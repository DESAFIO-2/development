"""A sincronização automática mantém o manifesto do snapshot CEAF corrente coerente."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.ingestion import infosaude_sync

ESTOQUE = {
    "panel_updated_at_utc": "2026-12-02T09:00:00+00:00",
    "synced_at_utc": "2026-12-02T09:05:00+00:00",
    "update_schedule": "2x por dia útil",
    "total_records": 2,
    "distinct_medications": 1,
    "items": [
        {"cod_produto": "1", "desc_produto": "X", "unidade": "A", "disp_estoque": "COM ESTOQUE"},
        {"cod_produto": "1", "desc_produto": "X", "unidade": "B", "disp_estoque": "SEM ESTOQUE"},
    ],
}


def test_sync_reescreve_hash_e_contagens_preservando_campos_descritivos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifesto = tmp_path / "manifests" / "ceaf_snapshot_current.json"
    manifesto.parent.mkdir()
    manifesto.write_text(
        json.dumps(
            {
                "snapshot_path": "data/processed/ceaf_live_stock.json",
                "sha256": "antigo",
                "consumer_endpoint": "GET /api/v1/ceaf-stock",
                "scope": "texto fixo",
                "total_records": 857,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(infosaude_sync, "post_powerbi_query", lambda *a, **k: {})
    monkeypatch.setattr(infosaude_sync, "parse_ceaf_stock_payload", lambda *a, **k: dict(ESTOQUE))

    saida = tmp_path / "processed"
    infosaude_sync.sync_infosaude_files(saida, sync_maps=False, manifest_path=manifesto)

    atual: dict[str, Any] = json.loads(manifesto.read_text(encoding="utf-8"))
    sha_real = hashlib.sha256((saida / "ceaf_live_stock.json").read_bytes()).hexdigest()
    assert atual["sha256"] == sha_real
    assert atual["total_records"] == 2
    assert atual["synced_at_utc"] == ESTOQUE["synced_at_utc"]
    assert atual["scope"] == "texto fixo"
    assert atual["consumer_endpoint"] == "GET /api/v1/ceaf-stock"


def test_sync_sem_manifesto_nao_cria_arquivo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(infosaude_sync, "post_powerbi_query", lambda *a, **k: {})
    monkeypatch.setattr(infosaude_sync, "parse_ceaf_stock_payload", lambda *a, **k: dict(ESTOQUE))
    infosaude_sync.sync_infosaude_files(tmp_path, sync_maps=False)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ceaf_live_stock.json"]


def test_workflow_de_sync_atualiza_e_versiona_o_manifesto() -> None:
    raiz = Path(__file__).resolve().parents[3]
    workflow = (raiz / ".github/workflows/infosaude-stock-sync.yml").read_text(encoding="utf-8")
    assert '--manifest "$candidate/manifest.json"' in workflow
    assert 'cp "$candidate/manifest.json" data/manifests/ceaf_snapshot_current.json' in workflow
    assert "git add" in workflow and "data/manifests/ceaf_snapshot_current.json" in workflow
