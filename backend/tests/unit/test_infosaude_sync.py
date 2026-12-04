"""Testes unitários offline para o sincronizador InfoSaúde-DF (Power BI DSR)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.ingestion.infosaude_sync import (
    decode_powerbi_dsr,
    parse_ceaf_stock_payload,
    parse_establishments_payload,
    post_powerbi_query,
    sync_infosaude_files,
)


def _sample_ceaf_dsr() -> dict[str, object]:
    return {
        "results": [
            {
                "result": {
                    "data": {
                        "dsr": {
                            "DS": [
                                {
                                    "ValueDicts": {
                                        "D0": ["90001"],
                                        "D1": ["ADALIMUMABE 40 MG"],
                                        "D2": ["Ceilândia", "Asa Sul"],
                                        "D3": ["COM ESTOQUE", "SEM ESTOQUE"],
                                        "D4": ["Ministério da Saúde"],
                                        "D5": ["Não"],
                                        "D6": ["26/11/2026 09:00:00"],
                                    },
                                    "PH": [
                                        {
                                            "DM0": [
                                                {
                                                    "S": [
                                                        {"DN": "D0"},
                                                        {"DN": "D1"},
                                                        {"DN": "D2"},
                                                        {"DN": "D3"},
                                                        {"DN": "D4"},
                                                        {},
                                                        {"DN": "D5"},
                                                        {"DN": "D6"},
                                                    ],
                                                    "C": [0, 0, 0, 0, 0, "Info", 0, 0],
                                                },
                                                {
                                                    "R": 1 + 2 + 16 + 32 + 64 + 128,
                                                    "C": [1, 1],
                                                },
                                            ]
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }


def _sample_establishments_dsr() -> dict[str, object]:
    return {
        "results": [
            {
                "result": {
                    "data": {
                        "dsr": {
                            "DS": [
                                {
                                    "ValueDicts": {"D0": ["12345"], "D1": ["UBS 1 CEILANDIA"]},
                                    "PH": [
                                        {
                                            "DM0": [
                                                {
                                                    "S": [
                                                        {"DN": "D0"},
                                                        {"DN": "D1"},
                                                        {},
                                                        {},
                                                        {},
                                                        {},
                                                        {},
                                                        {},
                                                        {},
                                                    ],
                                                    "C": [
                                                        0,
                                                        0,
                                                        "QNN 1",
                                                        "10",
                                                        None,
                                                        "Ceilândia",
                                                        -15.82,
                                                        -48.11,
                                                        "UBS",
                                                    ],
                                                    "Ø": 0,
                                                }
                                            ]
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }


def test_decode_powerbi_dsr_e_parsers() -> None:
    raw_stock = _sample_ceaf_dsr()
    ds = raw_stock["results"][0]["result"]["data"]["dsr"]["DS"][0]  # type: ignore[index]
    rows = decode_powerbi_dsr(ds)
    assert len(rows) == 2
    assert rows[1][0] == "90001"
    assert rows[1][2] == "Asa Sul"
    assert rows[1][3] == "SEM ESTOQUE"

    stock_out = parse_ceaf_stock_payload(raw_stock, synced_at_utc="2026-11-26T12:00:00+00:00")
    assert stock_out["total_records"] == 2
    assert stock_out["distinct_medications"] == 1
    assert stock_out["stock_by_unit"]["Ceilândia"]["COM ESTOQUE"] == 1
    assert stock_out["panel_updated_at_utc"] == "2026-11-26T12:00:00+00:00"
    assert stock_out["synced_at_utc"] == "2026-11-26T12:00:00+00:00"

    maps_out = parse_establishments_payload(_sample_establishments_dsr())
    assert maps_out["total_establishments"] == 4
    assert maps_out["geolocated_with_lat_lng"] == 4


def test_parse_ceaf_separa_data_fonte_da_data_de_coleta() -> None:
    stale_source = _sample_ceaf_dsr()
    stale_source["results"][0]["result"]["data"]["dsr"]["DS"][0]["ValueDicts"]["D6"] = [  # type: ignore[index]
        "01/01/2020 10:00:00"
    ]
    parsed = parse_ceaf_stock_payload(stale_source, synced_at_utc="2026-11-26T18:00:00+00:00")
    assert parsed["synced_at_utc"] == "2026-11-26T18:00:00+00:00"
    assert parsed["panel_updated_at_utc"] == "2020-01-01T13:00:00+00:00"

    missing_date = _sample_ceaf_dsr()
    missing_date["results"][0]["result"]["data"]["dsr"]["DS"][0]["ValueDicts"]["D6"] = [""]  # type: ignore[index]
    parsed_missing = parse_ceaf_stock_payload(
        missing_date, synced_at_utc="2026-11-26T18:00:00+00:00"
    )
    assert parsed_missing["synced_at_utc"] == "2026-11-26T18:00:00+00:00"
    assert parsed_missing["panel_updated_at_utc"] is None


def test_post_powerbi_query_rejeita_http_nao_seguro() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        post_powerbi_query("k", {}, endpoint="http://insecure.local/query")


def test_sync_infosaude_files_grava_snapshots_atomicos(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    with patch(
        "app.ingestion.infosaude_sync.post_powerbi_query",
        side_effect=[_sample_ceaf_dsr(), _sample_establishments_dsr()],
    ):
        summary = sync_infosaude_files(tmp_path, manifest_path=manifest_path)
    assert summary["stock_records"] == 2
    assert summary["total_establishments"] == 4
    stock_json = json.loads((tmp_path / "ceaf_live_stock.json").read_text(encoding="utf-8"))
    maps_json = json.loads((tmp_path / "df_pharmacies_geolocated.json").read_text(encoding="utf-8"))
    manifesto = json.loads(manifest_path.read_bytes())
    assert (
        manifesto["sha256"]
        == hashlib.sha256((tmp_path / "ceaf_live_stock.json").read_bytes()).hexdigest()
    )
    assert len(stock_json["items"]) == 2
    assert len(maps_json["pharmacies"]) == 4


def test_data_nula_dsr_nao_herda_data_da_linha_anterior() -> None:
    raw = _sample_ceaf_dsr()
    ds = raw["results"][0]["result"]["data"]["dsr"]["DS"][0]  # type: ignore[index]
    second = ds["PH"][0]["DM0"][1]
    second["R"] &= ~128
    second["Ø"] = 128
    assert decode_powerbi_dsr(ds)[1][7] is None
    parsed = parse_ceaf_stock_payload(raw)
    assert parsed["items"][0]["ultima_atualizacao"] == "26/11/2026 09:00:00"
    assert parsed["items"][1]["ultima_atualizacao"] == ""


def test_parse_establishments_deduplica_ceaf_oficial_e_preserva_curadoria(
    tmp_path: Path,
) -> None:
    raw = {
        "results": [
            {
                "result": {
                    "data": {
                        "dsr": {
                            "DS": [
                                {
                                    "ValueDicts": {},
                                    "PH": [
                                        {
                                            "DM0": [
                                                {
                                                    "S": [{} for _ in range(9)],
                                                    "C": [
                                                        "2816741",
                                                        "Farmácia Asa Sul Duplicada",
                                                        "102 Sul",
                                                        None,
                                                        None,
                                                        "Asa Sul",
                                                        -15.805,
                                                        -47.890,
                                                        "CEAF",
                                                    ],
                                                    "Ø": 0,
                                                },
                                                {
                                                    "S": [{} for _ in range(9)],
                                                    "C": [
                                                        "0010545",
                                                        "HRBZ",
                                                        "AREA ESPECIAL N\ufffd 2",
                                                        None,
                                                        None,
                                                        "SETOR TRADICIONAL",
                                                        None,
                                                        None,
                                                        "Atenção Secundária",
                                                    ],
                                                    "Ø": 0,
                                                },
                                            ]
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }
    parsed = parse_establishments_payload(raw, synced_at_utc="2026-12-03T12:00:00+00:00")
    assert parsed["total_establishments"] == 4
    cnes_list = [p["cnes"] for p in parsed["pharmacies"]]
    assert cnes_list.count("2816741") == 1

    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps(
            {
                "release_version": "unidades-sus-df-v1-aprovado-2026-12-01",
                "pharmacies": [
                    {
                        "cnes": "0010545",
                        "name": "HRBZ",
                        "address": "AREA ESPECIAL Nº 2",
                        "neighborhood_or_ra": "SETOR TRADICIONAL",
                        "ra_canonica": "Brazlândia",
                        "subarea": "Setor Tradicional",
                        "cep": "72705-900",
                        "phone": "(61) 3479-9600",
                        "latitude": -15.67,
                        "longitude": -48.20,
                        "coord_verified": True,
                        "google_maps_url": "https://maps.example/hrbz",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with patch(
        "app.ingestion.infosaude_sync.post_powerbi_query",
        side_effect=[_sample_ceaf_dsr(), raw],
    ):
        sync_infosaude_files(tmp_path)
    merged = json.loads((tmp_path / "df_pharmacies_geolocated.json").read_text(encoding="utf-8"))
    hrbz = next(p for p in merged["pharmacies"] if p["cnes"] == "0010545")
    assert hrbz["ra_canonica"] == "Brazlândia"
    assert hrbz["cep"] == "72705-900"
    assert hrbz["address"] == "AREA ESPECIAL Nº 2"
    assert hrbz["latitude"] == -15.67
    assert merged["geolocated_with_lat_lng"] == 4
    assert merged["release_version"] == "unidades-sus-df-v1-aprovado-2026-12-01"


def test_coordenadas_novas_nao_herdam_verificacao_de_coordenadas_antigas() -> None:
    from app.ingestion.infosaude_sync import mesclar_curadoria_estabelecimentos

    curadoria = {
        "pharmacies": [
            {
                "cnes": "0010545",
                "ra_canonica": "Brazlândia",
                "latitude": -15.6700,
                "longitude": -48.2000,
                "coord_verified": True,
                "coord_source": "CNES_CURADO",
                "coord_precision": "rooftop",
                "google_maps_embed": "https://maps.example/embed-a",
                "google_maps_url": "https://maps.example/a",
            },
            {
                "cnes": "0010546",
                "ra_canonica": "Ceilândia",
                "latitude": -15.8200,
                "longitude": -48.1100,
                "coord_verified": True,
                "coord_source": "CNES_CURADO",
                "coord_precision": "rooftop",
                "google_maps_url": "https://maps.example/b",
            },
        ]
    }
    nova_carga = {
        "pharmacies": [
            {
                "cnes": "0010545",
                "name": "HRBZ",
                "latitude": -15.9999,
                "longitude": -47.9999,
                "google_maps_url": "https://maps.example/nova-carga",
            },
            {
                "cnes": "0010546",
                "name": "UBS Ceilândia",
                "latitude": -15.8200,
                "longitude": -48.1100,
                "google_maps_url": "https://maps.example/raw-b",
            },
        ]
    }
    mesclado = mesclar_curadoria_estabelecimentos(nova_carga, curadoria)
    alterada = mesclado["pharmacies"][0]
    assert alterada["ra_canonica"] == "Brazlândia"
    assert alterada["latitude"] == -15.9999
    assert alterada["longitude"] == -47.9999
    assert alterada["coord_verified"] is False
    assert alterada["coord_source"] == "infosaude_df"
    assert "coord_precision" not in alterada
    assert "google_maps_embed" not in alterada
    assert alterada["google_maps_url"] == "https://maps.example/nova-carga"

    inalterada = mesclado["pharmacies"][1]
    assert inalterada["coord_verified"] is True
    assert inalterada["coord_source"] == "CNES_CURADO"
    assert inalterada["coord_precision"] == "rooftop"
    assert inalterada["google_maps_url"] == "https://maps.example/b"


def test_parse_establishments_evita_duplicar_numero_complemento_no_endereco() -> None:
    raw = {
        "results": [
            {
                "result": {
                    "data": {
                        "dsr": {
                            "DS": [
                                {
                                    "ValueDicts": {},
                                    "PH": [
                                        {
                                            "DM0": [
                                                {
                                                    "S": [{} for _ in range(9)],
                                                    "C": [
                                                        "7686455",
                                                        "UBS 11 VICENTE PIRES TAGUATINGA",
                                                        "RUA 4C LOTE 12 VICENTE PIRES",
                                                        "12",
                                                        "12",
                                                        "VICENTE PIRES",
                                                        None,
                                                        None,
                                                        "UBS",
                                                    ],
                                                    "Ø": 0,
                                                },
                                                {
                                                    "S": [{} for _ in range(9)],
                                                    "C": [
                                                        "0000001",
                                                        "UBS EXEMPLO 1",
                                                        "QNM 14",
                                                        "10",
                                                        "10",
                                                        "CEILANDIA",
                                                        -15.81,
                                                        -48.10,
                                                        "UBS",
                                                    ],
                                                    "Ø": 0,
                                                },
                                                {
                                                    "S": [{} for _ in range(9)],
                                                    "C": [
                                                        "0000002",
                                                        "UBS EXEMPLO 2",
                                                        "QNM 14",
                                                        "10",
                                                        "BLOCO A",
                                                        "CEILANDIA",
                                                        -15.82,
                                                        -48.11,
                                                        "UBS",
                                                    ],
                                                    "Ø": 0,
                                                },
                                            ]
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }
    parsed = parse_establishments_payload(raw, synced_at_utc="2026-12-04T12:00:00+00:00")
    por_cnes = {p["cnes"]: p for p in parsed["pharmacies"]}
    assert por_cnes["7686455"]["address"] == "RUA 4C LOTE 12 VICENTE PIRES"
    assert por_cnes["0000001"]["address"] == "QNM 14, 10"
    assert por_cnes["0000002"]["address"] == "QNM 14, 10, BLOCO A"


def test_mesclar_preserva_metadados_sem_coordenadas_e_endereco_curado() -> None:
    from app.ingestion.infosaude_sync import mesclar_curadoria_estabelecimentos

    curadoria = {
        "pharmacies": [
            {
                "cnes": "7686455",
                "name": "UBS 11 VICENTE PIRES TAGUATINGA",
                "address": "RUA 4C LOTE 12 VICENTE PIRES",
                "neighborhood_or_ra": "VICENTE PIRES",
                "ra_canonica": "Vicente Pires",
                "latitude": None,
                "longitude": None,
                "coord_precision": None,
                "coord_source": None,
                "coord_verified": False,
                "google_maps_url": "https://maps.example/curado",
                "google_maps_embed": "",
            }
        ]
    }
    nova_carga = {
        "pharmacies": [
            {
                "cnes": "7686455",
                "name": "UBS 11 VICENTE PIRES TAGUATINGA",
                "address": "RUA 4C LOTE 12 VICENTE PIRES, 12, 12",
                "neighborhood_or_ra": "VICENTE PIRES",
                "latitude": None,
                "longitude": None,
                "google_maps_url": "https://maps.example/bruto",
            }
        ]
    }
    mesclado = mesclar_curadoria_estabelecimentos(nova_carga, curadoria)
    unidade = mesclado["pharmacies"][0]
    assert unidade["address"] == "RUA 4C LOTE 12 VICENTE PIRES"
    assert unidade["coord_verified"] is False
    assert unidade["google_maps_embed"] == ""
    assert unidade["coord_precision"] is None
    assert unidade["coord_source"] is None
    assert unidade["google_maps_url"] == "https://maps.example/curado"


def test_mesclar_e_idempotente_sobre_base_real_df_pharmacies() -> None:
    from app.ingestion.infosaude_sync import (
        _CEAF_POLOS,
        mesclar_curadoria_estabelecimentos,
    )

    raiz = Path(__file__).resolve().parents[3]
    base_real = json.loads(
        (raiz / "data/processed/df_pharmacies_geolocated.json").read_text(encoding="utf-8")
    )
    raw_pharmacies: list[dict[str, object]] = [dict(p) for p in _CEAF_POLOS]
    seen = {str(p["cnes"]) for p in raw_pharmacies}
    for item in base_real["pharmacies"]:
        cnes = str(item["cnes"])
        if cnes in seen:
            continue
        seen.add(cnes)
        raw_pharmacies.append(
            {
                "cnes": cnes,
                "name": item["name"],
                "address": f"{item['address']}, 0",
                "neighborhood_or_ra": item["neighborhood_or_ra"],
                "pharmacy_type": item["pharmacy_type"],
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
                "google_maps_url": "https://maps.example/bruto",
            }
        )
    carga_bruta = {
        "synced_at_utc": "2026-12-04T12:00:00+00:00",
        "total_establishments": len(raw_pharmacies),
        "geolocated_with_lat_lng": sum(
            1 for p in raw_pharmacies if p["latitude"] is not None and p["longitude"] is not None
        ),
        "pharmacies": raw_pharmacies,
    }

    primeira = mesclar_curadoria_estabelecimentos(carga_bruta, base_real)
    segunda = mesclar_curadoria_estabelecimentos(carga_bruta, primeira)

    assert len(primeira["pharmacies"]) == 228
    assert primeira["pharmacies"] == segunda["pharmacies"]

    por_cnes_real = {p["cnes"]: p for p in base_real["pharmacies"]}
    por_cnes_primeira = {p["cnes"]: p for p in primeira["pharmacies"]}
    assert set(por_cnes_primeira) == set(por_cnes_real)
    for cnes, orig in por_cnes_real.items():
        merged = por_cnes_primeira[cnes]
        assert merged["address"] == orig["address"], cnes
        assert merged.get("latitude") == orig.get("latitude"), cnes
        assert merged.get("longitude") == orig.get("longitude"), cnes
        assert merged.get("coord_verified") == orig.get("coord_verified"), cnes
        assert merged.get("google_maps_embed") == orig.get("google_maps_embed"), cnes
        assert merged.get("subarea") == orig.get("subarea"), cnes

    assert sum(1 for p in primeira["pharmacies"] if p.get("coord_verified") is True) == 183
    assert sum(1 for p in primeira["pharmacies"] if p.get("coord_verified") is False) == 45
    assert all("google_maps_embed" in p for p in primeira["pharmacies"])
    assert sum(1 for p in primeira["pharmacies"] if bool(p.get("google_maps_embed"))) == 3


def test_sync_rejeita_coleta_parcial_sem_alterar_arquivos_vigentes(tmp_path: Path) -> None:
    origem = Path(__file__).resolve().parents[3] / "data/processed/df_pharmacies_geolocated.json"
    mapas = tmp_path / origem.name
    mapas.write_bytes(origem.read_bytes())
    snapshot = tmp_path / "ceaf_live_stock.json"
    snapshot.write_text("estoque vigente", encoding="utf-8")
    manifesto = tmp_path / "manifest.json"
    manifesto.write_text("manifesto vigente", encoding="utf-8")
    vigente = {p: p.read_bytes() for p in (mapas, snapshot, manifesto)}

    base = json.loads(vigente[mapas])
    removida = base["pharmacies"].pop()
    assert len(base["pharmacies"]) == 227
    with (
        patch(
            "app.ingestion.infosaude_sync.post_powerbi_query",
            side_effect=[_sample_ceaf_dsr(), {}],
        ),
        patch("app.ingestion.infosaude_sync.parse_establishments_payload", return_value=base),
        pytest.raises(ValueError, match=f"ausentes=.*{removida['cnes']}"),
    ):
        sync_infosaude_files(tmp_path, manifest_path=manifesto)

    assert {p: p.read_bytes() for p in vigente} == vigente
