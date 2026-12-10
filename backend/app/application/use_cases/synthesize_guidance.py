"""Síntese em 5 blocos (determinística ou Q-LLM quarentenado) e controles de saída."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from typing import Any

from app.application.agents import (
    ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA,
    STATUS_COM_CHAMADA_LLM,
    AgentRequest,
    AgentResponse,
    CoberturaNormativaPayload,
    EstoqueTemporalPayload,
    GenerationFailure,
    GenerationMetadata,
    GuidanceBlockDTO,
    RedeCredenciadaPfpbPayload,
    UnidadesTerritoriaisPayload,
)
from app.application.input_merge import MergedMedicationItem
from app.application.ports import GeneratorPort, RetrievalHitDTO
from app.application.use_cases.blocks_composer import (
    montar_blocos_deterministas,
    renderizar_resposta_cidada_dos_blocos,
    renderizar_saida_qllm_validada,
    renderizar_secoes_operacionais_dos_blocos,
    serializar_blocos_para_qllm,
)
from app.application.use_cases.consult_norms import question_supports_item_fallback
from app.domain.guidance import CitizenGuidanceCard
from app.domain.medication import CoverageRoute
from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS
from app.retrieval.text_normalizer import normalizar_texto_pt
from app.seguranca.citacoes import expandir_citacoes, formatar_citacao_evidencia, remover_citacoes
from app.seguranca.contexto import PublicContextRegistry
from app.seguranca.saida import (
    detectar_violacao_owa_texto,
    validar_saida,
    validar_sintese_4_estagios,
)

_CITATION = re.compile(r"\[\s*fonte\s*:[^\]]*\]", re.IGNORECASE)
_LOCATION_QUERY_RE = re.compile(
    r"\b(?:onde\s+(?:fica|retir\w*|peg\w*|busc\w*|encontr\w*)|localizac[aã]o|enderec[oa]"
    r"|qual\s+(?:polo|unidade|local))\b"
)
_NON_LOCATION_DETAIL_RE = re.compile(
    r"\b(?:document\w*|laudo\w*|receita\w*|exame\w*|requisit\w*|criteri\w*|lme|ter|pcdt"
    r"|procurac\w*|prazo\w*|validad\w*|estoq\w*|disponib\w*|infosaud\w*|como\s+(?:solicitar|agendar))\b"
)
_LOCATION_CHUNK_RE = re.compile(
    r"\b(?:localizad[oa]|atende\s+moradores|praca|estacao|enderec[oa]|subsolo|regionalizad[oa])\b"
)
_REGIONAL_LOCATION_CHUNK_RE = re.compile(r"\b(?:regionalizad[oa]|atende\s+moradores)\b")
NO_EVIDENCE = (
    "Não localizamos evidência suficiente para responder à dúvida. "
    "Confirme com a UBS de referência."
)


def _focused_generation_candidates(
    question: str | None,
    candidates: list[RetrievalHitDTO],
    *,
    use_item_evidence: bool,
) -> list[RetrievalHitDTO]:
    """Em consultas puras de localização, foca no trecho regional principal sem cortar citações."""
    if use_item_evidence or not question or len(candidates) <= 1:
        return candidates
    norm_q = normalizar_texto_pt(question)
    if not _LOCATION_QUERY_RE.search(norm_q) or _NON_LOCATION_DETAIL_RE.search(norm_q):
        return candidates
    for cand in candidates:
        if _REGIONAL_LOCATION_CHUNK_RE.search(normalizar_texto_pt(cand.text)):
            return [cand]
    norm_top = normalizar_texto_pt(candidates[0].text)
    if _LOCATION_CHUNK_RE.search(norm_top):
        return [candidates[0]]
    return candidates


def citation(hit: RetrievalHitDTO) -> str:
    return formatar_citacao_evidencia(hit)


def _eh_gerador_qllm_estruturado(generator: GeneratorPort | None) -> bool:
    if generator is None:
        return False
    if bool(getattr(generator, "structured_blocks_mode", False)):
        return True
    return getattr(generator, "prompt_version", None) == PROMPT_VERSION_QLLM_BLOCOS


def _mascarar_catalogo_dos_blocos(texto: str, blocos: Sequence[GuidanceBlockDTO]) -> str:
    """Mascara nomes/endereços públicos verificados dos blocos antes do check de PII pessoal."""
    mascarado = texto
    valores: set[str] = set()
    for bloco in blocos:
        pl = bloco.payload
        if isinstance(pl, UnidadesTerritoriaisPayload):
            for u in pl.unidades:
                if u.name:
                    valores.add(u.name)
                if u.address:
                    valores.add(u.address)
        elif isinstance(pl, RedeCredenciadaPfpbPayload):
            for est in pl.estabelecimentos:
                if est.name:
                    valores.add(est.name)
                if est.address:
                    valores.add(est.address)
        elif isinstance(pl, EstoqueTemporalPayload):
            for u_est in pl.unidades_com_registro:
                if u_est.unidade:
                    valores.add(u_est.unidade)
    for val in sorted(valores, key=len, reverse=True):
        mascarado = mascarado.replace(val, "[CATALOGO_PUBLICO]")
    return mascarado


def _resolver_rota_primaria(
    *,
    request: AgentRequest,
    card: CitizenGuidanceCard,
    normative_hits: Sequence[RetrievalHitDTO],
    blocos: Sequence[GuidanceBlockDTO],
    barrier: Any,
    input_conflict: bool,
    suspend_specific_conclusions: bool,
    disambiguation_candidates: Sequence[str],
    requested_intents: Sequence[str] = (),
) -> str:
    if input_conflict and suspend_specific_conclusions:
        return "ORIENTACAO_NORMATIVA" if normative_hits else "CONFLITO_ENTRADA"

    routes = {item.via_retirada.value for item in card.itens_auditados}
    routes.discard(CoverageRoute.NAO_PADRONIZADO.value)
    if any(hit.route_category == "SISREG_EXAME_CONSULTA" for hit in normative_hits):
        routes.add(CoverageRoute.SISREG_EXAME_CONSULTA.value)
    primary = (
        "ROTEIRO_MISTO_MULTICANAL" if len(routes) > 1 else next(iter(routes), "NAO_PADRONIZADO")
    )
    if not request.itens and normative_hits and not routes:
        primary = "ORIENTACAO_NORMATIVA"

    if primary != "NAO_PADRONIZADO":
        return primary

    stock_atendido = any(
        b.block_type == "ESTOQUE_TEMPORAL" and b.status in {"OK", "STALE"} for b in blocos
    )
    territorial_atendido = any(
        b.block_type in {"REDE_CREDENCIADA_PFPB", "UNIDADES_TERRITORIAIS"}
        and b.status in {"OK", "STALE"}
        for b in blocos
    )
    vtm_pendente = any(
        (
            isinstance(b.payload, EstoqueTemporalPayload)
            and b.payload.presentation_confirmation_required
        )
        or (
            isinstance(b.payload, CoberturaNormativaPayload)
            and any(i.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO" for i in b.payload.items)
            and (
                bool(request.itens) or not normative_hits or "COBERTURA_E_ROTA" in requested_intents
            )
        )
        for b in blocos
    )
    unresolved_operacional = any(
        isinstance(b.payload, CoberturaNormativaPayload)
        and any(
            i.resolution_status == "NAO_RESOLVIDO" and i.presentation is None
            for i in b.payload.items
        )
        for b in blocos
    )

    if disambiguation_candidates or vtm_pendente:
        return "AGUARDANDO_CONFIRMACAO"
    if unresolved_operacional and not stock_atendido:
        return "NAO_PADRONIZADO"
    if barrier is not None and (stock_atendido or territorial_atendido):
        if "REDE_PFPB" in barrier.requested_intents and territorial_atendido:
            return "FARMACIA_POPULAR"
        if "UNIDADES_TERRITORIAIS" in barrier.requested_intents and territorial_atendido:
            return "ORIENTACAO_TERRITORIAL"
        if "ESTOQUE_DISPONIBILIDADE" in barrier.requested_intents and stock_atendido:
            return "ESTOQUE_TEMPORAL"
    return primary


def synthesize(
    *,
    request: AgentRequest,
    card: CitizenGuidanceCard,
    audit_hits: list[RetrievalHitDTO],
    normative_hits: list[RetrievalHitDTO],
    generator: GeneratorPort | None,
    strict: bool,
    public_context: PublicContextRegistry | None = None,
    barrier: Any = None,
    merged_items: Sequence[MergedMedicationItem] = (),
    conflict_warnings: Sequence[str] = (),
    disambiguation_candidates: Sequence[str] = (),
    input_conflict: bool = False,
    resolved_ra: str | None = None,
    intents_detected: Sequence[str] = (),
    suspend_specific_conclusions: bool = False,
) -> AgentResponse:
    hits = list({h.chunk_id: h for h in [*audit_hits, *normative_hits]}.values())
    # Também inspecionar o canal recuperado antes de enviar texto ao provedor
    # ou devolvê-lo como trecho literal. Reutilizar os controles oficiais.
    registry = public_context or PublicContextRegistry()
    unsafe_context = any(not registry.approved(hit) for hit in hits)
    if unsafe_context:
        rejected = GenerationMetadata(status="CONTEXTO_REJEITADO", error_code="VALIDACAO_CONTEXTO")
        if strict:
            raise GenerationFailure(rejected)
        return AgentResponse(
            card=CitizenGuidanceCard(
                sucesso=False,
                regiao_administrativa="Distrito Federal",
                itens_auditados=[],
                resumo_acolhedor=(
                    "Não foi possível validar as fontes recuperadas. Consulte sua UBS."
                ),
            ),
            primary_route="BLOQUEADO",
            generation=rejected,
            blocos=[],
            input_conflict=input_conflict,
            intents_detected=list(intents_detected),
        )

    # Evidência literal comprova presença documental, não benefício/estoque atual.
    citations = [citation(hit) for hit in hits]
    ids = [hit.chunk_id for hit in hits]
    use_item_evidence = (
        bool(request.pergunta_adicional)
        and not normative_hits
        and bool(audit_hits)
        and question_supports_item_fallback(normalizar_texto_pt(request.pergunta_adicional or ""))
        and any(it.via_retirada != CoverageRoute.NAO_PADRONIZADO for it in card.itens_auditados)
    )

    blocos = montar_blocos_deterministas(
        card=card,
        audit_hits=audit_hits,
        normative_hits=normative_hits,
        use_item_evidence=use_item_evidence,
        barrier=barrier,
        merged_items=merged_items,
        conflict_warnings=conflict_warnings,
        disambiguation_candidates=disambiguation_candidates,
        input_conflict=input_conflict,
        resolved_ra=resolved_ra,
    )

    abstention_notices = (
        tuple(n for n in barrier.abstention_notices if n not in conflict_warnings)
        if barrier is not None
        else ()
    )
    additional_det = renderizar_resposta_cidada_dos_blocos(
        blocos=blocos,
        has_question=bool(request.pergunta_adicional),
        has_structured_items=bool(request.itens),
        requested_intents=intents_detected,
        abstention_notices=abstention_notices,
        no_evidence_text=NO_EVIDENCE,
    )
    additional = additional_det

    tem_conteudo_operacional = any(
        b.block_type in {"ESTOQUE_TEMPORAL", "REDE_CREDENCIADA_PFPB", "UNIDADES_TERRITORIAIS"}
        for b in blocos
    )
    tem_pendencia_cobertura = any(
        isinstance(b.payload, CoberturaNormativaPayload)
        and (
            b.payload.input_conflict
            or any(
                i.coverage_status in {"AGUARDANDO_CONFIRMACAO", "ATIVO_APENAS_PRINCIPIO_ATIVO"}
                for i in b.payload.items
            )
        )
        for b in blocos
    )
    metadata = GenerationMetadata()
    if not hits and not tem_conteudo_operacional and not tem_pendencia_cobertura:
        metadata.status = "ABSTENCAO"

    candidates = (
        list(normative_hits)
        if (request.pergunta_adicional and not use_item_evidence)
        else list(audit_hits)
    )
    focused_candidates = _focused_generation_candidates(
        request.pergunta_adicional, candidates, use_item_evidence=use_item_evidence
    )
    context: list[RetrievalHitDTO] = []
    budget = 6000
    for hit in {hit.chunk_id: hit for hit in focused_candidates}.values():
        size = len(hit.text) + len(citation(hit)) + 200
        if size <= budget:
            context.append(hit)
            budget -= size
    context_truncated = len(context) < len({hit.chunk_id for hit in candidates})

    qllm_mode = _eh_gerador_qllm_estruturado(generator)
    tem_bloco_substantivo = (
        bool(normative_hits)
        or use_item_evidence
        or tem_conteudo_operacional
        or tem_pendencia_cobertura
    )
    can_generate = (
        (
            tem_bloco_substantivo
            if request.pergunta_adicional
            else (bool(context) or tem_conteudo_operacional or tem_pendencia_cobertura)
        )
        if qllm_mode
        else (
            bool(context)
            and (not request.pergunta_adicional or bool(normative_hits) or use_item_evidence)
        )
    )
    prompt_version: str | None = getattr(generator, "prompt_version", None) if generator else None
    stock_statuses_blocos = [
        b.payload.stock_status for b in blocos if isinstance(b.payload, EstoqueTemporalPayload)
    ]
    tem_pfpb_bloco = any(b.block_type == "REDE_CREDENCIADA_PFPB" for b in blocos)

    if generator and can_generate:
        start = time.perf_counter()
        try:
            if qllm_mode:
                prompt_qllm = serializar_blocos_para_qllm(
                    blocos=blocos,
                    input_conflict=input_conflict,
                    resolved_ra=resolved_ra,
                )
                # Quarentena Q-LLM (SPEC-17 § 5.2): envia exclusivamente a projeção
                # serializada e desidentificada dos blocos (sem texto bruto, sem chunks crus).
                result = generator.generate(
                    prompt_qllm,
                    (),
                    rag_mode=False,
                )
            else:
                result = generator.generate(
                    request.pergunta_adicional
                    or "Explique apenas a presença documental dos itens consultados.",
                    tuple(context),
                    rag_mode=True,
                )

            reportado = (result.reported_model or "").strip() or None
            if reportado is None and result.provider_metadata:
                meta_model = result.provider_metadata.get("model")
                if isinstance(meta_model, str) and meta_model.strip():
                    reportado = meta_model.strip()
            metadata = GenerationMetadata(
                status="GERADO",
                provider=result.provider,
                model=reportado or result.model_name,
                requested_model=result.model_name,
                reported_model=reportado,
                latency_ms=result.latency_ms,
                error_code=result.error_code,
                prompt_version=prompt_version,
                context_chunk_ids=[hit.chunk_id for hit in context],
                context_truncated=context_truncated,
            )

            if qllm_mode:
                prov = barrier.provenance if barrier is not None else None
                validacao = validar_sintese_4_estagios(
                    result,
                    blocos=blocos,
                    provenance=prov,
                    input_conflict=input_conflict,
                )
                if (
                    validacao.aprovada
                    and validacao.payload is not None
                    and validacao.payload.claims
                ):
                    composta = renderizar_saida_qllm_validada(
                        validacao.payload,
                        blocos=blocos,
                        abstention_notices=abstention_notices,
                    )
                    res_final = validar_saida(_mascarar_catalogo_dos_blocos(composta, blocos), ids)
                    owa_final = detectar_violacao_owa_texto(
                        composta, stock_statuses_blocos, tem_pfpb=tem_pfpb_bloco
                    )
                    if res_final.aprovada and not owa_final:
                        additional = composta
                    else:
                        metadata.status = "SAIDA_REJEITADA"
                        metadata.error_code = (
                            owa_final[0] if owa_final else f"ESTAGIO4_SAIDA_{res_final.motivos[0]}"
                        )
                elif (
                    validacao.estagio_falha == 1
                    and result.error_code is not None
                    and result.error_code != "RESPOSTA_TRUNCADA"
                ):
                    metadata.status = "FALHA_PROVEDOR"
                    metadata.error_code = result.error_code
                else:
                    metadata.status = "SAIDA_REJEITADA"
                    metadata.error_code = (
                        validacao.motivos[0] if validacao.motivos else "SINTESE_SEM_AFIRMACOES"
                    )
            else:
                text, _ = expandir_citacoes(result.text, context)
                allowed = {citation(hit) for hit in context}
                finish_ok = result.finish_reason is None or result.finish_reason == "stop"
                owa_ok = not detectar_violacao_owa_texto(
                    text, stock_statuses_blocos, tem_pfpb=tem_pfpb_bloco
                )
                valid = (
                    finish_ok
                    and owa_ok
                    and bool(remover_citacoes(text).strip())
                    and result.execution_kind == "llm"
                    and validar_saida(text, [hit.chunk_id for hit in context]).aprovada
                    and all(match.group() in allowed for match in _CITATION.finditer(text))
                )
                if result.error_code and result.error_code != "RESPOSTA_TRUNCADA":
                    metadata.status = "FALHA_PROVEDOR"
                elif not valid or result.error_code == "RESPOSTA_TRUNCADA":
                    metadata.status = "SAIDA_REJEITADA"
                    metadata.error_code = (
                        f"ESTAGIO1_FINISH_REASON_INVALIDO:{result.finish_reason}"
                        if not finish_ok or result.error_code == "RESPOSTA_TRUNCADA"
                        else "VALIDACAO_SAIDA"
                    )
                else:
                    texto_normativo_llm = remover_citacoes(text)
                    secoes_op = renderizar_secoes_operacionais_dos_blocos(
                        blocos=blocos,
                        has_structured_items=bool(request.itens),
                        abstention_notices=abstention_notices,
                    )
                    additional = (
                        f"{texto_normativo_llm}\n\n{secoes_op}"
                        if secoes_op
                        else texto_normativo_llm
                    )
        except (OSError, TimeoutError, ValueError, RuntimeError):
            metadata = GenerationMetadata(
                status="FALHA_PROVEDOR",
                error_code="ERRO_GERADOR",
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                prompt_version=prompt_version,
                context_chunk_ids=[hit.chunk_id for hit in context],
                context_truncated=context_truncated,
            )
        if metadata.status in {"FALHA_PROVEDOR", "SAIDA_REJEITADA"}:
            if strict:
                raise GenerationFailure(metadata)
            metadata.fallback_used = True
            additional = additional_det
    elif strict and generator is None:
        raise GenerationFailure(
            GenerationMetadata(status="FALHA_PROVEDOR", error_code="GERADOR_NAO_CONFIGURADO")
        )
    elif generator and not can_generate:
        metadata.status = "ABSTENCAO"
        metadata.prompt_version = prompt_version
        metadata.context_truncated = context_truncated

    primary = _resolver_rota_primaria(
        request=request,
        card=card,
        normative_hits=normative_hits,
        blocos=blocos,
        barrier=barrier,
        input_conflict=input_conflict,
        suspend_specific_conclusions=suspend_specific_conclusions,
        disambiguation_candidates=disambiguation_candidates,
        requested_intents=intents_detected,
    )

    # Validar também o caminho determinístico e todos os campos exibidos do cartão.
    def _validar_resposta_completa(texto_adicional: str | None, *, gerado_por_llm: bool) -> bool:
        validation_additional = texto_adicional or ""
        if not gerado_por_llm:
            hits_para_mascara = (
                [*normative_hits, *audit_hits] if use_item_evidence else list(normative_hits)
            )
            for hit in hits_para_mascara:
                validation_additional = validation_additional.replace(
                    hit.text, registry.validation_text(hit)
                )
        validation_additional = _mascarar_catalogo_dos_blocos(validation_additional, blocos)
        texts = [
            card.resumo_acolhedor,
            card.regiao_administrativa,
            validation_additional,
            *citations,
        ]
        for item in card.itens_auditados:
            texts.extend(
                [
                    item.medicamento_ou_exame,
                    item.principio_ativo_dcb,
                    registry.scrub_approved_processes(item.local_sugerido),
                    item.citacao_normativa,
                    *item.o_que_levar,
                ]
            )
        return all(validar_saida(text, ids).aprovada for text in texts)

    if not _validar_resposta_completa(additional, gerado_por_llm=metadata.status == "GERADO"):
        # Sem chamada ao gerador, a rejeição é do texto determinístico: código próprio
        # para que as métricas não contem uma tentativa de LLM que não aconteceu.
        houve_chamada_llm = metadata.status in STATUS_COM_CHAMADA_LLM
        metadata.status = "SAIDA_REJEITADA"
        metadata.error_code = (
            "VALIDACAO_RESPOSTA_FINAL"
            if houve_chamada_llm
            else ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA
        )
        if strict:
            raise GenerationFailure(metadata)
        metadata.fallback_used = True
        if additional != additional_det and _validar_resposta_completa(
            additional_det, gerado_por_llm=False
        ):
            additional = additional_det
        else:
            card = CitizenGuidanceCard(
                sucesso=False,
                regiao_administrativa="Distrito Federal",
                itens_auditados=[],
                resumo_acolhedor=(
                    "Não foi possível apresentar uma orientação segura. Consulte sua UBS."
                ),
            )
            additional, citations, hits, primary, blocos = None, [], [], "BLOQUEADO", []

    return AgentResponse(
        card=card,
        resposta_adicional=additional,
        primary_route=primary,
        evidencias=hits,
        citacoes=citations,
        generation=metadata,
        blocos=blocos,
        input_conflict=input_conflict,
        intents_detected=list(intents_detected),
    )
