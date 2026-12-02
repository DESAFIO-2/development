"""Uma linha ruim no snapshot não derruba Farmácias/CEAF; o arquivo inteiro ruim, sim."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.application.pharmacy_stock import SnapshotIndisponivelError
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)

FARMACIA_OK = {
    "cnes": "UBS-1",
    "name": "UBS 1 Asa Sul",
    "address": "SGAS 612",
    "neighborhood_or_ra": "Asa Sul",
    "pharmacy_type": "UBS",
}
ITEM_OK = {
    "cod_produto": "101",
    "desc_produto": "LOSARTANA 50 MG",
    "unidade": "Asa Sul",
    "disp_estoque": "COM ESTOQUE",
}


def _gravar(pasta: Path, nome: str, conteudo: dict[str, object]) -> None:
    (pasta / nome).write_text(json.dumps(conteudo), encoding="utf-8")


def test_linha_com_campo_vazio_da_sincronizacao_e_descartada_sem_503(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # `infosaude_sync.py` grava campo nulo do painel como "" (str(row[i] or "")).
    _gravar(tmp_path, "ceaf_live_stock.json", {"items": [ITEM_OK, {**ITEM_OK, "unidade": ""}]})
    _gravar(
        tmp_path,
        "df_pharmacies_geolocated.json",
        {"pharmacies": [FARMACIA_OK, {**FARMACIA_OK, "cnes": "X", "name": ""}]},
    )
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)

    with caplog.at_level("WARNING", logger="app.snapshots"):
        estoque = repo.query_ceaf_stock(q="losartana")
        farmacias = repo.find_nearby(ra="Asa Sul")

    assert estoque.total == 1
    assert farmacias.total == 1
    assert farmacias.items[0].cnes == "UBS-1"
    assert any("descartados" in r.__dict__ for r in caplog.records)


def test_todas_as_linhas_invalidas_continua_503(tmp_path: Path) -> None:
    _gravar(tmp_path, "ceaf_live_stock.json", {"items": [{**ITEM_OK, "unidade": ""}] * 3})
    with pytest.raises(SnapshotIndisponivelError):
        LocalPharmacyStockRepository(data_dir=tmp_path).query_ceaf_stock(q="losartana")


def test_snapshot_vazio_continua_valido(tmp_path: Path) -> None:
    _gravar(tmp_path, "ceaf_live_stock.json", {"items": []})
    assert LocalPharmacyStockRepository(data_dir=tmp_path).query_ceaf_stock(q="x").total == 0


def test_latitude_numerica_em_texto_continua_aceita(tmp_path: Path) -> None:
    farmacia = {**FARMACIA_OK, "latitude": "-15.80", "longitude": "-47.88"}
    _gravar(tmp_path, "df_pharmacies_geolocated.json", {"pharmacies": [farmacia]})
    resposta = LocalPharmacyStockRepository(data_dir=tmp_path).find_nearby(ra="Asa Sul")
    assert resposta.total == 1
    assert resposta.items[0].latitude == pytest.approx(-15.80)
    assert resposta.items[0].longitude == pytest.approx(-47.88)
