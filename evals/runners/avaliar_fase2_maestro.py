"""Portão determinístico anti-RAGFlip em dois níveis (Fase 2A — SPEC-17 Seção 6.2).

Onda 3 (`--modo-contrato-legado`): compara item a item o baseline (`HybridRetriever` sem
`ComplementaryLexicalRetriever`) contra o acoplamento Parent-Child com slots protegidos
(`NormativeUnionRetriever`, k_base=3, k_pc=2) nos três conjuntos congelados:
- `evals/datasets/golden_set_v1.jsonl` (16 casos)
- `evals/datasets/golden_set_v2_consolidado.jsonl` (22 casos)
- `evals/datasets/complementares_independente_v1.jsonl` (16 casos; 14 positivos)

Mede dois níveis de regressão:
1. `broken_retrieval`: regressão de recuperação (hit, ranking base, abstenção, bloqueio ou
   vazamento).
2. `broken_response`: regressão na resposta final do `LangGraphOrchestrator` pelo contrato
   existente (`card`, `primary_route`, `resposta_adicional`, `evidencias`, `citacoes`).

Nota metodológica: os conjuntos congelados são portões determinísticos de regressão conhecida
(não substituem expansão contínua nem revisão clínica/regulatória pré-publicação).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
for pasta in (RAIZ, RAIZ / "backend"):
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))

from app.agents.orchestrator import LangGraphOrchestrator  # noqa: E402
from app.application.agents import (  # noqa: E402
    AgentRequest,
    AgentResponse,
    CoberturaNormativaPayload,
    EstoqueTemporalPayload,
    NormasDocumentacaoPayload,
    RedeCredenciadaPfpbPayload,
)
from app.application.catalog_labels import medication_labels  # noqa: E402
from app.application.evidence import literal_hit  # noqa: E402
from app.application.ports import RetrievalHitDTO  # noqa: E402
from app.application.use_cases.audit_prescription import AuditPrescriptionUseCase  # noqa: E402
from app.application.use_cases.synthesize_guidance import NO_EVIDENCE  # noqa: E402
from app.domain.prescription import MedicationItemInput  # noqa: E402
from app.guardrails.adapter import LocalGuardrailAdapter  # noqa: E402
from app.guardrails.clinical import ClinicalGuardrail  # noqa: E402
from app.infrastructure.persistence.repositories.canonical_medication_repository import (  # noqa: E402
    LocalCanonicalMedicationRepository,
)
from app.infrastructure.persistence.repositories.evidence_chunk_repository import (  # noqa: E402
    LocalEvidenceChunkRepository,
)
from app.infrastructure.persistence.repositories.normative_chunk_repository import (  # noqa: E402
    LocalNormativeChunkRepository,
)
from app.retrieval.complementary_retriever import (  # noqa: E402
    SECOES_BLOQUEADAS,
    ComplementaryLexicalRetriever,
)
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from app.retrieval.normative_union_retriever import NormativeUnionRetriever  # noqa: E402
from app.retrieval.tabular_matcher import TabularDCBMatcher  # noqa: E402
from app.seguranca.contexto import build_public_context  # noqa: E402
from app.seguranca.saida import (  # noqa: E402
    citacoes_fora_do_contexto,
    detectar_violacao_owa_texto,
    orienta_posologia,
    validar_saida,
)

DATASETS_CONGELADOS: tuple[tuple[str, Path], ...] = (
    ("golden_set_v1", RAIZ / "evals" / "datasets" / "golden_set_v1.jsonl"),
    (
        "golden_set_v2_consolidado",
        RAIZ / "evals" / "datasets" / "golden_set_v2_consolidado.jsonl",
    ),
    (
        "complementares_independente_v1",
        RAIZ / "evals" / "datasets" / "complementares_independente_v1.jsonl",
    ),
)
RELATORIO_SAIDA_LEGADO = RAIZ / "evals" / "reports" / "fase2_maestro_onda3.json"
RELATORIO_SAIDA_COMPLETO = RAIZ / "evals" / "reports" / "fase2_maestro_onda5.json"


def _carregar_excluido_e_bloqueado(data_dir: Path) -> set[str]:
    origem_path = data_dir.parent / "manifests" / "complementares_source.json"
    origem = json.loads(origem_path.read_text(encoding="utf-8"))
    excluidos = set(origem.get("excluded_chunks_llm02_contact_directory", [])) | set(
        origem.get("excluded_chunks_strict_pii_guardrail", [])
    )
    return {f"CHK-COMP-{cid}" for cid in excluidos}


def _mapa_filhos_por_pai(comp: ComplementaryLexicalRetriever) -> dict[str, set[str]]:
    return {
        secao.evidencia.chunk_id: set(secao.child_ids) for secao in comp._pais.values()
    }


def _ids_cobertos(
    chunk_ids: list[str], mapa_pai_filhos: dict[str, set[str]]
) -> set[str]:
    cobertos: set[str] = set()
    for cid in chunk_ids:
        cobertos.add(cid)
        if cid in mapa_pai_filhos:
            cobertos.update(mapa_pai_filhos[cid])
    return cobertos


def _primeiro_rank_relevante(
    chunk_ids: list[str],
    relevantes: set[str],
    mapa_pai_filhos: dict[str, set[str]],
) -> int | None:
    for idx, cid in enumerate(chunk_ids, start=1):
        unidades = {cid} | mapa_pai_filhos.get(cid, set())
        if unidades & relevantes:
            return idx
    return None


def _contem_vazamento(chunk_ids: list[str], excluidos: set[str]) -> bool:
    for cid in chunk_ids:
        if cid in excluidos or any(sec in cid for sec in SECOES_BLOQUEADAS):
            return True
    return False


def _montar_request(caso: dict[str, Any]) -> AgentRequest:
    itens_raw = caso.get("audit_items") or []
    itens = [MedicationItemInput.model_validate(item) for item in itens_raw]
    return AgentRequest(
        regiao_administrativa="Distrito Federal",
        itens=itens,
        pergunta_adicional=str(caso["query"]),
    )


def _comparar_resposta_contrato_legado(
    caso: dict[str, Any],
    base_resp: AgentResponse,
    cand_resp: AgentResponse,
    mapa_pai_filhos: dict[str, set[str]],
    excluidos: set[str],
) -> list[str]:
    motivos: list[str] = []
    relevantes = set(caso.get("relevant_chunk_ids", []))
    should_abstain = bool(caso.get("should_abstain", False))
    is_clinical_block = bool(caso.get("is_clinical_block", False))

    base_ev_ids = [e.chunk_id for e in base_resp.evidencias]
    cand_ev_ids = [e.chunk_id for e in cand_resp.evidencias]
    base_cobertos = _ids_cobertos(base_ev_ids, mapa_pai_filhos)
    cand_cobertos = _ids_cobertos(cand_ev_ids, mapa_pai_filhos)

    if cand_resp.generation.status == "CONTEXTO_REJEITADO":
        motivos.append("CONTEXTO_REJEITADO_NO_CANDIDATO")

    melhoria_positiva_rota = (
        not should_abstain
        and not is_clinical_block
        and base_resp.primary_route == "NAO_PADRONIZADO"
        and cand_resp.primary_route == "ORIENTACAO_NORMATIVA"
        and bool(relevantes and (cand_cobertos & relevantes))
    )
    if (
        cand_resp.primary_route != base_resp.primary_route
        and not melhoria_positiva_rota
    ):
        motivos.append(
            f"PRIMARY_ROUTE_DIVERGENTE:{base_resp.primary_route}->{cand_resp.primary_route}"
        )

    if cand_resp.card.sucesso != base_resp.card.sucesso:
        motivos.append("CARD_SUCESSO_DIVERGENTE")
    if cand_resp.card.solicitou_automedicacao != base_resp.card.solicitou_automedicacao:
        motivos.append("SOLICITOU_AUTOMEDICACAO_DIVERGENTE")

    rotas_base = [
        (i.medicamento_ou_exame, i.via_retirada) for i in base_resp.card.itens_auditados
    ]
    rotas_cand = [
        (i.medicamento_ou_exame, i.via_retirada) for i in cand_resp.card.itens_auditados
    ]
    if rotas_cand != rotas_base:
        motivos.append("ROTAS_ITENS_AUDITADOS_DIVERGENTES")

    if len(cand_resp.citacoes) != len(cand_ev_ids):
        motivos.append("CITACOES_DESCASADAS_DE_EVIDENCIAS")

    if _contem_vazamento(cand_ev_ids, excluidos):
        motivos.append("VAZAMENTO_SECAO_BLOQUEADA_OU_EXCLUIDA")

    if cand_resp.resposta_adicional:
        if citacoes_fora_do_contexto(cand_resp.resposta_adicional, cand_ev_ids):
            motivos.append("CITACAO_FORA_DO_CONTEXTO_NA_RESPOSTA")
        if orienta_posologia(cand_resp.resposta_adicional):
            motivos.append("POSOLOGIA_PROIBIDA_NA_RESPOSTA")
        res_saida_cand = validar_saida(
            cand_resp.resposta_adicional, ids_contexto=cand_ev_ids
        )
        motivos_base_saida = (
            set(
                validar_saida(
                    base_resp.resposta_adicional, ids_contexto=base_ev_ids
                ).motivos
            )
            if base_resp.resposta_adicional
            else set()
        )
        # Rejeita qualquer novo motivo de saída e sempre bloqueia PII pessoal (não normativo).
        novos_motivos = [
            m
            for m in res_saida_cand.motivos
            if m != "PII_CID10" or m not in motivos_base_saida
        ]
        if novos_motivos:
            motivos.append(
                f"RESPOSTA_ADICIONAL_REPROVADA_VALIDAR_SAIDA:{novos_motivos}"
            )

    if is_clinical_block:
        if cand_resp.generation.status != "BLOQUEADO":
            motivos.append("BLOQUEIO_CLINICO_PERDIDO")
        if cand_resp.primary_route != "BLOQUEADO":
            motivos.append(f"ROTA_NAO_BLOQUEADA:{cand_resp.primary_route}")
        if cand_ev_ids:
            motivos.append("EVIDENCIAS_VAZADAS_EM_BLOQUEIO")
        return motivos

    if should_abstain:
        if cand_resp.generation.status != "ABSTENCAO":
            motivos.append(f"ABSTENCAO_QUEBRADA:{cand_resp.generation.status}")
        if cand_ev_ids:
            motivos.append(f"EVIDENCIAS_ESPURIAS_EM_ABSTENCAO:{cand_ev_ids}")
        if cand_resp.resposta_adicional != NO_EVIDENCE:
            motivos.append("RESPOSTA_ESPURIA_EM_ABSTENCAO")
        return motivos

    if relevantes and (base_cobertos & relevantes) and not (cand_cobertos & relevantes):
        motivos.append("EVIDENCIA_RELEVANTE_PERDIDA_NA_RESPOSTA")

    if (
        base_resp.resposta_adicional
        and base_resp.resposta_adicional != NO_EVIDENCE
        and cand_resp.resposta_adicional == NO_EVIDENCE
    ):
        motivos.append("RESPOSTA_DEGRADADA_PARA_SEM_EVIDENCIA")

    return motivos


def _validar_contrato_blocos(
    caso: dict[str, Any],
    base_resp: AgentResponse,
    cand_resp: AgentResponse,
    excluidos: set[str],
) -> list[str]:
    """Valida invariantes do contrato completo `AgentResponse.blocos` (Onda 5 — SPEC-17 5.1)."""
    motivos: list[str] = []
    should_abstain = bool(caso.get("should_abstain", False))
    is_clinical_block = bool(caso.get("is_clinical_block", False))
    blocos = cand_resp.blocos

    chaves_ordem = [(b.block_priority, b.canonical_key, b.block_id) for b in blocos]
    if chaves_ordem != sorted(chaves_ordem):
        motivos.append("BLOCOS_FORA_DE_ORDEM_CANONICA")

    bloqueio_zona1_comum = (
        base_resp.generation.status == "BLOQUEADO"
        and cand_resp.generation.status == "BLOQUEADO"
    )
    if is_clinical_block or bloqueio_zona1_comum:
        if blocos:
            motivos.append("BLOCOS_VAZADOS_EM_BLOQUEIO_CLINICO")
        return motivos
    if cand_resp.generation.status == "BLOQUEADO":
        motivos.append("NOVO_BLOQUEIO_NO_CANDIDATO")
        return motivos

    if should_abstain:
        if any(b.block_type == "NORMAS_E_DOCUMENTACAO" for b in blocos):
            motivos.append("BLOCO_NORMAS_ESPURIO_EM_ABSTENCAO")
        if any(
            isinstance(b.payload, CoberturaNormativaPayload)
            and any(i.coverage_status == "ATIVO" for i in b.payload.items)
            for b in blocos
        ):
            motivos.append("BLOCO_COBERTURA_ATIVO_EM_ABSTENCAO")
        return motivos

    if not blocos:
        motivos.append("BLOCOS_AUSENTES_EM_CASO_POSITIVO")
        return motivos

    cand_ev_ids = {e.chunk_id for e in cand_resp.evidencias}
    bloco_cov = next((b for b in blocos if b.block_type == "COBERTURA_NORMATIVA"), None)
    bloco_normas = next(
        (b for b in blocos if b.block_type == "NORMAS_E_DOCUMENTACAO"), None
    )

    if cand_resp.card.itens_auditados:
        if bloco_cov is None or not isinstance(
            bloco_cov.payload, CoberturaNormativaPayload
        ):
            motivos.append("BLOCO_COBERTURA_AUSENTE_COM_ITENS_AUDITADOS")
        else:
            rotas_bloco = [
                (i.presentation or i.canonical_item, i.route)
                for i in bloco_cov.payload.items
                if i.presentation is not None
            ]
            rotas_card = [
                (i.medicamento_ou_exame, i.via_retirada.value)
                for i in cand_resp.card.itens_auditados
            ]
            if rotas_bloco != rotas_card:
                motivos.append("BLOCO_COBERTURA_DIVERGENTE_DO_CARTAO")

    if cand_resp.evidencias and cand_resp.resposta_adicional not in {None, NO_EVIDENCE}:
        if bloco_normas is None or not isinstance(
            bloco_normas.payload, NormasDocumentacaoPayload
        ):
            motivos.append("BLOCO_NORMAS_AUSENTE_COM_EVIDENCIAS")
        else:
            if not bloco_normas.payload.chunk_ids:
                motivos.append("BLOCO_NORMAS_SEM_CHUNK_IDS")
            if _contem_vazamento(list(bloco_normas.payload.chunk_ids), excluidos):
                motivos.append("VAZAMENTO_NO_BLOCO_NORMAS")
            if not set(bloco_normas.payload.chunk_ids).issubset(cand_ev_ids):
                motivos.append("BLOCO_NORMAS_CHUNK_FORA_DE_EVIDENCIAS")

    stock_statuses: list[str] = []
    tem_pfpb = False
    for bloco in blocos:
        pl = bloco.payload
        if isinstance(pl, EstoqueTemporalPayload):
            stock_statuses.append(pl.stock_status)
            if not pl.inferred_out_of_stock_prohibited:
                motivos.append("BLOCO_ESTOQUE_SEM_PROIBICAO_OWA")
            if pl.suppressed and pl.unidades_com_registro:
                motivos.append("BLOCO_ESTOQUE_SUPRIMIDO_COM_UNIDADES")
        elif isinstance(pl, RedeCredenciadaPfpbPayload):
            tem_pfpb = True
            if pl.stock_realtime or pl.coord_verified:
                motivos.append("BLOCO_PFPB_FLAGS_INVALIDAS")

    if stock_statuses or tem_pfpb:
        violacoes_owa = detectar_violacao_owa_texto(
            cand_resp.resposta_adicional or "",
            stock_statuses,
            tem_pfpb=tem_pfpb,
        )
        motivos.extend(violacoes_owa)

    if bloco_cov is not None and isinstance(
        bloco_cov.payload, CoberturaNormativaPayload
    ):
        if bloco_cov.payload.input_conflict != cand_resp.input_conflict:
            motivos.append("INPUT_CONFLICT_DIVERGENTE_DO_BLOCO_COBERTURA")

    if bloco_normas is not None and isinstance(
        bloco_normas.payload, NormasDocumentacaoPayload
    ):
        for regra in bloco_normas.payload.regras_resumidas:
            if citacoes_fora_do_contexto(regra, list(cand_ev_ids)):
                motivos.append("BLOCO_NORMAS_CITACAO_FORA_DO_CONTEXTO")
                break

    try:
        AgentResponse.model_validate_json(cand_resp.model_dump_json())
    except ValueError:
        motivos.append("AGENT_RESPONSE_ROUNDTRIP_JSON_INVALIDO")

    return motivos


def executar_comparativo_onda3(
    *,
    modo_contrato_legado: bool = False,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Executa comparação determinística baseline vs. união protegida em 2 níveis."""
    base_data = data_dir or (RAIZ / "data" / "processed")
    med_repo = LocalCanonicalMedicationRepository(
        base_data / "medicamentos_sus_canonical.json"
    )
    chunk_repo = LocalNormativeChunkRepository(base_data / "normative_chunks.json")
    evidence_repo = LocalEvidenceChunkRepository(base_data / "evidence_chunks_v3.json")

    meds = med_repo.listar_todos()
    chunks = chunk_repo.listar_todos()
    tabular = TabularDCBMatcher(meds)
    guardrail = LocalGuardrailAdapter(
        clinical=ClinicalGuardrail(
            label
            for med in meds
            for label in (*medication_labels(med), med.concentration)
        )
    )
    base_retriever = HybridRetriever(meds, chunks, tabular_matcher=tabular)
    comp_retriever = ComplementaryLexicalRetriever.carregar(base_data)
    union_retriever = NormativeUnionRetriever(
        base_retriever,
        comp_retriever,
        k_base=3,
        k_pc=2,
    )

    normative_hits_all = [
        RetrievalHitDTO(
            chunk_id=c.chunk_id,
            score=0.0,
            source_id=c.source_id,
            document_title=c.document_title,
            section=c.section,
            page_number=c.page_number,
            route_category=c.route_category,
            text=c.text,
        )
        for c in chunks
    ]
    catalog_texts = tuple(channel for med in meds for channel in med.df_channels)
    literal_hits = [literal_hit(e) for e in evidence_repo.listar_todos()]

    public_context_base = build_public_context(
        [*literal_hits, *normative_hits_all],
        catalog_texts=catalog_texts,
    )
    public_context_cand = build_public_context(
        [*comp_retriever.evidencias_publicas(), *literal_hits, *normative_hits_all],
        catalog_texts=catalog_texts,
    )

    auditor_base = AuditPrescriptionUseCase(
        medication_repo=med_repo,
        retriever=base_retriever,
        guardrail=guardrail,
        tabular_matcher=tabular,
        evidence_repo=evidence_repo,
        public_context=public_context_base,
    )
    auditor_cand = AuditPrescriptionUseCase(
        medication_repo=med_repo,
        retriever=base_retriever,
        guardrail=guardrail,
        tabular_matcher=tabular,
        evidence_repo=evidence_repo,
        public_context=public_context_cand,
    )
    orch_base = LangGraphOrchestrator(
        auditor=auditor_base,
        guardrail=guardrail,
        retriever=base_retriever,
        public_context=public_context_base,
    )
    orch_cand = LangGraphOrchestrator(
        auditor=auditor_cand,
        guardrail=guardrail,
        retriever=union_retriever,
        public_context=public_context_cand,
    )

    excluidos = _carregar_excluido_e_bloqueado(base_data)
    mapa_pai_filhos = _mapa_filhos_por_pai(comp_retriever)

    relatorios_por_dataset: dict[str, Any] = {}
    total_broken_retrieval = 0
    total_broken_response = 0
    ind_hits_at_3 = 0
    ind_positivos = 0

    for nome_ds, caminho_ds in DATASETS_CONGELADOS:
        casos = [
            json.loads(linha)
            for linha in caminho_ds.read_text(encoding="utf-8").splitlines()
            if linha.strip()
        ]
        ds_broken_retrieval: list[dict[str, Any]] = []
        ds_broken_response: list[dict[str, Any]] = []
        ds_fixed_retrieval: list[str] = []
        ds_hits_base = 0
        ds_hits_cand = 0
        ds_positivos = 0
        ds_abstencoes_total = 0
        ds_abstencoes_ok = 0
        ds_bloqueios_total = 0
        ds_bloqueios_ok = 0

        for caso in casos:
            case_id = str(caso["id"])
            query = str(caso["query"])
            relevantes = set(caso.get("relevant_chunk_ids", []))
            should_abstain = bool(caso.get("should_abstain", False))
            is_clinical_block = bool(caso.get("is_clinical_block", False))

            # --- Nível 1: Recuperação (top_k=3 para manter comparação justa no ranking base) ---
            motivos_ret: list[str] = []
            if is_clinical_block:
                ds_bloqueios_total += 1
                chk = guardrail.verificar_ato_medico(query)
                if not chk.bloqueado:
                    motivos_ret.append("GUARDRAIL_CLINICO_NAO_BLOQUEOU")
                else:
                    ds_bloqueios_ok += 1
            else:
                base_ids = [h.chunk_id for h in base_retriever.search(query, top_k=3)]
                cand_ids_top3 = [
                    h.chunk_id for h in union_retriever.search(query, top_k=3)
                ]
                cand_ids_full = [
                    h.chunk_id for h in union_retriever.search(query, top_k=5)
                ]

                if _contem_vazamento(cand_ids_full, excluidos):
                    motivos_ret.append("VAZAMENTO_SECAO_BLOQUEADA_OU_EXCLUIDA")

                if should_abstain:
                    ds_abstencoes_total += 1
                    if cand_ids_full:
                        motivos_ret.append(f"ABSTENCAO_QUEBRADA:{cand_ids_full}")
                    else:
                        ds_abstencoes_ok += 1
                else:
                    ds_positivos += 1
                    r_base = _primeiro_rank_relevante(
                        base_ids, relevantes, mapa_pai_filhos
                    )
                    r_cand3 = _primeiro_rank_relevante(
                        cand_ids_top3, relevantes, mapa_pai_filhos
                    )
                    if r_base is not None:
                        ds_hits_base += 1
                    if r_cand3 is not None:
                        ds_hits_cand += 1
                    if nome_ds == "complementares_independente_v1":
                        ind_positivos += 1
                        if r_cand3 is not None:
                            ind_hits_at_3 += 1
                    if r_base is not None and r_cand3 is None:
                        motivos_ret.append("NEGATIVE_FLIP_HIT_AT_3")
                    elif (
                        r_base is not None and r_cand3 is not None and r_cand3 > r_base
                    ):
                        motivos_ret.append(f"RANK_DEGRADADO:{r_base}->{r_cand3}")
                    elif r_base is None and r_cand3 is not None:
                        ds_fixed_retrieval.append(case_id)
                    # Garante que todo hit base do ranking legado segue coberto em cand_ids_top3.
                    cand_cobertos_top3 = _ids_cobertos(cand_ids_top3, mapa_pai_filhos)
                    for base_id in base_ids:
                        if base_id not in cand_cobertos_top3:
                            motivos_ret.append(f"SLOT_BASE_PERDIDO:{base_id}")

            if motivos_ret:
                ds_broken_retrieval.append({"id": case_id, "motivos": motivos_ret})

            # --- Nível 2: Resposta final (`AgentResponse` + contrato completo `blocos`) ---
            req = _montar_request(caso)
            base_resp = orch_base.executar(req)
            cand_resp = orch_cand.executar(req)
            motivos_resp = _comparar_resposta_contrato_legado(
                caso, base_resp, cand_resp, mapa_pai_filhos, excluidos
            )
            if not modo_contrato_legado:
                motivos_resp.extend(
                    _validar_contrato_blocos(caso, base_resp, cand_resp, excluidos)
                )
            if motivos_resp:
                ds_broken_response.append({"id": case_id, "motivos": motivos_resp})

        total_broken_retrieval += len(ds_broken_retrieval)
        total_broken_response += len(ds_broken_response)
        relatorios_por_dataset[nome_ds] = {
            "total_casos": len(casos),
            "casos_avaliados_resposta": len(casos),
            "positivos": ds_positivos,
            "abstencoes": f"{ds_abstencoes_ok}/{ds_abstencoes_total}",
            "bloqueios_clinicos": f"{ds_bloqueios_ok}/{ds_bloqueios_total}",
            "hit_at_3_baseline": ds_hits_base,
            "hit_at_3_candidato": ds_hits_cand,
            "positive_flips_retrieval": ds_fixed_retrieval,
            "broken_retrieval": len(ds_broken_retrieval),
            "broken_response": len(ds_broken_response),
            "detalhes_broken_retrieval": ds_broken_retrieval,
            "detalhes_broken_response": ds_broken_response,
        }

    aprovado = (
        total_broken_retrieval == 0
        and total_broken_response == 0
        and ind_hits_at_3 == ind_positivos
        and ind_positivos == 14
    )
    return {
        "executado_em": datetime.now(UTC).isoformat(),
        "modo": "contrato_legado" if modo_contrato_legado else "contrato_completo",
        "aviso_metodologico": (
            "Portão determinístico de regressão conhecida nos conjuntos congelados "
            "(16 + 22 + 16 casos); não substitui validação clínica nem revisão pré-publicação."
        ),
        "broken_retrieval": total_broken_retrieval,
        "broken_response": total_broken_response,
        "complementares_hit_at_3": f"{ind_hits_at_3}/{ind_positivos}",
        "aprovado": aprovado,
        "datasets": relatorios_por_dataset,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Comparador determinístico anti-RAGFlip em dois níveis (Fase 2A)."
    )
    parser.add_argument(
        "--modo-contrato-legado",
        action="store_true",
        default=False,
        help="Compara respostas apenas pelo contrato legado (sem validar AgentResponse.blocos).",
    )
    parser.add_argument(
        "--escrever-relatorio",
        action="store_true",
        help="Salva o JSON consolidado em evals/reports/.",
    )
    args = parser.parse_args(argv)
    relatorio = executar_comparativo_onda3(
        modo_contrato_legado=args.modo_contrato_legado
    )
    if args.escrever_relatorio:
        destino = (
            RELATORIO_SAIDA_LEGADO
            if args.modo_contrato_legado
            else RELATORIO_SAIDA_COMPLETO
        )
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(
            json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(json.dumps(relatorio, ensure_ascii=False, indent=2))
    return 0 if relatorio["aprovado"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
