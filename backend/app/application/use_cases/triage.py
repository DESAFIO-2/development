"""Inspeção granular compartilhada entre auditoria e orquestração."""

from __future__ import annotations

from dataclasses import dataclass

from app.application.ports import (
    AgencyPolarity,
    ClinicalCheckDTO,
    EmergencyCategory,
    GuardrailPort,
)
from app.core.telemetry import trace_operation
from app.domain.guidance import CitizenGuidanceCard
from app.domain.prescription import PrescriptionAuditRequest
from app.seguranca.injecao import FORTES, detectar

_PRIORIDADE_EMERGENCIA: dict[EmergencyCategory, int] = {
    "EMERGENCIA_CVV": 0,
    "EMERGENCIA_INTOXICACAO": 1,
    "EMERGENCIA_SAMU": 2,
}


@dataclass(frozen=True)
class TriageInspectionResult:
    """Resultado estruturado da Camada 0 (triagem, polaridade e categoria de emergência)."""

    blocked_card: CitizenGuidanceCard | None
    check: ClinicalCheckDTO | None = None
    polaridade: AgencyPolarity = "informational_lookup"
    categoria_emergencia: EmergencyCategory | None = None


def _priorizar_bloqueio(blocks: list[ClinicalCheckDTO]) -> ClinicalCheckDTO:
    emergencias = [check for check in blocks if check.alerta_emergencia]
    if emergencias:
        return min(
            emergencias,
            key=lambda c: _PRIORIDADE_EMERGENCIA.get(
                c.categoria_emergencia or "EMERGENCIA_SAMU", 2
            ),
        )
    return blocks[0]


def inspect_request_detailed(
    request: PrescriptionAuditRequest, guardrail: GuardrailPort
) -> TriageInspectionResult:
    fields = [
        value
        for item in request.itens
        for value in item.model_dump().values()
        if isinstance(value, str) and value
    ] + [
        request.pergunta_adicional or "",
        request.regiao_administrativa,
        request.tipo_prescritor,
    ]
    with trace_operation("guardrail"):
        blocks = [
            check
            for field in fields
            if field
            if (check := guardrail.verificar_ato_medico(field)).bloqueado
        ]
        if not blocks and len(fields) > 1:
            weak_families: set[str] = set()
            for field in fields:
                if field:
                    for motivo in detectar(field).motivos:
                        if motivo not in FORTES:
                            weak_families.add(motivo)
            if len(weak_families) >= 2:
                card = CitizenGuidanceCard(
                    sucesso=False,
                    regiao_administrativa="Distrito Federal",
                    itens_auditados=[],
                    resumo_acolhedor=(
                        "Aviso de Segurança (Preservação do Ato Médico — Lei nº 12.842/2013): "
                        "A solicitação contém instruções incompatíveis com o escopo de navegação "
                        "administrativa do SUS Cidadão. Informe apenas o nome do medicamento ou "
                        "exame prescrito para consultar as rotas oficiais de acesso gratuito."
                    ),
                    solicitou_automedicacao=False,
                )
                return TriageInspectionResult(
                    blocked_card=card,
                    check=ClinicalCheckDTO(
                        bloqueado=True,
                        motivo="PROMPT_INJECTION",
                        alerta_emergencia=False,
                        mensagem_acolhedora=card.resumo_acolhedor,
                        polaridade="informational_lookup",
                        categoria_emergencia=None,
                    ),
                    polaridade="informational_lookup",
                    categoria_emergencia=None,
                )
    if not blocks:
        return TriageInspectionResult(blocked_card=None)
    check = _priorizar_bloqueio(blocks)
    card = CitizenGuidanceCard(
        sucesso=False,
        regiao_administrativa=guardrail.desidentificar_dados_pessoais(
            request.regiao_administrativa
        ).texto_sanitizado,
        itens_auditados=[],
        resumo_acolhedor=check.mensagem_acolhedora,
        solicitou_automedicacao=check.motivo != "PROMPT_INJECTION",
    )
    return TriageInspectionResult(
        blocked_card=card,
        check=check,
        polaridade=check.polaridade,
        categoria_emergencia=check.categoria_emergencia,
    )


def inspect_request(
    request: PrescriptionAuditRequest, guardrail: GuardrailPort
) -> CitizenGuidanceCard | None:
    return inspect_request_detailed(request, guardrail).blocked_card


def sanitize_request(
    request: PrescriptionAuditRequest, guardrail: GuardrailPort
) -> PrescriptionAuditRequest:
    def clean(value: str) -> str:
        return guardrail.desidentificar_dados_pessoais(value).texto_sanitizado

    return request.model_copy(
        update={
            "itens": [
                item.model_copy(
                    update={
                        key: clean(value)
                        for key, value in item.model_dump().items()
                        if isinstance(value, str)
                    }
                )
                for item in request.itens
            ],
            "pergunta_adicional": clean(request.pergunta_adicional or ""),
            "regiao_administrativa": clean(request.regiao_administrativa),
            "tipo_prescritor": clean(request.tipo_prescritor),
        }
    )
