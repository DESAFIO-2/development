"""Especialistas escopados (menor privilégio) e Barreira Agregadora da Onda 4 (SPEC-17)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, TypedDict

from app.application.input_merge import MergedMedicationItem
from app.application.pharmacy_stock import (
    CeafStockItemDTO,
    CeafStockResponseDTO,
    PharmacyLocationDTO,
    SnapshotIndisponivelError,
    UbsStockResponse,
    UbsStockRow,
)
from app.application.ports import RetrievalHitDTO
from app.domain.prescription import MedicationItemInput
from app.domain.stock_dates import StockStatusCode, classificar_estado_estoque_owa
from app.infrastructure.persistence.repositories.pfpb_repository import LocalPfpbRepository
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository
from app.retrieval.free_text_extractor import IntentType, TerritorialMotivo
from app.retrieval.tabular_matcher import TabularDCBMatcher
from app.retrieval.text_normalizer import normalizar_texto_pt

SpecialistName = Literal[
    "specialist_coverage",
    "specialist_norms",
    "specialist_stock",
    "specialist_territorial",
]
SpecialistStatus = Literal["OK", "EMPTY", "UNAVAILABLE", "STALE", "SKIPPED"]

BLOCK_PRIORITY_BY_SPECIALIST: dict[SpecialistName, int] = {
    "specialist_coverage": 1,
    "specialist_norms": 2,
    "specialist_stock": 3,
    "specialist_territorial": 4,
}


@dataclass(frozen=True)
class SpecialistOutcome:
    """Resultado estruturado com saúde binária/circuit-breaker de um especialista."""

    specialist: SpecialistName
    status: SpecialistStatus
    intents_covered: tuple[IntentType, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    canonical_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProvenanceAllowlist:
    """Conjuntos imutáveis out-of-band da Barreira Agregadora para validação pós-síntese."""

    allowed_chunk_ids: frozenset[str] = frozenset()
    allowed_cnes: frozenset[str] = frozenset()
    allowed_establishment_ids: frozenset[str] = frozenset()
    allowed_timestamps: frozenset[str] = frozenset()
    stock_statuses: tuple[tuple[str, str, StockStatusCode], ...] = ()


@dataclass(frozen=True)
class AggregatorBarrierResult:
    """Consolidação canônica e determinística da Zona 3 com check de completude."""

    ordered_outcomes: tuple[SpecialistOutcome, ...]
    requested_intents: tuple[IntentType, ...]
    resolved_intents: tuple[IntentType, ...]
    missing_intents: tuple[IntentType, ...]
    abstention_notices: tuple[str, ...]
    provenance: ProvenanceAllowlist
    block_skeletons: tuple[dict[str, Any], ...]


class CoverageSendPayload(TypedDict):
    """Payload escopado enviado via Send ao specialist_coverage (sem texto bruto/PHI)."""

    itens_para_auditoria: list[MedicationItemInput]
    regiao_administrativa: str
    tipo_prescritor: str
    data_emissao: date | None
    merged_items: tuple[MergedMedicationItem, ...]
    input_conflict: bool
    conflict_warnings: tuple[str, ...]
    disambiguation_candidates: tuple[str, ...]


class NormsSendPayload(TypedDict):
    """Payload escopado enviado via Send ao specialist_norms (pergunta já desidentificada)."""

    sanitized_question: str
    itens_para_fallback: list[MedicationItemInput]
    regiao_administrativa: str
    skip_retrieval: bool
    top_k: int | None
    requested_intents: tuple[IntentType, ...]


class StockSendPayload(TypedDict):
    """Payload escopado enviado via Send ao specialist_stock (somente chaves canônicas)."""

    canonical_items: tuple[tuple[str, str, str], ...]
    vtm_only_items: tuple[tuple[str, tuple[str, ...]], ...]
    resolved_ra: str | None
    polo_ceaf: str | None
    territorio_motivo: TerritorialMotivo
    candidatos_territorio_ambiguos: tuple[str, ...]
    input_conflict: bool
    all_items_suspended_by_conflict: bool
    has_unresolved_or_ambiguous: bool
    now_utc: datetime | None


class TerritorialSendPayload(TypedDict):
    """Payload escopado enviado via Send ao specialist_territorial (sem texto bruto/PHI)."""

    resolved_ra: str | None
    subarea: str | None
    polo_ceaf: str | None
    territorio_motivo: TerritorialMotivo
    candidatos_territorio_ambiguos: tuple[str, ...]
    query_territorial: str
    include_sus_df: bool
    include_pfpb: bool
    requested_intents: tuple[IntentType, ...]


def _coletar_cnes_da_ra(
    pharmacy_stock_repo: LocalPharmacyStockRepository | None,
    resolved_ra: str | None,
) -> set[str]:
    if not resolved_ra or pharmacy_stock_repo is None:
        return set()
    try:
        nearby = pharmacy_stock_repo.find_nearby(ra=resolved_ra, limite=100)
    except SnapshotIndisponivelError:
        return set()
    return {item.cnes for item in nearby.items if item.cnes}


def _filtrar_linhas_ubs_por_ra(
    rows: list[UbsStockRow],
    resolved_ra: str | None,
    cnes_da_ra: set[str],
) -> list[UbsStockRow]:
    if not resolved_ra:
        return rows
    norm_ra = normalizar_texto_pt(resolved_ra)
    # Nome da unidade só desempata quando a linha não traz a RA: palavra inteira e nunca a
    # variante numerada ("Sobradinho" não casa "Sobradinho II"; "Riacho Fundo" não casa
    # "Riacho Fundo II"). Com a RA preenchida, vale só a comparação exata.
    nome_ra = re.compile(rf"\b{re.escape(norm_ra)}\b(?!\s+(?:i{{1,3}}|iv|v|vi{{0,3}}|\d+)\b)")
    filtradas = [
        row
        for row in rows
        if (cnes_da_ra and row.cnes in cnes_da_ra)
        or (
            normalizar_texto_pt(row.ra) == norm_ra
            if row.ra
            else bool(nome_ra.search(normalizar_texto_pt(row.unidade)))
        )
    ]
    return filtradas


def _aviso_territorio_nao_resolvido(
    motivo: TerritorialMotivo,
    candidatos: tuple[str, ...],
) -> str:
    if motivo == "AMBIGUA":
        opcoes = ", ".join(candidatos[:6]) if candidatos else "mais de uma região"
        return (
            f"Território ambíguo na pergunta ({opcoes}). Informe uma única Região Administrativa "
            "ou polo CEAF do Distrito Federal para consultar estoque ou unidades específicas."
        )
    return (
        "Localidade informada está fora da área de cobertura deste serviço (exclusivo para o "
        "Distrito Federal). Informe uma Região Administrativa do DF para consultar unidades ou "
        "estoque local."
    )


def _extrair_doses_simples(texto: str) -> set[str]:
    return {
        TabularDCBMatcher.normalizar_concentracao(dose)
        for dose in TabularDCBMatcher._DOSE.findall(texto)
    }


def _dose_linha_compativel(dcb: str, concentracao: str, descricao_linha: str) -> bool:
    """Garante correspondência exata de concentração na linha de estoque (500 mg != 500 mg/mL)."""
    if not concentracao.strip():
        return True
    doses_alvo = _extrair_doses_simples(concentracao)
    doses_linha = _extrair_doses_simples(descricao_linha)
    if not doses_alvo or not doses_linha:
        return False
    dcb_norm = normalizar_texto_pt(dcb)
    return any(
        TabularDCBMatcher._doses_equivalentes(dcb_norm, alvo, encontrada)
        for alvo in doses_alvo
        for encontrada in doses_linha
    )


def _consultar_ceaf_apresentacao(
    repo: LocalPharmacyStockRepository,
    *,
    dcb: str,
    concentracao: str,
    unidade: str,
    now_utc: datetime | None,
) -> CeafStockResponseDTO:
    query_completa = f"{dcb} {concentracao}".strip()
    resp = repo.query_ceaf_stock(q=query_completa, unidade=unidade, limite=10, now_utc=now_utc)
    if resp.items:
        return resp
    nucleo = " ".join(TabularDCBMatcher._nome_sem_sal(dcb))
    if nucleo and nucleo != normalizar_texto_pt(dcb):
        query_nucleo = f"{nucleo} {concentracao}".strip()
        resp_nucleo = repo.query_ceaf_stock(
            q=query_nucleo, unidade=unidade, limite=10, now_utc=now_utc
        )
        if resp_nucleo.items:
            return resp_nucleo
    return resp


def _consultar_ubs_apresentacao(
    repo: LocalUbsStockRepository,
    *,
    dcb: str,
    concentracao: str,
    now_utc: datetime | None,
) -> tuple[UbsStockResponse, list[UbsStockRow]]:
    nucleo = " ".join(TabularDCBMatcher._nome_sem_sal(dcb)) or normalizar_texto_pt(dcb)
    conc_compacta = "".join(concentracao.lower().split())
    candidatos_q = list(
        dict.fromkeys(
            q
            for q in (
                f"{dcb} {concentracao}".strip(),
                f"{nucleo} {conc_compacta}".strip(),
                f"{nucleo} {concentracao}".strip(),
            )
            if q
        )
    )
    ultima_resp: UbsStockResponse | None = None
    combinadas: dict[tuple[str, str, str], UbsStockRow] = {}
    for q_try in candidatos_q:
        # Sem teto aqui: cortar antes dos filtros de dose e de RA descartava unidades que
        # vinham depois na ordenação (ex.: dipirona 500 mg tem 416 linhas no snapshot).
        resp = repo.query(
            q=q_try, codigo_produto="", cnes="", limite=_SEM_LIMITE_UBS, now_utc=now_utc
        )
        ultima_resp = resp
        for row in resp.items:
            if _dose_linha_compativel(dcb, concentracao, row.medicamento):
                combinadas[(row.cnes, row.codigo_produto, row.medicamento)] = row
        if combinadas:
            break
    assert ultima_resp is not None
    rows_ordenadas = sorted(
        combinadas.values(),
        key=lambda r: (r.medicamento, r.unidade, r.cnes, r.codigo_produto),
    )
    return ultima_resp, rows_ordenadas


_SEM_LIMITE_UBS = 1_000_000
_CEAF_MARCAS_SEM_ESTOQUE = ("sem estoque", "sem demanda", "indisponivel", "zerado")


def _ceaf_sem_estoque(item: CeafStockItemDTO) -> bool:
    disp = normalizar_texto_pt(item.disp_estoque)
    return any(marca in disp for marca in _CEAF_MARCAS_SEM_ESTOQUE) or disp == "0"


def _ceaf_com_estoque(item: CeafStockItemDTO) -> bool:
    """Positivo: "COM ESTOQUE" (inclusive "PROGRAMADO - COM ESTOQUE"), "Disponível" ou saldo > 0.

    Status desconhecidos ("RECÉM PADRONIZADO") não são anunciados como estoque.
    """
    if _ceaf_sem_estoque(item):
        return False
    disp = normalizar_texto_pt(item.disp_estoque)
    if "com estoque" in disp or disp.startswith("disponivel"):
        return True
    return disp.isdigit() and int(disp) > 0


def _serializar_item_ceaf(item: CeafStockItemDTO) -> dict[str, Any]:
    return {
        "cod_produto": item.cod_produto,
        "desc_produto": item.desc_produto,
        "unidade": item.unidade,
        "disp_estoque": item.disp_estoque,
        # O compositor lê `situacao`; sem ela o status do polo se perdia.
        "situacao": item.disp_estoque,
        "item_updated_at_utc": item.updated_at,
        "stale_warning": item.stale_warning,
    }


def _serializar_item_ubs(item: UbsStockRow) -> dict[str, Any]:
    return {
        "cnes": item.cnes,
        "unidade": item.unidade,
        "codigo_produto": item.codigo_produto,
        "medicamento": item.medicamento,
        "quantidade": item.quantidade,
        "item_updated_at_utc": item.updated_at,
        "stale_warning": item.stale_warning,
    }


def _serializar_unidade(loc: PharmacyLocationDTO) -> dict[str, Any]:
    return {
        "cnes": loc.cnes,
        "establishment_id": loc.establishment_id,
        "rede": loc.rede,
        "name": loc.name,
        "pharmacy_type": loc.pharmacy_type,
        "address": loc.address,
        "ra_canonica": loc.ra_canonica,
        "subarea": loc.subarea,
        "phone": loc.phone,
        "cep": loc.cep,
        "latitude": loc.latitude,
        "longitude": loc.longitude,
        "coord_verified": loc.coord_verified,
        "stock_realtime": loc.stock_realtime,
        "google_maps_url": loc.google_maps_url,
        "source_declared_updated_at": loc.source_declared_updated_at,
    }


def executar_especialista_estoque(
    payload: StockSendPayload,
    *,
    pharmacy_stock_repo: LocalPharmacyStockRepository | None,
    ubs_stock_repo: LocalUbsStockRepository | None,
) -> SpecialistOutcome:
    """Consulta estoque temporal (CEAF e UBS) sob epistemologia OWA estrita e circuit-breaker."""
    if payload["all_items_suspended_by_conflict"]:
        return SpecialistOutcome(
            specialist="specialist_stock",
            status="SKIPPED",
            intents_covered=("ESTOQUE_DISPONIBILIDADE",),
            payload={
                "suspended_by_conflict": True,
                "entries": [],
                "notice": (
                    "Consulta de estoque suspensa para os itens com divergência entre a receita "
                    "e a pergunta até confirmação da apresentação."
                ),
            },
        )

    territorio_motivo = payload.get("territorio_motivo", "AUSENTE")
    candidatos_terr = payload.get("candidatos_territorio_ambiguos", ())
    if territorio_motivo in {"AMBIGUA", "FORA_DO_DF"}:
        return SpecialistOutcome(
            specialist="specialist_stock",
            status="SKIPPED",
            intents_covered=("ESTOQUE_DISPONIBILIDADE",),
            payload={
                "suspended_by_conflict": False,
                "territorio_nao_resolvido": True,
                "territorio_motivo": territorio_motivo,
                "candidatos_territorio_ambiguos": list(candidatos_terr),
                "entries": [],
                "notice": _aviso_territorio_nao_resolvido(territorio_motivo, candidatos_terr),
            },
        )

    canonical_items = payload["canonical_items"]
    vtm_only_items = payload["vtm_only_items"]
    resolved_ra = payload["resolved_ra"]
    polo_ceaf = payload["polo_ceaf"]
    now_utc = payload["now_utc"]

    entries: list[dict[str, Any]] = []
    canonical_keys: list[str] = []
    any_unavailable = False
    any_stale = False
    error_code: str | None = None

    # Itens VTM (sem concentração/apresentação fechada): não afirmam estoque específico.
    for dcb, apresentacoes in vtm_only_items:
        canonical_keys.append(dcb)
        entries.append(
            {
                "canonical_item": dcb,
                "source": "vtm_confirmation_required",
                "stock_status": "STOCK_FEED_UNAVAILABLE",
                "panel_updated_at_utc": None,
                "item_updated_at_utc": None,
                "age_hours": None,
                "stale_warning": True,
                "suppressed": True,
                "inferred_out_of_stock_prohibited": True,
                "presentation_confirmation_required": True,
                "apresentacoes_padronizadas": list(apresentacoes),
                "unidades_com_registro": [],
            }
        )

    cnes_da_ra = _coletar_cnes_da_ra(pharmacy_stock_repo, resolved_ra) if canonical_items else set()

    for dcb, concentracao, route in sorted(canonical_items):
        item_key = f"{dcb} {concentracao}".strip()
        canonical_keys.append(item_key)

        if route == "ALTO_CUSTO_CEAF":
            if pharmacy_stock_repo is None:
                any_unavailable = True
                error_code = error_code or "REPOSITORIO_CEAF_NAO_CONFIGURADO"
                entries.append(
                    {
                        "canonical_item": item_key,
                        "source": "ceaf",
                        "stock_status": "STOCK_FEED_UNAVAILABLE",
                        "panel_updated_at_utc": None,
                        "item_updated_at_utc": None,
                        "age_hours": None,
                        "stale_warning": True,
                        "suppressed": True,
                        "inferred_out_of_stock_prohibited": True,
                        "unidades_com_registro": [],
                    }
                )
                continue
            try:
                unidade_filtro = polo_ceaf.removeprefix("CEAF ").strip() if polo_ceaf else ""
                resp_ceaf = _consultar_ceaf_apresentacao(
                    pharmacy_stock_repo,
                    dcb=dcb,
                    concentracao=concentracao,
                    unidade=unidade_filtro,
                    now_utc=now_utc,
                )
                itens_ceaf_filtrados = [
                    item
                    for item in resp_ceaf.items
                    if _dose_linha_compativel(dcb, concentracao, item.desc_produto)
                ]
                ceaf_dates = [
                    item.updated_at for item in itens_ceaf_filtrados if item.updated_at is not None
                ]
                ceaf_oldest = (
                    min(ceaf_dates)
                    if itens_ceaf_filtrados and len(ceaf_dates) == len(itens_ceaf_filtrados)
                    else None
                )
                todos_zero_ceaf = bool(itens_ceaf_filtrados) and all(
                    _ceaf_sem_estoque(item) for item in itens_ceaf_filtrados
                )
                # Bloco positivo só anuncia polos COM estoque: listar um polo "SEM ESTOQUE"
                # ou "SEM DEMANDA" como registro mandaria o cidadão para onde não há.
                ceaf_positivos = [item for item in itens_ceaf_filtrados if _ceaf_com_estoque(item)]
                owa_ceaf = classificar_estado_estoque_owa(
                    panel_updated_at=resp_ceaf.panel_updated_at_utc,
                    item_updated_at=ceaf_oldest,
                    positive_only=False,
                    has_record=bool(ceaf_positivos) or todos_zero_ceaf,
                    is_explicit_zero=todos_zero_ceaf,
                    now_utc=now_utc,
                )
                unidades_ceaf = (
                    []
                    if owa_ceaf.suppressed
                    else [
                        {**_serializar_item_ceaf(item), "stale_warning": owa_ceaf.stale_warning}
                        for item in (itens_ceaf_filtrados if todos_zero_ceaf else ceaf_positivos)
                    ]
                )
                if owa_ceaf.stock_status == "STOCK_FEED_UNAVAILABLE":
                    any_unavailable = True
                elif owa_ceaf.stock_status == "POSITIVE_SNAPSHOT_STALE":
                    any_stale = True
                entries.append(
                    {
                        "canonical_item": item_key,
                        "source": "ceaf",
                        "stock_status": owa_ceaf.stock_status,
                        "panel_updated_at_utc": owa_ceaf.panel_updated_at_utc,
                        "item_updated_at_utc": owa_ceaf.item_updated_at_utc,
                        "age_hours": owa_ceaf.age_hours,
                        "stale_warning": owa_ceaf.stale_warning,
                        "suppressed": owa_ceaf.suppressed,
                        "inferred_out_of_stock_prohibited": True,
                        "unidades_com_registro": unidades_ceaf,
                    }
                )
            except SnapshotIndisponivelError:
                any_unavailable = True
                error_code = "SNAPSHOT_CEAF_INDISPONIVEL"
                entries.append(
                    {
                        "canonical_item": item_key,
                        "source": "ceaf",
                        "stock_status": "STOCK_FEED_UNAVAILABLE",
                        "panel_updated_at_utc": None,
                        "item_updated_at_utc": None,
                        "age_hours": None,
                        "stale_warning": True,
                        "suppressed": True,
                        "inferred_out_of_stock_prohibited": True,
                        "error_code": "SNAPSHOT_CEAF_INDISPONIVEL",
                        "unidades_com_registro": [],
                    }
                )
            continue

        # Atenção Primária / REME-DF / Farmácia Popular (consulta retrato positivo UBS).
        if ubs_stock_repo is None:
            any_unavailable = True
            error_code = error_code or "REPOSITORIO_UBS_NAO_CONFIGURADO"
            entries.append(
                {
                    "canonical_item": item_key,
                    "source": "ubs",
                    "stock_status": "STOCK_FEED_UNAVAILABLE",
                    "panel_updated_at_utc": None,
                    "item_updated_at_utc": None,
                    "age_hours": None,
                    "stale_warning": True,
                    "suppressed": True,
                    "inferred_out_of_stock_prohibited": True,
                    "unidades_com_registro": [],
                }
            )
            continue
        try:
            resp_ubs, linhas_apresentacao = _consultar_ubs_apresentacao(
                ubs_stock_repo,
                dcb=dcb,
                concentracao=concentracao,
                now_utc=now_utc,
            )
            linhas_filtradas = _filtrar_linhas_ubs_por_ra(
                linhas_apresentacao, resolved_ra, cnes_da_ra
            )
            item_dates = [r.updated_at for r in linhas_filtradas if r.updated_at is not None]
            oldest_item_date = (
                min(item_dates)
                if linhas_filtradas and len(item_dates) == len(linhas_filtradas)
                else None
            )
            # Reaplica precedência OWA em 2 fases sobre o recorte territorial (RA), mantendo
            # a precedência da fonte (>24h/inválida -> STOCK_FEED_UNAVAILABLE antes de ausência).
            owa = classificar_estado_estoque_owa(
                panel_updated_at=resp_ubs.data_extracao,
                item_updated_at=oldest_item_date,
                positive_only=True,
                has_record=bool(linhas_filtradas),
                is_explicit_zero=False,
                now_utc=now_utc,
            )
            unidades_ubs = (
                []
                if owa.suppressed
                else [_serializar_item_ubs(row) for row in linhas_filtradas[:8]]
            )
            if owa.stock_status == "STOCK_FEED_UNAVAILABLE":
                any_unavailable = True
            elif owa.stock_status == "POSITIVE_SNAPSHOT_STALE":
                any_stale = True
            entries.append(
                {
                    "canonical_item": item_key,
                    "source": "ubs",
                    "ra_consultada": resolved_ra,
                    "stock_status": owa.stock_status,
                    "panel_updated_at_utc": owa.panel_updated_at_utc,
                    "item_updated_at_utc": owa.item_updated_at_utc,
                    "age_hours": owa.age_hours,
                    "stale_warning": owa.stale_warning,
                    "suppressed": owa.suppressed,
                    "inferred_out_of_stock_prohibited": True,
                    "unidades_com_registro": unidades_ubs,
                }
            )
        except SnapshotIndisponivelError:
            any_unavailable = True
            error_code = "SNAPSHOT_UBS_INDISPONIVEL"
            entries.append(
                {
                    "canonical_item": item_key,
                    "source": "ubs",
                    "ra_consultada": resolved_ra,
                    "stock_status": "STOCK_FEED_UNAVAILABLE",
                    "panel_updated_at_utc": None,
                    "item_updated_at_utc": None,
                    "age_hours": None,
                    "stale_warning": True,
                    "suppressed": True,
                    "inferred_out_of_stock_prohibited": True,
                    "error_code": "SNAPSHOT_UBS_INDISPONIVEL",
                    "unidades_com_registro": [],
                }
            )

    if not entries:
        status: SpecialistStatus = "EMPTY"
    elif all(e.get("presentation_confirmation_required") for e in entries):
        status = "SKIPPED"
    elif any_unavailable and all(e["stock_status"] == "STOCK_FEED_UNAVAILABLE" for e in entries):
        status = "UNAVAILABLE"
    elif any_stale or any_unavailable:
        status = "STALE"
    else:
        status = "OK"

    return SpecialistOutcome(
        specialist="specialist_stock",
        status=status,
        intents_covered=("ESTOQUE_DISPONIBILIDADE",),
        payload={
            "suspended_by_conflict": payload["input_conflict"],
            "has_unresolved_or_ambiguous": payload["has_unresolved_or_ambiguous"],
            "resolved_ra": resolved_ra,
            "entries": entries,
        },
        error_code=error_code,
        canonical_keys=tuple(sorted(set(canonical_keys))),
    )


def executar_especialista_territorial(
    payload: TerritorialSendPayload,
    *,
    pharmacy_stock_repo: LocalPharmacyStockRepository | None,
    pfpb_repo: LocalPfpbRepository | None,
) -> SpecialistOutcome:
    """Consulta unidades SUS-DF e rede credenciada PFPB mantendo as duas redes separadas."""
    resolved_ra = payload["resolved_ra"] or ""
    polo_ceaf = payload["polo_ceaf"]
    territorio_motivo = payload.get("territorio_motivo", "AUSENTE")
    candidatos_terr = payload.get("candidatos_territorio_ambiguos", ())
    query_territorial = payload["query_territorial"]
    include_sus_df = payload["include_sus_df"]
    include_pfpb = payload["include_pfpb"]

    covered_early: list[IntentType] = []
    if include_sus_df and "UNIDADES_TERRITORIAIS" in payload["requested_intents"]:
        covered_early.append("UNIDADES_TERRITORIAIS")
    if include_pfpb and "REDE_PFPB" in payload["requested_intents"]:
        covered_early.append("REDE_PFPB")

    if territorio_motivo in {"AMBIGUA", "FORA_DO_DF"}:
        notice_terr = _aviso_territorio_nao_resolvido(territorio_motivo, candidatos_terr)
        return SpecialistOutcome(
            specialist="specialist_territorial",
            status="EMPTY",
            intents_covered=tuple(covered_early),
            payload={
                "ra_consultada": None,
                "subarea": None,
                "polo_ceaf": None,
                "territorio_nao_resolvido": True,
                "territorio_motivo": territorio_motivo,
                "candidatos_territorio_ambiguos": list(candidatos_terr),
                "notice": notice_terr,
                "sus_df": {"status": "EMPTY" if include_sus_df else "SKIPPED", "unidades": []},
                "pfpb": {
                    "status": "EMPTY" if include_pfpb else "SKIPPED",
                    "stock_realtime": False,
                    "coord_verified": False,
                    "source_declared_updated_at": None,
                    "estabelecimentos": [],
                },
            },
        )

    # Sem RA nem polo CEAF, os repositórios tratam o filtro vazio como "DF inteiro" e a
    # resposta viraria uma lista alfabética de 8 unidades possivelmente longe do cidadão.
    # Não cobre a intenção: a barreira acrescenta o pedido da Região Administrativa/CEP.
    if not resolved_ra and not polo_ceaf and (include_sus_df or include_pfpb):
        return SpecialistOutcome(
            specialist="specialist_territorial",
            status="EMPTY",
            intents_covered=(),
            payload={
                "ra_consultada": None,
                "subarea": None,
                "polo_ceaf": None,
                "territorio_nao_resolvido": True,
                "territorio_motivo": "AUSENTE",
                "candidatos_territorio_ambiguos": [],
                "sus_df": {"status": "EMPTY" if include_sus_df else "SKIPPED", "unidades": []},
                "pfpb": {
                    "status": "EMPTY" if include_pfpb else "SKIPPED",
                    "stock_realtime": False,
                    "coord_verified": False,
                    "source_declared_updated_at": None,
                    "estabelecimentos": [],
                },
            },
        )

    sus_unidades: list[dict[str, Any]] = []
    pfpb_estabelecimentos: list[dict[str, Any]] = []
    sus_status: SpecialistStatus = "SKIPPED"
    pfpb_status: SpecialistStatus = "SKIPPED"
    pfpb_updated_at: str | None = None
    errors: list[str] = []

    if include_sus_df:
        if pharmacy_stock_repo is None:
            sus_status = "UNAVAILABLE"
            errors.append("REPOSITORIO_SUS_DF_NAO_CONFIGURADO")
        else:
            try:
                if polo_ceaf:
                    ra_busca = polo_ceaf.removeprefix("CEAF ").strip()
                    q_busca = "CEAF"
                else:
                    ra_busca = resolved_ra
                    q_busca = query_territorial
                nearby = pharmacy_stock_repo.find_nearby(
                    ra=ra_busca,
                    q=q_busca,
                    limite=8,
                )
                ordenados = sorted(
                    nearby.items,
                    key=lambda u: (not bool(u.coord_verified), u.name, u.cnes),
                )
                sus_unidades = [_serializar_unidade(u) for u in ordenados]
                sus_status = "OK" if sus_unidades else "EMPTY"
            except SnapshotIndisponivelError:
                sus_status = "UNAVAILABLE"
                errors.append("SNAPSHOT_UNIDADES_SUS_DF_INDISPONIVEL")

    if include_pfpb:
        if pfpb_repo is None:
            pfpb_status = "UNAVAILABLE"
            errors.append("REPOSITORIO_PFPB_NAO_CONFIGURADO")
        else:
            try:
                pfpb_rows = pfpb_repo.search(ra=resolved_ra, q="")
                ordenados_pfpb = sorted(
                    pfpb_rows,
                    key=lambda u: (
                        not bool(u.coord_verified),
                        u.name,
                        u.establishment_id or "",
                    ),
                )[:8]
                pfpb_estabelecimentos = [_serializar_unidade(u) for u in ordenados_pfpb]
                if ordenados_pfpb:
                    pfpb_updated_at = ordenados_pfpb[0].source_declared_updated_at
                pfpb_status = "OK" if pfpb_estabelecimentos else "EMPTY"
            except SnapshotIndisponivelError:
                pfpb_status = "UNAVAILABLE"
                errors.append("SNAPSHOT_PFPB_INDISPONIVEL")

    covered: list[IntentType] = []
    if include_sus_df and "UNIDADES_TERRITORIAIS" in payload["requested_intents"]:
        covered.append("UNIDADES_TERRITORIAIS")
    if include_pfpb and "REDE_PFPB" in payload["requested_intents"]:
        covered.append("REDE_PFPB")

    estados_ativos = [s for s in (sus_status, pfpb_status) if s != "SKIPPED"]
    if not estados_ativos:
        overall: SpecialistStatus = "SKIPPED"
    elif all(s == "UNAVAILABLE" for s in estados_ativos):
        overall = "UNAVAILABLE"
    elif any(s == "OK" for s in estados_ativos):
        overall = "OK"
    elif any(s == "UNAVAILABLE" for s in estados_ativos):
        overall = "UNAVAILABLE"
    else:
        overall = "EMPTY"

    return SpecialistOutcome(
        specialist="specialist_territorial",
        status=overall,
        intents_covered=tuple(covered),
        payload={
            "ra_consultada": resolved_ra or None,
            "subarea": payload["subarea"],
            "polo_ceaf": payload["polo_ceaf"],
            "sus_df": {
                "status": sus_status,
                "unidades": sus_unidades,
            },
            "pfpb": {
                "status": pfpb_status,
                "stock_realtime": False,
                "coord_verified": bool(pfpb_estabelecimentos)
                and all(bool(e.get("coord_verified")) for e in pfpb_estabelecimentos),
                "source_declared_updated_at": pfpb_updated_at,
                "estabelecimentos": pfpb_estabelecimentos,
            },
        },
        error_code=";".join(errors) if errors else None,
        canonical_keys=(resolved_ra,) if resolved_ra else (),
    )


def consolidar_barreira_agregadora(
    *,
    outcomes: list[SpecialistOutcome],
    requested_intents: tuple[IntentType, ...],
    audit_hits: list[RetrievalHitDTO],
    normative_hits: list[RetrievalHitDTO],
    resolved_ra: str | None,
    input_conflict: bool,
    conflict_warnings: tuple[str, ...],
) -> AggregatorBarrierResult:
    """Ordena resultados de forma comutativa, verifica completude e constrói allowlists."""
    ordered = tuple(
        sorted(
            outcomes,
            key=lambda out: (
                BLOCK_PRIORITY_BY_SPECIALIST[out.specialist],
                out.canonical_keys,
                out.status,
                out.error_code or "",
            ),
        )
    )

    resolved_set: set[IntentType] = set()
    for out in ordered:
        resolved_set.update(out.intents_covered)

    missing = tuple(intent for intent in requested_intents if intent not in resolved_set)
    notices: list[str] = list(conflict_warnings)

    for intent in missing:
        if intent == "ESTOQUE_DISPONIBILIDADE":
            notices.append(
                "Não foi possível consultar o estoque temporal para a solicitação atual. "
                "Confirme diretamente na UBS ou no polo CEAF de referência."
            )
        elif intent == "REDE_PFPB":
            notices.append(
                "Não foi possível listar farmácias credenciadas do Farmácia Popular para a "
                "região informada. Informe a Região Administrativa no DF."
            )
        elif intent == "UNIDADES_TERRITORIAIS":
            notices.append(
                "Não foi possível identificar a unidade de saúde para o território informado. "
                "Informe a Região Administrativa ou CEP no DF."
            )
        elif intent == "NORMAS_E_DOCUMENTOS":
            notices.append(
                "Não localizamos evidência normativa suficiente para os documentos solicitados."
            )
        elif intent == "COBERTURA_E_ROTA":
            notices.append(
                "Não foi possível confirmar a cobertura normativa do item solicitado no elenco SUS."
            )

    allowed_chunks: set[str] = {h.chunk_id for h in (*audit_hits, *normative_hits)}
    allowed_cnes: set[str] = set()
    allowed_estabs: set[str] = set()
    allowed_timestamps: set[str] = set()
    stock_statuses: list[tuple[str, str, StockStatusCode]] = []
    block_skeletons: list[tuple[tuple[int, str, str], dict[str, Any]]] = []

    for out in ordered:
        if out.specialist == "specialist_coverage":
            block_skeletons.append(
                (
                    (1, ",".join(out.canonical_keys), ""),
                    {
                        "block_priority": 1,
                        "block_type": "COBERTURA_NORMATIVA",
                        "status": out.status,
                        "input_conflict": input_conflict,
                        "source_ids": sorted({h.source_id for h in audit_hits}),
                        "payload": out.payload,
                    },
                )
            )
        elif out.specialist == "specialist_norms" and out.status != "SKIPPED":
            block_skeletons.append(
                (
                    (2, "", ""),
                    {
                        "block_priority": 2,
                        "block_type": "NORMAS_E_DOCUMENTACAO",
                        "status": out.status,
                        "chunk_ids": [h.chunk_id for h in normative_hits],
                        "payload": out.payload,
                    },
                )
            )
        elif out.specialist == "specialist_stock":
            entries: list[dict[str, Any]] = list(out.payload.get("entries", []))
            for entry in entries:
                item_key = str(entry.get("canonical_item") or "")
                source = str(entry.get("source") or "")
                s_status: StockStatusCode = entry.get("stock_status", "STOCK_FEED_UNAVAILABLE")
                stock_statuses.append((item_key, source, s_status))
                for ts_key in ("panel_updated_at_utc", "item_updated_at_utc"):
                    ts_val = entry.get(ts_key)
                    if isinstance(ts_val, str) and ts_val:
                        allowed_timestamps.add(ts_val)
                unidades = entry.get("unidades_com_registro", [])
                for u in unidades:
                    cnes_val = u.get("cnes")
                    if isinstance(cnes_val, str) and cnes_val:
                        allowed_cnes.add(cnes_val)
                    item_ts = u.get("item_updated_at_utc")
                    if isinstance(item_ts, str) and item_ts:
                        allowed_timestamps.add(item_ts)
                first_unit = (
                    str(unidades[0].get("cnes") or unidades[0].get("unidade") or "")
                    if unidades
                    else ""
                )
                block_skeletons.append(
                    (
                        (3, item_key, first_unit),
                        {
                            "block_priority": 3,
                            "block_type": "ESTOQUE_TEMPORAL",
                            "status": out.status,
                            "payload": entry,
                        },
                    )
                )
            if not entries and out.payload.get("suspended_by_conflict"):
                block_skeletons.append(
                    (
                        (3, "", ""),
                        {
                            "block_priority": 3,
                            "block_type": "ESTOQUE_TEMPORAL",
                            "status": "SKIPPED",
                            "payload": out.payload,
                        },
                    )
                )
        elif out.specialist == "specialist_territorial":
            pfpb_data = out.payload.get("pfpb", {})
            sus_data = out.payload.get("sus_df", {})
            pfpb_ts = pfpb_data.get("source_declared_updated_at")
            if isinstance(pfpb_ts, str) and pfpb_ts:
                allowed_timestamps.add(pfpb_ts)
            pfpb_list = pfpb_data.get("estabelecimentos", [])
            for est in pfpb_list:
                eid = est.get("establishment_id")
                if isinstance(eid, str) and eid:
                    allowed_estabs.add(eid)
            if pfpb_data.get("status") != "SKIPPED":
                first_eid = str(pfpb_list[0].get("establishment_id") or "") if pfpb_list else ""
                block_skeletons.append(
                    (
                        (4, resolved_ra or "", first_eid),
                        {
                            "block_priority": 4,
                            "block_type": "REDE_CREDENCIADA_PFPB",
                            "status": pfpb_data.get("status", "EMPTY"),
                            "payload": pfpb_data,
                        },
                    )
                )
            sus_list = sus_data.get("unidades", [])
            for u in sus_list:
                cnes_val = u.get("cnes")
                if isinstance(cnes_val, str) and cnes_val:
                    allowed_cnes.add(cnes_val)
            if sus_data.get("status") != "SKIPPED":
                first_cnes = str(sus_list[0].get("cnes") or "") if sus_list else ""
                block_skeletons.append(
                    (
                        (5, resolved_ra or "", first_cnes),
                        {
                            "block_priority": 5,
                            "block_type": "UNIDADES_TERRITORIAIS",
                            "status": sus_data.get("status", "EMPTY"),
                            "payload": sus_data,
                        },
                    )
                )

    block_skeletons.sort(key=lambda pair: pair[0])
    resolved_ordered = tuple(intent for intent in requested_intents if intent in resolved_set)
    return AggregatorBarrierResult(
        ordered_outcomes=ordered,
        requested_intents=requested_intents,
        resolved_intents=resolved_ordered,
        missing_intents=missing,
        abstention_notices=tuple(dict.fromkeys(notices)),
        provenance=ProvenanceAllowlist(
            allowed_chunk_ids=frozenset(allowed_chunks),
            allowed_cnes=frozenset(allowed_cnes),
            allowed_establishment_ids=frozenset(allowed_estabs),
            allowed_timestamps=frozenset(allowed_timestamps),
            stock_statuses=tuple(sorted(stock_statuses)),
        ),
        block_skeletons=tuple(skeleton for _, skeleton in block_skeletons),
    )


__all__ = [
    "AggregatorBarrierResult",
    "BLOCK_PRIORITY_BY_SPECIALIST",
    "CoverageSendPayload",
    "NormsSendPayload",
    "ProvenanceAllowlist",
    "SpecialistName",
    "SpecialistOutcome",
    "SpecialistStatus",
    "StockSendPayload",
    "TerritorialSendPayload",
    "consolidar_barreira_agregadora",
    "executar_especialista_estoque",
    "executar_especialista_territorial",
]
