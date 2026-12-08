"""Álgebra determinística de fusão e política de conflito (itens[] ⊕ pergunta_adicional)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.domain.prescription import MedicationItemInput
from app.retrieval.free_text_extractor import (
    FreeTextExtractor,
    IntentType,
    TerritorialResolution,
)
from app.retrieval.tabular_matcher import MedicationResolution, TabularDCBMatcher
from app.retrieval.text_normalizer import normalizar_texto_pt

ItemSource = Literal["form_ocr", "free_text"]
CoverageStatus = Literal[
    "ATIVO",
    "ATIVO_APENAS_PRINCIPIO_ATIVO",
    "SUSPENSO_POR_CONFLITO",
    "AGUARDANDO_CONFIRMACAO",
    "NAO_RESOLVIDO",
]
ConflictType = Literal["DOSE", "SAL_OU_FORMA", "FARMACO"]

_CONFLITO_SUBSTITUICAO_RE = re.compile(
    r"\b(?:em\s+vez\s+d[eoa]|no\s+lugar\s+d[eoa]|ao\s+inves\s+d[eoa]|posso\s+pegar\s+outro)\b"
)
_CONFLITO_SUBSTITUICAO_ALVO_RE = re.compile(
    r"\b(?:em\s+vez\s+d[eoa]|no\s+lugar\s+d[eoa]|ao\s+inves\s+d[eoa])\s+([a-z]{4,})\b"
)


@dataclass(frozen=True)
class ConflictDetail:
    """Registro auditável de divergência entre itens[] estruturados e pergunta_adicional."""

    tipo: ConflictType
    dcb_relacionada: str
    item_estruturado: str
    item_texto_livre: str
    mensagem: str


@dataclass(frozen=True)
class MergedMedicationItem:
    """Item consolidado após fusão determinística com proveniência e isolamento por item."""

    resolution: MedicationResolution
    sources: tuple[ItemSource, ...]
    coverage_status: CoverageStatus
    original_structured: MedicationItemInput | None = None
    suspend_specific_conclusions: bool = False
    suspend_stock_lookup: bool = False


@dataclass(frozen=True)
class InputMergeResult:
    """Resultado consolidado da Zona 2 pronto para despacho aos especialistas."""

    itens: tuple[MergedMedicationItem, ...]
    input_conflict: bool
    conflict_candidates: tuple[MedicationResolution, ...]
    conflict_details: tuple[ConflictDetail, ...]
    suspend_specific_conclusions: bool
    suspend_stock_lookup: bool
    allow_general_dose_independent_norms: bool
    territorio: TerritorialResolution
    intencoes: tuple[IntentType, ...]

    @property
    def active_items(self) -> tuple[MergedMedicationItem, ...]:
        """Itens com apresentação confirmada (VMP), liberados para rota específica e estoque."""
        return tuple(
            item
            for item in self.itens
            if item.coverage_status == "ATIVO" and not item.suspend_specific_conclusions
        )

    @property
    def principle_only_items(self) -> tuple[MergedMedicationItem, ...]:
        """Itens resolvidos apenas ao nível do princípio ativo (VTM): sem rota/estoque fechado."""
        return tuple(
            item for item in self.itens if item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
        )

    @property
    def suspended_items(self) -> tuple[MergedMedicationItem, ...]:
        """Apenas os itens suspensos por conflito (sem afetar itens independentes)."""
        return tuple(item for item in self.itens if item.coverage_status == "SUSPENSO_POR_CONFLITO")


def _nucleo_resolucao(res: MedicationResolution) -> tuple[str, ...]:
    if not res.dcb_canonica:
        return ()
    return TabularDCBMatcher._nome_sem_sal(res.dcb_canonica)


def _montar_item(
    resolution: MedicationResolution,
    sources: tuple[ItemSource, ...],
    coverage_status: CoverageStatus,
    original_structured: MedicationItemInput | None = None,
) -> MergedMedicationItem:
    suspender = coverage_status != "ATIVO"
    return MergedMedicationItem(
        resolution=resolution,
        sources=sources,
        coverage_status=coverage_status,
        original_structured=original_structured,
        suspend_specific_conclusions=suspender,
        suspend_stock_lookup=suspender,
    )


def _coverage_status_para_resolucao(res: MedicationResolution) -> CoverageStatus:
    if res.status == "RESOLVIDO_APRESENTACAO":
        return "ATIVO"
    if res.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO":
        return "ATIVO_APENAS_PRINCIPIO_ATIVO"
    if res.status == "AMBIGUO_DESAMBIGUACAO":
        return "AGUARDANDO_CONFIRMACAO"
    return "NAO_RESOLVIDO"


def _descrever_resolucao(res: MedicationResolution) -> str:
    if res.item_resolvido is not None:
        return (
            f"{res.item_resolvido.dcb_name} {res.item_resolvido.concentration} "
            f"({res.item_resolvido.pharmaceutical_form})"
        )
    partes = [
        res.dcb_canonica or res.query_original,
        res.concentracao_detectada or "",
        res.forma_detectada or "",
        res.sal_detectado or "",
    ]
    return " ".join(p for p in partes if p).strip()


def _detectar_tipo_conflito(
    est: MedicationResolution, livre: MedicationResolution, matcher: TabularDCBMatcher
) -> ConflictType | None:
    conc_est = est.concentracao_detectada or ""
    conc_liv = livre.concentracao_detectada or ""
    if conc_est and conc_liv:
        dcb_ref = normalizar_texto_pt(est.dcb_canonica or livre.dcb_canonica or "")
        if not matcher._doses_equivalentes(dcb_ref, conc_est, conc_liv):
            return "DOSE"

    if est.sal_detectado and livre.sal_detectado and est.sal_detectado != livre.sal_detectado:
        return "SAL_OU_FORMA"

    if (
        est.perfil_liberacao_detectado
        and livre.perfil_liberacao_detectado
        and est.perfil_liberacao_detectado != livre.perfil_liberacao_detectado
    ):
        return "SAL_OU_FORMA"

    forma_est = est.forma_detectada or (
        matcher.extrair_forma_controlada(est.item_resolvido.pharmaceutical_form)
        if est.item_resolvido is not None
        else None
    )
    if forma_est and livre.forma_detectada and forma_est != livre.forma_detectada:
        return "SAL_OU_FORMA"

    return None


def _resolver_item_estruturado(
    item: MedicationItemInput, matcher: TabularDCBMatcher
) -> MedicationResolution:
    consulta = item.principio_ativo_dcb or item.nome_digitado
    return matcher.resolver_item(
        consulta,
        concentracao=item.concentracao or "",
        forma=item.forma_farmaceutica or "",
    )


def merge_structured_and_free_text(
    itens_estruturados: list[MedicationItemInput],
    pergunta_adicional: str | None,
    *,
    matcher: TabularDCBMatcher,
    extractor: FreeTextExtractor,
    regiao_administrativa: str = "",
) -> InputMergeResult:
    """Executa a álgebra determinística de fusão e conflito entre itens[] e texto livre.

    Regras contratuais (SPEC-17 Seção 2.2):
    - Redundância exata -> deduplica com sources=("form_ocr", "free_text").
    - Subsunção hierárquica (VMP vs VTM) -> mantém VMP específico com ambas as fontes.
    - Complementação de atributos -> refina apresentação sem contradizer dose informada.
    - Conflito (dose, sal/forma ou fármaco) -> preserva ambos em conflict_candidates,
      marca input_conflict=True, suspende conclusões específicas de apresentação/rota/estoque
      (coverage_status="SUSPENSO_POR_CONFLITO") e permite apenas normas gerais sem dose.
    - Entidade adicional sem conflito -> união aditiva.
    """
    extracao = extractor.extrair(pergunta_adicional or "")

    # Resolve território priorizando menção explícita na pergunta; fallback para RA do cadastro
    # APENAS quando nenhuma localidade foi mencionada (motivo == "AUSENTE"). Nunca sobrescreve
    # menção explicitamente ambígua ("Planaltina ou Ceilândia") ou fora do DF ("Goiânia").
    territorio = extracao.territorio
    if (
        territorio.status == "RA_NAO_RESOLVIDA"
        and territorio.motivo == "AUSENTE"
        and regiao_administrativa.strip()
        and normalizar_texto_pt(regiao_administrativa) != "distrito federal"
    ):
        territorio = extractor._territorial.resolver(regiao_administrativa)

    estruturados_res: list[tuple[MedicationItemInput, MedicationResolution]] = [
        (item, _resolver_item_estruturado(item, matcher)) for item in itens_estruturados
    ]

    merged: list[MergedMedicationItem] = []
    conflict_candidates: list[MedicationResolution] = []
    conflict_details: list[ConflictDetail] = []
    free_usados: set[int] = set()

    norm_pergunta = normalizar_texto_pt(pergunta_adicional or "")
    match_substituicao = _CONFLITO_SUBSTITUICAO_RE.search(norm_pergunta)
    tem_frase_substituicao = match_substituicao is not None
    alvos_substituicao = set(_CONFLITO_SUBSTITUICAO_ALVO_RE.findall(norm_pergunta))

    for orig_item, est_res in estruturados_res:
        nucleo_est = _nucleo_resolucao(est_res)
        # Procura correspondência do mesmo princípio ativo no texto livre.
        match_idx: int | None = None
        for idx, liv_res in enumerate(extracao.itens_extraidos):
            if idx in free_usados:
                continue
            nucleo_liv = _nucleo_resolucao(liv_res)
            if nucleo_est and nucleo_liv and nucleo_est == nucleo_liv:
                match_idx = idx
                break

        if match_idx is None:
            # Quando há 1 item estruturado e texto livre sem repetir o nome do fármaco, verifica
            # tanto conflito implícito de dose/forma/sal quanto complementação de atributo ausente.
            if (
                len(estruturados_res) == 1
                and not extracao.itens_extraidos
                and (pergunta_adicional or "").strip()
            ):
                pergunta_txt = pergunta_adicional or ""
                try:
                    doses_livres = matcher.doses_no_texto(pergunta_txt)
                except ValueError:
                    doses_livres = set()
                dose_livre = next(iter(doses_livres)) if len(doses_livres) == 1 else ""
                forma_livre = matcher.extrair_forma_controlada(pergunta_txt)
                sal_livre = matcher.extrair_sal_controlado(pergunta_txt)
                perfil_livre = matcher.extrair_perfil_liberacao(pergunta_txt)

                if dose_livre or forma_livre or sal_livre or perfil_livre:
                    liv_implicito = matcher.resolver_item(
                        est_res.dcb_canonica or orig_item.nome_digitado,
                        concentracao=dose_livre,
                        forma=forma_livre or "",
                        sal=sal_livre or "",
                        perfil_liberacao=perfil_livre or "",
                    )
                    tipo_implicito = _detectar_tipo_conflito(est_res, liv_implicito, matcher)
                    if tipo_implicito is not None:
                        desc_est = _descrever_resolucao(est_res)
                        desc_liv = _descrever_resolucao(liv_implicito)
                        conflict_candidates.extend((est_res, liv_implicito))
                        conflict_details.append(
                            ConflictDetail(
                                tipo=tipo_implicito,
                                dcb_relacionada=est_res.dcb_canonica or "",
                                item_estruturado=desc_est,
                                item_texto_livre=desc_liv,
                                mensagem=(
                                    f"Divergência implícita ({tipo_implicito}) entre o item "
                                    f"estruturado ({desc_est}) e a pergunta ({desc_liv}). "
                                    "Conclusões específicas de apresentação, rota e estoque "
                                    "foram suspensas para este item."
                                ),
                            )
                        )
                        merged.append(
                            _montar_item(est_res, ("form_ocr",), "SUSPENSO_POR_CONFLITO", orig_item)
                        )
                        merged.append(
                            _montar_item(liv_implicito, ("free_text",), "SUSPENSO_POR_CONFLITO")
                        )
                        continue
                    if est_res.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO":
                        refinado = matcher.resolver_item(
                            est_res.dcb_canonica or orig_item.nome_digitado,
                            concentracao=est_res.concentracao_detectada or dose_livre,
                            forma=est_res.forma_detectada or forma_livre or "",
                            sal=est_res.sal_detectado or sal_livre or "",
                            perfil_liberacao=(
                                est_res.perfil_liberacao_detectado or perfil_livre or ""
                            ),
                        )
                        if refinado.status != "NAO_RESOLVIDO":
                            merged.append(
                                _montar_item(
                                    refinado,
                                    ("form_ocr", "free_text"),
                                    _coverage_status_para_resolucao(refinado),
                                    orig_item,
                                )
                            )
                            continue
            merged.append(
                _montar_item(
                    est_res,
                    ("form_ocr",),
                    _coverage_status_para_resolucao(est_res),
                    orig_item,
                )
            )
            continue

        free_usados.add(match_idx)
        liv_res = extracao.itens_extraidos[match_idx]

        # Caso 4: conflito de dose, sal, forma ou perfil de liberação.
        tipo_conflito = _detectar_tipo_conflito(est_res, liv_res, matcher)
        if tipo_conflito is not None:
            desc_est = _descrever_resolucao(est_res)
            desc_liv = _descrever_resolucao(liv_res)
            conflict_candidates.extend((est_res, liv_res))
            conflict_details.append(
                ConflictDetail(
                    tipo=tipo_conflito,
                    dcb_relacionada=est_res.dcb_canonica or liv_res.dcb_canonica or "",
                    item_estruturado=desc_est,
                    item_texto_livre=desc_liv,
                    mensagem=(
                        f"Divergência detectada ({tipo_conflito}) entre o item estruturado "
                        f"({desc_est}) e a pergunta ({desc_liv}). Conclusões específicas de "
                        "apresentação, rota e estoque foram suspensas para este item até "
                        "confirmação com a receita/prescritor."
                    ),
                )
            )
            merged.append(_montar_item(est_res, ("form_ocr",), "SUSPENSO_POR_CONFLITO", orig_item))
            merged.append(_montar_item(liv_res, ("free_text",), "SUSPENSO_POR_CONFLITO"))
            continue

        # Caso 2: subsunção hierárquica (estruturado VMP específico, texto livre VTM genérico).
        if (
            est_res.status == "RESOLVIDO_APRESENTACAO"
            and liv_res.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
        ):
            merged.append(_montar_item(est_res, ("form_ocr", "free_text"), "ATIVO", orig_item))
            continue

        # Caso 3: complementação de atributos (estruturado incompleto refinado pelo texto livre).
        if est_res.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO" and (
            liv_res.concentracao_detectada
            or liv_res.forma_detectada
            or liv_res.sal_detectado
            or liv_res.perfil_liberacao_detectado
        ):
            refinado = matcher.resolver_item(
                est_res.dcb_canonica or orig_item.nome_digitado,
                concentracao=est_res.concentracao_detectada or liv_res.concentracao_detectada or "",
                forma=est_res.forma_detectada or liv_res.forma_detectada or "",
                sal=est_res.sal_detectado or liv_res.sal_detectado or "",
                perfil_liberacao=(
                    est_res.perfil_liberacao_detectado or liv_res.perfil_liberacao_detectado or ""
                ),
            )
            merged.append(
                _montar_item(
                    refinado,
                    ("form_ocr", "free_text"),
                    _coverage_status_para_resolucao(refinado),
                    orig_item,
                )
            )
            continue

        # Caso 1: redundância exata.
        merged.append(
            _montar_item(
                est_res,
                ("form_ocr", "free_text"),
                _coverage_status_para_resolucao(est_res),
                orig_item,
            )
        )

    # Identifica qual item livre não usado (se houver) é de fato o substituto próximo à frase
    # de substituição, para não contaminar outros itens independentes da mesma pergunta.
    idx_substituto: int | None = None
    if tem_frase_substituicao and match_substituicao is not None:
        candidatos_sub: list[tuple[int, int]] = []
        sub_inicio, sub_fim = match_substituicao.span()
        for idx, liv_res in enumerate(extracao.itens_extraidos):
            if idx in free_usados or not liv_res.dcb_canonica:
                continue
            melhor_dist: int | None = None
            for tok in _nucleo_resolucao(liv_res):
                for m_tok in re.finditer(rf"\b{re.escape(tok)}\b", norm_pergunta):
                    d = (
                        sub_inicio - m_tok.end()
                        if m_tok.end() <= sub_inicio
                        else max(0, m_tok.start() - sub_fim)
                    )
                    if melhor_dist is None or d < melhor_dist:
                        melhor_dist = d
            if melhor_dist is not None and melhor_dist <= 60:
                candidatos_sub.append((melhor_dist, idx))
        if candidatos_sub:
            candidatos_sub.sort()
            idx_substituto = candidatos_sub[0][1]

    # Trata itens do texto livre que não casaram com nenhum item estruturado.
    for idx, liv_res in enumerate(extracao.itens_extraidos):
        if idx in free_usados:
            continue
        # Conflito de fármaco explícito em frase de substituição: identifica o item estruturado
        # alvo (mesmo quando há outros itens estruturados independentes na receita).
        alvo_substituido: MedicationResolution | None = None
        if tem_frase_substituicao and idx == idx_substituto and liv_res.dcb_canonica:
            if alvos_substituicao:
                for _, cand_est in estruturados_res:
                    nucleo_cand = _nucleo_resolucao(cand_est)
                    if (
                        cand_est.dcb_canonica
                        and nucleo_cand != _nucleo_resolucao(liv_res)
                        and any(tok in alvos_substituicao for tok in nucleo_cand)
                    ):
                        alvo_substituido = cand_est
                        break
            if (
                alvo_substituido is None
                and len(estruturados_res) == 1
                and estruturados_res[0][1].dcb_canonica
            ):
                cand_unico = estruturados_res[0][1]
                if _nucleo_resolucao(cand_unico) != _nucleo_resolucao(liv_res):
                    alvo_substituido = cand_unico

        if alvo_substituido is not None:
            desc_est = _descrever_resolucao(alvo_substituido)
            desc_liv = _descrever_resolucao(liv_res)
            conflict_candidates.extend((alvo_substituido, liv_res))
            conflict_details.append(
                ConflictDetail(
                    tipo="FARMACO",
                    dcb_relacionada=f"{alvo_substituido.dcb_canonica} vs {liv_res.dcb_canonica}",
                    item_estruturado=desc_est,
                    item_texto_livre=desc_liv,
                    mensagem=(
                        f"Divergência de fármaco entre receita ({desc_est}) e pergunta "
                        f"({desc_liv}). Conclusões específicas de apresentação, rota e estoque "
                        "foram suspensas apenas para os itens em conflito."
                    ),
                )
            )
            # Rebaixa apenas o item estruturado alvo para SUSPENSO_POR_CONFLITO, preservando
            # quaisquer outros itens independentes como ATIVO.
            merged = [
                (
                    _montar_item(
                        m.resolution,
                        m.sources,
                        "SUSPENSO_POR_CONFLITO",
                        m.original_structured,
                    )
                    if m.resolution == alvo_substituido
                    else m
                )
                for m in merged
            ]
            merged.append(_montar_item(liv_res, ("free_text",), "SUSPENSO_POR_CONFLITO"))
            continue

        # Caso 5: entidade adicional sem conflito (união aditiva).
        merged.append(
            _montar_item(
                liv_res,
                ("free_text",),
                _coverage_status_para_resolucao(liv_res),
            )
        )

    houve_conflito = bool(conflict_details)
    sem_item_independente_ativo = houve_conflito and not any(
        not item.suspend_specific_conclusions for item in merged
    )
    return InputMergeResult(
        itens=tuple(merged),
        input_conflict=houve_conflito,
        conflict_candidates=tuple(conflict_candidates),
        conflict_details=tuple(conflict_details),
        suspend_specific_conclusions=sem_item_independente_ativo,
        suspend_stock_lookup=sem_item_independente_ativo,
        allow_general_dose_independent_norms=True,
        territorio=territorio,
        intencoes=extracao.intencoes,
    )


__all__ = [
    "ConflictDetail",
    "ConflictType",
    "CoverageStatus",
    "InputMergeResult",
    "ItemSource",
    "MergedMedicationItem",
    "merge_structured_and_free_text",
]
