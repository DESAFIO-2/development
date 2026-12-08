"""Orquestrador Maestro determinístico em LangGraph (Onda 4 — SPEC-17 Seção 2.3).

Fluxo sem persistência:
- Zona 1 (`triagem`): triagem clínica, polaridade de agência, sanitização PII e encerramento
  imediato via `Command(goto=END)` em bloqueios.
- Zona 2 (dentro de `triagem` pós-sanitização): extração híbrida e álgebra de fusão/conflito.
- Zona 3 (fan-out condicional via `Send` API): despacho paralelo com payloads escopados
  (menor privilégio, sem texto bruto/PHI) para até 4 especialistas:
  `specialist_coverage`, `specialist_norms` (com `k = 0` adaptativo), `specialist_stock` (OWA +
  circuit-breaker) e `specialist_territorial` (SUS-DF e PFPB estritamente separados).
- Barreira Agregadora (`aggregator_barrier`): ordenação canônica comutativa, check de
  completude multi-intenção e construção de allowlists imutáveis de proveniência.
- Zona 4 (`sintetizador_cidadao`): síntese determinística ou Q-LLM opt-in validada.
"""

from __future__ import annotations

import operator
import re
import time
from datetime import date, datetime
from typing import Annotated, Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send
from langsmith import tracing_context

from app.agents.operational_summary import (
    renderizar_resumo_operacional as _renderizar_resumo_operacional,
)
from app.agents.specialists import (
    AggregatorBarrierResult,
    CoverageSendPayload,
    NormsSendPayload,
    SpecialistOutcome,
    SpecialistStatus,
    StockSendPayload,
    TerritorialSendPayload,
    consolidar_barreira_agregadora,
    executar_especialista_estoque,
    executar_especialista_territorial,
)
from app.application.agents import (
    AgentRequest,
    AgentResponse,
    AgentTrace,
    AuditorPort,
    GenerationFailure,
    GenerationMetadata,
)
from app.application.input_merge import (
    InputMergeResult,
    MergedMedicationItem,
    merge_structured_and_free_text,
)
from app.application.ports import (
    AgencyPolarity,
    EmergencyCategory,
    GeneratorPort,
    GuardrailPort,
    RetrievalHitDTO,
    RetrieverPort,
    adaptador_usa_terceiro_externo,
)
from app.application.use_cases.consult_norms import consult_norms
from app.application.use_cases.synthesize_guidance import NO_EVIDENCE, synthesize
from app.application.use_cases.triage import inspect_request_detailed, sanitize_request
from app.core.telemetry import trace_operation
from app.domain.guidance import CitizenGuidanceCard
from app.domain.prescription import MedicationItemInput
from app.infrastructure.persistence.repositories.pfpb_repository import LocalPfpbRepository
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository
from app.retrieval.complementary_retriever import ComplementaryLexicalRetriever
from app.retrieval.free_text_extractor import FreeTextExtractor, IntentType, TerritorialResolution
from app.retrieval.normative_union_retriever import NormativeUnionRetriever
from app.retrieval.tabular_matcher import TabularDCBMatcher
from app.retrieval.text_normalizer import normalizar_texto_pt
from app.seguranca.contexto import PublicContextRegistry
from app.seguranca.saida import validar_saida

_UBS_NUM_RE = re.compile(r"\bubs\s*(\d+)\b", re.IGNORECASE)
_CEAF_REGIONAL_QUERY_RE = re.compile(r"\b(?:alto\s+custo|ceaf|regionaliz\w*)\b")
_STOCK_WORD_RE = re.compile(r"\b(?:estoque|disponivel|disponibilidade|saldo|em\s+falta|faltando)\b")
_TEM_MED_RA_RE = re.compile(r"\btem\b")
_OPERATIONAL_ONLY_INTENTS: frozenset[IntentType] = frozenset(
    {"ESTOQUE_DISPONIBILIDADE", "REDE_PFPB", "UNIDADES_TERRITORIAIS"}
)


class AgentState(TypedDict, total=False):
    request: AgentRequest
    strict: bool
    autorizar_ia_externa: bool
    now_utc: datetime | None
    # Zona 1
    blocked: bool
    polaridade: AgencyPolarity
    alerta_emergencia: bool
    categoria_emergencia: EmergencyCategory | None
    sanitized_question: str
    # Zona 2
    merge_result: InputMergeResult
    merged_items: tuple[MergedMedicationItem, ...]
    input_conflict: bool
    conflict_warnings: tuple[str, ...]
    disambiguation_candidates: tuple[str, ...]
    resolved_ra: str | None
    requested_intents: tuple[IntentType, ...]
    # Zona 3
    card: CitizenGuidanceCard
    audit_hits: list[RetrievalHitDTO]
    normative_hits: list[RetrievalHitDTO]
    specialist_outcomes: Annotated[list[SpecialistOutcome], operator.add]
    agent_trace: Annotated[list[AgentTrace], operator.add]
    # Barreira Agregadora e Zona 4
    barrier: AggregatorBarrierResult
    response: AgentResponse


