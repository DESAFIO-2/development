"""Testes unitários da Onda 3 (SPEC-17 Seção 4): precedência OWA em 2 fases e 5 estados."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.domain.stock_dates import classificar_estado_estoque_owa
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository


def test_fase1_precedencia_feed_vencido_ou_invalido_nunca_vira_not_in_partial_owa() -> None:
    """Feed > 24h ou sem data gera STOCK_FEED_UNAVAILABLE mesmo ausente em positive_only."""
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

    # Fonte positive_only vencida (25h) com item ausente -> STOCK_FEED_UNAVAILABLE, nunca OWA.
    res_vencido = classificar_estado_estoque_owa(
        panel_updated_at=(agora - timedelta(hours=25)).isoformat(),
        item_updated_at=None,
        positive_only=True,
        has_record=False,
        now_utc=agora,
    )
    assert res_vencido.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_vencido.suppressed is True
    assert res_vencido.stale_warning is True
    assert res_vencido.age_hours == 25.0

    # Data global ausente ou inválida -> STOCK_FEED_UNAVAILABLE.
    res_sem_data = classificar_estado_estoque_owa(
        panel_updated_at=None,
        item_updated_at=None,
        positive_only=True,
        has_record=False,
        now_utc=agora,
    )
    assert res_sem_data.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_sem_data.suppressed is True

    res_invalida = classificar_estado_estoque_owa(
        panel_updated_at="data-corrompida",
        item_updated_at=None,
        positive_only=True,
        has_record=False,
        now_utc=agora,
    )
    assert res_invalida.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_invalida.suppressed is True

    # Data futura -> STOCK_FEED_UNAVAILABLE.
    res_futuro = classificar_estado_estoque_owa(
        panel_updated_at=(agora + timedelta(hours=2)).isoformat(),
        item_updated_at=None,
        positive_only=True,
        has_record=True,
        now_utc=agora,
    )
    assert res_futuro.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_futuro.suppressed is True

    # Erro explícito de fonte -> STOCK_FEED_UNAVAILABLE.
    res_erro = classificar_estado_estoque_owa(
        panel_updated_at=(agora - timedelta(hours=1)).isoformat(),
        item_updated_at=(agora - timedelta(hours=1)).isoformat(),
        positive_only=False,
        has_record=True,
        source_error=True,
        now_utc=agora,
    )
    assert res_erro.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_erro.suppressed is True


def test_fase2_distincao_panel_timestamp_vs_item_timestamp_e_janelas_8h_24h() -> None:
    """Timestamp global do painel não equivale à atualização individual do item (CEAF 854/857)."""
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    painel_2h = (agora - timedelta(hours=2)).isoformat()

    # Registro positivo sem item_updated_at (CEAF) -> NUNCA FRESH -> POSITIVE_SNAPSHOT_STALE.
    sem_item_ts = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=None,
        positive_only=False,
        has_record=True,
        now_utc=agora,
    )
    assert sem_item_ts.stock_status == "POSITIVE_SNAPSHOT_STALE"
    assert sem_item_ts.stale_warning is True
    assert sem_item_ts.suppressed is False
    assert sem_item_ts.panel_updated_at_utc == painel_2h
    assert sem_item_ts.item_updated_at_utc is None

    # Registro positivo com item_updated_at <= 8h -> POSITIVE_SNAPSHOT_FRESH.
    item_3h = (agora - timedelta(hours=3)).isoformat()
    fresco = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=item_3h,
        positive_only=False,
        has_record=True,
        now_utc=agora,
    )
    assert fresco.stock_status == "POSITIVE_SNAPSHOT_FRESH"
    assert fresco.stale_warning is False
    assert fresco.suppressed is False
    assert fresco.age_hours == 3.0
    assert fresco.item_updated_at_utc == item_3h

    # Registro positivo com 8h < item_updated_at <= 24h -> POSITIVE_SNAPSHOT_STALE.
    item_14h = (agora - timedelta(hours=14)).isoformat()
    defasado = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=item_14h,
        positive_only=False,
        has_record=True,
        now_utc=agora,
    )
    assert defasado.stock_status == "POSITIVE_SNAPSHOT_STALE"
    assert defasado.stale_warning is True
    assert defasado.suppressed is False
    assert defasado.age_hours == 14.0

    # Registro positivo com item_updated_at > 24h -> STOCK_FEED_UNAVAILABLE (suppressed=True).
    item_30h = (agora - timedelta(hours=30)).isoformat()
    expirado = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=item_30h,
        positive_only=False,
        has_record=True,
        now_utc=agora,
    )
    assert expirado.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert expirado.suppressed is True


def test_fase2_zero_explicito_fresco_vs_vencido_e_ausencia_owa_em_positive_only() -> None:
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    painel_2h = (agora - timedelta(hours=2)).isoformat()

    # Zero explícito em fonte não positive_only com item <= 8h -> EXPLICIT_ZERO_FRESH.
    zero_ok = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=(agora - timedelta(hours=4)).isoformat(),
        positive_only=False,
        has_record=True,
        is_explicit_zero=True,
        now_utc=agora,
    )
    assert zero_ok.stock_status == "EXPLICIT_ZERO_FRESH"
    assert zero_ok.stale_warning is False
    assert zero_ok.suppressed is False

    # Zero explícito com item > 8h ou sem data individual -> degrada para STOCK_FEED_UNAVAILABLE.
    zero_velho = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=(agora - timedelta(hours=10)).isoformat(),
        positive_only=False,
        has_record=True,
        is_explicit_zero=True,
        now_utc=agora,
    )
    assert zero_velho.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert zero_velho.suppressed is True

    zero_sem_ts = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=None,
        positive_only=False,
        has_record=True,
        is_explicit_zero=True,
        now_utc=agora,
    )
    assert zero_sem_ts.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert zero_sem_ts.suppressed is True

    # Ausência em fonte positive_only válida <= 8h -> NOT_IN_PARTIAL_SNAPSHOT_OWA (stale=False).
    owa_fresco = classificar_estado_estoque_owa(
        panel_updated_at=painel_2h,
        item_updated_at=None,
        positive_only=True,
        has_record=False,
        now_utc=agora,
    )
    assert owa_fresco.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA"
    assert owa_fresco.stale_warning is False
    assert owa_fresco.suppressed is False
    assert owa_fresco.inferred_out_of_stock_prohibited is True

    # Ausência em fonte positive_only válida entre 8h e 24h -> NOT_IN_PARTIAL_SNAPSHOT_OWA.
    owa_defasado = classificar_estado_estoque_owa(
        panel_updated_at=(agora - timedelta(hours=12)).isoformat(),
        item_updated_at=None,
        positive_only=True,
        has_record=False,
        now_utc=agora,
    )
    assert owa_defasado.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA"
    assert owa_defasado.stale_warning is True
    assert owa_defasado.suppressed is False
    assert owa_defasado.inferred_out_of_stock_prohibited is True


def _seed_ubs_snapshot(
    base_dir: Path, *, data_extracao: str, item_updated_at: str | None
) -> LocalUbsStockRepository:
    processed = base_dir / "processed"
    manifests = base_dir / "manifests"
    processed.mkdir(parents=True, exist_ok=True)
    manifests.mkdir(parents=True, exist_ok=True)
    payload = {
        "complete": True,
        "positive_only": True,
        "data_extracao": data_extracao,
        "synced_at_utc": data_extracao,
        "total_records": 1,
        "items": [
            {
                "codigo_produto": "10001",
                "medicamento": "DIPIRONA SODICA 500 MG COMPRIMIDO",
                "unidade": "FARMACIA UBS 1 PLANALTINA",
                "cnes": "1234567",
                "ra": "Planaltina",
                "quantidade": 250,
                "updated_at": item_updated_at,
            }
        ],
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    (processed / "ubs_live_stock.json").write_bytes(raw_bytes)
    manifest = {
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "total_records": 1,
        "data_extracao": data_extracao,
    }
    (manifests / "ubs_snapshot_current.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return LocalUbsStockRepository(data_dir=processed)


def test_repositorios_ceaf_e_ubs_expoem_campos_aditivos_owa_sem_quebrar_legado(
    tmp_path: Path,
) -> None:
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    painel_3h = (agora - timedelta(hours=3)).isoformat()
    painel_30h = (agora - timedelta(hours=30)).isoformat()

    # 1) CEAF com linha positiva sem timestamp individual (854/857) -> POSITIVE_SNAPSHOT_STALE.
    ceaf_dir = tmp_path / "ceaf"
    ceaf_dir.mkdir()
    (ceaf_dir / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "panel_updated_at_utc": painel_3h,
                "synced_at_utc": painel_3h,
                "items": [
                    {
                        "cod_produto": "101",
                        "desc_produto": "ADALIMUMABE 40 MG",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                        "ultima_atualizacao": "",
                    },
                    {
                        "cod_produto": "102",
                        "desc_produto": "INSULINA GLARGINA 100 UI/ML",
                        "unidade": "Ceilândia",
                        "disp_estoque": "SEM ESTOQUE",
                        "ultima_atualizacao": painel_3h,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ceaf_repo = LocalPharmacyStockRepository(data_dir=ceaf_dir)
    res_sem_ts = ceaf_repo.query_ceaf_stock(q="adalimumabe", now_utc=agora)
    assert res_sem_ts.total == 1
    assert res_sem_ts.updated_at is None
    assert res_sem_ts.panel_updated_at_utc == painel_3h
    assert res_sem_ts.stock_status == "POSITIVE_SNAPSHOT_STALE"
    assert res_sem_ts.suppressed is False

    res_zero_fresco = ceaf_repo.query_ceaf_stock(q="insulina glargina", now_utc=agora)
    assert res_zero_fresco.stock_status == "EXPLICIT_ZERO_FRESH"
    assert res_zero_fresco.suppressed is False
    assert res_zero_fresco.age_hours == 3.0

    # 2) UBS positivo fresco vs ausente em retrato parcial válido vs feed vencido > 24h.
    ubs_fresco = _seed_ubs_snapshot(
        tmp_path / "ubs_ok", data_extracao=painel_3h, item_updated_at=painel_3h
    )
    achado = ubs_fresco.query(q="dipirona", codigo_produto="", cnes="", limite=5, now_utc=agora)
    assert achado.stock_status == "POSITIVE_SNAPSHOT_FRESH"
    assert achado.suppressed is False
    assert achado.age_hours == 3.0

    ausente_valido = ubs_fresco.query(
        q="losartana", codigo_produto="", cnes="", limite=5, now_utc=agora
    )
    assert ausente_valido.total == 0
    assert ausente_valido.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA"
    assert ausente_valido.suppressed is False

    ubs_vencido = _seed_ubs_snapshot(
        tmp_path / "ubs_old", data_extracao=painel_30h, item_updated_at=painel_30h
    )
    ausente_vencido = ubs_vencido.query(
        q="losartana", codigo_produto="", cnes="", limite=5, now_utc=agora
    )
    assert ausente_vencido.total == 0
    assert ausente_vencido.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert ausente_vencido.suppressed is True


def test_ceaf_sem_panel_updated_at_nao_herda_synced_at_local_e_item_malformado_falha_fechado(
    tmp_path: Path,
) -> None:
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    coleta_recente = (agora - timedelta(hours=1)).isoformat()

    # CEAF sem panel_updated_at_utc, mas com synced_at_utc recente -> STOCK_FEED_UNAVAILABLE.
    ceaf_sem_panel = tmp_path / "ceaf_sem_panel"
    ceaf_sem_panel.mkdir()
    (ceaf_sem_panel / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "synced_at_utc": coleta_recente,
                "items": [
                    {
                        "cod_produto": "101",
                        "desc_produto": "ADALIMUMABE 40 MG",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                        "ultima_atualizacao": coleta_recente,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    repo = LocalPharmacyStockRepository(data_dir=ceaf_sem_panel)
    res = repo.query_ceaf_stock(q="adalimumabe", now_utc=agora)
    assert res.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res.suppressed is True
    assert res.panel_updated_at_utc is None

    # Timestamp individual presente porém corrompido -> fail-closed STOCK_FEED_UNAVAILABLE.
    res_item_invalido = classificar_estado_estoque_owa(
        panel_updated_at=coleta_recente,
        item_updated_at="data-invalida-xyz",
        positive_only=False,
        has_record=True,
        now_utc=agora,
    )
    assert res_item_invalido.stock_status == "STOCK_FEED_UNAVAILABLE"
    assert res_item_invalido.suppressed is True
    assert res_item_invalido.motivo == "TIMESTAMP_INDIVIDUAL_INVALIDO"
