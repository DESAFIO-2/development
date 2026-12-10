"""Container de composição de serviços da API (inicializado no lifespan)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache

from app.agents.orchestrator import LangGraphOrchestrator
from app.application.agents import OrchestratorPort
from app.application.catalog_labels import medication_labels
from app.application.cep_lookup import ResolveCepToUbsUseCase
from app.application.evidence import literal_hit
from app.application.multimodal import AudioTranscriberPort, PDFExtractorPort
from app.application.ports import (
    EvidenceRepositoryPort,
    GeneratorPort,
    GuardrailPort,
    RetrievalHitDTO,
)
from app.application.use_cases.audit_prescription import AuditPrescriptionUseCase
from app.application.use_cases.process_multimodal import ProcessMultimodalUseCase
from app.core.config import settings
from app.core.politica_llm import validar_politica_llm, validar_politica_stt
from app.guardrails.adapter import LocalGuardrailAdapter
from app.guardrails.clinical import ClinicalGuardrail
from app.infrastructure.external.cep_client import HttpxCepProvider
from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS, build_generator
from app.infrastructure.multimodal import PyPDFDigitalExtractor, build_audio_transcriber
from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.infrastructure.persistence.repositories.evidence_chunk_repository import (
    LocalEvidenceChunkRepository,
)
from app.infrastructure.persistence.repositories.normative_chunk_repository import (
    LocalNormativeChunkRepository,
)
from app.infrastructure.persistence.repositories.pfpb_repository import LocalPfpbRepository
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.public_units_catalog import carregar_catalogo_ubs
from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository
from app.retrieval.complementary_retriever import ComplementaryLexicalRetriever
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.tabular_matcher import TabularDCBMatcher
from app.seguranca.contexto import PublicContextRegistry, build_public_context

logger = logging.getLogger("app.container")


@dataclass(frozen=True)
class ServiceContainer:
    medication_repo: LocalCanonicalMedicationRepository
    chunk_repo: LocalNormativeChunkRepository
    evidence_chunk_repo: EvidenceRepositoryPort
    tabular_matcher: TabularDCBMatcher
    hybrid_retriever: HybridRetriever
    guardrail: GuardrailPort
    audit_use_case: AuditPrescriptionUseCase
    agents: OrchestratorPort
    public_context: PublicContextRegistry
    pdf_extractor: PDFExtractorPort
    audio_transcriber: AudioTranscriberPort | None
    multimodal_use_case: ProcessMultimodalUseCase
    pharmacy_stock_repo: LocalPharmacyStockRepository | None = None
    pfpb_repo: LocalPfpbRepository | None = None
    ubs_stock_repo: LocalUbsStockRepository | None = None
    complementary_retriever: ComplementaryLexicalRetriever | None = None


_cached_services: ServiceContainer | None = None


def build_services() -> ServiceContainer:
    """Instancia repositórios, matcher único e caso de uso principal."""
    # Antes de carregar o corpus: fora do local, geração por LLM exige declarações
    # explícitas (app/core/politica_llm.py). Falha na subida, não no primeiro pedido.
    validar_politica_llm(settings)
    validar_politica_stt(settings)
    medication_repo = LocalCanonicalMedicationRepository()
    chunk_repo = LocalNormativeChunkRepository()
    evidence_chunk_repo = LocalEvidenceChunkRepository()
    medications = medication_repo.listar_todos()
    # Falha fechado se o catálogo anunciar ocorrências sem evidência no pacote.
    evidence_chunk_repo.buscar_por_occurrence_ids(
        tuple(oid for med in medications for oid in med.occurrence_ids)
    )
    chunks = chunk_repo.listar_todos()
    tabular_matcher = TabularDCBMatcher(medications)
    hybrid_retriever = HybridRetriever(
        medications=medications,
        chunks=chunks,
        tabular_matcher=tabular_matcher,
    )
    guardrail = LocalGuardrailAdapter(
        clinical=ClinicalGuardrail(
            label for med in medications for label in (*medication_labels(med), med.concentration)
        )
    )
    complementares = (
        ComplementaryLexicalRetriever.carregar(settings.data_processed_dir)
        if settings.complementary_retriever_enabled
        else None
    )
    public_context = build_public_context(
        [
            *(complementares.evidencias_publicas() if complementares else []),
            *(literal_hit(e) for e in evidence_chunk_repo.listar_todos()),
            *(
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
            ),
        ],
        catalog_texts=(channel for med in medications for channel in med.df_channels),
    )
    audit_use_case = AuditPrescriptionUseCase(
        medication_repo=medication_repo,
        retriever=hybrid_retriever,
        guardrail=guardrail,
        tabular_matcher=tabular_matcher,
        public_context=public_context,
    )
    agents_auditor = AuditPrescriptionUseCase(
        medication_repo=medication_repo,
        retriever=hybrid_retriever,
        guardrail=guardrail,
        tabular_matcher=tabular_matcher,
        evidence_repo=evidence_chunk_repo,
        public_context=public_context,
    )
    generator = None
    if settings.agents_provider != "deterministic":
        agents_model = settings.resolver_agents_model()
        if not agents_model:
            raise ValueError("APP_AGENTS_MODEL é obrigatório para geração")
        generator = build_generator(
            settings.agents_provider,
            model_name=agents_model,
            timeout_seconds=settings.agents_timeout_seconds,
            prompt_version=PROMPT_VERSION_QLLM_BLOCOS,
            skip_input_guardrail=True,
            # Teto diário só para o provedor pago; Ollama local não tem custo por chamada.
            cota_diaria=(
                settings.gemini_cota_diaria if settings.agents_provider == "gemini" else None
            ),
            provedor_externo=(
                not settings.agents_local_verificado
                if settings.agents_provider == "ollama"
                else True
            ),
            api_key=(
                settings.groq_api_key.get_secret_value()
                if settings.agents_provider == "groq"
                else settings.google_api_key.get_secret_value()
                if settings.agents_provider == "gemini"
                else None
            ),
        )
    pharmacy_stock_repo = LocalPharmacyStockRepository()
    pfpb_repo = LocalPfpbRepository()
    ubs_stock_repo = LocalUbsStockRepository()
    agents = LangGraphOrchestrator(
        auditor=agents_auditor,
        guardrail=guardrail,
        retriever=hybrid_retriever,
        generator=generator,
        public_context=public_context,
        pharmacy_stock_repo=pharmacy_stock_repo,
        pfpb_repo=pfpb_repo,
        ubs_stock_repo=ubs_stock_repo,
        complementary_retriever=complementares,
        tabular_matcher=tabular_matcher,
    )
    pdf_extractor = PyPDFDigitalExtractor()
    stt_model = settings.resolver_stt_model()
    stt_externo = (
        False
        if settings.stt_provider in {"disabled", "faster_whisper"}
        else (
            not settings.stt_local_verificado if settings.stt_provider == "whisper_http" else True
        )
    )
    if (
        settings.stt_provider == "groq_whisper"
        and not settings.groq_api_key.get_secret_value().strip()
    ):
        logger.warning("stt_groq_sem_chave", extra={"provedor": "groq_whisper"})
    audio_transcriber = build_audio_transcriber(
        settings.stt_provider,
        model_name=stt_model,
        base_url=settings.stt_base_url,
        timeout_seconds=settings.stt_timeout_seconds,
        # Fora do local, nada de baixar modelo em execução (OWASP LLM04).
        permitir_download=settings.ambiente_local,
        provedor_externo=stt_externo,
        api_key=(
            settings.groq_api_key.get_secret_value()
            if settings.stt_provider == "groq_whisper"
            else None
        ),
    )
    multimodal_use_case = ProcessMultimodalUseCase(
        orchestrator=agents,
        guardrail=guardrail,
        tabular_matcher=tabular_matcher,
        medication_repo=medication_repo,
        retriever=hybrid_retriever,
        pdf_extractor=pdf_extractor,
        audio_transcriber=audio_transcriber,
    )
    return ServiceContainer(
        medication_repo=medication_repo,
        chunk_repo=chunk_repo,
        evidence_chunk_repo=evidence_chunk_repo,
        tabular_matcher=tabular_matcher,
        hybrid_retriever=hybrid_retriever,
        guardrail=guardrail,
        audit_use_case=audit_use_case,
        agents=agents,
        public_context=public_context,
        pdf_extractor=pdf_extractor,
        audio_transcriber=audio_transcriber,
        multimodal_use_case=multimodal_use_case,
        pharmacy_stock_repo=pharmacy_stock_repo,
        pfpb_repo=pfpb_repo,
        ubs_stock_repo=ubs_stock_repo,
        complementary_retriever=complementares,
    )


def build_orchestrator(
    services: ServiceContainer, generator: GeneratorPort | None
) -> LangGraphOrchestrator:
    """Compõe o grafo de agentes com um gerador específico sobre o container existente."""
    auditor = AuditPrescriptionUseCase(
        medication_repo=services.medication_repo,
        retriever=services.hybrid_retriever,
        guardrail=services.guardrail,
        tabular_matcher=services.tabular_matcher,
        evidence_repo=services.evidence_chunk_repo,
        public_context=services.public_context,
    )
    return LangGraphOrchestrator(
        auditor=auditor,
        guardrail=services.guardrail,
        retriever=services.hybrid_retriever,
        generator=generator,
        public_context=services.public_context,
        pharmacy_stock_repo=services.pharmacy_stock_repo,
        pfpb_repo=services.pfpb_repo,
        ubs_stock_repo=services.ubs_stock_repo,
        complementary_retriever=services.complementary_retriever,
        tabular_matcher=services.tabular_matcher,
    )


def build_multimodal_use_case(
    services: ServiceContainer,
    *,
    orchestrator: OrchestratorPort | None = None,
    audio_transcriber: AudioTranscriberPort | None = None,
) -> ProcessMultimodalUseCase:
    """Compõe o caso de uso multimodal reaproveitando o catálogo e o matcher do container."""
    return ProcessMultimodalUseCase(
        orchestrator=orchestrator or services.agents,
        guardrail=services.guardrail,
        tabular_matcher=services.tabular_matcher,
        medication_repo=services.medication_repo,
        retriever=services.hybrid_retriever,
        pdf_extractor=services.pdf_extractor,
        audio_transcriber=audio_transcriber,
    )


def set_services(container: ServiceContainer | None) -> None:
    global _cached_services
    _cached_services = container


def get_services() -> ServiceContainer:
    """Retorna o container aquecido no lifespan ou inicializa sob demanda (ex.: TestClient)."""
    global _cached_services
    if _cached_services is None:
        _cached_services = build_services()
    return _cached_services


@lru_cache(maxsize=1)
def get_cep_lookup() -> ResolveCepToUbsUseCase:
    return ResolveCepToUbsUseCase(carregar_catalogo_ubs(), HttpxCepProvider())
