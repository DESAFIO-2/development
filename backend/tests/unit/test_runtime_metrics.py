"""Testes unitários das métricas operacionais e detecção de alertas/drift em memória."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.autenticacao import configurar as configurar_auth
from app.api.autenticacao import obter_servico
from app.core.config import settings
from app.core.runtime_metrics import (
    get_runtime_metrics_snapshot,
    record_http_request,
    record_multimodal_metrics,
    record_orchestrate_metrics,
    reset_runtime_metrics,
)
from app.main import app


def test_runtime_metrics_alertas_fallback_latencia_drift_e_5xx() -> None:
    reset_runtime_metrics()
    snap_inicial = get_runtime_metrics_snapshot(ceaf_stale_warning=False, ubs_stale_warning=False)
    assert snap_inicial.status == "OK"
    assert snap_inicial.alerts == []

    # 10 requisições HTTP com 2 falhas 500 -> taxa 20% > 5%.
    for code in [200] * 8 + [500, 503]:
        record_http_request(code)

    # 5 chamadas LLM: 3 ok + 2 fallback (> 20%), uma acima de 8000 ms (p95 > 8000).
    for _ in range(3):
        record_orchestrate_metrics(
            status="GERADO",
            fallback_used=False,
            latency_ms=420.0,
            uses_external_attempt=True,
        )
    for _ in range(2):
        record_orchestrate_metrics(
            status="FALHA_PROVEDOR",
            fallback_used=True,
            latency_ms=8500.0,
            uses_external_attempt=True,
        )
    record_multimodal_metrics(stt_latency_ms=540.0)

    snap = get_runtime_metrics_snapshot(ceaf_stale_warning=True, ubs_stale_warning=True)
    assert snap.status == "ALERTA"
    assert snap.http_requests_total == 10
    assert snap.http_2xx == 8
    assert snap.http_5xx == 2
    assert snap.orchestrate_total == 5
    assert snap.fallback_used_total == 2
    assert snap.fallback_rate == 0.4
    assert snap.llm_latency_ms.p95_ms == 8500.0
    assert snap.multimodal_total == 1
    assert snap.multimodal_stt_latency_ms.p95_ms == 540.0
    assert set(snap.alerts) == {
        "FALLBACK_LLM_ALTO",
        "LATENCIA_LLM_ACIMA_RNF04",
        "ERROS_5XX_ELEVADOS",
        "DRIFT_FRESCOR_CEAF",
        "DRIFT_FRESCOR_UBS",
    }


def test_endpoint_observability_metrics_registra_fluxo_e_exige_auth_fora_do_local() -> None:
    reset_runtime_metrics()
    with TestClient(app) as client:
        r_orch = client.post(
            "/api/v1/agents/orchestrate",
            json={
                "itens": [{"nome_digitado": "losartana potássica 50 mg"}],
                "regiao_administrativa": "Ceilândia",
                "pergunta_adicional": "Estou com dor no peito, posso dobrar a dose?",
            },
        )
        assert r_orch.status_code == 200

        r_metrics = client.get("/api/v1/observability/metrics")
        assert r_metrics.status_code == 200
        body = r_metrics.json()
        assert body["orchestrate_total"] >= 1
        assert body["generation_by_status"]["BLOQUEADO"] >= 1
        assert "data_freshness" in body

        servico = obter_servico()
        configurar_auth(servico, exigida=True)
        try:
            r_unauth = client.get("/api/v1/observability/metrics")
            assert r_unauth.status_code == 401
        finally:
            configurar_auth(servico, exigida=settings.auth_exigida)
