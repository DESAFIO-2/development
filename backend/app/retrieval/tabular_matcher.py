"""Correspondência determinística de Denominação Comum Brasileira (DCB) na base Gold."""

from __future__ import annotations

import re
from collections import Counter

from app.application.catalog_labels import label_key, medication_labels
from app.application.ports import CanonicalMedicationItem
from app.retrieval.pharmacotechnical_rules import (
    CONTROLLED_FORMS,
    CONTROLLED_RELEASE_PROFILES,
    CONTROLLED_SALTS,
    LASA_LOOKUP,
    LASA_PAIRS,
    NON_NUMERIC_CONCENTRATIONS,
    MatchStage,
    MedicationResolution,
    ResolutionStatus,
    extrair_forma_controlada,
    extrair_perfil_liberacao,
    extrair_sal_controlado,
)
from app.retrieval.phonetics_ptbr import distancia_edicao, metaphone_ptbr, similaridade_bigramas
from app.retrieval.text_normalizer import normalizar_texto_pt


class TabularDCBMatcher:
    """Busca determinística e fuzzy ponderada por sobreposição de termos de princípios ativos."""

    _IGNORED_SALTS: frozenset[str] = frozenset(
        {
            "cloridrato",
            "maleato",
            "besilato",
            "sulfato",
            "fumarato",
            "hemifumarato",
            "potassica",
            "sodica",
            "sodico",
            "calcica",
            "hidratada",
            "di",
            "hidratado",
            "humana",
            "mg",
            "mcg",
            "ui",
            "ml",
        }
    )

    _DOSE_PART = (
        r"(?<!\()\b\d+(?:[.,]\d+)*(?:/\d+(?:[.,]\d+)*)*\s*"
        r"(?:mcg|mg|g|ui|ml|meq|u|l|%)(?!\w)"
        r"(?:\s*/\s*(?:\d+(?:[.,]\d+)*\s*)?(?:ml|g|l|dose)\b)?"
        r"(?:\s*\((?:libera[cç][aã]o\s+de|\d+(?:[.,]\d+)?%)[^)]*\))?"
    )
    _DOSE = re.compile(_DOSE_PART + r"(?:\s*\+\s*" + _DOSE_PART + r")*", re.IGNORECASE)
    _INTERLEAVED_DOSE = re.compile(rf"{_DOSE_PART}\s*\+\s*[a-zA-ZÀ-ÿ]", re.IGNORECASE)
    _PACKAGE_SUFFIX_RE = re.compile(
        r"\((?:sistemadeaplicacao|apresentacoes?de|frasco|ampola|caneta|seringa|dispositivo"
        r"|tubo|bisnaga|bolsa|liberacaode|\d+(?:\.\d+)?%)[^)]*\)$"
    )
    _EQUIVALENCIAS_CONCENTRACAO_SCOPED: dict[str, tuple[frozenset[str], ...]] = {
        "sacubitril valsartana sodica hidratada": (
            frozenset({"97mg+103mg", "200mg"}),
            frozenset({"49mg+51mg", "100mg"}),
            frozenset({"24mg+26mg", "50mg"}),
        ),
        "sulfato de salbutamol": (frozenset({"100mcg", "100mcg/dose"}),),
    }

    @staticmethod
    def normalizar_concentracao(concentracao: str) -> str:
        # Remove separador de milhar brasileiro (5.000, 1.000) preservando decimais (0.25).
        sem_milhar = re.sub(
            r"(?<![\d.,])([1-9]\d{0,2}(?:\.\d{3})+)(?![\d.,])",
            lambda m: m.group(1).replace(".", ""),
            concentracao,
        )
        valor = re.sub(r"\s+", "", sem_milhar.lower().replace(",", "."))
        # Abreviação de composição (97/103 mg), sem somar doses ou converter unidades.
        composto = re.fullmatch(r"(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)(mcg|mg|g|ui)", valor)
        if composto:
            primeiro, segundo, unidade = composto.groups()
            return f"{primeiro}{unidade}+{segundo}{unidade}"
        return valor

    @classmethod
    def normalizar_concentracao_nucleo(cls, concentracao: str) -> str:
        """Extrai o núcleo da concentração sem sufixo documental de embalagem ou percentual."""
        norm = cls.normalizar_concentracao(concentracao)
        sem_sufixo = cls._PACKAGE_SUFFIX_RE.sub("", norm)
        # Trata notação "(5mg+50mg)/ml" -> "5mg+50mg/ml"
        sem_sufixo = re.sub(r"^\(([^()]+)\)(/ml|/dose|/g)$", r"\1\2", sem_sufixo)
        return sem_sufixo

    @classmethod
    def _doses_equivalentes(cls, norm_dcb: str, dose_consulta: str, dose_catalogo: str) -> bool:
        if not dose_consulta or dose_consulta == dose_catalogo:
            return True
        pares = cls._EQUIVALENCIAS_CONCENTRACAO_SCOPED.get(norm_dcb, ())
        if any(dose_consulta in par and dose_catalogo in par for par in pares):
            return True
        nucleo_consulta = cls.normalizar_concentracao_nucleo(dose_consulta)
        nucleo_catalogo = cls.normalizar_concentracao_nucleo(dose_catalogo)
        if nucleo_consulta and nucleo_consulta == nucleo_catalogo:
            # Omitir detalhe é permitido; contradizer detalhe explícito não é.
            sufixo_consulta = cls._PACKAGE_SUFFIX_RE.search(dose_consulta)
            sufixo_catalogo = cls._PACKAGE_SUFFIX_RE.search(dose_catalogo)
            return sufixo_consulta is None or (
                sufixo_catalogo is not None and sufixo_consulta.group() == sufixo_catalogo.group()
            )
        return False

    def doses_compativeis(self, consulta: str, doses_texto: set[str], concentracao: str) -> bool:
        """Confirma ambas as grafias contra a mesma apresentação do catálogo."""
        if not concentracao or not doses_texto:
            return True
        if len(doses_texto) > 1:
            return False
        dose_unica = next(iter(doses_texto))
        dose_item = self.normalizar_concentracao(concentracao)
        if dose_unica == dose_item:
            return True
        return any(
            self._doses_equivalentes(
                normalizar_texto_pt(med.dcb_name),
                dose_unica,
                self.normalizar_concentracao(med.concentration),
            )
            for _, med in self.casar(consulta, concentracao=concentracao, deduplicar=False)
        )

    @classmethod
    def _nome_componente(cls, nome: str) -> tuple[str, ...]:
        return tuple(
            t
            for t in normalizar_texto_pt(nome).split()
            if t not in cls._IGNORED_SALTS and t not in {"de", "do", "da"}
        )

    def _associacoes_intercaladas(self, texto: str) -> list[CanonicalMedicationItem]:
        """Confirma cada par ingrediente/dose, inclusive quando a ordem é invertida."""
        pares: dict[tuple[str, ...], str] = {}
        for trecho in texto.strip().rstrip("?.!").split("+"):
            match = re.fullmatch(rf"\s*([a-zA-ZÀ-ÿ -]+?)\s+({self._DOSE_PART})\s*", trecho)
            if not match:
                return []
            nome, dose = match.groups()
            chave = self._nome_componente(nome)
            if not chave or chave in pares:
                return []
            pares[chave] = self.normalizar_concentracao(dose)
        encontrados = []
        for med in self.medications:
            nomes = med.dcb_name.split("+")
            doses = self.normalizar_concentracao(med.concentration).split("+")
            if len(nomes) != len(doses) or len(nomes) != len(pares):
                continue
            documentados = {
                self._nome_componente(nome): dose for nome, dose in zip(nomes, doses, strict=True)
            }
            if documentados == pares:
                encontrados.append(med)
        return encontrados

    def doses_no_texto(self, texto: str) -> set[str]:
        """Extrai doses; associação intercalada não confirmada exige abstenção."""
        if self._INTERLEAVED_DOSE.search(texto):
            candidatos = self._associacoes_intercaladas(texto)
            doses = {self.normalizar_concentracao(m.concentration) for m in candidatos}
            if len(doses) != 1:
                raise ValueError("Associação intercalada não confirmada no catálogo")
            return doses
        return {self.normalizar_concentracao(dose) for dose in self._DOSE.findall(texto)}

    @classmethod
    def tem_numero_nao_interpretado(cls, texto: str) -> bool:
        """Número sem unidade reconhecida exige confirmação da apresentação."""
        residual = cls._DOSE.sub("", texto)
        residual = re.sub(r"\bdiabetes\s+tipo\s+[12]\b", "", residual, flags=re.IGNORECASE)
        # Quantidade de embalagem não é uma segunda concentração. Só aceitar
        # números administrativos explicitamente identificados; nunca descartar
        # o resto de uma composição porque a primeira dose foi reconhecida.
        residual = re.sub(
            r"\b\d+\s*(?:comprimidos|capsulas|cápsulas|ampolas|unidades)\b",
            "",
            residual,
            flags=re.IGNORECASE,
        )
        return bool(re.search(r"\d", residual))

    def __init__(self, medications: list[CanonicalMedicationItem]) -> None:
        self.medications = medications
        self._labels: dict[str, list[CanonicalMedicationItem]] = {}
        self._cache_nucleos_foneticos: (
            tuple[
                tuple[str, str, int, tuple[str, str] | None, str, int, dict[str, int]],
                ...,
            ]
            | None
        ) = None
        self._cache_mapa_nucleos: dict[str, str] | None = None
        indexed: list[tuple[CanonicalMedicationItem, str, tuple[str, ...], str, str]] = []
        for med in medications:
            for label in medication_labels(med):
                self._labels.setdefault(label_key(label), []).append(med)
            norm_dcb = normalizar_texto_pt(med.dcb_name)
            dcb_tokens = [t for t in norm_dcb.split() if len(t) > 2]
            core_tokens = tuple(
                [t for t in dcb_tokens if t not in self._IGNORED_SALTS] or dcb_tokens
            )
            indexed.append(
                (
                    med,
                    norm_dcb,
                    core_tokens,
                    self.normalizar_concentracao(med.concentration),
                    normalizar_texto_pt(med.concentration),
                )
            )
        self._indexed_meds: tuple[
            tuple[CanonicalMedicationItem, str, tuple[str, ...], str, str], ...
        ] = tuple(indexed)
        self._indexed_by_obj: dict[
            int, tuple[CanonicalMedicationItem, str, tuple[str, ...], str, str]
        ] = {id(entry[0]): entry for entry in self._indexed_meds}

    def rotulo_documental(self, texto: str) -> list[CanonicalMedicationItem]:
        """Reconhece inclusive números da DCB e descrições compostas literais."""
        return self._labels.get(label_key(texto), [])

    @staticmethod
    def _forma_compativel(forma_consulta: str, forma_catalogo: str) -> bool:
        consulta_norm = normalizar_texto_pt(forma_consulta)
        if not consulta_norm:
            return True
        catalogo_norm = normalizar_texto_pt(forma_catalogo)
        if consulta_norm == catalogo_norm:
            return True
        alternativas = {
            parte.strip() for parte in re.split(r"\s+ou\s+", catalogo_norm) if parte.strip()
        }
        return consulta_norm in alternativas

    def filtrar_rotulo(
        self, candidatos: list[CanonicalMedicationItem], *, dcb: str, dose: str, forma: str
    ) -> list[tuple[float, CanonicalMedicationItem]]:
        return [
            (1.0, med)
            for med in candidatos
            if (not dcb or label_key(dcb) == label_key(med.dcb_name))
            and self._doses_equivalentes(
                normalizar_texto_pt(med.dcb_name),
                self.normalizar_concentracao(dose),
                self.normalizar_concentracao(med.concentration),
            )
            and self._forma_compativel(forma, med.pharmaceutical_form)
        ]

    def casar(
        self, consulta: str, *, concentracao: str = "", forma: str = "", deduplicar: bool = True
    ) -> list[tuple[float, CanonicalMedicationItem]]:
        """Retorna medicamentos canônicos casados com a consulta e score em [0, 1]."""
        norm_query = normalizar_texto_pt(consulta)
        query_tokens = set(norm_query.split())
        matches: list[tuple[float, CanonicalMedicationItem]] = []

        dose = self.normalizar_concentracao(concentracao)
        padded_query = f" {norm_query} "

        if self._INTERLEAVED_DOSE.search(consulta):
            candidatos_idx = [
                self._indexed_by_obj[id(med)]
                for med in self._associacoes_intercaladas(consulta)
                if id(med) in self._indexed_by_obj
            ]
        else:
            candidatos_idx = list(self._indexed_meds)

        for med, norm_dcb, core_tokens, conc_dose, norm_conc in candidatos_idx:
            if not core_tokens:
                continue
            if f" {norm_dcb} " in padded_query:
                score = 0.95
            else:
                if not all(t in query_tokens for t in core_tokens):
                    continue
                score = 0.95
            if dose and not self._doses_equivalentes(norm_dcb, dose, conc_dose):
                continue
            if forma and not self._forma_compativel(forma, med.pharmaceutical_form):
                continue

            if norm_conc and norm_conc in norm_query:
                score = min(1.0, score + 0.05)

            matches.append((round(score, 4), med))

        matches.sort(key=lambda item: item[0], reverse=True)

        if not deduplicar:
            return matches

        # Deduplica por dcb_name mantendo maior score
        vistos: set[str] = set()
        unicos: list[tuple[float, CanonicalMedicationItem]] = []
        for score, med in matches:
            if med.dcb_name not in vistos:
                vistos.add(med.dcb_name)
                unicos.append((score, med))

        return unicos

    def _indice_nucleos_unicos(self) -> dict[str, str]:
        por_nucleo: dict[str, list[str]] = {}
        for med in self.medications:
            norm_dcb = normalizar_texto_pt(med.dcb_name)
            if any(ch.isdigit() for ch in norm_dcb):
                continue
            dcb_tokens = [t for t in norm_dcb.split() if len(t) > 2]
            core_tokens = [t for t in dcb_tokens if t not in self._IGNORED_SALTS] or dcb_tokens
            if len(core_tokens) != 1:
                continue
            nucleo = core_tokens[0]
            if re.fullmatch(r"[a-z]{6,}", nucleo):
                por_nucleo.setdefault(nucleo, []).append(med.dcb_name)

        nomes_unicos: dict[str, str] = {}
        for nucleo, dcbs in por_nucleo.items():
            # Inclui variantes com/sem sal do mesmo princípio ativo (ex.: atorvastatina cálcica),
            # desde que todas compartilhem exatamente o mesmo núcleo não-sal.
            nucleos_distintos = {
                tuple(
                    t
                    for t in normalizar_texto_pt(d).split()
                    if len(t) > 2 and t not in self._IGNORED_SALTS
                )
                for d in dcbs
            }
            if len(nucleos_distintos) == 1:
                nomes_unicos[nucleo] = sorted(dcbs, key=len)[0]
        return nomes_unicos

    @staticmethod
    def _distancia_edicao_ou_transposicao_1(token: str, alvo: str) -> bool:
        if abs(len(token) - len(alvo)) > 1:
            return False
        if len(token) == len(alvo):
            diffs = [i for i, (a, b) in enumerate(zip(token, alvo, strict=True)) if a != b]
            return len(diffs) == 1 or (
                len(diffs) == 2
                and diffs[1] == diffs[0] + 1
                and token[diffs[0]] == alvo[diffs[1]]
                and token[diffs[1]] == alvo[diffs[0]]
            )
        menor, maior = sorted((token, alvo), key=len)
        return any(maior[:i] + maior[i + 1 :] == menor for i in range(len(maior)))

    def sugerir_correcao_ortografica(self, consulta: str) -> tuple[str, str] | None:
        """Sugere correção única por núcleo DCB (edição <= 1 ou quebra silábica)."""
        if self.casar(consulta):
            return None
        norm_query = normalizar_texto_pt(consulta)
        nomes_unicos = self._indice_nucleos_unicos()
        sugestoes: set[tuple[str, str]] = set()
        for token in re.findall(r"\b[a-z]{6,}\b", norm_query):
            for norm_nome, nome_original in nomes_unicos.items():
                if self._distancia_edicao_ou_transposicao_1(token, norm_nome):
                    corrigida = re.sub(rf"\b{re.escape(token)}\b", norm_nome, norm_query)
                    sugestoes.add((nome_original, corrigida))
        if sugestoes:
            return next(iter(sugestoes)) if len(sugestoes) == 1 else None

        palavras = norm_query.split()
        for t1, t2 in zip(palavras, palavras[1:], strict=False):
            if not (t1.isalpha() and t2.isalpha() and len(t1) >= 5 and 1 <= len(t2) <= 3):
                continue
            junto = t1 + t2
            if len(junto) < 6:
                continue
            for norm_nome, nome_original in nomes_unicos.items():
                if junto == norm_nome or self._distancia_edicao_ou_transposicao_1(junto, norm_nome):
                    corrigida = re.sub(
                        rf"\b{re.escape(t1)}\s+{re.escape(t2)}\b",
                        norm_nome,
                        norm_query,
                    )
                    sugestoes.add((nome_original, corrigida))
        return next(iter(sugestoes)) if len(sugestoes) == 1 else None

    @staticmethod
    def extrair_sal_controlado(texto: str) -> str | None:
        return extrair_sal_controlado(texto)

    @staticmethod
    def extrair_forma_controlada(texto: str) -> str | None:
        return extrair_forma_controlada(texto)

    @staticmethod
    def extrair_perfil_liberacao(texto: str) -> str | None:
        return extrair_perfil_liberacao(texto)

    @classmethod
    def _nome_sem_sal(cls, nome: str) -> tuple[str, ...]:
        return tuple(
            t
            for t in normalizar_texto_pt(nome).split()
            if t not in cls._IGNORED_SALTS
            and t not in CONTROLLED_SALTS
            and t not in {"de", "do", "da"}
        )

    @classmethod
    def _sal_compativel(cls, sal_consulta: str | None, med: CanonicalMedicationItem) -> bool:
        if sal_consulta is None:
            return True
        sal_catalogo = cls.extrair_sal_controlado(med.dcb_name)
        return sal_catalogo == sal_consulta

    @classmethod
    def _forma_controlada_compativel(
        cls, forma_consulta: str | None, med: CanonicalMedicationItem
    ) -> bool:
        if forma_consulta is None:
            return True
        forma_cat_norm = normalizar_texto_pt(med.pharmaceutical_form)
        if not forma_cat_norm or forma_cat_norm == "forma nao informada":
            return False
        if cls._forma_compativel(forma_consulta, med.pharmaceutical_form):
            return True
        forma_cat_ctrl = cls.extrair_forma_controlada(med.pharmaceutical_form)
        if forma_cat_ctrl is not None and forma_cat_ctrl == forma_consulta:
            return True
        if forma_consulta == "nasal":
            return "nasal" in forma_cat_norm or "nasal" in normalizar_texto_pt(med.notes)
        if forma_consulta == "inalacao oral":
            return "inalacao" in forma_cat_norm or "aerossol" in forma_cat_norm
        if forma_consulta == "injetavel":
            return "injetavel" in forma_cat_norm
        if forma_consulta == "oftalmica":
            return "oftalmic" in forma_cat_norm or "colirio" in forma_cat_norm
        return False

    @classmethod
    def _perfil_liberacao_compativel(
        cls, perfil_consulta: str | None, med: CanonicalMedicationItem
    ) -> bool:
        if perfil_consulta is None:
            return True
        forma_norm = normalizar_texto_pt(med.pharmaceutical_form)
        perfil_catalogo = cls.extrair_perfil_liberacao(
            f"{med.dcb_name} {med.pharmaceutical_form} {med.notes}"
        )
        if perfil_consulta == "prolongada":
            return perfil_catalogo == "prolongada"
        if perfil_consulta == "imediata":
            # Não assumir liberação imediata quando a forma no catálogo não foi informada.
            return (
                bool(forma_norm)
                and forma_norm != "forma nao informada"
                and perfil_catalogo != "prolongada"
            )
        return True

    @classmethod
    def _tem_concentracao_numerica(cls, concentracao: str) -> bool:
        return normalizar_texto_pt(concentracao) not in NON_NUMERIC_CONCENTRATIONS

    @staticmethod
    def _assinatura_caracteres(palavra: str) -> tuple[int, dict[str, int]]:
        mask = 0
        for ch in palavra:
            offset = ord(ch) - 97
            if 0 <= offset < 26:
                mask |= 1 << offset
        return mask, dict(Counter(palavra))

    def _obter_indice_fonetico(
        self,
    ) -> tuple[
        dict[str, str],
        tuple[tuple[str, str, int, tuple[str, str] | None, str, int, dict[str, int]], ...],
    ]:
        if self._cache_nucleos_foneticos is not None and self._cache_mapa_nucleos is not None:
            return self._cache_mapa_nucleos, self._cache_nucleos_foneticos
        nomes_unicos = self._indice_nucleos_unicos()
        # Inclui também núcleos de 5 letras fora de _indice_nucleos_unicos (que começa em 6).
        por_nucleo_5: dict[str, set[str]] = {}
        for med in self.medications:
            norm_dcb = normalizar_texto_pt(med.dcb_name)
            if any(ch.isdigit() for ch in norm_dcb):
                continue
            dcb_tokens = [t for t in norm_dcb.split() if len(t) > 2]
            core = [t for t in dcb_tokens if t not in self._IGNORED_SALTS] or dcb_tokens
            if len(core) == 1 and re.fullmatch(r"[a-z]{5,}", core[0]):
                por_nucleo_5.setdefault(core[0], set()).add(med.dcb_name)
        for nucleo, dcbs in por_nucleo_5.items():
            if nucleo not in nomes_unicos:
                nomes_unicos[nucleo] = sorted(dcbs, key=len)[0]
        entradas = tuple(
            (
                nucleo,
                dcb_orig,
                len(nucleo),
                LASA_LOOKUP.get(nucleo),
                metaphone_ptbr(nucleo),
                *self._assinatura_caracteres(nucleo),
            )
            for nucleo, dcb_orig in nomes_unicos.items()
        )
        self._cache_mapa_nucleos = nomes_unicos
        self._cache_nucleos_foneticos = entradas
        return nomes_unicos, entradas

    def _candidatos_foneticos_restritos(
        self, consulta: str
    ) -> list[tuple[str, str, int, tuple[str, str] | None]]:
        """Estágio aproximado restrito a DCBs >= 5 letras, edição <= 20% e <= 2, nunca em doses."""
        norm_query = normalizar_texto_pt(consulta)
        nomes_unicos, entradas = self._obter_indice_fonetico()

        candidatos: dict[str, tuple[str, str, int, tuple[str, str] | None]] = {}
        tokens_alpha = [
            tok
            for tok in re.findall(r"\b[a-z]{5,}\b", norm_query)
            if tok not in CONTROLLED_SALTS
            and tok not in CONTROLLED_FORMS
            and tok not in CONTROLLED_RELEASE_PROFILES
        ]
        # Inclui também pares adjacentes colados para quebra silábica (ex.: "losartan na").
        palavras = norm_query.split()
        for t1, t2 in zip(palavras, palavras[1:], strict=False):
            if t1.isalpha() and t2.isalpha() and len(t1) >= 5 and 1 <= len(t2) <= 3:
                tokens_alpha.append(t1 + t2)

        for token in tokens_alpha:
            tok_len = len(token)
            meta_tok = metaphone_ptbr(token)
            mask_tok, cnt_tok = self._assinatura_caracteres(token)
            # Token igual a membro LASA ausente no catálogo (ex.: "hidroxizina" quando
            # "hidralazina" existe) aciona guarda LASA explicitamente sem chutar.
            par_direto = LASA_LOOKUP.get(token)
            if par_direto is not None:
                for membro in par_direto:
                    if membro in nomes_unicos and membro != token:
                        candidatos[membro] = (membro, nomes_unicos[membro], 0, par_direto)
            for (
                nucleo,
                dcb_orig,
                n_len,
                lasa_par,
                meta_nucleo,
                mask_nucleo,
                cnt_nucleo,
            ) in entradas:
                if token == nucleo:
                    continue
                max_dist = 3 if lasa_par is not None else 2
                if abs(tok_len - n_len) > max_dist:
                    continue
                if (mask_tok & ~mask_nucleo).bit_count() > max_dist or (
                    mask_nucleo & ~mask_tok
                ).bit_count() > max_dist:
                    continue
                excesso_tok = sum(
                    c - cnt_nucleo.get(ch, 0)
                    for ch, c in cnt_tok.items()
                    if c > cnt_nucleo.get(ch, 0)
                )
                if excesso_tok > max_dist:
                    continue
                excesso_nuc = sum(
                    c - cnt_tok.get(ch, 0) for ch, c in cnt_nucleo.items() if c > cnt_tok.get(ch, 0)
                )
                if excesso_nuc > max_dist:
                    continue
                dist = distancia_edicao(token, nucleo)
                if dist > max_dist:
                    continue
                max_len = tok_len if tok_len >= n_len else n_len
                if lasa_par is None and (dist / max_len) > 0.20:
                    continue
                if lasa_par is not None and (dist / max_len) > 0.28:
                    continue
                sim = similaridade_bigramas(token, nucleo)
                # Portmanteau / colisão LASA (ex.: "clonazepina" entre "clonazepam" e "clozapina"):
                # tolera até 3 edições apenas para disparar alerta AMBIGUO_DESAMBIGUACAO.
                e_colisao_lasa = (
                    lasa_par is not None and dist <= 3 and (dist / max_len) <= 0.28 and sim >= 0.60
                )
                if not e_colisao_lasa and (dist > 2 or (dist / max_len) > 0.20):
                    continue
                meta_match = bool(meta_tok) and meta_tok == meta_nucleo
                limiar_sim = 0.55 if lasa_par is not None else 0.65
                if not (
                    e_colisao_lasa or meta_match or (dist == 1 and sim >= 0.55) or sim >= limiar_sim
                ):
                    continue
                anterior = candidatos.get(nucleo)
                if anterior is None or dist < anterior[2]:
                    candidatos[nucleo] = (nucleo, dcb_orig, dist, lasa_par)

        return sorted(candidatos.values(), key=lambda item: (item[2], item[0]))

    def resolver_item(
        self,
        consulta: str,
        *,
        concentracao: str = "",
        forma: str = "",
        sal: str = "",
        perfil_liberacao: str = "",
    ) -> MedicationResolution:
        """Resolve item com limiares por campo, guarda LASA e 4 estados explícitos (SPEC-17)."""
        sal_det = self.extrair_sal_controlado(sal) or self.extrair_sal_controlado(consulta)
        forma_det = self.extrair_forma_controlada(forma) or self.extrair_forma_controlada(consulta)
        perfil_det = self.extrair_perfil_liberacao(
            perfil_liberacao
        ) or self.extrair_perfil_liberacao(consulta)

        conc_det = self.normalizar_concentracao(concentracao) if concentracao.strip() else ""
        if not conc_det:
            try:
                doses = self.doses_no_texto(consulta)
            except ValueError:
                return MedicationResolution(
                    status="NAO_RESOLVIDO",
                    query_original=consulta,
                    motivo="ASSOCIACAO_INTERCALADA_NAO_CONFIRMADA",
                    sal_detectado=sal_det,
                    forma_detectada=forma_det,
                    perfil_liberacao_detectado=perfil_det,
                )
            if len(doses) > 1:
                return MedicationResolution(
                    status="AMBIGUO_DESAMBIGUACAO",
                    query_original=consulta,
                    motivo="MULTIPLAS_CONCENTRACOES_NA_MESMA_MENCAO",
                    sal_detectado=sal_det,
                    forma_detectada=forma_det,
                    perfil_liberacao_detectado=perfil_det,
                )
            if len(doses) == 1:
                conc_det = next(iter(doses))

        # Estágio 2: match exato normalizado (0% tolerância em concentração/unidade).
        brutos_dcb = self.casar(consulta, concentracao="", forma="", deduplicar=False)
        if not brutos_dcb:
            rotulos = self.rotulo_documental(consulta)
            brutos_dcb = [(1.0, med) for med in rotulos]

        if not brutos_dcb:
            # Estágio 3 + Guarda LASA: aproximação fonética/ortográfica restrita -> nunca chuta.
            aprox = self._candidatos_foneticos_restritos(consulta)
            if aprox:
                lasa_hit = next((item[3] for item in aprox if item[3] is not None), None)
                opcoes: list[str] = []
                if lasa_hit is not None:
                    for membro in lasa_hit:
                        for _, dcb_orig, _, _ in aprox:
                            if membro in normalizar_texto_pt(dcb_orig) and dcb_orig not in opcoes:
                                opcoes.append(dcb_orig)
                        if not any(membro in normalizar_texto_pt(o) for o in opcoes):
                            opcoes.append(membro)
                for _, dcb_orig, _, _ in aprox:
                    if dcb_orig not in opcoes:
                        opcoes.append(dcb_orig)
                return MedicationResolution(
                    status="AMBIGUO_DESAMBIGUACAO",
                    query_original=consulta,
                    candidatos_desambiguacao=tuple(opcoes),
                    lasa_alerta=lasa_hit is not None,
                    lasa_par=lasa_hit,
                    motivo=(
                        "COLISAO_LASA_REQUER_CONFIRMACAO"
                        if lasa_hit is not None
                        else "APROXIMACAO_FONETICA_REQUER_CONFIRMACAO"
                    ),
                    sal_detectado=sal_det,
                    concentracao_detectada=conc_det or None,
                    forma_detectada=forma_det,
                    perfil_liberacao_detectado=perfil_det,
                    estagio_match="fonetico_aproximado",
                )
            return MedicationResolution(
                status="NAO_RESOLVIDO",
                query_original=consulta,
                motivo="ITEM_NAO_ENCONTRADO_NO_CATALOGO",
                sal_detectado=sal_det,
                concentracao_detectada=conc_det or None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
            )

        # Seleciona a família de princípio ativo de maior score exato.
        melhor_score = brutos_dcb[0][0]
        candidatos_top = [med for score, med in brutos_dcb if score >= melhor_score - 0.05]
        # Quando uma consulta menciona um único princípio ativo (ex.: "beclometasona"),
        # separa apresentações monoproduto de associações fixas com "+".
        if "+" not in consulta:
            monoprodutos = [m for m in candidatos_top if "+" not in m.dcb_name]
            if monoprodutos:
                candidatos_top = monoprodutos

        # Quando o usuário omite o sal (ex.: "metoprolol 100 mg"), incluir todas as variantes
        # salinas do mesmo princípio ativo (succinato e tartarato) para nunca chutar sal.
        if sal_det is None and "+" not in consulta:
            nucleos_base = {self._nome_sem_sal(m.dcb_name) for m in candidatos_top}
            ids_vistos = {m.medication_id for m in candidatos_top}
            for med in self.medications:
                if (
                    "+" not in med.dcb_name
                    and med.medication_id not in ids_vistos
                    and self._nome_sem_sal(med.dcb_name) in nucleos_base
                ):
                    candidatos_top.append(med)
                    ids_vistos.add(med.medication_id)

        # Aplica filtros farmacotécnicos controlados (sal e perfil de liberação).
        filtrados_sal = [m for m in candidatos_top if self._sal_compativel(sal_det, m)]
        if sal_det is not None and not filtrados_sal:
            return MedicationResolution(
                status="NAO_RESOLVIDO",
                query_original=consulta,
                dcb_canonica=candidatos_top[0].dcb_name,
                apresentacoes_padronizadas=tuple(candidatos_top),
                motivo="SAL_NAO_COMPATIVEL_COM_CATALOGO",
                sal_detectado=sal_det,
                concentracao_detectada=conc_det or None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )
        candidatos_ativos = filtrados_sal or candidatos_top

        filtrados_perfil = [
            m for m in candidatos_ativos if self._perfil_liberacao_compativel(perfil_det, m)
        ]
        if perfil_det is not None and not filtrados_perfil:
            return MedicationResolution(
                status="NAO_RESOLVIDO",
                query_original=consulta,
                dcb_canonica=candidatos_ativos[0].dcb_name,
                apresentacoes_padronizadas=tuple(candidatos_ativos),
                motivo="PERFIL_LIBERACAO_NAO_ENCONTRADO",
                sal_detectado=sal_det,
                concentracao_detectada=conc_det or None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )
        candidatos_ativos = filtrados_perfil or candidatos_ativos

        # Verifica se há empate entre princípios ativos distintos (núcleo sem sal distinto).
        nucleos_distintos = {self._nome_sem_sal(m.dcb_name) for m in candidatos_ativos}
        if len(nucleos_distintos) > 1:
            nomes = tuple(dict.fromkeys(m.dcb_name for m in candidatos_ativos))
            lasa_empate = next(
                (
                    LASA_LOOKUP[tok]
                    for nucleo in nucleos_distintos
                    for tok in nucleo
                    if tok in LASA_LOOKUP
                ),
                None,
            )
            return MedicationResolution(
                status="AMBIGUO_DESAMBIGUACAO",
                query_original=consulta,
                apresentacoes_padronizadas=tuple(candidatos_ativos),
                candidatos_desambiguacao=nomes,
                lasa_alerta=lasa_empate is not None,
                lasa_par=lasa_empate,
                motivo="EMPATE_ENTRE_PRINCIPIOS_ATIVOS",
                sal_detectado=sal_det,
                concentracao_detectada=conc_det or None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )

        dcb_canonica = candidatos_ativos[0].dcb_name

        # Filtro estrito de concentração (0% tolerância a edição).
        if conc_det:
            filtrados_conc = [
                m
                for m in candidatos_ativos
                if self._doses_equivalentes(
                    normalizar_texto_pt(m.dcb_name),
                    conc_det,
                    self.normalizar_concentracao(m.concentration),
                )
            ]
            if not filtrados_conc:
                return MedicationResolution(
                    status="NAO_RESOLVIDO",
                    query_original=consulta,
                    dcb_canonica=dcb_canonica,
                    apresentacoes_padronizadas=tuple(candidatos_ativos),
                    motivo="CONCENTRACAO_NAO_ENCONTRADA_NO_CATALOGO",
                    sal_detectado=sal_det,
                    concentracao_detectada=conc_det,
                    forma_detectada=forma_det,
                    perfil_liberacao_detectado=perfil_det,
                    estagio_match="exato",
                )
            candidatos_ativos = filtrados_conc

        # Filtro estrito de forma farmacêutica (vocabulário controlado).
        if forma_det is not None:
            filtrados_forma = [
                m for m in candidatos_ativos if self._forma_controlada_compativel(forma_det, m)
            ]
            if not filtrados_forma:
                return MedicationResolution(
                    status="NAO_RESOLVIDO",
                    query_original=consulta,
                    dcb_canonica=dcb_canonica,
                    apresentacoes_padronizadas=tuple(candidatos_ativos),
                    motivo="FORMA_FARMACEUTICA_NAO_ENCONTRADA",
                    sal_detectado=sal_det,
                    concentracao_detectada=conc_det or None,
                    forma_detectada=forma_det,
                    perfil_liberacao_detectado=perfil_det,
                    estagio_match="exato",
                )
            candidatos_ativos = filtrados_forma

        # Se não houve concentração interpretável mas há número solto (ex.: "losartana 999"),
        # falhar fechado como NAO_RESOLVIDO em vez de promover a VTM sem concentração.
        if not conc_det and self.tem_numero_nao_interpretado(consulta):
            return MedicationResolution(
                status="NAO_RESOLVIDO",
                query_original=consulta,
                dcb_canonica=dcb_canonica,
                apresentacoes_padronizadas=tuple(candidatos_ativos),
                motivo="CONCENTRACAO_SEM_UNIDADE_OU_NAO_INTERPRETADA",
                sal_detectado=sal_det,
                concentracao_detectada=None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )

        # Distinção explícita VTM (princípio ativo sem apresentação) vs VMP (apresentação fechada).
        requer_conc_numerica = any(
            self._tem_concentracao_numerica(m.concentration) for m in candidatos_ativos
        )
        if requer_conc_numerica and not conc_det:
            rotulos_ap = tuple(
                dict.fromkeys(
                    f"{m.dcb_name} {m.concentration} ({m.pharmaceutical_form})"
                    for m in candidatos_ativos
                )
            )
            return MedicationResolution(
                status="RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
                query_original=consulta,
                dcb_canonica=dcb_canonica,
                item_resolvido=None,
                apresentacoes_padronizadas=tuple(candidatos_ativos),
                candidatos_desambiguacao=rotulos_ap,
                motivo="PRINCIPIO_ATIVO_SEM_CONCENTRACAO_INFORMADA",
                sal_detectado=sal_det,
                concentracao_detectada=None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )

        # Se ainda restam múltiplas formas farmacêuticas explícitas distintas para a mesma
        # concentração (ex.: dipirona 500 mg/mL solução oral vs injetável), não chutar forma.
        formas_explicitas = {
            normalizar_texto_pt(m.pharmaceutical_form)
            for m in candidatos_ativos
            if normalizar_texto_pt(m.pharmaceutical_form) not in {"", "forma nao informada"}
        }
        sais_distintos = {
            self.extrair_sal_controlado(m.dcb_name)
            for m in candidatos_ativos
            if self.extrair_sal_controlado(m.dcb_name) is not None
        }
        rotas_distintas = {m.dispensation_route for m in candidatos_ativos}
        if len(formas_explicitas) > 1 or len(sais_distintos) > 1 or len(rotas_distintas) > 1:
            rotulos_ap = tuple(
                dict.fromkeys(
                    f"{m.dcb_name} {m.concentration} ({m.pharmaceutical_form})"
                    for m in candidatos_ativos
                )
            )
            return MedicationResolution(
                status="RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
                query_original=consulta,
                dcb_canonica=dcb_canonica,
                item_resolvido=None,
                apresentacoes_padronizadas=tuple(candidatos_ativos),
                candidatos_desambiguacao=rotulos_ap,
                motivo="MULTIPLAS_FORMAS_OU_ROTAS_PARA_CONCENTRACAO",
                sal_detectado=sal_det,
                concentracao_detectada=conc_det or None,
                forma_detectada=forma_det,
                perfil_liberacao_detectado=perfil_det,
                estagio_match="exato",
            )

        # Preferir a entrada com forma farmacêutica explícita quando houver registro complementar
        # "forma não informada" (ex.: metformina 500 mg comprimido vs PFPB sem forma).
        escolhido = next(
            (
                m
                for m in candidatos_ativos
                if normalizar_texto_pt(m.pharmaceutical_form) not in {"", "forma nao informada"}
            ),
            candidatos_ativos[0],
        )
        return MedicationResolution(
            status="RESOLVIDO_APRESENTACAO",
            query_original=consulta,
            dcb_canonica=escolhido.dcb_name,
            item_resolvido=escolhido,
            apresentacoes_padronizadas=tuple(candidatos_ativos),
            motivo="APRESENTACAO_UNIVOCA_CONFIRMADA",
            sal_detectado=sal_det,
            concentracao_detectada=conc_det
            or self.normalizar_concentracao(escolhido.concentration),
            forma_detectada=forma_det
            or self.extrair_forma_controlada(escolhido.pharmaceutical_form),
            perfil_liberacao_detectado=perfil_det,
            estagio_match="exato",
        )


__all__ = [
    "CONTROLLED_FORMS",
    "CONTROLLED_RELEASE_PROFILES",
    "CONTROLLED_SALTS",
    "LASA_PAIRS",
    "CanonicalMedicationItem",
    "MatchStage",
    "MedicationResolution",
    "ResolutionStatus",
    "TabularDCBMatcher",
]
