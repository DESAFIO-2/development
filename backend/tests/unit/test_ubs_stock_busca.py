"""Busca no estoque UBS: o termo casa com o começo de uma palavra, não com qualquer trecho."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository

AGORA = "2026-12-05T10:00:00+00:00"
NOMES = {
    "1": "DIPIRONA SODICA 500MG COMPRIMIDO",
    "2": "DIPIRONA SODICA 500 MG/ML SOLUCAO",
    "3": "SORO FISIOLOGICO 0,9% 1500 ML",
    "4": "HEPARINA 5000 UI/ML",
    "5": "PARACETAMOL 200MG/ML GOTAS",
}


@pytest.fixture
def repo(tmp_path: Path) -> LocalUbsStockRepository:
    processed = tmp_path / "processed"
    (tmp_path / "manifests").mkdir()
    processed.mkdir()
    itens = [
        {
            "codigo_produto": codigo,
            "medicamento": nome,
            "quantidade": 10,
            "unidade": "FARMÁCIA - UBS 1 GAMA",
            "cnes": "0000001",
            "ra": "Gama",
            "updated_at": AGORA,
        }
        for codigo, nome in NOMES.items()
    ]
    bruto = json.dumps(
        {
            "complete": True,
            "positive_only": True,
            "data_extracao": AGORA,
            "synced_at_utc": AGORA,
            "total_records": len(itens),
            "items": itens,
        }
    ).encode()
    (processed / "ubs_live_stock.json").write_bytes(bruto)
    (tmp_path / "manifests/ubs_snapshot_current.json").write_text(
        json.dumps(
            {
                "sha256": hashlib.sha256(bruto).hexdigest(),
                "total_records": len(itens),
                "data_extracao": AGORA,
            }
        )
    )
    return LocalUbsStockRepository(processed)


def _codigos(repo: LocalUbsStockRepository, q: str) -> set[str]:
    return {r.codigo_produto for r in repo.query(q=q, codigo_produto="", cnes="", limite=50).items}


def test_numero_nao_casa_com_numero_maior(repo: LocalUbsStockRepository) -> None:
    assert _codigos(repo, "dipirona 500") == {"1", "2"}
    assert _codigos(repo, "500") == {"1", "2"}  # nem 1500 (soro) nem 5000 (heparina)


def test_prefixo_de_palavra_continua_funcionando(repo: LocalUbsStockRepository) -> None:
    assert _codigos(repo, "dipir") == {"1", "2"}
    assert _codigos(repo, "parac 200") == {"5"}


def test_trecho_no_meio_da_palavra_nao_casa(repo: LocalUbsStockRepository) -> None:
    assert _codigos(repo, "pirona") == set()


def test_letra_solta_nao_filtra(repo: LocalUbsStockRepository) -> None:
    assert _codigos(repo, "a") == _codigos(repo, "")
