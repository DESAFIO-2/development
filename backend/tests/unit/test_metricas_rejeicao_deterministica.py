"""Rejeição do texto determinístico não é tentativa de LLM nas métricas operacionais."""

from __future__ import annotations

from app.application.agents import (
    ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA,
    AgentRequest,
    GenerationMetadata,
    houve_chamada_llm,
)
from app.application.use_cases.synthesize_guidance import synthesize
from app.core.runtime_metrics import (
    get_runtime_metrics_snapshot,
    record_orchestrate_metrics,
    reset_runtime_metrics,
)
from app.domain.guidance import CitizenGuidanceCard


def _sintese_deterministica_rejeitada() -> GenerationMetadata:
    # Sem gerador e com posologia no cartão: a validação final rejeita o texto
    # determinístico sem que nenhum LLM tenha sido chamado.
    resposta = synthesize(
        request=AgentRequest(pergunta_adicional="Onde retiro meu remédio?"),
        card=CitizenGuidanceCard(
            sucesso=True,
            regiao_administrativa="Distrito Federal",
            itens_auditados=[],
            resumo_acolhedor="Tome 2 comprimidos a cada 8 horas.",
        ),
        audit_hits=[],
        normative_hits=[],
        generator=None,
        strict=False,
    )
    return resposta.generation


def test_rejeicao_sem_gerador_usa_codigo_deterministico() -> None:
    gen = _sintese_deterministica_rejeitada()
    assert gen.status == "SAIDA_REJEITADA"
    assert gen.fallback_used is True
    assert gen.error_code == ERRO_VALIDACAO_RESPOSTA_DETERMINISTICA
    assert not houve_chamada_llm(gen)


def test_houve_chamada_llm_por_status_e_codigo() -> None:
    assert houve_chamada_llm(GenerationMetadata(status="GERADO"))
    assert houve_chamada_llm(GenerationMetadata(status="FALHA_PROVEDOR"))
    assert houve_chamada_llm(
        GenerationMetadata(status="SAIDA_REJEITADA", error_code="VALIDACAO_RESPOSTA_FINAL")
    )
    assert not houve_chamada_llm(None)
    assert not houve_chamada_llm(GenerationMetadata(status="DETERMINISTICO"))
    assert not houve_chamada_llm(GenerationMetadata(status="BLOQUEADO"))


def test_rejeicoes_deterministicas_nao_disparam_alerta_de_fallback_llm() -> None:
    reset_runtime_metrics()
    gen = _sintese_deterministica_rejeitada()
    for _ in range(20):
        record_orchestrate_metrics(
            status=gen.status,
            fallback_used=gen.fallback_used,
            latency_ms=gen.latency_ms,
            uses_external_attempt=houve_chamada_llm(gen),
        )
    snap = get_runtime_metrics_snapshot(ceaf_stale_warning=False, ubs_stale_warning=False)
    assert snap.orchestrate_total == 20
    assert snap.generation_by_status == {"SAIDA_REJEITADA": 20}
    assert snap.fallback_used_total == 0
    assert snap.fallback_rate == 0.0
    assert "FALLBACK_LLM_ALTO" not in snap.alerts
    reset_runtime_metrics()
