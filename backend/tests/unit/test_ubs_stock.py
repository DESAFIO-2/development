"""Paginação e leitura do estoque positivo UBS."""

from pathlib import Path
from typing import Any

import pytest

from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository
from app.ingestion import infosaude_ubs


def test_coleta_ubs_protege_contra_token_repetido(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fetch(body: dict[str, Any], timeout: float) -> dict[str, Any]:
        calls.append(body)
        return {"RT": ["next"], "IC": False}

    monkeypatch.setattr(infosaude_ubs, "_fetch", fetch)
    monkeypatch.setattr(
        infosaude_ubs,
        "decode_powerbi_dsr",
        lambda block: [["123", "Item", 2, 0, None, "FARMÁCIA UBS", "123456", "Gama"]],
    )
    with pytest.raises(ValueError, match="RestartTokens repetido"):
        infosaude_ubs.collect_ubs_snapshot()
    assert len(calls) == 2
    command = calls[1]["queries"][0]["Query"]["Commands"][0]["SemanticQueryDataShapeCommand"]
    assert command["Binding"]["DataReduction"]["Primary"]["Window"]["RestartTokens"] == ["next"]


def test_snapshot_ubs_indexado_sem_inferir_estoque_ausente() -> None:
    data = Path(__file__).resolve().parents[3] / "data/processed"
    repo = LocalUbsStockRepository(data)
    consulta = repo.query(q="", codigo_produto="", cnes="", limite=1)
    assert consulta.total > 0 and consulta.data_extracao
    first = consulta.items[0]
    found = repo.query(q="", codigo_produto=first.codigo_produto, cnes=first.cnes, limite=50)
    assert first.codigo_produto in {row.codigo_produto for row in found.items}
    missing = repo.query(q="", codigo_produto="SEM-CODIGO", cnes=first.cnes, limite=1)
    assert missing.total == 0 and missing.stale_warning
