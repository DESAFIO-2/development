"""Testes de contrato estrito do validador InfoSaúde da orquestração."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

RAIZ_REPO = Path(__file__).resolve().parents[2]
if str(RAIZ_REPO / "orquestracao") not in sys.path:
    sys.path.insert(0, str(RAIZ_REPO / "orquestracao"))

from tarefas.validar_infosaude import main, validar_snapshot_infosaude  # noqa: E402


def _escrever_snapshot_valido(pasta: Path) -> None:
    estoque: dict[str, Any] = {
        "synced_at_utc": "2026-12-03T12:00:00+00:00",
        "total_records": 1,
        "items": [
            {
                "cod_produto": "1001",
                "desc_produto": "ADALIMUMABE 40MG",
                "unidade": "Asa Sul",
                "disp_estoque": "COM ESTOQUE",
                "ultima_atualizacao": "03/12/2026 09:00:00",
            }
        ],
    }
    farmacias: dict[str, Any] = {
        "total_establishments": 2,
        "pharmacies": [
            {
                "cnes": "2816741",
                "name": "Farmácia de Alto Custo Asa Sul",
                "address": "EQS 102/103 Bloco A",
                "neighborhood_or_ra": "Asa Sul",
                "ra_canonica": "Plano Piloto",
                "pharmacy_type": "CEAF",
                "unit_category": "CEAF",
                "latitude": -15.805,
                "longitude": -47.89,
                "coord_verified": True,
            },
            {
                "cnes": "0010545",
                "name": "HRBZ",
                "address": "Área Especial Nº 2",
                "neighborhood_or_ra": "Setor Tradicional",
                "ra_canonica": "Brazlândia",
                "pharmacy_type": "Farmácias da Atenção Secundária",
                "unit_category": "ATENCAO_SECUNDARIA",
                "latitude": None,
                "longitude": None,
                "coord_verified": False,
            },
        ],
    }
    (pasta / "ceaf_live_stock.json").write_text(json.dumps(estoque), encoding="utf-8")
    (pasta / "df_pharmacies_geolocated.json").write_text(json.dumps(farmacias), encoding="utf-8")


def test_snapshot_valido_passa(tmp_path: Path) -> None:
    _escrever_snapshot_valido(tmp_path)
    aprovado, msg = validar_snapshot_infosaude(tmp_path)
    assert aprovado is True
    assert "2 farmácias" in msg
    assert main(["validar_infosaude.py", str(tmp_path)]) == 0


def test_cnes_duplicado_reprova(tmp_path: Path) -> None:
    _escrever_snapshot_valido(tmp_path)
    dados = json.loads((tmp_path / "df_pharmacies_geolocated.json").read_text(encoding="utf-8"))
    dados["pharmacies"][1]["cnes"] = "2816741"
    (tmp_path / "df_pharmacies_geolocated.json").write_text(json.dumps(dados), encoding="utf-8")

    aprovado, msg = validar_snapshot_infosaude(tmp_path)
    assert aprovado is False
    assert "duplicados" in msg
    assert "2816741" in msg
    assert main(["validar_infosaude.py", str(tmp_path)]) == 1


def test_perda_de_ra_canonica_reprova(tmp_path: Path) -> None:
    _escrever_snapshot_valido(tmp_path)
    dados = json.loads((tmp_path / "df_pharmacies_geolocated.json").read_text(encoding="utf-8"))
    for row in dados["pharmacies"]:
        row.pop("ra_canonica", None)
    (tmp_path / "df_pharmacies_geolocated.json").write_text(json.dumps(dados), encoding="utf-8")

    aprovado, msg = validar_snapshot_infosaude(tmp_path)
    assert aprovado is False
    assert "ra_canonica" in msg
    assert main(["validar_infosaude.py", str(tmp_path)]) == 1


def test_cnes_legado_ou_coordenada_incompleta_reprova(tmp_path: Path) -> None:
    _escrever_snapshot_valido(tmp_path)
    dados = json.loads((tmp_path / "df_pharmacies_geolocated.json").read_text(encoding="utf-8"))
    dados["pharmacies"][0]["cnes"] = "CEAF-ASA-SUL"
    dados["pharmacies"][1]["latitude"] = -15.67
    (tmp_path / "df_pharmacies_geolocated.json").write_text(json.dumps(dados), encoding="utf-8")

    aprovado, msg = validar_snapshot_infosaude(tmp_path)
    assert aprovado is False
    assert "legados" in msg
    assert "coordenadas" in msg


def test_divergencia_total_ou_campo_vazio_estoque_reprova(tmp_path: Path) -> None:
    _escrever_snapshot_valido(tmp_path)
    dados = json.loads((tmp_path / "ceaf_live_stock.json").read_text(encoding="utf-8"))
    dados["total_records"] = 99
    dados["items"][0]["disp_estoque"] = ""
    (tmp_path / "ceaf_live_stock.json").write_text(json.dumps(dados), encoding="utf-8")

    aprovado, msg = validar_snapshot_infosaude(tmp_path)
    assert aprovado is False
    assert "total_records" in msg
    assert "disp_estoque" in msg
