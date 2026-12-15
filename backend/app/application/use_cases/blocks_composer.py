"""Compositor Determinístico Modular em 5 Blocos (Onda 5 — SPEC-17 Seção 5.1)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, cast

from app.application.agents import (
    BitemporalMetaDTO,
    CoberturaItemDTO,
    CoberturaNormativaPayload,
    EstabelecimentoPfpbDTO,
    EstoqueTemporalPayload,
    GuidanceBlockDTO,
    GuidanceBlockStatus,
    NormasDocumentacaoPayload,
    RedeCredenciadaPfpbPayload,
    ResolutionStatusContract,
    StructuredSynthesisPayload,
    UnidadeEstoqueRegistroDTO,
    UnidadesTerritoriaisPayload,
    UnidadeSusDfDTO,
)
from app.application.input_merge import MergedMedicationItem
from app.application.ports import RetrievalHitDTO
from app.domain.guidance import CitizenGuidanceCard
from app.domain.medication import CoverageRoute
from app.domain.stock_dates import StockStatusCode
from app.retrieval.text_normalizer import normalizar_texto_pt
from app.seguranca.citacoes import formatar_citacao_evidencia

GLOSSARIO_SIGLAS_SUS: dict[str, str] = {
    "LME": "Laudo de Solicitação, Avaliação e Autorização de Medicamento",
    "PCDT": "Protocolo Clínico e Diretrizes Terapêuticas",
    "DCB": "Denominação Comum Brasileira (nome do princípio ativo)",
    "CEAF": "Componente Especializado da Assistência Farmacêutica (Farmácia de Alto Custo)",
    "RENAME": "Relação Nacional de Medicamentos Essenciais",
    "SISREG": "Sistema Nacional de Regulação (agendamento de exames e consultas no SUS)",
}

_DOC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Receita médica", re.compile(r"\breceit\w*|\bprescric\w*")),
    (
        "Documento de identificação com foto",
        re.compile(r"\bdocumento\b.*\bfoto|\brg\b|\bidentidad"),
    ),
    ("CPF", re.compile(r"\bcpf\b")),
    ("Cartão Nacional de Saúde (Cartão SUS)", re.compile(r"\bcartao\s+(?:do\s+)?sus\b|\bcns\b")),
    ("LME (Laudo de Medicamento Especializado)", re.compile(r"\blme\b")),
    ("Laudo médico ou exames complementares", re.compile(r"\blaudo\b|\bexames?\b")),
    ("Procuração ou autorização de representante", re.compile(r"\bprocurac\w*|\brepresentant")),
    ("Guia ou encaminhamento SISREG", re.compile(r"\bsisreg\b|\bencaminhamento\b|\bguia\b")),
    ("Comprovante de residência", re.compile(r"\bcomprovante\s+de\s+residencia\b")),
)
_VALIDADE_DIAS_RE = re.compile(
    r"(?:validad\w*|prazo|vigenc\w*)[^.\n]{0,40}?\b(\d{1,3})\s*dias\b"
    r"|\b(\d{1,3})\s*dias\b[^.\n]{0,30}?(?:de\s+validade|apos\s+a\s+emissao)"
)


def _extrair_checklist_documentos(hits: Sequence[RetrievalHitDTO]) -> tuple[str, ...]:
    texto_norm = " ".join(normalizar_texto_pt(h.text) for h in hits)
    encontrados: list[str] = []
    for label, pattern in _DOC_PATTERNS:
        if pattern.search(texto_norm):
            encontrados.append(label)
    return tuple(encontrados)


def _extrair_validade_dias(hits: Sequence[RetrievalHitDTO]) -> int | None:
    for hit in hits:
        match = _VALIDADE_DIAS_RE.search(normalizar_texto_pt(hit.text))
        if match:
            bruto = match.group(1) or match.group(2)
            if bruto:
                dias = int(bruto)
                if 1 <= dias <= 365:
                    return dias
    return None


def _normalizar_status_bloco(raw: str | None) -> GuidanceBlockStatus:
    if raw in {"OK", "EMPTY", "UNAVAILABLE", "STALE", "SKIPPED"}:
        return cast(GuidanceBlockStatus, raw)
    return "EMPTY"


def _normalizar_stock_status(raw: Any) -> StockStatusCode:
    if raw in {
        "STOCK_FEED_UNAVAILABLE",
        "POSITIVE_SNAPSHOT_FRESH",
        "POSITIVE_SNAPSHOT_STALE",
        "EXPLICIT_ZERO_FRESH",
        "NOT_IN_PARTIAL_SNAPSHOT_OWA",
    }:
        return cast(StockStatusCode, raw)
    return "STOCK_FEED_UNAVAILABLE"


def _montar_bloco_cobertura(
    *,
    card: CitizenGuidanceCard,
    audit_hits: Sequence[RetrievalHitDTO],
    merged_items: Sequence[MergedMedicationItem],
    conflict_warnings: Sequence[str],
    disambiguation_candidates: Sequence[str],
    input_conflict: bool,
    include_unresolved: bool,
) -> GuidanceBlockDTO | None:
    itens_cobertura: list[CoberturaItemDTO] = []
    chaves_registradas: set[str] = set()

    for item in card.itens_auditados:
        via = item.via_retirada.value
        eh_nao_padronizado = item.via_retirada == CoverageRoute.NAO_PADRONIZADO
        res_status: ResolutionStatusContract = (
            "NAO_RESOLVIDO" if eh_nao_padronizado else "RESOLVIDO_APRESENTACAO"
        )
        cov_status = "NAO_PADRONIZADO" if eh_nao_padronizado else "ATIVO"
        chave_canon = (item.principio_ativo_dcb or item.medicamento_ou_exame).strip()
        chaves_registradas.add(normalizar_texto_pt(chave_canon))
        chaves_registradas.add(normalizar_texto_pt(item.medicamento_ou_exame))
        requires_lme = any("lme" in doc.lower() for doc in item.o_que_levar)
        itens_cobertura.append(
            CoberturaItemDTO(
                canonical_item=chave_canon,
                dcb_name=item.principio_ativo_dcb or None,
                presentation=item.medicamento_ou_exame,
                resolution_status=res_status,
                coverage_status=cov_status,
                route=via,
                requires_lme=requires_lme,
                pfpb_free=item.via_retirada == CoverageRoute.FARMACIA_POPULAR,
                input_conflict=False,
            )
        )

    conflitantes_por_dcb: dict[str, list[str]] = {}
    for m in merged_items:
        if m.coverage_status == "SUSPENSO_POR_CONFLITO":
            res_c = m.resolution
            dcb_key = normalizar_texto_pt(res_c.dcb_canonica or res_c.query_original)
            if res_c.item_resolvido is not None:
                rotulo_c = (
                    f"{res_c.item_resolvido.dcb_name} {res_c.item_resolvido.concentration} "
                    f"({res_c.item_resolvido.pharmaceutical_form})"
                )
            else:
                rotulo_c = res_c.query_original
            conflitantes_por_dcb.setdefault(dcb_key, []).append(rotulo_c)

    for m in merged_items:
        res = m.resolution
        chave_m = (res.dcb_canonica or res.query_original).strip()
        chave_norm = normalizar_texto_pt(chave_m)
        if m.coverage_status == "SUSPENSO_POR_CONFLITO":
            if chave_norm in chaves_registradas:
                continue
            itens_cobertura.append(
                CoberturaItemDTO(
                    canonical_item=chave_m,
                    dcb_name=res.dcb_canonica,
                    presentation=None,
                    resolution_status=res.status,
                    coverage_status="SUSPENSO_POR_CONFLITO",
                    route=None,
                    input_conflict=True,
                    conflict_candidates=tuple(
                        dict.fromkeys(conflitantes_por_dcb.get(chave_norm, ()))
                    ),
                )
            )
            chaves_registradas.add(chave_norm)
        elif (
            m.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
            and res.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
            and chave_norm not in chaves_registradas
        ):
            aprs = tuple(
                f"{ap.dcb_name} {ap.concentration} ({ap.pharmaceutical_form})"
                for ap in res.apresentacoes_padronizadas[:6]
            )
            itens_cobertura.append(
                CoberturaItemDTO(
                    canonical_item=chave_m,
                    dcb_name=res.dcb_canonica,
                    presentation=None,
                    resolution_status="RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
                    coverage_status="ATIVO_APENAS_PRINCIPIO_ATIVO",
                    route=None,
                    standardized_presentations=aprs,
                )
            )
            chaves_registradas.add(chave_norm)
        elif (
            res.status == "AMBIGUO_DESAMBIGUACAO"
            and m.coverage_status == "AGUARDANDO_CONFIRMACAO"
            and chave_norm not in chaves_registradas
        ):
            cands = tuple(
                dict.fromkeys(
                    [
                        *res.candidatos_desambiguacao[:6],
                        *disambiguation_candidates,
                    ]
                )
            )
            itens_cobertura.append(
                CoberturaItemDTO(
                    canonical_item=chave_m,
                    dcb_name=res.dcb_canonica,
                    presentation=None,
                    resolution_status="AMBIGUO_DESAMBIGUACAO",
                    coverage_status="AGUARDANDO_CONFIRMACAO",
                    route=None,
                    disambiguation_candidates=cands,
                )
            )
            chaves_registradas.add(chave_norm)
        elif (
            include_unresolved
            and res.status == "NAO_RESOLVIDO"
            and m.original_structured is None
            and chave_norm not in chaves_registradas
        ):
            itens_cobertura.append(
                CoberturaItemDTO(
                    canonical_item=chave_m,
                    dcb_name=None,
                    presentation=None,
                    resolution_status="NAO_RESOLVIDO",
                    coverage_status="NAO_PADRONIZADO",
                    route=None,
                )
            )
            chaves_registradas.add(chave_norm)

    if not itens_cobertura and not conflict_warnings and not disambiguation_candidates:
        return None

    source_ids = tuple(sorted({h.source_id for h in audit_hits if h.source_id}))
    if input_conflict:
        resumo = (
            "Divergência identificada entre os itens informados: conclusões específicas de rota "
            "e estoque foram suspensas até confirmação na receita."
        )
        status: GuidanceBlockStatus = "SKIPPED"
    elif any(i.coverage_status == "AGUARDANDO_CONFIRMACAO" for i in itens_cobertura):
        resumo = "Confirmação necessária do nome exato e da concentração antes de indicar rota."
        status = "SKIPPED"
    elif any(i.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO" for i in itens_cobertura):
        resumo = (
            "Princípio ativo localizado no catálogo do SUS; informe a concentração e a forma "
            "farmacêutica para confirmar a cobertura e a rota específica."
        )
        status = "OK"
    elif any(i.coverage_status == "ATIVO" for i in itens_cobertura):
        resumo = card.resumo_acolhedor or "Cobertura normativa verificada no elenco oficial do SUS."
        status = "OK"
    else:
        resumo = "Item não localizado no elenco padronizado consultado."
        status = "EMPTY"

    canonical_key = ",".join(
        sorted({i.canonical_item for i in itens_cobertura if i.canonical_item})
    )
    return GuidanceBlockDTO(
        block_id="BLK-1-COBERTURA",
        block_priority=1,
        block_type="COBERTURA_NORMATIVA",
        epistemology="LCWA",
        status=status,
        canonical_key=canonical_key,
        summary=resumo,
        payload=CoberturaNormativaPayload(
            items=tuple(itens_cobertura),
            source_ids=source_ids,
            input_conflict=input_conflict,
            conflict_warnings=tuple(conflict_warnings),
        ),
    )


def _montar_bloco_normas(
    *,
    normative_hits: Sequence[RetrievalHitDTO],
    audit_hits: Sequence[RetrievalHitDTO],
    use_item_evidence: bool,
) -> GuidanceBlockDTO | None:
    hits_bloco = (
        list(normative_hits) if normative_hits else (list(audit_hits) if use_item_evidence else [])
    )
    if not hits_bloco:
        return None

    regras = tuple(f"{h.text} {formatar_citacao_evidencia(h)}" for h in hits_bloco)
    chunk_ids = tuple(h.chunk_id for h in hits_bloco)
    checklist = _extrair_checklist_documentos(hits_bloco)
    validade = _extrair_validade_dias(hits_bloco)
    bitemporal = tuple(
        BitemporalMetaDTO(
            chunk_id=h.chunk_id,
            valid_from=h.valid_from,
            valid_to=h.valid_to,
            recorded_at=h.recorded_at,
            superseded_by=h.superseded_by,
        )
        for h in hits_bloco
        if any((h.valid_from, h.valid_to, h.recorded_at, h.superseded_by))
    )
    resumo = (
        "Evidências documentais dos itens consultados."
        if use_item_evidence and not normative_hits
        else f"Orientações normativas oficiais localizadas ({len(hits_bloco)} trecho(s))."
    )
    return GuidanceBlockDTO(
        block_id="BLK-2-NORMAS",
        block_priority=2,
        block_type="NORMAS_E_DOCUMENTACAO",
        epistemology="NORMATIVO",
        status="OK",
        canonical_key=",".join(chunk_ids[:3]),
        summary=resumo,
        payload=NormasDocumentacaoPayload(
            checklist_documentos=checklist,
            validade_dias=validade,
            regras_resumidas=regras,
            chunk_ids=chunk_ids,
            bitemporal_meta=bitemporal,
        ),
    )


def _resumo_estoque_entry(payload: EstoqueTemporalPayload) -> str:
    item_nome = payload.canonical_item or "item consultado"
    if payload.suspended_by_conflict and payload.notice:
        return payload.notice
    if payload.notice and not payload.canonical_item:
        return payload.notice
    if payload.presentation_confirmation_required:
        aprs = ", ".join(payload.standardized_presentations[:5])
        return (
            f"Princípio ativo identificado ({item_nome}), mas sem apresentação "
            "completa confirmada — estoque específico não consultado. "
            f"Apresentações padronizadas no catálogo: {aprs}. Informe a concentração "
            "e forma farmacêutica da receita para confirmar cobertura, rota e "
            "disponibilidade específica."
        )
    if payload.stock_status == "STOCK_FEED_UNAVAILABLE":
        return (
            f"Estoque temporal indisponível ou desatualizado (>24h) para {item_nome}: "
            "números vencidos foram suprimidos por segurança. Confirme diretamente "
            "na UBS, no polo CEAF, no Meu SUS Digital ou pelo Disque 136."
        )
    if payload.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA":
        ts_info = (
            f" (coleta global do painel: {payload.panel_updated_at_utc})"
            if payload.panel_updated_at_utc
            else ""
        )
        return (
            f"Retrato parcial de estoque UBS para {item_nome}{ts_info}: o item não "
            "aparece listado no recorte positivo consultado, o que não permite afirmar "
            "ruptura ou indisponibilidade na unidade. Confirme diretamente na UBS "
            "de referência."
        )
    if payload.stock_status == "POSITIVE_SNAPSHOT_FRESH":
        nomes_u = ", ".join(u.unidade for u in payload.unidades_com_registro[:3] if u.unidade)
        return (
            f"Registro positivo recente de estoque para {item_nome} "
            f"(atualização do item: {payload.item_updated_at_utc}; "
            f"coleta do painel: {payload.panel_updated_at_utc}): "
            f"{nomes_u}. O saldo pode variar ao longo do dia."
        )
    if payload.stock_status == "POSITIVE_SNAPSHOT_STALE":
        nomes_u = ", ".join(u.unidade for u in payload.unidades_com_registro[:3] if u.unidade)
        nota_ts = (
            f"coleta global do painel em {payload.panel_updated_at_utc} "
            "sem confirmação individual recente"
            if not payload.item_updated_at_utc
            else f"última atualização do item em {payload.item_updated_at_utc} "
            f"(coleta global do painel: {payload.panel_updated_at_utc})"
        )
        return (
            f"Registro histórico de estoque (aviso de defasagem — {nota_ts}) para "
            f"{item_nome}: {nomes_u}. A data do painel não comprova disponibilidade "
            "atual; confirme antes de se deslocar."
        )
    return (
        f"A fonte oficial registrou indisponibilidade recente para {item_nome} "
        f"(atualização: {payload.item_updated_at_utc}). Verifique alternativas na rede "
        "credenciada ou confirme com a unidade."
    )


def _montar_blocos_operacionais(
    *,
    barrier: Any,
    resolved_ra: str | None,
) -> list[GuidanceBlockDTO]:
    blocos: list[GuidanceBlockDTO] = []
    if barrier is None:
        return blocos

    stock_idx = 0
    for out in barrier.ordered_outcomes:
        if out.specialist == "specialist_stock":
            entries = list(out.payload.get("entries", []))
            if not entries and (
                out.payload.get("suspended_by_conflict")
                or out.payload.get("territorio_nao_resolvido")
            ):
                notice = str(out.payload.get("notice") or "")
                payload_skip = EstoqueTemporalPayload(
                    canonical_item="",
                    source="",
                    stock_status="STOCK_FEED_UNAVAILABLE",
                    stale_warning=True,
                    suppressed=True,
                    suspended_by_conflict=bool(out.payload.get("suspended_by_conflict")),
                    notice=notice or None,
                )
                blocos.append(
                    GuidanceBlockDTO(
                        block_id=f"BLK-3-ESTOQUE-{stock_idx}",
                        block_priority=3,
                        block_type="ESTOQUE_TEMPORAL",
                        epistemology="OWA",
                        status="SKIPPED",
                        canonical_key="",
                        summary=_resumo_estoque_entry(payload_skip),
                        payload=payload_skip,
                    )
                )
                stock_idx += 1
                continue

            for entry in entries:
                s_status = _normalizar_stock_status(entry.get("stock_status"))
                suppressed = bool(entry.get("suppressed")) or s_status == "STOCK_FEED_UNAVAILABLE"
                unidades_raw = () if suppressed else entry.get("unidades_com_registro", [])
                unidades_dto = tuple(
                    UnidadeEstoqueRegistroDTO(
                        unidade=str(u.get("unidade") or ""),
                        cnes=str(u["cnes"]) if u.get("cnes") else None,
                        ra=str(u["ra"]) if u.get("ra") else None,
                        quantidade=u.get("quantidade"),
                        situacao=str(u["situacao"]) if u.get("situacao") else None,
                        item_updated_at_utc=(
                            str(u["item_updated_at_utc"]) if u.get("item_updated_at_utc") else None
                        ),
                    )
                    for u in unidades_raw
                )
                payload_est = EstoqueTemporalPayload(
                    canonical_item=str(entry.get("canonical_item") or ""),
                    source=str(entry.get("source") or ""),
                    stock_status=s_status,
                    panel_updated_at_utc=(
                        str(entry["panel_updated_at_utc"])
                        if entry.get("panel_updated_at_utc")
                        else None
                    ),
                    item_updated_at_utc=(
                        str(entry["item_updated_at_utc"])
                        if entry.get("item_updated_at_utc")
                        else None
                    ),
                    age_hours=entry.get("age_hours"),
                    stale_warning=bool(entry.get("stale_warning", True)),
                    suppressed=suppressed,
                    presentation_confirmation_required=bool(
                        entry.get("presentation_confirmation_required", False)
                    ),
                    standardized_presentations=tuple(
                        str(p) for p in entry.get("apresentacoes_padronizadas", [])
                    ),
                    unidades_com_registro=unidades_dto,
                )
                entry_status: GuidanceBlockStatus = (
                    "SKIPPED"
                    if payload_est.presentation_confirmation_required
                    else "UNAVAILABLE"
                    if s_status == "STOCK_FEED_UNAVAILABLE"
                    else "STALE"
                    if (
                        s_status == "POSITIVE_SNAPSHOT_STALE"
                        or (s_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA" and payload_est.stale_warning)
                    )
                    else "OK"
                )
                blocos.append(
                    GuidanceBlockDTO(
                        block_id=f"BLK-3-ESTOQUE-{stock_idx}",
                        block_priority=3,
                        block_type="ESTOQUE_TEMPORAL",
                        epistemology="OWA",
                        status=entry_status,
                        canonical_key=payload_est.canonical_item,
                        summary=_resumo_estoque_entry(payload_est),
                        payload=payload_est,
                    )
                )
                stock_idx += 1

        elif out.specialist == "specialist_territorial":
            ra_label = out.payload.get("ra_consultada") or resolved_ra
            terr_nao_resolvido = bool(out.payload.get("territorio_nao_resolvido"))
            notice_terr = str(out.payload.get("notice") or "") or None
            pfpb_data = out.payload.get("pfpb", {})
            sus_data = out.payload.get("sus_df", {})

            if pfpb_data.get("status") != "SKIPPED" or (
                terr_nao_resolvido and "REDE_PFPB" in barrier.requested_intents
            ):
                estabs = tuple(
                    EstabelecimentoPfpbDTO(
                        establishment_id=str(u.get("establishment_id") or ""),
                        name=str(u.get("name") or ""),
                        address=str(u.get("address") or ""),
                        ra_canonica=str(u["ra_canonica"]) if u.get("ra_canonica") else None,
                        phone=str(u["phone"]) if u.get("phone") else None,
                        cep=str(u["cep"]) if u.get("cep") else None,
                        latitude=(
                            float(u["latitude"])
                            if u.get("latitude") is not None
                            and not isinstance(u.get("latitude"), bool)
                            else None
                        ),
                        longitude=(
                            float(u["longitude"])
                            if u.get("longitude") is not None
                            and not isinstance(u.get("longitude"), bool)
                            else None
                        ),
                        coord_verified=bool(u.get("coord_verified", False)),
                        google_maps_url=(
                            str(u["google_maps_url"]) if u.get("google_maps_url") else None
                        ),
                    )
                    for u in pfpb_data.get("estabelecimentos", [])
                )
                pfpb_status = (
                    "EMPTY"
                    if terr_nao_resolvido
                    else _normalizar_status_bloco(pfpb_data.get("status"))
                )
                if terr_nao_resolvido and notice_terr:
                    resumo_pfpb = notice_terr
                elif pfpb_status == "OK" and estabs:
                    nomes_pfpb = "; ".join(f"{u.name} ({u.address})" for u in estabs[:3])
                    ra_pfpb = ra_label or "Distrito Federal"
                    resumo_pfpb = (
                        f"Rede credenciada Farmácia Popular (PFPB) em {ra_pfpb} "
                        f"(sem consulta de estoque em tempo real): {nomes_pfpb}."
                    )
                elif pfpb_status == "UNAVAILABLE":
                    resumo_pfpb = (
                        "Cadastro da rede credenciada Farmácia Popular (PFPB) temporariamente "
                        "indisponível para consulta local."
                    )
                else:
                    resumo_pfpb = (
                        f"Nenhuma farmácia credenciada PFPB encontrada em "
                        f"{ra_label or 'Distrito Federal'}."
                    )
                blocos.append(
                    GuidanceBlockDTO(
                        block_id="BLK-4-PFPB",
                        block_priority=4,
                        block_type="REDE_CREDENCIADA_PFPB",
                        epistemology="CATALOGO_PFPB",
                        status=pfpb_status,
                        canonical_key=str(ra_label or ""),
                        summary=resumo_pfpb,
                        payload=RedeCredenciadaPfpbPayload(
                            ra_consultada=str(ra_label) if ra_label else None,
                            coord_verified=bool(estabs) and all(e.coord_verified for e in estabs),
                            source_declared_updated_at=(
                                str(pfpb_data["source_declared_updated_at"])
                                if pfpb_data.get("source_declared_updated_at")
                                else None
                            ),
                            notice=notice_terr if terr_nao_resolvido else None,
                            estabelecimentos=estabs,
                        ),
                    )
                )

            if sus_data.get("status") != "SKIPPED" or (
                terr_nao_resolvido
                and (
                    "UNIDADES_TERRITORIAIS" in barrier.requested_intents
                    or "ESTOQUE_DISPONIBILIDADE" in barrier.requested_intents
                )
            ):
                unidades_sus = tuple(
                    UnidadeSusDfDTO(
                        cnes=str(u.get("cnes") or ""),
                        name=str(u.get("name") or ""),
                        pharmacy_type=str(u.get("pharmacy_type") or ""),
                        address=str(u.get("address") or ""),
                        phone=str(u["phone"]) if u.get("phone") else None,
                        cep=str(u["cep"]) if u.get("cep") else None,
                        coord_verified=bool(u.get("coord_verified", False)),
                        google_maps_url=(
                            str(u["google_maps_url"]) if u.get("google_maps_url") else None
                        ),
                    )
                    for u in sus_data.get("unidades", [])
                )
                sus_status = (
                    "EMPTY"
                    if terr_nao_resolvido
                    else _normalizar_status_bloco(sus_data.get("status"))
                )
                if terr_nao_resolvido and notice_terr:
                    resumo_sus = notice_terr
                elif sus_status == "OK" and unidades_sus:
                    nomes_sus = "; ".join(f"{u.name} ({u.address})" for u in unidades_sus[:3])
                    resumo_sus = (
                        f"Unidades públicas SUS-DF em {ra_label or 'Distrito Federal'}: "
                        f"{nomes_sus}."
                    )
                elif sus_status == "UNAVAILABLE":
                    resumo_sus = (
                        "Cadastro de unidades públicas SUS-DF temporariamente indisponível "
                        "para consulta local."
                    )
                else:
                    resumo_sus = (
                        f"Nenhuma unidade pública SUS-DF encontrada para "
                        f"{ra_label or 'Distrito Federal'}."
                    )
                blocos.append(
                    GuidanceBlockDTO(
                        block_id="BLK-5-TERRITORIAL",
                        block_priority=5,
                        block_type="UNIDADES_TERRITORIAIS",
                        epistemology="CATALOGO_SUS_DF",
                        status=sus_status,
                        canonical_key=str(ra_label or ""),
                        summary=resumo_sus,
                        payload=UnidadesTerritoriaisPayload(
                            ra_consultada=str(ra_label) if ra_label else None,
                            notice=notice_terr if terr_nao_resolvido else None,
                            unidades=unidades_sus,
                        ),
                    )
                )

    return blocos


def montar_blocos_deterministas(
    *,
    card: CitizenGuidanceCard,
    audit_hits: Sequence[RetrievalHitDTO],
    normative_hits: Sequence[RetrievalHitDTO],
    use_item_evidence: bool = False,
    barrier: Any = None,
    merged_items: Sequence[MergedMedicationItem] = (),
    conflict_warnings: Sequence[str] = (),
    disambiguation_candidates: Sequence[str] = (),
    input_conflict: bool = False,
    resolved_ra: str | None = None,
) -> list[GuidanceBlockDTO]:
    """Constrói os até 5 blocos tipados em ordem canônica determinística (1..5)."""
    tem_operacional = barrier is not None and any(
        out.specialist in {"specialist_stock", "specialist_territorial"}
        for out in barrier.ordered_outcomes
    )
    blocos: list[GuidanceBlockDTO] = []

    bloco_1 = _montar_bloco_cobertura(
        card=card,
        audit_hits=audit_hits,
        merged_items=merged_items,
        conflict_warnings=conflict_warnings,
        disambiguation_candidates=disambiguation_candidates,
        input_conflict=input_conflict,
        include_unresolved=tem_operacional,
    )
    if bloco_1 is not None:
        blocos.append(bloco_1)

    bloco_2 = _montar_bloco_normas(
        normative_hits=normative_hits,
        audit_hits=audit_hits,
        use_item_evidence=use_item_evidence,
    )
    if bloco_2 is not None:
        blocos.append(bloco_2)

    blocos.extend(_montar_blocos_operacionais(barrier=barrier, resolved_ra=resolved_ra))
    blocos.sort(key=lambda b: (b.block_priority, b.canonical_key, b.block_id))
    return blocos


def _glossario_siglas_presentes(texto: str) -> str | None:
    usadas: list[str] = []
    for sigla, definicao in GLOSSARIO_SIGLAS_SUS.items():
        if re.search(rf"\b{re.escape(sigla)}\b", texto):
            usadas.append(f"{sigla} ({definicao})")
    if not usadas:
        return None
    return "Siglas usadas: " + "; ".join(usadas) + "."


def _resposta_direta_inicial(blocos: Sequence[GuidanceBlockDTO]) -> str | None:
    if not blocos:
        return None
    for bloco in blocos:
        if isinstance(bloco.payload, CoberturaNormativaPayload) and bloco.payload.input_conflict:
            return (
                "Identificamos divergência entre os dados informados e suspendemos conclusões "
                "específicas de rota e estoque até confirmação na receita."
            )
    for bloco in blocos:
        if isinstance(bloco.payload, CoberturaNormativaPayload):
            if any(i.coverage_status == "AGUARDANDO_CONFIRMACAO" for i in bloco.payload.items):
                return (
                    "Antes de indicar cobertura ou estoque, precisamos confirmar o nome exato "
                    "e a concentração do medicamento na sua receita."
                )
            if any(
                i.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO" for i in bloco.payload.items
            ):
                return (
                    "Localizamos o princípio ativo no catálogo do SUS, mas falta a apresentação "
                    "completa para confirmar rota ou estoque específico."
                )
    for bloco in blocos:
        if isinstance(bloco.payload, EstoqueTemporalPayload):
            if bloco.status == "SKIPPED":
                if (
                    bloco.payload.presentation_confirmation_required
                    or bloco.payload.suspended_by_conflict
                ):
                    continue
                if bloco.payload.notice:
                    return (
                        "Para consultar estoque ou unidades de saúde, precisamos confirmar "
                        "uma única Região Administrativa do Distrito Federal."
                    )
                continue
            if bloco.payload.stock_status == "STOCK_FEED_UNAVAILABLE":
                return (
                    "O painel de estoque temporal está indisponível ou desatualizado (>24h), "
                    "por isso os saldos vencidos foram suprimidos."
                )
            if bloco.payload.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA":
                return (
                    "O retrato parcial de estoque positivo da UBS não lista o item consultado, "
                    "o que não comprova falta na unidade."
                )
            if bloco.payload.stock_status == "POSITIVE_SNAPSHOT_FRESH":
                return "Encontramos registro recente de estoque no painel oficial consultado."
            if bloco.payload.stock_status == "POSITIVE_SNAPSHOT_STALE":
                return (
                    "Encontramos registro histórico de estoque com aviso de defasagem; "
                    "confirme a disponibilidade antes de ir à unidade."
                )
            if bloco.payload.stock_status == "EXPLICIT_ZERO_FRESH":
                return "A fonte oficial registrou indisponibilidade recente para o item consultado."
    for bloco in blocos:
        if isinstance(bloco.payload, RedeCredenciadaPfpbPayload) and bloco.status == "OK":
            return "Localizamos farmácias credenciadas do Farmácia Popular na região consultada."
        if isinstance(bloco.payload, UnidadesTerritoriaisPayload) and bloco.status == "OK":
            return "Localizamos unidades públicas da rede SUS-DF para a região consultada."
    return None


def _coletar_secoes_operacionais(
    *,
    blocos: Sequence[GuidanceBlockDTO],
    has_structured_items: bool,
    requested_intents: Sequence[str] = (),
    abstention_notices: Sequence[str] = (),
) -> list[str]:
    bloco_normas = next((b for b in blocos if b.block_type == "NORMAS_E_DOCUMENTACAO"), None)
    blocos_estoque = [b for b in blocos if b.block_type == "ESTOQUE_TEMPORAL"]
    blocos_rede = [
        b for b in blocos if b.block_type in {"REDE_CREDENCIADA_PFPB", "UNIDADES_TERRITORIAIS"}
    ]
    bloco_cobertura = next((b for b in blocos if b.block_type == "COBERTURA_NORMATIVA"), None)

    dcbs_vtm_no_estoque: set[str] = {
        normalizar_texto_pt(b.payload.canonical_item)
        for b in blocos_estoque
        if isinstance(b.payload, EstoqueTemporalPayload)
        and b.payload.presentation_confirmation_required
        and b.payload.canonical_item
    }

    secoes_operacionais: list[str] = []
    if bloco_cobertura is not None and isinstance(
        bloco_cobertura.payload, CoberturaNormativaPayload
    ):
        cov = bloco_cobertura.payload
        if cov.conflict_warnings:
            secoes_operacionais.append("Atenção — divergência detectada nos dados informados:")
            secoes_operacionais.extend(f"- {aviso}" for aviso in cov.conflict_warnings)

        disamb_all: list[str] = []
        unresolved_all: list[str] = []
        vtm_only_items: list[CoberturaItemDTO] = []
        vtm_visivel = (
            has_structured_items
            or bloco_normas is None
            or "COBERTURA_E_ROTA" in requested_intents
            or cov.input_conflict
        )
        for item in cov.items:
            if item.coverage_status == "AGUARDANDO_CONFIRMACAO" and item.disambiguation_candidates:
                disamb_all.extend(item.disambiguation_candidates)
            elif (
                item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
                and item.resolution_status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
                and normalizar_texto_pt(item.canonical_item) not in dcbs_vtm_no_estoque
                and vtm_visivel
            ):
                vtm_only_items.append(item)
            elif item.resolution_status == "NAO_RESOLVIDO" and item.presentation is None:
                unresolved_all.append(item.canonical_item)

        if disamb_all:
            opcoes = ", ".join(dict.fromkeys(disamb_all[:6]))
            secoes_operacionais.append(
                "Confirmação necessária antes de indicar cobertura ou estoque (possível semelhança "
                f"entre nomes de medicamentos): você quis dizer {opcoes}? Confirme o nome exato e "
                "a concentração na receita."
            )

        if unresolved_all:
            nomes_nr = ", ".join(dict.fromkeys(unresolved_all[:5]))
            secoes_operacionais.append(
                f"Não foi possível identificar com segurança no catálogo oficial do SUS: "
                f"{nomes_nr}. Por isso não é possível confirmar cobertura nem consultar estoque "
                "específico; verifique a grafia exata e a concentração na receita."
            )

        for vtm in vtm_only_items:
            aprs = ", ".join(vtm.standardized_presentations[:5])
            secoes_operacionais.append(
                f"Princípio ativo identificado ({vtm.canonical_item}), mas sem apresentação "
                "completa confirmada. Apresentações padronizadas no catálogo: "
                f"{aprs}. Informe a concentração e forma farmacêutica da receita para confirmar "
                "a cobertura e a rota específica."
            )

    for b_est in blocos_estoque:
        if b_est.summary and b_est.summary not in secoes_operacionais:
            secoes_operacionais.append(b_est.summary)

    for b_rede in blocos_rede:
        if b_rede.status in {"OK", "UNAVAILABLE"} or (
            isinstance(b_rede.payload, (RedeCredenciadaPfpbPayload, UnidadesTerritoriaisPayload))
            and b_rede.payload.notice
        ):
            if b_rede.summary and b_rede.summary not in secoes_operacionais:
                secoes_operacionais.append(b_rede.summary)

    for notice in abstention_notices:
        if notice and notice not in secoes_operacionais:
            secoes_operacionais.append(notice)

    return secoes_operacionais


def renderizar_secoes_operacionais_dos_blocos(
    *,
    blocos: Sequence[GuidanceBlockDTO],
    has_structured_items: bool,
    requested_intents: Sequence[str] = (),
    abstention_notices: Sequence[str] = (),
) -> str | None:
    """Retorna apenas o bloco operacional/conflito/OWA determinístico (sem repetir normas)."""
    secoes = _coletar_secoes_operacionais(
        blocos=blocos,
        has_structured_items=has_structured_items,
        requested_intents=requested_intents,
        abstention_notices=abstention_notices,
    )
    return "\n".join(secoes) if secoes else None


def renderizar_resposta_cidada_dos_blocos(
    *,
    blocos: Sequence[GuidanceBlockDTO],
    has_question: bool,
    has_structured_items: bool,
    requested_intents: Sequence[str] = (),
    abstention_notices: Sequence[str] = (),
    no_evidence_text: str = (
        "Não localizamos evidência suficiente para responder à dúvida. "
        "Confirme com a UBS de referência."
    ),
    incluir_glossario: bool = True,
) -> str | None:
    """Renderiza `resposta_adicional` em linguagem cidadã limpa a partir dos blocos validados."""
    bloco_normas = next((b for b in blocos if b.block_type == "NORMAS_E_DOCUMENTACAO"), None)
    secoes_operacionais = _coletar_secoes_operacionais(
        blocos=blocos,
        has_structured_items=has_structured_items,
        requested_intents=requested_intents,
        abstention_notices=abstention_notices,
    )

    bloco_normas_texto: str | None = None
    if bloco_normas is not None and isinstance(bloco_normas.payload, NormasDocumentacaoPayload):
        cabecalho = (
            "Evidências documentais dos itens consultados:"
            if bloco_normas.summary.startswith("Evidências documentais")
            else "Trechos normativos recuperados para consulta:"
        )
        bloco_normas_texto = cabecalho + "\n" + "\n".join(bloco_normas.payload.regras_resumidas)

    if not secoes_operacionais and bloco_normas_texto is None:
        return no_evidence_text if has_question else None

    partes: list[str] = []
    if secoes_operacionais:
        direta = _resposta_direta_inicial(blocos)
        if direta and direta not in secoes_operacionais:
            partes.append(direta)
    if bloco_normas_texto:
        partes.append(bloco_normas_texto)
    if secoes_operacionais:
        partes.append("\n".join(secoes_operacionais))

    texto_final = "\n\n".join(partes)
    if incluir_glossario and secoes_operacionais:
        glossario = _glossario_siglas_presentes(texto_final)
        if glossario:
            texto_final = f"{texto_final}\n\n{glossario}"
    return texto_final


def renderizar_saida_qllm_validada(
    payload: StructuredSynthesisPayload,
    *,
    blocos: Sequence[GuidanceBlockDTO],
    abstention_notices: Sequence[str] = (),
    incluir_glossario: bool = True,
) -> str:
    """Converte um `StructuredSynthesisPayload` aprovado em texto cidadão objetivo."""
    abertura = _resposta_direta_inicial(blocos) or "Confira a orientação para a sua consulta."
    linhas_claims = "\n".join(f"- {claim.statement.strip()}" for claim in payload.claims)
    texto = f"{abertura}\n\n{linhas_claims}"
    avisos_blocos = [
        b.payload.notice.strip()
        for b in blocos
        if isinstance(
            b.payload,
            (EstoqueTemporalPayload, RedeCredenciadaPfpbPayload, UnidadesTerritoriaisPayload),
        )
        and b.payload.notice
        and b.payload.notice.strip()
    ]
    avisos_extras = [
        notice.strip()
        for notice in dict.fromkeys([*avisos_blocos, *abstention_notices])
        if notice and notice.strip() and notice.strip() not in texto
    ]
    if avisos_extras:
        texto = f"{texto}\n\n" + "\n".join(avisos_extras)
    if incluir_glossario:
        siglas = [
            f"{sigla} ({GLOSSARIO_SIGLAS_SUS[sigla]})"
            for sigla in payload.glossary_terms
            if sigla in GLOSSARIO_SIGLAS_SUS
        ]
        if not siglas:
            gloss = _glossario_siglas_presentes(texto)
            if gloss:
                texto = f"{texto}\n\n{gloss}"
        else:
            texto = f"{texto}\n\nSiglas usadas: {'; '.join(siglas)}."
    return texto


_QLLM_CAMPOS_CATALOGO: frozenset[str] = frozenset(
    {
        "block_id",
        "block_type",
        "epistemology",
        "status",
        "chunk_id",
        "chunk_ids",
        "source_ids",
        "cnes",
        "establishment_id",
        "name",
        "address",
        "phone",
        "cep",
        "google_maps_url",
        "unidade",
        "ra",
        "ra_canonica",
        "ra_consultada",
        "panel_updated_at_utc",
        "item_updated_at_utc",
        "source_declared_updated_at",
        "valid_from",
        "valid_to",
        "recorded_at",
        "superseded_by",
        "stock_status",
        "route",
        "resolution_status",
        "coverage_status",
    }
)


def _coletar_textos_catalogo_blocos(blocos: Sequence[GuidanceBlockDTO]) -> tuple[str, ...]:
    valores: set[str] = set()
    for bloco in blocos:
        pl = bloco.payload
        if isinstance(pl, UnidadesTerritoriaisPayload):
            for u in pl.unidades:
                valores.update(v for v in (u.name, u.address) if v)
        elif isinstance(pl, RedeCredenciadaPfpbPayload):
            for est in pl.estabelecimentos:
                valores.update(v for v in (est.name, est.address) if v)
        elif isinstance(pl, EstoqueTemporalPayload):
            for u_est in pl.unidades_com_registro:
                if u_est.unidade:
                    valores.add(u_est.unidade)
    return tuple(sorted(valores, key=len, reverse=True))


def _sanitizar_valor_qllm(valor: Any, *, textos_catalogo: Sequence[str] = ()) -> Any:
    """Desidentifica strings livres preservando nomes/endereços públicos verificados do catálogo."""
    from app.guardrails.pii import PIIMasker

    masker = PIIMasker()

    def _mascarar_preservando_catalogo(texto: str) -> str:
        protegido = texto
        marcadores: list[tuple[str, str]] = []
        for idx, val in enumerate(textos_catalogo):
            if val in protegido:
                token = f"__CATPUB_{idx}__"
                protegido = protegido.replace(val, token)
                marcadores.append((token, val))
        sanitizado = masker.mascarar(protegido).texto_sanitizado
        for token, val in marcadores:
            sanitizado = sanitizado.replace(token, val)
        return sanitizado

    def _limpar(obj: Any, chave: str | None = None) -> Any:
        if isinstance(obj, dict):
            return {k: _limpar(v, k) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_limpar(v, chave) for v in obj]
        if isinstance(obj, str) and chave not in _QLLM_CAMPOS_CATALOGO:
            return _mascarar_preservando_catalogo(obj)
        return obj

    return _limpar(valor)


_BLOCOS_COM_ITEM = frozenset({"COBERTURA_NORMATIVA", "ESTOQUE_TEMPORAL"})
_CAMPOS_PFPB_FORA_DA_QLLM = ("latitude", "longitude", "google_maps_url")


def _sem_ids_de_fonte(valor: Any) -> Any:
    if isinstance(valor, dict):
        return {k: _sem_ids_de_fonte(v) for k, v in valor.items() if k != "source_ids"}
    if isinstance(valor, list):
        return [_sem_ids_de_fonte(v) for v in valor]
    return valor


def _projetar_bloco_para_qllm(bloco: GuidanceBlockDTO) -> dict[str, Any]:
    """O que a Q-LLM vê de um bloco: só o que ela pode citar ou afirmar.

    - `source_ids` (código interno da fonte do catálogo, ex.: "F04") não é trecho citável;
      exposto, o modelo o punha em `cited_chunk_ids` e o Estágio 4 rejeitava a resposta.
    - Fora de cobertura/estoque o `canonical_key` não é remédio (chunk_ids ou RA); exposto,
      o modelo o copiava para `canonical_item` (ITEM_FORA_DO_CONJUNTO).
    Os blocos completos seguem intactos para o validador e o compositor.
    """
    projecao: dict[str, Any] = _sem_ids_de_fonte(bloco.model_dump(mode="json"))
    # canonical_key só identifica remédio em cobertura e estoque. Nos demais blocos ele guarda
    # chunk_ids (normas) ou o nome da RA (territoriais/PFPB) e o modelo o copiava para
    # canonical_item (ex.: "Gama"), derrubando a síntese no Estágio 4.
    if bloco.block_type not in _BLOCOS_COM_ITEM:
        projecao["canonical_key"] = None
    # Coordenadas e link do mapa servem ao card e à API, não ao texto: a Q-LLM não os cita e
    # cada farmácia somaria dezenas de tokens ao prompt (limite por minuto do Groq).
    if isinstance(bloco.payload, RedeCredenciadaPfpbPayload):
        for est in projecao.get("payload", {}).get("estabelecimentos", []):
            for campo in _CAMPOS_PFPB_FORA_DA_QLLM:
                est.pop(campo, None)
    return projecao


def serializar_blocos_para_qllm(
    *,
    blocos: Sequence[GuidanceBlockDTO],
    input_conflict: bool,
    resolved_ra: str | None,
) -> str:
    """Projeção JSON estritamente escopada e desidentificada dos blocos para a Q-LLM (zero PHI)."""
    textos_catalogo = _coletar_textos_catalogo_blocos(blocos)
    estrutura = _sanitizar_valor_qllm(
        {
            "input_conflict": input_conflict,
            "resolved_ra": resolved_ra,
            "blocos": [_projetar_bloco_para_qllm(b) for b in blocos],
        },
        textos_catalogo=textos_catalogo,
    )
    return (
        "Sintetize em JSON estrito (`StructuredSynthesisPayload`) apenas os fatos dos blocos:\n"
        + json.dumps(estrutura, ensure_ascii=False, separators=(",", ":"))
    )


__all__ = [
    "GLOSSARIO_SIGLAS_SUS",
    "montar_blocos_deterministas",
    "renderizar_resposta_cidada_dos_blocos",
    "renderizar_saida_qllm_validada",
    "renderizar_secoes_operacionais_dos_blocos",
    "serializar_blocos_para_qllm",
]
