"""Curadoria pedida e ausente: a sincronização falha antes de chamar o painel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.ingestion import infosaude_sync


def test_curadoria_ausente_falha_antes_do_painel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chamadas: list[Any] = []

    def painel_falso(*args: Any, **kwargs: Any) -> dict[str, Any]:
        chamadas.append(args)
        return {}

    monkeypatch.setattr(infosaude_sync, "post_powerbi_query", painel_falso)
    ausente = tmp_path / "nao-existe.json"

    with pytest.raises(FileNotFoundError, match="Curadoria de estabelecimentos não encontrada"):
        infosaude_sync.sync_infosaude_files(tmp_path / "saida", curated_maps_path=ausente)

    assert chamadas == [], "não pode consultar o painel quando a curadoria pedida não existe"
    assert not (tmp_path / "saida").exists()