def _trace(name: str, start: float, status: str = "CONCLUIDO") -> list[AgentTrace]:
    return [
        AgentTrace(
            agent=name,
            elapsed_ms=round((time.perf_counter() - start) * 1000, 3),
            status=status,
        )
    ]


def _sanitizar_card_bloqueado(card: CitizenGuidanceCard) -> CitizenGuidanceCard:
    updates: dict[str, str] = {}
    if not validar_saida(card.resumo_acolhedor).aprovada:
        updates["resumo_acolhedor"] = (
            "Não é possível orientar sobre essa solicitação. Procure atendimento de saúde."
        )
    if not validar_saida(card.regiao_administrativa).aprovada:
        updates["regiao_administrativa"] = "Distrito Federal"
    return card.model_copy(update=updates) if updates else card


def _extrair_query_territorial_escopada(sanitized_question: str, polo_ceaf: str | None) -> str:
    """Extrai apenas chave territorial controlada (ex.: 'UBS 1' ou polo CEAF), nunca texto bruto."""
    norm = normalizar_texto_pt(sanitized_question)
    m_ubs = _UBS_NUM_RE.search(norm)
    if m_ubs is not None:
        return f"UBS {int(m_ubs.group(1))}"
    if polo_ceaf:
        return polo_ceaf
    if "policlinica" in norm:
        return "Policlínica"
    return ""


