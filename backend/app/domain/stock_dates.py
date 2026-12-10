"""Datas de posição do estoque público e epistemologia OWA em 2 fases (SPEC-17 Seção 4)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

_BRT_TZ = ZoneInfo("America/Sao_Paulo")

FRESH_WINDOW_HOURS: float = 8.0
STALE_WINDOW_HOURS: float = 24.0

StockStatusCode = Literal[
    "STOCK_FEED_UNAVAILABLE",
    "POSITIVE_SNAPSHOT_FRESH",
    "POSITIVE_SNAPSHOT_STALE",
    "EXPLICIT_ZERO_FRESH",
    "NOT_IN_PARTIAL_SNAPSHOT_OWA",
]


@dataclass(frozen=True)
class StockOwaEvaluation:
    """Resultado auditável da classificação OWA de estoque em 2 fases."""

    stock_status: StockStatusCode
    panel_updated_at_utc: str | None
    item_updated_at_utc: str | None
    age_hours: float | None
    panel_age_hours: float | None
    stale_warning: bool
    suppressed: bool
    inferred_out_of_stock_prohibited: bool = True
    motivo: str = ""


def parse_source_timestamp_utc(raw_value: Any) -> datetime | None:
    """Converte timestamp da fonte InfoSaúde-DF (BRT/ISO/epoch) para UTC sem fabricar data atual."""
    if raw_value is None or isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, datetime):
        dt = raw_value if raw_value.tzinfo is not None else raw_value.replace(tzinfo=_BRT_TZ)
        return dt.astimezone(UTC)
    if isinstance(raw_value, int | float):
        if not math.isfinite(raw_value) or raw_value <= 0:
            return None
        seconds = raw_value / 1000.0 if abs(raw_value) >= 1e11 else float(raw_value)
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(raw_value).strip()
    if not text:
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=_BRT_TZ).astimezone(UTC)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_BRT_TZ)
    return parsed.astimezone(UTC)


def classificar_estado_estoque_owa(
    *,
    panel_updated_at: Any,
    item_updated_at: Any = None,
    positive_only: bool,
    has_record: bool,
    is_explicit_zero: bool = False,
    source_error: bool = False,
    now_utc: datetime | None = None,
    fresh_hours: float = FRESH_WINDOW_HOURS,
    max_age_hours: float = STALE_WINDOW_HOURS,
) -> StockOwaEvaluation:
    """Classifica estado OWA de estoque com precedência estrita em 2 fases (SPEC-17 Seção 4).

    Fase 1 (sempre primeiro): valida disponibilidade, integridade e frescor global da fonte
    (<= 24h). Um feed vencido ou sem data válida gera STOCK_FEED_UNAVAILABLE (suppressed=True)
    ANTES de avaliar presença ou ausência de registro — jamais vira NOT_IN_PARTIAL_SNAPSHOT_OWA.

    Fase 2 (somente com fonte íntegra e <= 24h): interpreta presença/ausência do item e distingue
    explicitamente panel_updated_at_utc (coleta global) de item_updated_at_utc (atualização
    individual do item). Ausência de item_updated_at_utc nunca autoriza estado FRESH.
    """
    ref = now_utc or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)

    # --- Fase 1: disponibilidade e frescor global da fonte ---
    panel_dt = parse_source_timestamp_utc(panel_updated_at)
    if source_error or panel_dt is None:
        return StockOwaEvaluation(
            stock_status="STOCK_FEED_UNAVAILABLE",
            panel_updated_at_utc=panel_dt.isoformat() if panel_dt else None,
            item_updated_at_utc=None,
            age_hours=None,
            panel_age_hours=None,
            stale_warning=True,
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            motivo="FONTE_INDISPONIVEL_OU_SEM_DATA_GLOBAL",
        )

    panel_age = (ref - panel_dt).total_seconds() / 3600.0
    panel_iso = panel_dt.isoformat()
    panel_age_rounded = round(panel_age, 2)
    if panel_age < 0.0 or panel_age > max_age_hours:
        return StockOwaEvaluation(
            stock_status="STOCK_FEED_UNAVAILABLE",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=None,
            age_hours=panel_age_rounded,
            panel_age_hours=panel_age_rounded,
            stale_warning=True,
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            motivo="FEED_EXPIRADO_OU_TIMESTAMP_FUTURO",
        )

    # --- Fase 2: interpretação de presença/ausência e frescor individual ---
    item_raw_presente = item_updated_at is not None and (
        not isinstance(item_updated_at, str) or bool(item_updated_at.strip())
    )
    item_dt = parse_source_timestamp_utc(item_updated_at)
    item_iso = item_dt.isoformat() if item_dt is not None else None
    item_age = (ref - item_dt).total_seconds() / 3600.0 if item_dt is not None else None

    if not has_record:
        if positive_only:
            return StockOwaEvaluation(
                stock_status="NOT_IN_PARTIAL_SNAPSHOT_OWA",
                panel_updated_at_utc=panel_iso,
                item_updated_at_utc=None,
                age_hours=panel_age_rounded,
                panel_age_hours=panel_age_rounded,
                stale_warning=panel_age > fresh_hours,
                suppressed=False,
                inferred_out_of_stock_prohibited=True,
                motivo="AUSENTE_EM_RETRATO_PARCIAL_POSITIVO",
            )
        return StockOwaEvaluation(
            stock_status="STOCK_FEED_UNAVAILABLE",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=None,
            age_hours=panel_age_rounded,
            panel_age_hours=panel_age_rounded,
            stale_warning=True,
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            motivo="REGISTRO_NAO_ENCONTRADO_NA_FONTE",
        )

    if is_explicit_zero:
        if positive_only:
            return StockOwaEvaluation(
                stock_status="STOCK_FEED_UNAVAILABLE",
                panel_updated_at_utc=panel_iso,
                item_updated_at_utc=item_iso,
                age_hours=panel_age_rounded,
                panel_age_hours=panel_age_rounded,
                stale_warning=True,
                suppressed=True,
                inferred_out_of_stock_prohibited=True,
                motivo="ZERO_INVALIDO_EM_FONTE_POSITIVE_ONLY",
            )
        if item_age is not None and 0.0 <= item_age <= fresh_hours:
            return StockOwaEvaluation(
                stock_status="EXPLICIT_ZERO_FRESH",
                panel_updated_at_utc=panel_iso,
                item_updated_at_utc=item_iso,
                age_hours=round(item_age, 2),
                panel_age_hours=panel_age_rounded,
                stale_warning=False,
                suppressed=False,
                inferred_out_of_stock_prohibited=False,
                motivo="SALDO_ZERO_EXPLICITO_FRESCO",
            )
        return StockOwaEvaluation(
            stock_status="STOCK_FEED_UNAVAILABLE",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=item_iso,
            age_hours=round(item_age, 2) if item_age is not None else panel_age_rounded,
            panel_age_hours=panel_age_rounded,
            stale_warning=True,
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            motivo="SALDO_ZERO_SEM_FRESCOR_INDIVIDUAL",
        )

    # Registro positivo presente: timestamp global NÃO substitui atualização individual.
    if item_age is None:
        if item_raw_presente:
            return StockOwaEvaluation(
                stock_status="STOCK_FEED_UNAVAILABLE",
                panel_updated_at_utc=panel_iso,
                item_updated_at_utc=None,
                age_hours=panel_age_rounded,
                panel_age_hours=panel_age_rounded,
                stale_warning=True,
                suppressed=True,
                inferred_out_of_stock_prohibited=True,
                motivo="TIMESTAMP_INDIVIDUAL_INVALIDO",
            )
        return StockOwaEvaluation(
            stock_status="POSITIVE_SNAPSHOT_STALE",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=None,
            age_hours=panel_age_rounded,
            panel_age_hours=panel_age_rounded,
            stale_warning=True,
            suppressed=False,
            inferred_out_of_stock_prohibited=True,
            motivo="ITEM_SEM_TIMESTAMP_INDIVIDUAL",
        )

    if item_age < 0.0 or item_age > max_age_hours:
        return StockOwaEvaluation(
            stock_status="STOCK_FEED_UNAVAILABLE",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=item_iso,
            age_hours=round(item_age, 2),
            panel_age_hours=panel_age_rounded,
            stale_warning=True,
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            motivo="ITEM_EXPIRADO_OU_TIMESTAMP_FUTURO",
        )

    if item_age <= fresh_hours:
        return StockOwaEvaluation(
            stock_status="POSITIVE_SNAPSHOT_FRESH",
            panel_updated_at_utc=panel_iso,
            item_updated_at_utc=item_iso,
            age_hours=round(item_age, 2),
            panel_age_hours=panel_age_rounded,
            stale_warning=False,
            suppressed=False,
            inferred_out_of_stock_prohibited=True,
            motivo="REGISTRO_POSITIVO_FRESCO",
        )

    return StockOwaEvaluation(
        stock_status="POSITIVE_SNAPSHOT_STALE",
        panel_updated_at_utc=panel_iso,
        item_updated_at_utc=item_iso,
        age_hours=round(item_age, 2),
        panel_age_hours=panel_age_rounded,
        stale_warning=True,
        suppressed=False,
        inferred_out_of_stock_prohibited=True,
        motivo="REGISTRO_POSITIVO_DEFASADO",
    )


__all__ = [
    "FRESH_WINDOW_HOURS",
    "STALE_WINDOW_HOURS",
    "StockOwaEvaluation",
    "StockStatusCode",
    "classificar_estado_estoque_owa",
    "parse_source_timestamp_utc",
]
