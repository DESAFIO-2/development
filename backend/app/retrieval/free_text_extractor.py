"""Extração determinística de medicamentos, território e multi-intenções em texto livre."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.config import settings
from app.retrieval.tabular_matcher import (
    CONTROLLED_FORMS,
    CONTROLLED_RELEASE_PROFILES,
    CONTROLLED_SALTS,
    MedicationResolution,
    TabularDCBMatcher,
)
from app.retrieval.text_normalizer import PT_STOPWORDS, normalizar_texto_pt

IntentType = Literal[
    "COBERTURA_E_ROTA",
    "NORMAS_E_DOCUMENTOS",
    "ESTOQUE_DISPONIBILIDADE",
    "REDE_PFPB",
    "UNIDADES_TERRITORIAIS",
]

TerritorialStatus = Literal["RA_RESOLVIDA", "RA_NAO_RESOLVIDA"]

_GENERIC_TERRITORIAL_ALIASES: frozenset[str] = frozenset(
    {"sul", "norte", "centro", "leste", "oeste", "areal", "metropolitana", "setor sul"}
)

_CEAF_POLE_PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"\b(?:ceaf|alto\s+custo)\s+(?:da\s+|do\s+|de\s+|na\s+|no\s+)?asa\s+sul\b"),
        "CEAF Asa Sul",
        "Plano Piloto",
    ),
    (
        re.compile(r"\b(?:ceaf|alto\s+custo)\s+(?:da\s+|do\s+|de\s+|na\s+|no\s+)?ceilandia\b"),
        "CEAF Ceilândia",
        "Ceilândia",
    ),
    (
        re.compile(r"\b(?:ceaf|alto\s+custo)\s+(?:da\s+|do\s+|de\s+|na\s+|no\s+)?gama\b"),
        "CEAF Gama",
        "Gama",
    ),
)

_INTENT_PATTERNS: tuple[tuple[IntentType, re.Pattern[str]], ...] = (
    (
        "COBERTURA_E_ROTA",
        re.compile(
            r"\b(?:tem\s+no\s+sus|cobertura|coberto|padronizado|gratuit[ao]s?|de\s+graca"
            r"|onde\s+(?:retiro|retirar|pego|pegar|busco|buscar|consigo|conseguir)"
            r"|qual\s+(?:o\s+)?(?:canal|rota)|rename|reme(?:\s+df)?)\b"
        ),
    ),
    (
        "NORMAS_E_DOCUMENTOS",
        re.compile(
            r"\b(?:receita|prescricao|validade|vale\s+quantos|quantos\s+dias|vence|renovar"
            r"|documentos?|o\s+que\s+levar|lme|pcdt|laudo|procuracao|terceiros?|representante"
            r"|sisreg|controle\s+especial|notificacao|norma\w*|regra\w*|exigencia\w*"
            r"|requisito\w*|jejum|preparo|medicamento\s+em\s+casa)\b"
        ),
    ),
    (
        "ESTOQUE_DISPONIBILIDADE",
        re.compile(
            r"\b(?:estoque|disponivel|disponibilidade|em\s+falta|faltando|saldo|chegou"
            r"|tem\s+(?:na\s+ubs|no\s+posto|no\s+ceaf|em\s+estoque))\b"
        ),
    ),
    (
        "REDE_PFPB",
        re.compile(
            r"\b(?:farmacia\s+popular|pfpb|credenciad[ao]s?|drogaria\w*\s+credenciad\w*"
            r"|aqui\s+tem\s+farmacia\s+popular)\b"
        ),
    ),
    (
        "UNIDADES_TERRITORIAIS",
        re.compile(
            r"\b(?:onde\s+fica|endereco|telefone|horario|localizacao|como\s+chegar"
            r"|ubs\s+\d+|policlinica|unidade\s+basica|posto\s+mais\s+proximo|mais\s+proxim[ao])\b"
        ),
    ),
)

_NON_DRUG_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "precisa",
        "receita",
        "estoque",
        "disponivel",
        "disponibilidade",
        "farmacia",
        "popular",
        "credenciada",
        "credenciadas",
        "posto",
        "saude",
        "unidade",
        "unidades",
        "basica",
        "endereco",
        "telefone",
        "horario",
        "documentos",
        "documento",
        "validade",
        "prazo",
        "buscar",
        "retirar",
        "retiro",
        "pegar",
        "pego",
        "conseguir",
        "consigo",
        "quero",
        "preciso",
        "gostaria",
        "saber",
        "quanto",
        "quantos",
        "tempo",
        "onde",
        "fica",
        "perto",
        "proximo",
        "proxima",
        "remedio",
        "remedios",
        "medicamento",
        "medicamentos",
        "medicacao",
        "cobertura",
        "padronizado",
        "padronizada",
        "padronizados",
        "padronizadas",
        "dispensacao",
        "generico",
        "genericos",
        "alternativa",
        "alternativas",
        "opcoes",
        "informacao",
        "informacoes",
        "gratuito",
        "gratuita",
        "gratuitos",
        "gratuitas",
        "graca",
        "tratamento",
        "componente",
        "ministerio",
        "secretaria",
        "protocolo",
        "representante",
        "documentacao",
        "controle",
        "especial",
        "procuracao",
        "laudo",
        "exame",
        "exames",
        "consulta",
        "paciente",
        "cartao",
        "cadastro",
        "brasilia",
        "distrito",
        "federal",
        "tambem",
        "posso",
        "tenho",
        "minha",
        "estou",
        "rinite",
        "asma",
        "pressao",
        "diabetes",
        "dor",
        "febre",
        "gripe",
        "jejum",
        "preparo",
        "renovar",
        "renovacao",
        "policlinica",
        "hospital",
        "alto",
        "custo",
        "ceaf",
        "sisreg",
        "pfpb",
        "rename",
    }
    | PT_STOPWORDS
    | set(CONTROLLED_SALTS)
    | set(CONTROLLED_FORMS)
    | set(CONTROLLED_RELEASE_PROFILES)
)

_DOSE_NEAR_TOKEN_RE = re.compile(
    r"\b(?P<cand>[a-z]{5,})\s+"
    r"(?P<dose>\d+(?:[.,]\d+)*\s*(?:mcg|mg|g|ui|ml|meq|u|%)"
    r"(?:\s*/\s*(?:\d+\s*)?(?:ml|g|dose))?)(?![a-z0-9])",
    re.IGNORECASE,
)
_RELEASE_NEAR_TOKEN_RE = re.compile(
    r"\b(?P<cand>[a-z]{5,})\s+(?P<rel>ap|xr|cr|sr|lp|retard)\b",
    re.IGNORECASE,
)


TerritorialMotivo = Literal["RESOLVIDA", "AUSENTE", "AMBIGUA", "FORA_DO_DF"]

_CIDADES_FORA_DF: frozenset[str] = frozenset(
    {
        "goiania",
        "anapolis",
        "valparaiso",
        "aguas lindas",
        "luziania",
        "formosa",
        "novo gama",
        "cidade ocidental",
        "santo antonio do descoberto",
        "planaltina de goias",
        "padre bernardo",
        "alexania",
        "cristalina",
        "sao paulo",
        "rio de janeiro",
        "belo horizonte",
        "curitiba",
        "salvador",
        "recife",
        "fortaleza",
        "porto alegre",
        "manaus",
        "belem",
        "goias",
    }
)


@dataclass(frozen=True)
class TerritorialResolution:
    """Resultado tipado da resolução territorial por vocabulário controlado."""

    status: TerritorialStatus
    ra_canonica: str | None = None
    subarea: str | None = None
    polo_ceaf: str | None = None
    fonte_alias: str | None = None
    motivo: TerritorialMotivo = "AUSENTE"
    candidatos_ambiguos: tuple[str, ...] = ()


@dataclass(frozen=True)
class FreeTextExtractionResult:
    """Saída estruturada da extração determinística de texto livre (SPEC-17 Seção 2.2)."""

    itens_extraidos: tuple[MedicationResolution, ...]
    territorio: TerritorialResolution
    intencoes: tuple[IntentType, ...]
    mencoes_brutas: tuple[str, ...] = ()


def extrair_intencoes(texto: str) -> tuple[IntentType, ...]:
    """Decompõe a consulta em todas as sub-intenções explícitas presentes no texto."""
    norm = normalizar_texto_pt(texto)
    if not norm:
        return ()
    encontradas: list[IntentType] = []
    for intent, pattern in _INTENT_PATTERNS:
        if pattern.search(norm):
            encontradas.append(intent)
    return tuple(encontradas)


def _carregar_aliases_territoriais(vocab_dir: Path) -> dict[str, tuple[str, str | None]]:
    aliases: dict[str, tuple[str, str | None]] = {}
    pfpb_path = vocab_dir / "pfpb_ra_aliases.json"
    if pfpb_path.exists():
        dados = json.loads(pfpb_path.read_bytes())
        for chave, info in dados.get("aliases", {}).items():
            chave_norm = normalizar_texto_pt(chave)
            if chave_norm and chave_norm not in _GENERIC_TERRITORIAL_ALIASES:
                aliases[chave_norm] = (str(info["ra"]), info.get("subarea"))
    df_path = vocab_dir / "df_ra_territorio.json"
    if df_path.exists():
        dados = json.loads(df_path.read_bytes())
        for chave, info in dados.get("unit_aliases", {}).items():
            chave_norm = normalizar_texto_pt(chave)
            if (
                chave_norm
                and chave_norm not in _GENERIC_TERRITORIAL_ALIASES
                and chave_norm not in aliases
            ):
                aliases[chave_norm] = (str(info["ra"]), info.get("subarea"))
    return aliases


class TerritorialExtractor:
    """Resolve menções de RA, subárea e polos CEAF via vocabulário controlado."""

    def __init__(self, vocab_dir: Path | None = None) -> None:
        base_dir = vocab_dir or (settings.data_processed_dir / "vocab")
        self._aliases = _carregar_aliases_territoriais(base_dir)
        self._sorted_aliases = sorted(self._aliases, key=len, reverse=True)
        self._alias_tokens = {
            tok for alias in self._aliases for tok in alias.split() if len(tok) >= 4
        }

    @property
    def alias_tokens(self) -> set[str]:
        return set(self._alias_tokens)

    def resolver(self, texto: str) -> TerritorialResolution:
        norm = normalizar_texto_pt(texto)
        if not norm:
            return TerritorialResolution(status="RA_NAO_RESOLVIDA", motivo="AUSENTE")

        for cidade_fora in _CIDADES_FORA_DF:
            if cidade_fora not in norm:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(cidade_fora)}(?![a-z0-9])", norm):
                return TerritorialResolution(
                    status="RA_NAO_RESOLVIDA",
                    motivo="FORA_DO_DF",
                    fonte_alias=cidade_fora,
                )

        polos_encontrados: list[tuple[str, str, str]] = []
        for pattern, polo_nome, polo_ra in _CEAF_POLE_PATTERNS:
            if pattern.search(norm):
                polos_encontrados.append((polo_nome, polo_ra, polo_nome.removeprefix("CEAF ")))

        # Casamento longest-first sem sobreposição de spans para todas as RAs/subáreas.
        spans_ocupados: list[tuple[int, int]] = []
        subareas_por_ra: dict[str, set[str]] = {}
        alias_por_ra: dict[str, str] = {}
        for alias in self._sorted_aliases:
            if alias not in norm:
                continue
            for match in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm):
                inicio, fim = match.span()
                if any(not (fim <= s or inicio >= e) for s, e in spans_ocupados):
                    continue
                spans_ocupados.append((inicio, fim))
                ra, subarea = self._aliases[alias]
                subareas_por_ra.setdefault(ra, set())
                if subarea:
                    subareas_por_ra[ra].add(subarea)
                alias_por_ra.setdefault(ra, alias)

        ras_totais = set(subareas_por_ra) | {polo_ra for _, polo_ra, _ in polos_encontrados}
        # Múltiplos polos CEAF ou múltiplas RAs distintas -> explicitamente ambíguo.
        if len(polos_encontrados) > 1 or len(ras_totais) > 1:
            candidatos = tuple(sorted(ras_totais | {p for p, _, _ in polos_encontrados}))
            return TerritorialResolution(
                status="RA_NAO_RESOLVIDA",
                motivo="AMBIGUA",
                candidatos_ambiguos=candidatos,
            )

        if not ras_totais:
            return TerritorialResolution(status="RA_NAO_RESOLVIDA", motivo="AUSENTE")

        ra = next(iter(ras_totais))
        subareas = set(subareas_por_ra.get(ra, set()))
        polo_ceaf: str | None = None
        fonte_alias: str | None = None
        if len(polos_encontrados) == 1:
            polo_ceaf, _, sub_polo = polos_encontrados[0]
            subareas.add(sub_polo)
            fonte_alias = polo_ceaf.lower()
        else:
            fonte_alias = alias_por_ra.get(ra)

        # Múltiplas subáreas dentro da mesma RA (ex.: "Asa Sul ou Asa Norte"): preserva RA,
        # mas não escolhe arbitrariamente uma subárea.
        subarea_final = next(iter(subareas)) if len(subareas) == 1 else None
        return TerritorialResolution(
            status="RA_RESOLVIDA",
            ra_canonica=ra,
            subarea=subarea_final,
            polo_ceaf=polo_ceaf,
            fonte_alias=fonte_alias,
            motivo="RESOLVIDA",
        )


class FreeTextExtractor:
    """Extrai menções de medicamentos/insumos, território e multi-intenções de texto livre."""

    def __init__(
        self,
        matcher: TabularDCBMatcher,
        *,
        vocab_dir: Path | None = None,
    ) -> None:
        self._matcher = matcher
        self._territorial = TerritorialExtractor(vocab_dir=vocab_dir)
        self._catalog_terms = self._indexar_termos_catalogo()
        self._sorted_terms = sorted(self._catalog_terms, key=len, reverse=True)

    def _indexar_termos_catalogo(self) -> set[str]:
        termos: set[str] = set()
        for med in self._matcher.medications:
            norm_dcb = normalizar_texto_pt(med.dcb_name)
            if not norm_dcb or "+" in norm_dcb:
                continue
            if len(norm_dcb) >= 4:
                termos.add(norm_dcb)
            core = TabularDCBMatcher._nome_componente(med.dcb_name)
            if len(core) == 1 and len(core[0]) >= 5 and core[0].isalpha():
                termos.add(core[0])
            elif len(core) >= 2:
                frase_core = " ".join(core)
                if len(frase_core) >= 6:
                    termos.add(frase_core)
        return {t for t in termos if t not in _NON_DRUG_COMMON_WORDS}

    @staticmethod
    def _extrair_janela_local(
        texto: str,
        inicio: int,
        fim: int,
        proximo_inicio: int | None,
        anterior_fim: int | None,
    ) -> str:
        # Janela local estrita: captura sal imediatamente anterior (até 25 chars) e
        # dose/forma/perfil imediatamente posteriores (até próxima menção ou separador forte).
        lim_esq = max(anterior_fim or 0, inicio - 28)
        prefixo = texto[lim_esq:inicio]
        corte_esq = max(
            (prefixo.rfind(sep) for sep in (".", "?", "!", ";", ",", "\n")),
            default=-1,
        )
        if corte_esq >= 0:
            prefixo = prefixo[corte_esq + 1 :]
        # Mantém do prefixo apenas tokens de sal/preposição imediatamente antes da menção.
        tokens_pref = prefixo.strip().split()
        sal_pref: list[str] = []
        for tok in reversed(tokens_pref):
            tok_norm = normalizar_texto_pt(tok)
            if tok_norm in CONTROLLED_SALTS or tok_norm in {"de", "do", "da"}:
                sal_pref.append(tok)
            else:
                break
        sal_pref.reverse()

        lim_dir = min(proximo_inicio if proximo_inicio is not None else len(texto), fim + 55)
        sufixo = texto[fim:lim_dir]
        corte_dir = re.search(
            r"[.?!;,\n]|\b(?:e\s+tem|e\s+precisa|ou\s+tem"
            r"|em\s+(?!gotas\b|comprimidos?\b|capsulas?\b|xarope\b|spray\b"
            r"|creme\b|pomada\b|gel\b|po\b|solucao\b|suspensao\b)"
            r"|na\s+ubs|no\s+posto|no\s+ceaf)\b",
            sufixo,
            re.IGNORECASE,
        )
        if corte_dir is not None:
            sufixo = sufixo[: corte_dir.start()]

        partes = [*sal_pref, texto[inicio:fim], sufixo.strip()]
        return " ".join(p for p in partes if p).strip()

    def _encontrar_spans_exatos(self, texto: str) -> list[tuple[int, int, str]]:
        # Localiza termos exatos no texto normalizado sem sobreposição de spans.
        norm = normalizar_texto_pt(texto)
        spans: list[tuple[int, int, str]] = []
        for termo in self._sorted_terms:
            if termo not in norm:
                continue
            for match in re.finditer(rf"(?<![a-z0-9]){re.escape(termo)}(?![a-z0-9])", norm):
                inicio, fim = match.span()
                if any(not (fim <= s or inicio >= e) for s, e, _ in spans):
                    continue
                spans.append((inicio, fim, termo))
        spans.sort(key=lambda item: item[0])
        return spans

    def _extrair_mencoes_nao_exatas(
        self,
        norm_texto: str,
        texto_original: str,
        spans_exatos: list[tuple[int, int, str]],
    ) -> list[str]:
        mencoes: list[str] = []
        vistos: set[str] = set()
        alias_tokens = self._territorial.alias_tokens
        norm_com_decimais = _restaurar_decimais_da_janela(norm_texto, texto_original)

        def _sobrepoe(inicio: int, fim: int) -> bool:
            return any(not (fim <= s or inicio >= e) for s, e, _ in spans_exatos)

        for regex in (_DOSE_NEAR_TOKEN_RE, _RELEASE_NEAR_TOKEN_RE):
            for match in regex.finditer(norm_com_decimais):
                inicio, fim = match.span()
                cand = match.group("cand").lower()
                if _sobrepoe(inicio, fim) or cand in _NON_DRUG_COMMON_WORDS or cand in alias_tokens:
                    continue
                frase = match.group(0).strip()
                if frase not in vistos:
                    vistos.add(frase)
                    mencoes.append(frase)

        # Se nada foi encontrado (ex.: erro ortográfico/LASA sem dose como "tem losartina na UBS?"),
        # verifica se existe candidato fonético/LASA restrito nos tokens não comuns do texto.
        if not spans_exatos and not mencoes:
            palavras_norm = norm_texto.split()
            segmentos: list[str] = []
            tem_candidato = False
            idx_p = 0
            while idx_p < len(palavras_norm):
                tok = palavras_norm[idx_p]
                if tok not in _NON_DRUG_COMMON_WORDS and tok not in alias_tokens:
                    tem_candidato = True
                    if (
                        idx_p + 1 < len(palavras_norm)
                        and len(tok) >= 5
                        and 1 <= len(palavras_norm[idx_p + 1]) <= 3
                    ):
                        segmentos.append(f"{tok} {palavras_norm[idx_p + 1]}")
                        idx_p += 2
                        continue
                    segmentos.append(tok)
                else:
                    segmentos.append("0")
                idx_p += 1
            aprox = (
                self._matcher._candidatos_foneticos_restritos(" ".join(segmentos))
                if tem_candidato
                else []
            )
            if aprox:
                mencoes.append(norm_texto)
            else:
                # Detecta menção explícita de possível fármaco fictício sem dose em pergunta de
                # cobertura/estoque (ex.: "tem Zolpramida no SUS?", "cobertura de Zolpramida").
                padrao_ficticio_re = re.compile(
                    r"\b(?:tem\s+(?:(?:cobertura|estoque)\s+(?:de|da|do|para)\s+)?"
                    r"|retirar|retiro|pegar|pego|buscar|busco|precisa\s+de\s+receita\s+para"
                    r"|cobertura\s+(?:de|da|do|para)|estoque\s+(?:de|da|do|para))\s+"
                    r"(?:o\s+|a\s+)?([a-z]{6,})\b"
                )
                for m_fic in padrao_ficticio_re.finditer(norm_texto):
                    cand = m_fic.group(1)
                    if cand not in _NON_DRUG_COMMON_WORDS and cand not in alias_tokens:
                        mencoes.append(cand)
                        break
        return mencoes

    def extrair(self, texto: str) -> FreeTextExtractionResult:
        """Extrai medicamentos, território e sub-intenções deterministicamente."""
        texto_limpo = (texto or "").strip()
        if not texto_limpo:
            return FreeTextExtractionResult(
                itens_extraidos=(),
                territorio=TerritorialResolution(status="RA_NAO_RESOLVIDA"),
                intencoes=(),
                mencoes_brutas=(),
            )

        territorio = self._territorial.resolver(texto_limpo)
        intencoes = extrair_intencoes(texto_limpo)
        norm_texto = normalizar_texto_pt(texto_limpo)
        spans_exatos = self._encontrar_spans_exatos(texto_limpo)

        resolucoes: list[MedicationResolution] = []
        mencoes_brutas: list[str] = []

        # Usa texto normalizado preservando "." e "," para decimais de dose (ex.: "2,5 mg/mL").
        texto_doses = re.sub(r"\s+", " ", texto_limpo)
        norm_para_janela = normalizar_texto_pt(texto_doses)
        for idx, (inicio, fim, _termo) in enumerate(spans_exatos):
            anterior_fim = spans_exatos[idx - 1][1] if idx > 0 else None
            proximo_inicio = spans_exatos[idx + 1][0] if idx + 1 < len(spans_exatos) else None
            janela = self._extrair_janela_local(
                norm_para_janela, inicio, fim, proximo_inicio, anterior_fim
            )
            # Recupera eventual decimal com vírgula/ponto da frase original quando existir.
            janela_refinada = _restaurar_decimais_da_janela(janela, texto_limpo)
            mencoes_brutas.append(janela_refinada)
            resolucoes.append(self._matcher.resolver_item(janela_refinada))

        for mencao_extra in self._extrair_mencoes_nao_exatas(norm_texto, texto_limpo, spans_exatos):
            mencao_ref = _restaurar_decimais_da_janela(mencao_extra, texto_limpo)
            mencoes_brutas.append(mencao_ref)
            resolucoes.append(self._matcher.resolver_item(mencao_ref))

        return FreeTextExtractionResult(
            itens_extraidos=tuple(resolucoes),
            territorio=territorio,
            intencoes=intencoes,
            mencoes_brutas=tuple(mencoes_brutas),
        )


def _restaurar_decimais_da_janela(janela_norm: str, texto_original: str) -> str:
    """Preserva decimais ('2,5 mg/mL') e percentuais ('5%') removidos por normalizar_texto_pt."""
    for match in re.finditer(
        r"\b(\d+)[,.](\d+)\s*(mcg|mg|g|ui|ml|meq|u|%)(?:\s*/\s*(?:\d+\s*)?(?:ml|g|dose))?(?![a-z0-9])",
        texto_original,
        re.IGNORECASE,
    ):
        inteiro, frac, unidade = match.group(1), match.group(2), match.group(3)
        padrao_sep = rf"\b{re.escape(inteiro)}\s+{re.escape(frac)}\b"
        subst = f"{inteiro}.{frac}%" if unidade == "%" else f"{inteiro}.{frac}"
        if re.search(padrao_sep, janela_norm):
            janela_norm = re.sub(padrao_sep, subst, janela_norm, count=1)
    for match in re.finditer(r"\b(\d+)\s*%", texto_original):
        inteiro = match.group(1)
        padrao_pct = rf"\b{re.escape(inteiro)}\b(?!\s*%)"
        if re.search(padrao_pct, janela_norm):
            janela_norm = re.sub(padrao_pct, f"{inteiro}%", janela_norm, count=1)
    return janela_norm


def extrair_contexto_livre(
    texto: str, matcher: TabularDCBMatcher, *, vocab_dir: Path | None = None
) -> FreeTextExtractionResult:
    """Atalho funcional para extração determinística de texto livre."""
    return FreeTextExtractor(matcher, vocab_dir=vocab_dir).extrair(texto)


__all__ = [
    "FreeTextExtractionResult",
    "FreeTextExtractor",
    "IntentType",
    "TerritorialExtractor",
    "TerritorialMotivo",
    "TerritorialResolution",
    "TerritorialStatus",
    "extrair_contexto_livre",
    "extrair_intencoes",
]