class LangGraphOrchestrator:
    """Maestro determinístico fail-closed com fan-out condicional `Send` e 4 especialistas."""

    def __init__(
        self,
        *,
        auditor: AuditorPort,
        guardrail: GuardrailPort,
        retriever: RetrieverPort,
        generator: GeneratorPort | None = None,
        public_context: PublicContextRegistry | None = None,
        pharmacy_stock_repo: LocalPharmacyStockRepository | None = None,
        pfpb_repo: LocalPfpbRepository | None = None,
        ubs_stock_repo: LocalUbsStockRepository | None = None,
        complementary_retriever: ComplementaryLexicalRetriever | None = None,
        tabular_matcher: TabularDCBMatcher | None = None,
    ) -> None:
        self.auditor = auditor
        self.guardrail = guardrail
        self.retriever = retriever
        self.generator = generator
        self.public_context = public_context or PublicContextRegistry()
        self.pharmacy_stock_repo = pharmacy_stock_repo
        self.pfpb_repo = pfpb_repo
        self.ubs_stock_repo = ubs_stock_repo
        self.complementary_retriever = complementary_retriever
        self._normative_retriever: RetrieverPort = (
            NormativeUnionRetriever(retriever, complementary_retriever, k_base=3, k_pc=2)
            if complementary_retriever is not None
            and not isinstance(retriever, NormativeUnionRetriever)
            else retriever
        )
        matcher_candidato = (
            tabular_matcher
            or getattr(auditor, "tabular_matcher", None)
            or getattr(retriever, "tabular", None)
        )
        self._tabular_matcher: TabularDCBMatcher | None = (
            matcher_candidato if isinstance(matcher_candidato, TabularDCBMatcher) else None
        )
        self._free_text_extractor: FreeTextExtractor | None = (
            FreeTextExtractor(self._tabular_matcher) if self._tabular_matcher is not None else None
        )

        graph = StateGraph(AgentState)
        graph.add_node("triagem", self._triage)
        graph.add_node("specialist_coverage", cast(Any, self._specialist_coverage))
        graph.add_node("specialist_norms", cast(Any, self._specialist_norms))
        graph.add_node("specialist_stock", cast(Any, self._specialist_stock))
        graph.add_node("specialist_territorial", cast(Any, self._specialist_territorial))
        graph.add_node("aggregator_barrier", self._aggregator_barrier)
        graph.add_node("sintetizador_cidadao", self._synthesize)

        graph.add_edge(START, "triagem")
        graph.add_edge("specialist_coverage", "aggregator_barrier")
        graph.add_edge("specialist_norms", "aggregator_barrier")
        graph.add_edge("specialist_stock", "aggregator_barrier")
        graph.add_edge("specialist_territorial", "aggregator_barrier")
        graph.add_edge("aggregator_barrier", "sintetizador_cidadao")
        graph.add_edge("sintetizador_cidadao", END)
        self.graph = graph.compile()

    def executar(
        self,
        request: AgentRequest,
        *,
        strict: bool = False,
        autorizar_ia_externa: bool = False,
    ) -> AgentResponse:
        response, _ = self.executar_com_estado(
            request, strict=strict, autorizar_ia_externa=autorizar_ia_externa
        )
        return response

    def executar_com_estado(
        self,
        request: AgentRequest,
        *,
        strict: bool = False,
        autorizar_ia_externa: bool = False,
        now_utc: datetime | None = None,
    ) -> tuple[AgentResponse, AgentState]:
        """Executa o grafo retornando a resposta pública e o estado auditável da execução."""
        # O estado contém entrada bruta na triagem: nunca exportar para LangSmith,
        # inclusive quando houver variáveis de tracing no ambiente do operador.
        with tracing_context(enabled=False):
            raw_state = self.graph.invoke(
                AgentState(
                    request=request,
                    strict=strict,
                    autorizar_ia_externa=autorizar_ia_externa,
                    now_utc=now_utc,
                    specialist_outcomes=[],
                    agent_trace=[],
                )
            )
        state = cast(AgentState, raw_state)
        response: AgentResponse = state["response"]
        final_response = response.model_copy(update={"agent_trace": state.get("agent_trace", [])})
        return final_response, state

    def _planejar_zona2(self, sanitized: AgentRequest) -> InputMergeResult:
        if self._tabular_matcher is None or self._free_text_extractor is None:
            return InputMergeResult(
                itens=(),
                input_conflict=False,
                conflict_candidates=(),
                conflict_details=(),
                suspend_specific_conclusions=False,
                suspend_stock_lookup=False,
                allow_general_dose_independent_norms=True,
                territorio=TerritorialResolution(status="RA_NAO_RESOLVIDA"),
                intencoes=(),
            )
        merge = merge_structured_and_free_text(
            sanitized.itens,
            sanitized.pergunta_adicional,
            matcher=self._tabular_matcher,
            extractor=self._free_text_extractor,
            regiao_administrativa=sanitized.regiao_administrativa,
        )
        # Consultas coloquiais do tipo "tem metformina em Planaltina?" implicam estoque + cobertura
        # quando há medicamento resolvido + RA explícita + verbo "tem" sem palavra normativa.
        if (
            not merge.intencoes
            and merge.territorio.status == "RA_RESOLVIDA"
            and merge.itens
            and _TEM_MED_RA_RE.search(normalizar_texto_pt(sanitized.pergunta_adicional or ""))
        ):
            merge = InputMergeResult(
                itens=merge.itens,
                input_conflict=merge.input_conflict,
                conflict_candidates=merge.conflict_candidates,
                conflict_details=merge.conflict_details,
                suspend_specific_conclusions=merge.suspend_specific_conclusions,
                suspend_stock_lookup=merge.suspend_stock_lookup,
                allow_general_dose_independent_norms=merge.allow_general_dose_independent_norms,
                territorio=merge.territorio,
                intencoes=("ESTOQUE_DISPONIBILIDADE",),
            )
        return merge

    def _deve_pular_normas_k0(
        self,
        sanitized_question: str,
        requested_intents: tuple[IntentType, ...],
    ) -> bool:
        if not sanitized_question.strip():
            return False
        if not requested_intents:
            return False
        if not set(requested_intents).issubset(_OPERATIONAL_ONLY_INTENTS):
            return False
        # Regionalização de Alto Custo (polos CEAF) reside no corpus normativo quando não é
        # consulta explícita de estoque/UBS/PFPB.
        norm_q = normalizar_texto_pt(sanitized_question)
        if (
            _CEAF_REGIONAL_QUERY_RE.search(norm_q)
            and not _STOCK_WORD_RE.search(norm_q)
            and "REDE_PFPB" not in requested_intents
        ):
            return False
        tem_repo_operacional = (
            self.pharmacy_stock_repo is not None
            or self.ubs_stock_repo is not None
            or self.pfpb_repo is not None
        )
        return tem_repo_operacional

    def _build_specialist_sends(
        self,
        *,
        sanitized: AgentRequest,
        merge: InputMergeResult,
        now_utc: datetime | None,
    ) -> list[Send]:
        sanitized_question = sanitized.pergunta_adicional or ""
        requested_intents = merge.intencoes
        resolved_ra = (
            merge.territorio.ra_canonica if merge.territorio.status == "RA_RESOLVIDA" else None
        )
        regiao_explicita = sanitized.regiao_administrativa.strip()
        regiao_cadastro_valida = (
            bool(regiao_explicita) and normalizar_texto_pt(regiao_explicita) != "distrito federal"
        )
        if merge.territorio.motivo in {"AMBIGUA", "FORA_DO_DF"}:
            regiao_efetiva = "Distrito Federal"
        elif resolved_ra:
            # Preserva rótulo mais específico do request (ex.: "Asa Sul") quando pertence à mesma
            # RA resolvida; se a pergunta apontou outra RA (ex.: cadastro Taguatinga, pergunta
            # Planaltina), prevalece a RA explícita da pergunta.
            mesma_ra_do_request = False
            if regiao_cadastro_valida and self._free_text_extractor is not None:
                res_cad = self._free_text_extractor._territorial.resolver(regiao_explicita)
                mesma_ra_do_request = (
                    res_cad.status == "RA_RESOLVIDA" and res_cad.ra_canonica == resolved_ra
                )
            regiao_efetiva = regiao_explicita if mesma_ra_do_request else resolved_ra
        else:
            regiao_efetiva = sanitized.regiao_administrativa

        # Itens para auditoria LCWA:
        # - Suspensos por conflito ou LASA/aproximação fonética nunca vão ao auditor.
        # - Itens estruturados restantes seguem ao auditor (propagando complementação de
        #   forma/dose vinda do texto livre quando refinados para VMP).
        # - Itens exclusivamente do texto livre só entram quando VMP confirmado (ATIVO).
        itens_para_auditoria: list[MedicationItemInput] = []
        if merge.itens:
            for item in merge.itens:
                if item.coverage_status == "SUSPENSO_POR_CONFLITO":
                    continue
                e_ambiguo_arriscado = item.coverage_status == "AGUARDANDO_CONFIRMACAO" and (
                    item.resolution.lasa_alerta
                    or item.resolution.estagio_match == "fonetico_aproximado"
                )
                if e_ambiguo_arriscado:
                    continue
                if item.original_structured is not None:
                    orig = item.original_structured
                    med = item.resolution.item_resolvido
                    if (
                        item.coverage_status == "ATIVO"
                        and item.resolution.status == "RESOLVIDO_APRESENTACAO"
                        and med is not None
                        and "free_text" in item.sources
                        and (not orig.forma_farmaceutica or not orig.concentracao)
                    ):
                        itens_para_auditoria.append(
                            orig.model_copy(
                                update={
                                    "principio_ativo_dcb": med.dcb_name,
                                    "concentracao": med.concentration,
                                    "forma_farmaceutica": med.pharmaceutical_form,
                                }
                            )
                        )
                    else:
                        itens_para_auditoria.append(orig)
                elif (
                    item.coverage_status == "ATIVO"
                    and item.resolution.status == "RESOLVIDO_APRESENTACAO"
                    and item.resolution.item_resolvido is not None
                ):
                    med = item.resolution.item_resolvido
                    itens_para_auditoria.append(
                        MedicationItemInput(
                            nome_digitado=f"{med.dcb_name} {med.concentration}".strip(),
                            principio_ativo_dcb=med.dcb_name,
                            concentracao=med.concentration,
                            forma_farmaceutica=med.pharmaceutical_form,
                        )
                    )
        else:
            itens_para_auditoria = list(sanitized.itens)

        conflict_warnings = tuple(c.mensagem for c in merge.conflict_details)
        disambiguation_candidates = tuple(
            dict.fromkeys(
                cand
                for item in merge.itens
                if item.resolution.status == "AMBIGUO_DESAMBIGUACAO"
                for cand in item.resolution.candidatos_desambiguacao
            )
        )

        sends: list[Send] = [
            Send(
                "specialist_coverage",
                CoverageSendPayload(
                    itens_para_auditoria=itens_para_auditoria,
                    regiao_administrativa=regiao_efetiva,
                    tipo_prescritor=sanitized.tipo_prescritor,
                    data_emissao=sanitized.data_emissao,
                    merged_items=merge.itens,
                    input_conflict=merge.input_conflict,
                    conflict_warnings=conflict_warnings,
                    disambiguation_candidates=disambiguation_candidates,
                ),
            )
        ]

        # Especialista normativo com k=0 adaptativo: omitido totalmente em consultas puramente
        # operacionais (estoque, PFPB, endereço de UBS), eliminando poluição contextual.
        pular_normas_k0 = self._deve_pular_normas_k0(sanitized_question, requested_intents)
        if not pular_normas_k0:
            sends.append(
                Send(
                    "specialist_norms",
                    NormsSendPayload(
                        sanitized_question=sanitized_question,
                        itens_para_fallback=itens_para_auditoria,
                        regiao_administrativa=regiao_efetiva,
                        skip_retrieval=not bool(sanitized_question.strip()),
                        top_k=None,
                        requested_intents=requested_intents,
                    ),
                )
            )

        # Especialista de estoque temporal (payload estritamente escopado por chaves canônicas).
        if "ESTOQUE_DISPONIBILIDADE" in requested_intents:
            canonical_vmp: list[tuple[str, str, str]] = []
            vtm_only: list[tuple[str, tuple[str, ...]]] = []
            has_unresolved_or_ambiguous = False
            for item in merge.itens:
                # Princípio ativo sem apresentação (VTM): NUNCA vai para canonical_vmp; vai apenas
                # para vtm_only a fim de pedir confirmação da apresentação listando opções.
                if (
                    item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
                    and item.resolution.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
                    and item.resolution.dcb_canonica
                ):
                    aprs_str = tuple(
                        f"{m.dcb_name} {m.concentration} ({m.pharmaceutical_form})"
                        for m in item.resolution.apresentacoes_padronizadas
                    )
                    vtm_only.append((item.resolution.dcb_canonica, aprs_str))
                    continue
                if item.suspend_stock_lookup:
                    if item.resolution.status in {"AMBIGUO_DESAMBIGUACAO", "NAO_RESOLVIDO"}:
                        has_unresolved_or_ambiguous = True
                    continue
                if (
                    item.coverage_status == "ATIVO"
                    and item.resolution.status == "RESOLVIDO_APRESENTACAO"
                    and item.resolution.item_resolvido is not None
                ):
                    med = item.resolution.item_resolvido
                    canonical_vmp.append((med.dcb_name, med.concentration, med.dispensation_route))
            all_suspended = merge.input_conflict and not canonical_vmp and not vtm_only
            sends.append(
                Send(
                    "specialist_stock",
                    StockSendPayload(
                        canonical_items=tuple(dict.fromkeys(canonical_vmp)),
                        vtm_only_items=tuple(dict.fromkeys(vtm_only)),
                        resolved_ra=resolved_ra,
                        polo_ceaf=merge.territorio.polo_ceaf,
                        territorio_motivo=merge.territorio.motivo,
                        candidatos_territorio_ambiguos=merge.territorio.candidatos_ambiguos,
                        input_conflict=merge.input_conflict,
                        all_items_suspended_by_conflict=all_suspended,
                        has_unresolved_or_ambiguous=has_unresolved_or_ambiguous,
                        now_utc=now_utc,
                    ),
                )
            )

        # Especialista territorial (SUS-DF e PFPB estritamente separados).
        precisa_territorial = bool(set(requested_intents) & _OPERATIONAL_ONLY_INTENTS)
        if precisa_territorial:
            tem_item_pfpb = any(
                item.coverage_status == "ATIVO"
                and item.resolution.item_resolvido is not None
                and item.resolution.item_resolvido.dispensation_route == "FARMACIA_POPULAR"
                for item in merge.itens
            )
            include_sus_df = (
                "UNIDADES_TERRITORIAIS" in requested_intents
                or "ESTOQUE_DISPONIBILIDADE" in requested_intents
            )
            include_pfpb = "REDE_PFPB" in requested_intents or (
                "ESTOQUE_DISPONIBILIDADE" in requested_intents and tem_item_pfpb
            )
            sends.append(
                Send(
                    "specialist_territorial",
                    TerritorialSendPayload(
                        resolved_ra=resolved_ra,
                        subarea=merge.territorio.subarea,
                        polo_ceaf=merge.territorio.polo_ceaf,
                        territorio_motivo=merge.territorio.motivo,
                        candidatos_territorio_ambiguos=merge.territorio.candidatos_ambiguos,
                        query_territorial=_extrair_query_territorial_escopada(
                            sanitized_question, merge.territorio.polo_ceaf
                        ),
                        include_sus_df=include_sus_df,
                        include_pfpb=include_pfpb,
                        requested_intents=requested_intents,
                    ),
                )
            )

        return sends

    def _triage(self, state: AgentState) -> Command[str]:
        start = time.perf_counter()
        with trace_operation("agent.triagem"):
            triage = inspect_request_detailed(state["request"], self.guardrail)
            if triage.blocked_card is not None:
                card = _sanitizar_card_bloqueado(triage.blocked_card)
                alerta_emergencia = bool(triage.check and triage.check.alerta_emergencia)
                blocked_response = AgentResponse(
                    card=card,
                    primary_route="BLOQUEADO",
                    evidencias=[],
                    citacoes=[],
                    generation=GenerationMetadata(status="BLOQUEADO"),
                )
                return Command(
                    goto=END,
                    update={
                        "blocked": True,
                        "polaridade": triage.polaridade,
                        "alerta_emergencia": alerta_emergencia,
                        "categoria_emergencia": triage.categoria_emergencia,
                        "card": card,
                        "response": blocked_response,
                        "agent_trace": [
                            *_trace("triagem", start),
                            AgentTrace(
                                agent="sintetizador_cidadao",
                                elapsed_ms=0.0,
                                status="BLOQUEADO",
                            ),
                        ],
                    },
                )

            sanitized = AgentRequest.model_validate(
                sanitize_request(state["request"], self.guardrail).model_dump()
            )
            merge = self._planejar_zona2(sanitized)
            resolved_ra = (
                merge.territorio.ra_canonica if merge.territorio.status == "RA_RESOLVIDA" else None
            )
            conflict_warnings = tuple(c.mensagem for c in merge.conflict_details)
            disambiguation_candidates = tuple(
                dict.fromkeys(
                    cand
                    for item in merge.itens
                    if item.resolution.status == "AMBIGUO_DESAMBIGUACAO"
                    for cand in item.resolution.candidatos_desambiguacao
                )
            )
            sends = self._build_specialist_sends(
                sanitized=sanitized,
                merge=merge,
                now_utc=state.get("now_utc"),
            )
            return Command(
                goto=sends,
                update={
                    "request": sanitized,
                    "blocked": False,
                    "polaridade": triage.polaridade,
                    "alerta_emergencia": False,
                    "categoria_emergencia": None,
                    "sanitized_question": sanitized.pergunta_adicional or "",
                    "merge_result": merge,
                    "merged_items": merge.itens,
                    "input_conflict": merge.input_conflict,
                    "conflict_warnings": conflict_warnings,
                    "disambiguation_candidates": disambiguation_candidates,
                    "resolved_ra": resolved_ra,
                    "requested_intents": merge.intencoes,
                    "agent_trace": _trace("triagem", start),
                },
            )

    def _specialist_coverage(self, payload: CoverageSendPayload) -> dict[str, Any]:
        start = time.perf_counter()
        with trace_operation("agent.auditor_farmaceutico"):
            audit_req = AgentRequest.model_construct(
                regiao_administrativa=payload["regiao_administrativa"],
                tipo_prescritor=payload["tipo_prescritor"],
                data_emissao=payload["data_emissao"] or date.today(),
                itens=payload["itens_para_auditoria"],
                pergunta_adicional="",
            )
            result = self.auditor.executar_com_evidencias(audit_req, already_triaged=True)
            vtm_summaries = [
                {
                    "dcb": m.resolution.dcb_canonica,
                    "apresentacoes_padronizadas": [
                        f"{ap.dcb_name} {ap.concentration} ({ap.pharmaceutical_form})"
                        for ap in m.resolution.apresentacoes_padronizadas
                    ],
                    "resolution_status": m.resolution.status,
                }
                for m in payload["merged_items"]
                if m.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
                and m.resolution.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
            ]
            unresolved = [
                m.resolution.query_original
                for m in payload["merged_items"]
                if m.resolution.status == "NAO_RESOLVIDO"
            ]
            canonical_keys = tuple(
                sorted(
                    {
                        item.principio_ativo_dcb or item.medicamento_ou_exame
                        for item in result.card.itens_auditados
                    }
                )
            )
            outcome = SpecialistOutcome(
                specialist="specialist_coverage",
                status="OK" if (result.card.itens_auditados or vtm_summaries) else "EMPTY",
                intents_covered=("COBERTURA_E_ROTA",),
                payload={
                    "itens_auditados_count": len(result.card.itens_auditados),
                    "vtm_summaries": vtm_summaries,
                    "unresolved_items": unresolved,
                    "disambiguation_candidates": list(payload["disambiguation_candidates"]),
                    "input_conflict": payload["input_conflict"],
                },
                canonical_keys=canonical_keys,
            )
            return {
                "card": result.card,
                "audit_hits": list(result.evidences),
                "specialist_outcomes": [outcome],
                "agent_trace": _trace("auditor_farmaceutico", start),
            }

    def _specialist_norms(self, payload: NormsSendPayload) -> dict[str, Any]:
        start = time.perf_counter()
        with trace_operation("agent.consultor_normativo"):
            norm_req = AgentRequest.model_construct(
                regiao_administrativa=payload["regiao_administrativa"],
                tipo_prescritor="SUS",
                data_emissao=date.today(),
                itens=payload["itens_para_fallback"],
                pergunta_adicional=payload["sanitized_question"],
            )
            hits = consult_norms(
                norm_req,
                self._normative_retriever,
                top_k=payload["top_k"],
                skip_retrieval=payload["skip_retrieval"],
            )
            status: SpecialistStatus = (
                "SKIPPED" if payload["skip_retrieval"] else ("OK" if hits else "EMPTY")
            )
            covered: tuple[IntentType, ...] = (
                ("NORMAS_E_DOCUMENTOS",)
                if "NORMAS_E_DOCUMENTOS" in payload["requested_intents"]
                and not payload["skip_retrieval"]
                else ()
            )
            outcome = SpecialistOutcome(
                specialist="specialist_norms",
                status=status,
                intents_covered=covered,
                payload={"hits_count": len(hits), "chunk_ids": [h.chunk_id for h in hits]},
            )
            return {
                "normative_hits": hits,
                "specialist_outcomes": [outcome],
                "agent_trace": _trace("consultor_normativo", start),
            }

    def _specialist_stock(self, payload: StockSendPayload) -> dict[str, Any]:
        start = time.perf_counter()
        with trace_operation("agent.especialista_estoque"):
            outcome = executar_especialista_estoque(
                payload,
                pharmacy_stock_repo=self.pharmacy_stock_repo,
                ubs_stock_repo=self.ubs_stock_repo,
            )
            return {
                "specialist_outcomes": [outcome],
                "agent_trace": _trace("especialista_estoque", start, status=outcome.status),
            }

    def _specialist_territorial(self, payload: TerritorialSendPayload) -> dict[str, Any]:
        start = time.perf_counter()
        with trace_operation("agent.especialista_territorial"):
            outcome = executar_especialista_territorial(
                payload,
                pharmacy_stock_repo=self.pharmacy_stock_repo,
                pfpb_repo=self.pfpb_repo,
            )
            return {
                "specialist_outcomes": [outcome],
                "agent_trace": _trace("especialista_territorial", start, status=outcome.status),
            }

    def _aggregator_barrier(self, state: AgentState) -> dict[str, Any]:
        with trace_operation("agent.aggregator_barrier"):
            barrier = consolidar_barreira_agregadora(
                outcomes=list(state.get("specialist_outcomes", [])),
                requested_intents=state.get("requested_intents", ()),
                audit_hits=list(state.get("audit_hits", [])),
                normative_hits=list(state.get("normative_hits", [])),
                resolved_ra=state.get("resolved_ra"),
                input_conflict=bool(state.get("input_conflict", False)),
                conflict_warnings=state.get("conflict_warnings", ()),
            )
            return {"barrier": barrier}

    def _synthesize(self, state: AgentState) -> dict[str, Any]:
        start = time.perf_counter()
        with trace_operation("agent.sintetizador_cidadao"):
            gerador_efetivo = self.generator
            if (
                gerador_efetivo is not None
                and adaptador_usa_terceiro_externo(gerador_efetivo)
                and not state.get("autorizar_ia_externa", False)
            ):
                if state["strict"]:
                    raise GenerationFailure(
                        GenerationMetadata(
                            status="FALHA_PROVEDOR",
                            provider=getattr(gerador_efetivo, "provider", None),
                            model=getattr(gerador_efetivo, "model_name", None),
                            error_code="CONSENTIMENTO_IA_EXTERNA_NECESSARIO",
                        )
                    )
                gerador_efetivo = None

            response = synthesize(
                request=state["request"],
                card=state["card"],
                audit_hits=state.get("audit_hits", []),
                normative_hits=state.get("normative_hits", []),
                generator=gerador_efetivo,
                strict=state["strict"],
                public_context=self.public_context,
            )

            barrier = state.get("barrier")
            if barrier is not None and response.generation.status != "CONTEXTO_REJEITADO":
                response = self._enriquecer_resposta_com_barreira(
                    state=state,
                    response=response,
                    barrier=barrier,
                )

            return {
                "response": response,
                "agent_trace": _trace("sintetizador_cidadao", start),
            }

    @staticmethod
    def _enriquecer_resposta_com_barreira(
        *,
        state: AgentState,
        response: AgentResponse,
        barrier: AggregatorBarrierResult,
    ) -> AgentResponse:
        merge = state.get("merge_result")
        input_conflict = bool(state.get("input_conflict", False))
        conflict_warnings = state.get("conflict_warnings", ())
        disambiguation = state.get("disambiguation_candidates", ())
        merged_items = state.get("merged_items", ())
        tem_especialista_operacional = any(
            out.specialist in {"specialist_stock", "specialist_territorial"}
            for out in barrier.ordered_outcomes
        )
        tem_vtm_principio = any(
            m.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
            and m.resolution.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
            for m in merged_items
        )
        include_vtm_summary = (
            not state["request"].itens and not state.get("normative_hits", []) and tem_vtm_principio
        )
        unresolved_items = (
            tuple(
                m.resolution.query_original
                for m in merged_items
                if m.resolution.status == "NAO_RESOLVIDO" and m.original_structured is None
            )
            if tem_especialista_operacional
            else ()
        )
        precisa_enriquecer = (
            input_conflict
            or bool(disambiguation)
            or tem_especialista_operacional
            or bool(barrier.missing_intents)
            or include_vtm_summary
            or bool(unresolved_items)
        )
        if not precisa_enriquecer:
            return response

        linhas = _renderizar_resumo_operacional(
            barrier=barrier,
            merged_items=merged_items,
            conflict_warnings=conflict_warnings,
            disambiguation_candidates=disambiguation,
            unresolved_items=unresolved_items,
            include_vtm_summary=include_vtm_summary,
        )
        if not linhas:
            return response

        bloco_extra = "\n".join(linhas)
        ids_contexto = [h.chunk_id for h in response.evidencias]
        # Endereços e nomes institucionais oriundos exclusivamente dos catálogos públicos
        # verificados (SUS-DF, PFPB e InfoSaúde) não são PII pessoal do cidadão.
        texto_validacao = bloco_extra
        for out in barrier.ordered_outcomes:
            if out.specialist == "specialist_territorial":
                for u in (
                    *out.payload.get("sus_df", {}).get("unidades", []),
                    *out.payload.get("pfpb", {}).get("estabelecimentos", []),
                ):
                    for campo in ("address", "name"):
                        val = u.get(campo)
                        if isinstance(val, str) and val:
                            texto_validacao = texto_validacao.replace(val, "[CATALOGO_PUBLICO]")
            elif out.specialist == "specialist_stock":
                for entry in out.payload.get("entries", []):
                    for u in entry.get("unidades_com_registro", []):
                        unome = u.get("unidade")
                        if isinstance(unome, str) and unome:
                            texto_validacao = texto_validacao.replace(unome, "[UNIDADE_PUBLICA]")
        if not validar_saida(texto_validacao, ids_contexto).aprovada:
            return response

        adicional_atual = response.resposta_adicional
        if not adicional_atual or adicional_atual == NO_EVIDENCE:
            novo_adicional = bloco_extra
        else:
            novo_adicional = f"{adicional_atual}\n\n{bloco_extra}"

        stock_atendido = any(
            out.specialist == "specialist_stock" and out.status in {"OK", "STALE"}
            for out in barrier.ordered_outcomes
        )
        territorial_atendido = any(
            out.specialist == "specialist_territorial" and out.status in {"OK", "STALE"}
            for out in barrier.ordered_outcomes
        )
        operacional_atendido = stock_atendido or territorial_atendido
        territorio_nao_resolvido = any(
            out.payload.get("territorio_nao_resolvido") for out in barrier.ordered_outcomes
        )
        vtm_em_estoque = any(
            entry.get("presentation_confirmation_required")
            for out in barrier.ordered_outcomes
            if out.specialist == "specialist_stock"
            for entry in out.payload.get("entries", [])
        )

        novo_primary = response.primary_route
        novo_gen = response.generation
        if input_conflict and merge is not None and merge.suspend_specific_conclusions:
            novo_primary = (
                "ORIENTACAO_NORMATIVA" if state.get("normative_hits", []) else "CONFLITO_ENTRADA"
            )
        elif novo_primary == "NAO_PADRONIZADO":
            if disambiguation or vtm_em_estoque or include_vtm_summary:
                novo_primary = "AGUARDANDO_CONFIRMACAO"
            elif unresolved_items and not stock_atendido:
                novo_primary = "NAO_PADRONIZADO"
            elif operacional_atendido:
                if "REDE_PFPB" in barrier.requested_intents and territorial_atendido:
                    novo_primary = "FARMACIA_POPULAR"
                elif "UNIDADES_TERRITORIAIS" in barrier.requested_intents and territorial_atendido:
                    novo_primary = "ORIENTACAO_TERRITORIAL"
                elif "ESTOQUE_DISPONIBILIDADE" in barrier.requested_intents and stock_atendido:
                    novo_primary = "ESTOQUE_TEMPORAL"

        if novo_gen.status == "ABSTENCAO" and (
            operacional_atendido
            or input_conflict
            or disambiguation
            or include_vtm_summary
            or vtm_em_estoque
            or territorio_nao_resolvido
        ):
            novo_gen = novo_gen.model_copy(update={"status": "DETERMINISTICO"})

        return response.model_copy(
            update={
                "resposta_adicional": novo_adicional,
                "primary_route": novo_primary,
                "generation": novo_gen,
            }
        )
