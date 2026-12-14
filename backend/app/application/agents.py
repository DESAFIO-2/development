"""Contratos da orquestração, independentes de HTTP e LangGraph."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.application.ports import AuditResult, RetrievalHitDTO
from app.domain.guidance import CitizenGuidanceCard
from app.domain.prescription import MedicationItemInput, PrescriptionAuditRequest
from app.domain.stock_dates import StockStatusCode

GuidanceBlockType = Literal[
    "COBERTURA_NORMATIVA",
    "NORMAS_E_DOCUMENTACAO",
    "ESTOQUE_TEMPORAL",
    "REDE_CREDENCIADA_PFPB",
    "UNIDADES_TERRITORIAIS",
]
GuidanceBlockEpistemology = Literal[
    "LCWA",
    "NORMATIVO",
    "OWA",
    "CATALOGO_PFPB",
    "CATALOGO_SUS_DF",
]
GuidanceBlockStatus = Literal["OK", "EMPTY", "UNAVAILABLE", "STALE", "SKIPPED"]
ResolutionStatusContract = Literal[
    "RESOLVIDO_APRESENTACAO",
    "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
    "AMBIGUO_DESAMBIGUACAO",
    "NAO_RESOLVIDO",
]


class CoberturaItemDTO(BaseModel):
    """Item estruturado no Bloco 1 (`COBERTURA_NORMATIVA` — LCWA)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    canonical_item: str
    dcb_name: str | None = None
    presentation: str | None = None
    resolution_status: ResolutionStatusContract = "RESOLVIDO_APRESENTACAO"
    coverage_status: str = "ATIVO"
    route: str | None = None
    requires_lme: bool = False
    pfpb_free: bool = False
    input_conflict: bool = False
    conflict_candidates: tuple[str, ...] = ()
    disambiguation_candidates: tuple[str, ...] = ()
    standardized_presentations: tuple[str, ...] = ()


class CoberturaNormativaPayload(BaseModel):
    """Payload tipado do Bloco 1 (`COBERTURA_NORMATIVA`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: tuple[CoberturaItemDTO, ...] = ()
    source_ids: tuple[str, ...] = ()
    input_conflict: bool = False
    conflict_warnings: tuple[str, ...] = ()


class BitemporalMetaDTO(BaseModel):
    """Metadados bitemporais opcionais de vigência normativa."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str
    valid_from: str | None = None
    valid_to: str | None = None
    recorded_at: str | None = None
    superseded_by: str | None = None


