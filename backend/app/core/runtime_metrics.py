"""Métricas operacionais sem PII e detecção automática de alertas/drift em memória."""

from __future__ import annotations

import logging
import math
import threading
from collections import deque
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger("app.observabilidade")

ALERT_FALLBACK_RATE_MAX = 0.20
ALERT_LLM_P95_MAX_MS = 8000.0
ALERT_5XX_RATE_MAX = 0.05
_MIN_LLM_FOR_FALLBACK_ALERT = 5
_MIN_HTTP_FOR_5XX_ALERT = 10


class LatencySummaryDTO(BaseModel):
    count: int = 0
    avg_ms: float = 0.0
    p95_ms: float = 0.0
    max_ms: float = 0.0


class DataFreshnessDTO(BaseModel):
    ceaf_stale_warning: bool | None = None
    ubs_stale_warning: bool | None = None


class RuntimeMetricsResponse(BaseModel):
    status: Literal["OK", "ALERTA"]
    alerts: list[str]
    http_requests_total: int
    http_2xx: int
    http_4xx: int
    http_5xx: int
    orchestrate_total: int
    generation_by_status: dict[str, int]
    fallback_used_total: int
    fallback_rate: float
    llm_latency_ms: LatencySummaryDTO
    multimodal_total: int
    multimodal_stt_latency_ms: LatencySummaryDTO
    data_freshness: DataFreshnessDTO
    thresholds: dict[str, float]


def _p95_ms(samples: list[float]) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _summarize_latencies(buf: deque[float]) -> LatencySummaryDTO:
    if not buf:
        return LatencySummaryDTO()
    samples = list(buf)
    return LatencySummaryDTO(
        count=len(samples),
        avg_ms=round(sum(samples) / len(samples), 2),
        p95_ms=_p95_ms(samples),
        max_ms=round(max(samples), 2),
    )


class _RuntimeMetricsStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.http_requests_total = 0
            self.http_2xx = 0
            self.http_4xx = 0
            self.http_5xx = 0
            self.orchestrate_total = 0
            self.generation_by_status: dict[str, int] = {}
            self.fallback_used_total = 0
            # Tentativas reais de LLM: vêm do sinal da rota, não do status, porque
            # SAIDA_REJEITADA também cobre o texto determinístico rejeitado.
            self.llm_attempts_total = 0
            self.llm_latencies: deque[float] = deque(maxlen=256)
            self.multimodal_total = 0
            self.stt_latencies: deque[float] = deque(maxlen=256)

    def record_http(self, status_code: int) -> None:
        with self._lock:
            self.http_requests_total += 1
            if 200 <= status_code < 300:
                self.http_2xx += 1
            elif 400 <= status_code < 500:
                self.http_4xx += 1
            elif status_code >= 500:
                self.http_5xx += 1

    def record_orchestrate(
        self,
        *,
        status: str | None,
        fallback_used: bool,
        latency_ms: float | None,
        uses_external_attempt: bool,
    ) -> None:
        with self._lock:
            self.orchestrate_total += 1
            if status:
                self.generation_by_status[status] = self.generation_by_status.get(status, 0) + 1
            if uses_external_attempt:
                self.llm_attempts_total += 1
                # Fallback do LLM só existe quando o LLM foi chamado.
                if fallback_used:
                    self.fallback_used_total += 1
                if latency_ms is not None and latency_ms > 0:
                    self.llm_latencies.append(float(latency_ms))

    def record_multimodal(self, *, stt_latency_ms: float | None) -> None:
        with self._lock:
            self.multimodal_total += 1
            if stt_latency_ms is not None and stt_latency_ms > 0:
                self.stt_latencies.append(float(stt_latency_ms))

    def snapshot(
        self,
        *,
        ceaf_stale_warning: bool | None = None,
        ubs_stale_warning: bool | None = None,
    ) -> RuntimeMetricsResponse:
        with self._lock:
            http_total = self.http_requests_total
            http_2xx = self.http_2xx
            http_4xx = self.http_4xx
            http_5xx = self.http_5xx
            orch_total = self.orchestrate_total
            by_status = dict(self.generation_by_status)
            fallback_total = self.fallback_used_total
            llm_attempts = self.llm_attempts_total
            llm_summary = _summarize_latencies(self.llm_latencies)
            mm_total = self.multimodal_total
            stt_summary = _summarize_latencies(self.stt_latencies)

        fallback_rate = round(fallback_total / llm_attempts, 4) if llm_attempts > 0 else 0.0
        error_5xx_rate = round(http_5xx / http_total, 4) if http_total > 0 else 0.0

        alerts: list[str] = []
        if llm_attempts >= _MIN_LLM_FOR_FALLBACK_ALERT and fallback_rate > ALERT_FALLBACK_RATE_MAX:
            alerts.append("FALLBACK_LLM_ALTO")
        if llm_summary.count > 0 and llm_summary.p95_ms > ALERT_LLM_P95_MAX_MS:
            alerts.append("LATENCIA_LLM_ACIMA_RNF04")
        if http_total >= _MIN_HTTP_FOR_5XX_ALERT and error_5xx_rate > ALERT_5XX_RATE_MAX:
            alerts.append("ERROS_5XX_ELEVADOS")
        if ceaf_stale_warning is True:
            alerts.append("DRIFT_FRESCOR_CEAF")
        if ubs_stale_warning is True:
            alerts.append("DRIFT_FRESCOR_UBS")

        if alerts:
            logger.warning("alerta_operacional_ativo", extra={"alerts": alerts})

        return RuntimeMetricsResponse(
            status="ALERTA" if alerts else "OK",
            alerts=alerts,
            http_requests_total=http_total,
            http_2xx=http_2xx,
            http_4xx=http_4xx,
            http_5xx=http_5xx,
            orchestrate_total=orch_total,
            generation_by_status=by_status,
            fallback_used_total=fallback_total,
            fallback_rate=fallback_rate,
            llm_latency_ms=llm_summary,
            multimodal_total=mm_total,
            multimodal_stt_latency_ms=stt_summary,
            data_freshness=DataFreshnessDTO(
                ceaf_stale_warning=ceaf_stale_warning,
                ubs_stale_warning=ubs_stale_warning,
            ),
            thresholds={
                "fallback_rate_max": ALERT_FALLBACK_RATE_MAX,
                "llm_p95_max_ms": ALERT_LLM_P95_MAX_MS,
                "http_5xx_rate_max": ALERT_5XX_RATE_MAX,
            },
        )


_STORE = _RuntimeMetricsStore()


def reset_runtime_metrics() -> None:
    _STORE.reset()


def record_http_request(status_code: int) -> None:
    _STORE.record_http(status_code)


def record_orchestrate_metrics(
    *,
    status: str | None,
    fallback_used: bool,
    latency_ms: float | None,
    uses_external_attempt: bool,
) -> None:
    _STORE.record_orchestrate(
        status=status,
        fallback_used=fallback_used,
        latency_ms=latency_ms,
        uses_external_attempt=uses_external_attempt,
    )


def record_multimodal_metrics(*, stt_latency_ms: float | None) -> None:
    _STORE.record_multimodal(stt_latency_ms=stt_latency_ms)


def get_runtime_metrics_snapshot(
    *,
    ceaf_stale_warning: bool | None = None,
    ubs_stale_warning: bool | None = None,
) -> RuntimeMetricsResponse:
    return _STORE.snapshot(
        ceaf_stale_warning=ceaf_stale_warning,
        ubs_stale_warning=ubs_stale_warning,
    )