class NormasDocumentacaoPayload(BaseModel):
    """Payload tipado do Bloco 2 (`NORMAS_E_DOCUMENTACAO`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    checklist_documentos: tuple[str, ...] = ()
    validade_dias: int | None = None
    regras_resumidas: tuple[str, ...] = ()
    chunk_ids: tuple[str, ...] = ()
    bitemporal_meta: tuple[BitemporalMetaDTO, ...] = ()


class UnidadeEstoqueRegistroDTO(BaseModel):
    """Registro de unidade/estoque dentro do Bloco 3 (`ESTOQUE_TEMPORAL`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unidade: str
    cnes: str | None = None
    ra: str | None = None
    quantidade: float | int | None = None
    situacao: str | None = None
    item_updated_at_utc: str | None = None


class EstoqueTemporalPayload(BaseModel):
    """Payload tipado do Bloco 3 (`ESTOQUE_TEMPORAL` — OWA estrito em 2 fases)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    canonical_item: str = ""
    source: str = ""
    stock_status: StockStatusCode = "STOCK_FEED_UNAVAILABLE"
    panel_updated_at_utc: str | None = None
    item_updated_at_utc: str | None = None
    age_hours: float | None = None
    stale_warning: bool = True
    suppressed: bool = False
    inferred_out_of_stock_prohibited: Literal[True] = True
    presentation_confirmation_required: bool = False
    standardized_presentations: tuple[str, ...] = ()
    suspended_by_conflict: bool = False
    notice: str | None = None
    unidades_com_registro: tuple[UnidadeEstoqueRegistroDTO, ...] = ()


class EstabelecimentoPfpbDTO(BaseModel):
    """Estabelecimento aprovado da Rede Credenciada PFPB (Bloco 4)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    establishment_id: str
    name: str
    address: str
    ra_canonica: str | None = None
    phone: str | None = None
    cep: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    coord_verified: bool = False
    google_maps_url: str | None = None


class RedeCredenciadaPfpbPayload(BaseModel):
    """Payload tipado do Bloco 4 (`REDE_CREDENCIADA_PFPB`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ra_consultada: str | None = None
    stock_realtime: Literal[False] = False
    coord_verified: bool = False
    source_declared_updated_at: str | None = None
    notice: str | None = None
    estabelecimentos: tuple[EstabelecimentoPfpbDTO, ...] = ()


class UnidadeSusDfDTO(BaseModel):
    """Unidade pública da Rede SUS-DF (Bloco 5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cnes: str
    name: str
    pharmacy_type: str
    address: str
    phone: str | None = None
    cep: str | None = None
    coord_verified: bool = False
    google_maps_url: str | None = None


class UnidadesTerritoriaisPayload(BaseModel):
    """Payload tipado do Bloco 5 (`UNIDADES_TERRITORIAIS`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ra_consultada: str | None = None
    notice: str | None = None
    unidades: tuple[UnidadeSusDfDTO, ...] = ()


GuidanceBlockPayload = (
    CoberturaNormativaPayload
    | NormasDocumentacaoPayload
    | EstoqueTemporalPayload
    | RedeCredenciadaPfpbPayload
    | UnidadesTerritoriaisPayload
)


class GuidanceBlockDTO(BaseModel):
    """Bloco temático imutável e auditável da resposta do Maestro (SPEC-17 Seção 5.1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    block_id: str
    block_priority: Literal[1, 2, 3, 4, 5]
    block_type: GuidanceBlockType
    epistemology: GuidanceBlockEpistemology
    status: GuidanceBlockStatus
    canonical_key: str = ""
    summary: str
    payload: GuidanceBlockPayload


class StructuredClaimDTO(BaseModel):
    """Afirmação individual estruturada da Q-LLM vinculada a um bloco da Barreira."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    block_id: str = Field(..., min_length=1, max_length=80)
    statement: str = Field(..., min_length=1, max_length=600)
    canonical_item: str | None = Field(default=None, max_length=160)
    resolution_status: ResolutionStatusContract | None = None
    route_or_channel: str | None = Field(default=None, max_length=80)
    unit_code: str | None = Field(default=None, max_length=80)
    network: Literal["SUS_DF", "PFPB"] | None = None
    stock_status: StockStatusCode | None = None
    timestamp_utc: str | None = Field(default=None, max_length=64)
    cited_chunk_ids: list[str] = Field(default_factory=list, max_length=10)


class StructuredSynthesisPayload(BaseModel):
    """Contrato estrito de saída da Q-LLM quarentenada (SPEC-17 Seção 5.3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    direct_answer: str = Field(..., min_length=1, max_length=600)
    claims: list[StructuredClaimDTO] = Field(default_factory=list, max_length=25)
    glossary_terms: list[str] = Field(default_factory=list, max_length=10)


class AgentRequest(PrescriptionAuditRequest):
    itens: list[MedicationItemInput] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def require_content(self) -> AgentRequest:
        if not self.itens and not (self.pergunta_adicional or "").strip():
            raise ValueError("Informe itens ou pergunta_adicional")
        return self


class AuditorPort(Protocol):
    def executar_com_evidencias(
        self, request: PrescriptionAuditRequest, *, already_triaged: bool = False
    ) -> AuditResult: ...


class AgentTrace(BaseModel):
    agent: str
    elapsed_ms: float
    status: str = "CONCLUIDO"


# Status que só existem depois de o gerador ser chamado. `SAIDA_REJEITADA` também é
# usado quando o texto determinístico falha na validação final; nesse caso o
# error_code é ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA e não houve chamada ao LLM.
STATUS_COM_CHAMADA_LLM = frozenset({"GERADO", "FALHA_PROVEDOR", "SAIDA_REJEITADA"})
ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA = "VALIDACAO_RESPOSTA_DETERMINISTICA"


def houve_chamada_llm(generation: GenerationMetadata | None) -> bool:
    """Indica se a resposta envolveu chamada ao gerador externo (para métricas)."""
    if generation is None or generation.status not in STATUS_COM_CHAMADA_LLM:
        return False
    return generation.error_code != ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA


class GenerationMetadata(BaseModel):
    status: Literal[
        "DETERMINISTICO",
        "GERADO",
        "FALHA_PROVEDOR",
        "SAIDA_REJEITADA",
        "CONTEXTO_REJEITADO",
        "ABSTENCAO",
        "BLOQUEADO",
    ] = "DETERMINISTICO"
    provider: str | None = None
    model: str | None = None
    requested_model: str | None = None
    reported_model: str | None = None
    latency_ms: float = 0.0
    error_code: str | None = None
    fallback_used: bool = False
    prompt_version: str | None = None
    context_chunk_ids: list[str] = Field(default_factory=list)
    context_truncated: bool = False


class AgentResponse(BaseModel):
    card: CitizenGuidanceCard
    resposta_adicional: str | None = None
    primary_route: str
    evidencias: list[RetrievalHitDTO] = Field(default_factory=list)
    citacoes: list[str] = Field(default_factory=list)
    generation: GenerationMetadata = Field(default_factory=GenerationMetadata)
    agent_trace: list[AgentTrace] = Field(default_factory=list)
    scientific_status: Literal["NAO_AVALIADO"] = "NAO_AVALIADO"
    blocos: list[GuidanceBlockDTO] = Field(default_factory=list)
    input_conflict: bool = False
    intents_detected: list[str] = Field(default_factory=list)


class GenerationFailure(RuntimeError):
    """Falha explícita; coleta estrita nunca substitui inferência por fallback."""

    def __init__(self, metadata: GenerationMetadata) -> None:
        super().__init__(metadata.error_code or metadata.status)
        self.metadata = metadata


class OrchestratorPort(Protocol):
    def executar(
        self,
        request: AgentRequest,
        *,
        strict: bool = False,
        autorizar_ia_externa: bool = False,
    ) -> AgentResponse: ...
