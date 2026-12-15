"""Testes de repositório e API para farmácias geolocalizadas e estoque CEAF-DF."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.cep_lookup import LocalizacaoCep, ResolveCepToUbsUseCase
from app.application.pharmacy_stock import SnapshotIndisponivelError
from app.core.telemetry import REDIGIDO, redigir_query
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.public_units_catalog import carregar_catalogo_ubs
from app.main import app


def _seed_files(base_dir: Path, *, updated_at: str | None, synced_at: str | None = None) -> None:
    maps_payload = {
        "update_schedule": "Semanal",
        "pharmacies": [
            {
                "cnes": "CEAF-ASA-SUL",
                "name": "Farmácia Asa Sul",
                "address": "102 Sul",
                "neighborhood_or_ra": "Asa Sul",
                "pharmacy_type": "Farmácias do Componente Especializado (Alto Custo - CEAF)",
                "latitude": -15.8055,
                "longitude": -47.8900,
                "google_maps_url": "https://maps.google.com/?q=-15.8055,-47.89",
                "covered_ras": ["Asa Sul", "Guará"],
            },
            {
                "cnes": "CEAF-CEILANDIA",
                "name": "Farmácia de Ceilândia",
                "address": "EQNN 18/20",
                "neighborhood_or_ra": "Ceilândia",
                "pharmacy_type": "Farmácias do Componente Especializado (Alto Custo - CEAF)",
                "latitude": -15.8147,
                "longitude": -48.1066,
                "google_maps_url": "https://maps.google.com/?q=-15.8147,-48.1066",
                "covered_ras": ["Ceilândia", "Taguatinga"],
            },
            {
                "cnes": "UBS-TAGUATINGA-PERTO",
                "name": "UBS 1 Taguatinga",
                "address": "QNB 10",
                "neighborhood_or_ra": "Taguatinga",
                "pharmacy_type": "Farmácias das Unidades Básicas de Saúde (UBS)",
                "latitude": -15.8330,
                "longitude": -48.0560,
                "google_maps_url": "https://maps.google.com/?q=-15.833,-48.056",
            },
        ],
    }
    stock_payload = {
        "panel_updated_at_utc": updated_at,
        "synced_at_utc": synced_at,
        "items": [
            {
                "cod_produto": "101",
                "desc_produto": "ADALIMUMABE 40 MG SERINGA",
                "unidade": "Ceilândia",
                "disp_estoque": "COM ESTOQUE",
                "origem_abastecimento": "Ministério da Saúde",
                "psicotropico": "Não",
                "ultima_atualizacao": updated_at,
            },
            {
                "cod_produto": "102",
                "desc_produto": "LOSARTANA 50 MG",
                "unidade": "Asa Sul",
                "disp_estoque": "SEM ESTOQUE",
                "origem_abastecimento": "SES-DF",
                "psicotropico": "Não",
                "ultima_atualizacao": updated_at,
            },
        ],
    }
    (base_dir / "df_pharmacies_geolocated.json").write_text(
        json.dumps(maps_payload, ensure_ascii=False), encoding="utf-8"
    )
    (base_dir / "ceaf_live_stock.json").write_text(
        json.dumps(stock_payload, ensure_ascii=False), encoding="utf-8"
    )


def test_repository_filtra_por_ra_gps_e_calcula_frescor(tmp_path: Path) -> None:
    now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
    fresh_ts = (now - timedelta(hours=12)).isoformat()
    _seed_files(tmp_path, updated_at=fresh_ts)
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)

    nearby = repo.find_nearby(ra="Taguatinga", lat=-15.815, lng=-48.107, limite=5)
    assert nearby.total == 2
    assert nearby.items[0].cnes == "CEAF-CEILANDIA"
    assert nearby.items[0].distance_km is not None
    assert nearby.items[0].distance_km < 1.0

    # Em busca por GPS ("Próximas"), a UBS mais próxima deve vir antes de um CEAF distante.
    gps_near_ubs = repo.find_nearby(lat=-15.8331, lng=-48.0561, limite=5)
    assert gps_near_ubs.items[0].cnes == "UBS-TAGUATINGA-PERTO"
    assert gps_near_ubs.items[0].distance_km is not None
    assert gps_near_ubs.items[1].distance_km is not None
    assert gps_near_ubs.items[0].distance_km < gps_near_ubs.items[1].distance_km

    gps_only = repo.find_nearby(lat=-15.815, lng=-48.107, limite=5)
    assert gps_only.total == 3
    assert gps_only.items[0].cnes == "CEAF-CEILANDIA"
    assert gps_only.items[1].cnes == "UBS-TAGUATINGA-PERTO"
    assert gps_only.items[2].cnes == "CEAF-ASA-SUL"

    fresh_stock = repo.query_ceaf_stock(q="adalimumabe", unidade="ceilandia", now_utc=now)
    assert fresh_stock.total == 1
    assert fresh_stock.stale_warning is False
    assert fresh_stock.cobertura_escopo == "CEAF_ALTO_CUSTO"
    assert fresh_stock.cobertura_ubs_disponivel is False

    # Coleta recente NÃO pode esconder fonte antiga (ex.: painel de 2020 coletado em 2026).
    _seed_files(
        tmp_path,
        updated_at="2020-01-01T13:00:00+00:00",
        synced_at=now.isoformat(),
    )
    old_source_repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    old_source_stock = old_source_repo.query_ceaf_stock(q="adalimumabe", now_utc=now)
    assert old_source_stock.stale_warning is True
    assert old_source_stock.updated_at == "2020-01-01T13:00:00+00:00"
    assert old_source_stock.synced_at_utc == now.isoformat()

    stale_ts = (now - timedelta(hours=49)).isoformat()
    _seed_files(tmp_path, updated_at=stale_ts)
    stale_repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    stale_stock = stale_repo.query_ceaf_stock(q="adalimumabe", now_utc=now)
    assert stale_stock.stale_warning is True


def test_repository_ausente_ou_corrompido_falha_com_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_ausente = LocalPharmacyStockRepository(data_dir=tmp_path)
    with pytest.raises(SnapshotIndisponivelError):
        repo_ausente.find_nearby(ra="Ceilândia")
    with pytest.raises(SnapshotIndisponivelError):
        repo_ausente.query_ceaf_stock(q="adalimumabe")

    # JSON inválido
    (tmp_path / "df_pharmacies_geolocated.json").write_text("{invalido", encoding="utf-8")
    (tmp_path / "ceaf_live_stock.json").write_text("{invalido", encoding="utf-8")
    with pytest.raises(SnapshotIndisponivelError):
        LocalPharmacyStockRepository(data_dir=tmp_path).find_nearby(ra="Ceilândia")
    with pytest.raises(SnapshotIndisponivelError):
        LocalPharmacyStockRepository(data_dir=tmp_path).query_ceaf_stock(q="adalimumabe")

    # Estrutura inválida (raiz não é dict ou lista contém item não-dict)
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps({"pharmacies": [123]}), encoding="utf-8"
    )
    (tmp_path / "ceaf_live_stock.json").write_text(json.dumps([]), encoding="utf-8")
    with pytest.raises(SnapshotIndisponivelError):
        LocalPharmacyStockRepository(data_dir=tmp_path).find_nearby(ra="Ceilândia")
    with pytest.raises(SnapshotIndisponivelError):
        LocalPharmacyStockRepository(data_dir=tmp_path).query_ceaf_stock(q="adalimumabe")

    # Rotas HTTP devolvem 503 sanitizado com cabeçalhos e X-Request-ID quando snapshot falta.
    with TestClient(app) as client:
        monkeypatch.setattr("app.api.routes.pharmacies._stock_repo", lambda: repo_ausente)
        for rota in ("/api/v1/pharmacies/nearby", "/api/v1/ceaf-stock"):
            resp = client.get(rota)
            assert resp.status_code == 503
            assert "detail" in resp.json()
            assert resp.headers["X-Request-ID"]
            assert resp.headers["Cache-Control"] == "no-store"
            assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_rotas_http_pharmacies_e_ceaf_stock() -> None:
    with TestClient(app) as client:
        pharm = client.get("/api/v1/pharmacies/nearby", params={"ra": "Ceilândia", "limite": 5})
        assert pharm.status_code == 200
        pharm_data = pharm.json()
        assert pharm_data["total"] >= 1
        # CEAF de Ceilândia consolidado pelo CNES oficial 6926967 (sem duplicata CEAF-CEILANDIA).
        assert any(it["cnes"] == "6926967" for it in pharm_data["items"])
        assert not any(it["cnes"] == "CEAF-CEILANDIA" for it in pharm_data["items"])

        bad_gps = client.get("/api/v1/pharmacies/nearby", params={"lat": -15.8})
        assert bad_gps.status_code == 422

        out_of_range = client.get("/api/v1/pharmacies/nearby", params={"lat": 95.0, "lng": -48.0})
        assert out_of_range.status_code == 422

        nan_gps = client.get("/api/v1/pharmacies/nearby", params={"lat": "nan", "lng": -48.0})
        assert nan_gps.status_code == 422

        sem_correspondencia_pharm = client.get(
            "/api/v1/pharmacies/nearby", params={"ra": "RegiaoInexistenteXYZ"}
        )
        assert sem_correspondencia_pharm.status_code == 200
        assert sem_correspondencia_pharm.json()["total"] == 0
        assert sem_correspondencia_pharm.json()["items"] == []

        sem_correspondencia_stock = client.get(
            "/api/v1/ceaf-stock", params={"q": "medicamento_inexistente_xyz"}
        )
        assert sem_correspondencia_stock.status_code == 200
        assert sem_correspondencia_stock.json()["total"] == 0
        assert sem_correspondencia_stock.json()["items"] == []

        stock = client.get(
            "/api/v1/ceaf-stock", params={"q": "adalimumabe", "unidade": "Ceilândia"}
        )
        assert stock.status_code == 200
        stock_data = stock.json()
        assert stock_data["cobertura_escopo"] == "CEAF_ALTO_CUSTO"
        assert stock_data["cobertura_ubs_disponivel"] is False
        assert stock_data["total"] >= 1
        assert stock_data["synced_at_utc"] is not None
        if any(item["updated_at"] is None for item in stock_data["items"]):
            assert stock_data["updated_at"] is None
            assert stock_data["stale_warning"] is True
        elif stock_data["updated_at"] is None:
            assert stock_data["stale_warning"] is True

        cpf = "123.456.789-00"
        pharm_pii = client.get("/api/v1/pharmacies/nearby", params={"ra": f"Ceilândia {cpf}"})
        assert pharm_pii.status_code == 200
        assert cpf not in pharm_pii.text
        assert "[CPF_MASCARADO_LGPD]" in pharm_pii.json()["ra"]

        stock_pii = client.get(
            "/api/v1/ceaf-stock",
            params={"q": f"adalimumabe {cpf}", "unidade": f"CPF {cpf}"},
        )
        assert stock_pii.status_code == 200
        assert cpf not in stock_pii.text
        assert "[CPF_MASCARADO_LGPD]" in stock_pii.json()["query"]
        assert "[CPF_MASCARADO_LGPD]" in stock_pii.json()["unidade"]


def test_frescor_por_item_nao_herda_data_recente_do_painel(tmp_path: Path) -> None:
    now = datetime(2026, 11, 26, 12, tzinfo=UTC)
    _seed_files(tmp_path, updated_at=now.isoformat(), synced_at=now.isoformat())
    path = tmp_path / "ceaf_live_stock.json"
    raw = json.loads(path.read_text())
    raw["items"][1]["ultima_atualizacao"] = "05/11/2026 13:45:15"
    path.write_text(json.dumps(raw))
    repo = LocalPharmacyStockRepository(tmp_path)
    old = repo.query_ceaf_stock(q="losartana", now_utc=now)
    assert old.updated_at == "2026-11-05T16:45:15+00:00"
    assert old.stale_warning and old.items[0].stale_warning
    fresh = repo.query_ceaf_stock(q="adalimumabe", now_utc=now)
    assert not fresh.stale_warning
    assert fresh.items[0].updated_at == now.isoformat()
    # O limite da página não pode esconder a existência de resultados antigos.
    mixed = repo.query_ceaf_stock(limite=1, now_utc=now)
    assert mixed.total == 2 and len(mixed.items) == 1
    assert mixed.stale_warning and mixed.updated_at == old.updated_at
    empty = repo.query_ceaf_stock(q="inexistente", now_utc=now)
    assert empty.updated_at is None and empty.stale_warning


def test_data_desconhecida_ou_futura_nunca_confirma_frescor(tmp_path: Path) -> None:
    now = datetime(2026, 11, 26, 12, tzinfo=UTC)
    for value in (None, "", "inválida", "2099-01-01T00:00:00Z"):
        _seed_files(tmp_path, updated_at=now.isoformat())
        path = tmp_path / "ceaf_live_stock.json"
        raw = json.loads(path.read_text())
        raw["items"][0]["ultima_atualizacao"] = value
        path.write_text(json.dumps(raw))
        result = LocalPharmacyStockRepository(tmp_path).query_ceaf_stock(now_utc=now)
        assert result.stale_warning
        assert result.items[0].stale_warning
        if value != "2099-01-01T00:00:00Z":
            assert result.updated_at is None
            assert result.items[0].updated_at is None


@pytest.mark.parametrize(
    "farmacia_invalida",
    [
        {},
        {
            "cnes": "CEAF-1",
            "name": "",
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
        },
        {
            "cnes": "CEAF-1",
            "name": 42,
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
        },
        {
            "cnes": "CEAF-1",
            "name": "Farmácia",
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
            "latitude": "texto",
        },
        {
            "cnes": "CEAF-1",
            "name": "Farmácia",
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
            "latitude": True,
        },
        {
            "cnes": "CEAF-1",
            "name": "Farmácia",
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
            "covered_ras": "Asa Sul",
        },
        {
            "cnes": "CEAF-1",
            "name": "Farmácia",
            "address": "Rua A",
            "neighborhood_or_ra": "Asa Sul",
            "pharmacy_type": "CEAF",
            "covered_ras": [123],
        },
    ],
)
def test_repository_rejeita_farmacia_invalida_com_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, farmacia_invalida: dict[str, object]
) -> None:
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps({"pharmacies": [farmacia_invalida]}), encoding="utf-8"
    )
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    with pytest.raises(SnapshotIndisponivelError):
        repo.find_nearby(ra="Asa Sul")
    with TestClient(app) as client:
        monkeypatch.setattr("app.api.routes.pharmacies._stock_repo", lambda: repo)
        assert client.get("/api/v1/pharmacies/nearby").status_code == 503


@pytest.mark.parametrize(
    "payload_estoque",
    [
        {"items": [{}]},
        {
            "items": [
                {
                    "cod_produto": "101",
                    "desc_produto": "",
                    "unidade": "Asa Sul",
                    "disp_estoque": "COM ESTOQUE",
                }
            ]
        },
        {
            "items": [
                {
                    "cod_produto": None,
                    "desc_produto": "LOSARTANA",
                    "unidade": "Asa Sul",
                    "disp_estoque": "COM ESTOQUE",
                }
            ]
        },
        {
            "items": [
                {
                    "cod_produto": "101",
                    "desc_produto": 123,
                    "unidade": "Asa Sul",
                    "disp_estoque": "COM ESTOQUE",
                }
            ]
        },
        {
            "items": [
                {
                    "cod_produto": "101",
                    "desc_produto": "LOSARTANA",
                    "unidade": "Asa Sul",
                    "disp_estoque": "COM ESTOQUE",
                    "ultima_atualizacao": 123,
                }
            ]
        },
        {
            "synced_at_utc": 999,
            "items": [
                {
                    "cod_produto": "101",
                    "desc_produto": "LOSARTANA",
                    "unidade": "Asa Sul",
                    "disp_estoque": "COM ESTOQUE",
                }
            ],
        },
    ],
)
def test_repository_rejeita_item_estoque_invalido_com_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload_estoque: dict[str, object]
) -> None:
    (tmp_path / "ceaf_live_stock.json").write_text(json.dumps(payload_estoque), encoding="utf-8")
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    with pytest.raises(SnapshotIndisponivelError):
        repo.query_ceaf_stock(q="losartana")
    with TestClient(app) as client:
        monkeypatch.setattr("app.api.routes.pharmacies._stock_repo", lambda: repo)
        assert client.get("/api/v1/ceaf-stock").status_code == 503


def test_repository_aceita_opcionais_ausentes_e_snapshots_reais(tmp_path: Path) -> None:
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps(
            {
                "pharmacies": [
                    {
                        "cnes": "UBS-1",
                        "name": "UBS 1 Asa Sul",
                        "address": "SGAS 612",
                        "neighborhood_or_ra": "Asa Sul",
                        "pharmacy_type": "UBS",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "cod_produto": "101",
                        "desc_produto": "LOSARTANA 50 MG",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                        "ultima_atualizacao": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    pharm = repo.find_nearby(ra="Asa Sul")
    assert pharm.total == 1
    assert pharm.items[0].latitude is None
    assert pharm.items[0].covered_ras is None
    stock = repo.query_ceaf_stock(q="losartana")
    assert stock.total == 1
    assert stock.stale_warning is True
    assert stock.updated_at is None

    # Snapshots reais versionados no repositório devem passar integralmente na validação.
    repo_real = LocalPharmacyStockRepository()
    assert repo_real.find_nearby(limite=1).total > 0
    assert repo_real.query_ceaf_stock(limite=1).total > 0


def test_repository_usa_campo_alternativo_na_leitura_quando_principal_nulo_ou_vazio(
    tmp_path: Path,
) -> None:
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps(
            {
                "pharmacies": [
                    {
                        "cnes": "CEAF-GAMA",
                        "name": "CEAF Gama",
                        "address": "Área Especial",
                        "neighborhood_or_ra": "Gama",
                        "pharmacy_type": "CEAF",
                        "google_maps_url": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "cod_produto": None,
                        "cod_produto2": "123",
                        "desc_produto": "",
                        "medicamento": "Teste",
                        "unidade": None,
                        "farmacia": "Gama",
                        "disp_estoque": "COM ESTOQUE",
                        "origem_abastecimento": None,
                        "psicotropico": None,
                        "ultima_atualizacao": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)

    pharm = repo.find_nearby(ra="Gama")
    assert pharm.total == 1
    assert pharm.items[0].google_maps_url == ""

    stock = repo.query_ceaf_stock(q="teste", unidade="gama")
    assert stock.total == 1
    item = stock.items[0]
    assert item.cod_produto == "123"
    assert item.desc_produto == "Teste"
    assert item.unidade == "Gama"
    assert item.disp_estoque == "COM ESTOQUE"
    assert item.origem_abastecimento == ""
    assert item.psicotropico == ""
    assert item.ultima_atualizacao == ""


def test_find_nearby_usa_ra_canonica_e_ceaf_expande_abreviacoes_sem_confundir_vias(
    tmp_path: Path,
) -> None:
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps(
            {
                "pharmacies": [
                    {
                        "cnes": "0010545",
                        "name": "HRBZ",
                        "address": "AREA ESPECIAL Nº 2",
                        "neighborhood_or_ra": "SETOR TRADICIONAL",
                        "ra_canonica": "Brazlândia",
                        "subarea": "Setor Tradicional",
                        "pharmacy_type": "Farmácias da Atenção Secundária",
                        "cep": "72705-900",
                        "phone": "(61) 3479-9600",
                        "coord_verified": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "cod_produto": "101",
                        "desc_produto": "ABATACEPTE 250 MG PÓ P/ SUSP INJ (FR-AMP) GRUPO 1.A",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                    },
                    {
                        "cod_produto": "102",
                        "desc_produto": "SALMETEROL + FLUTICASONA 50 + 500 MCG AEROSSOL ORAL",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                    },
                    {
                        "cod_produto": "103",
                        "desc_produto": "CALCITONINA 200 UI SPRAY NASAL",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    repo = LocalPharmacyStockRepository(data_dir=tmp_path)
    pharm = repo.find_nearby(ra="Brazlândia")
    assert pharm.total == 1
    assert pharm.items[0].ra_canonica == "Brazlândia"
    assert pharm.items[0].cep == "72705-900"

    susp = repo.query_ceaf_stock(q="abatacepte 250mg po para suspensao injetavel")
    assert susp.total == 1
    assert susp.items[0].cod_produto == "101"

    # Não inferir equivalência clínica entre spray nasal e aerossol oral.
    spray = repo.query_ceaf_stock(q="spray")
    assert [it.cod_produto for it in spray.items] == ["103"]
    aerossol = repo.query_ceaf_stock(q="aerossol")
    assert [it.cod_produto for it in aerossol.items] == ["102"]

    # Base real importada (unidades-sus-df-v1): 228 unidades únicas, 30 RAs e zero descartes.
    real = LocalPharmacyStockRepository().find_nearby(limite=25)
    assert real.total == 228
    braz = LocalPharmacyStockRepository().find_nearby(ra="Brazlândia", limite=25)
    assert any(it.cnes == "0010545" for it in braz.items)


def test_nearby_pfpb_distancia_cep_e_raio_sem_inventar_coordenadas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalogo = carregar_catalogo_ubs()

    class _ProvedorCepFake:
        def __init__(self, local: LocalizacaoCep | None) -> None:
            self.local = local

        async def consultar(self, cep: str) -> LocalizacaoCep | None:
            return self.local

    # Ponto verificado em Ceilândia QNM 12 (-15.8136693, -48.1065005).
    with TestClient(app) as client:
        resp_gps = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "pfpb", "lat": -15.8136693, "lng": -48.1065005, "raio_km": 1.0},
        )
        assert resp_gps.status_code == 200
        dados_gps = resp_gps.json()
        assert dados_gps["total"] >= 1
        assert all(
            item["coord_verified"] is True
            and item["stock_realtime"] is False
            and item["distance_km"] is not None
            and item["distance_km"] <= 1.0
            for item in dados_gps["items"]
        )

        # CEP com coordenada verificada -> calcula distância e aplica raio_km.
        resolver_coords = ResolveCepToUbsUseCase(
            catalogo,
            _ProvedorCepFake(
                LocalizacaoCep(
                    fonte="ses_df",
                    ra="Ceilândia",
                    latitude=-15.8136693,
                    longitude=-48.1065005,
                )
            ),
        )
        monkeypatch.setattr("app.api.routes.pharmacies.get_cep_lookup", lambda: resolver_coords)
        resp_cep_coords = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "cep": "72210-120", "raio_km": 2.0, "limite": 20},
        )
        assert resp_cep_coords.status_code == 200
        dados_cep = resp_cep_coords.json()
        assert dados_cep["escopo_aplicado"] == "perimetro"
        assert dados_cep["raio_km_aplicado"] == 2.0
        assert dados_cep["total"] >= 1
        assert "72210" not in dados_cep["ra"]
        assert all(
            item["coord_verified"] is True
            and item["distance_km"] is not None
            and item["distance_km"] <= 2.0
            for item in dados_cep["items"]
        )
        distancias = [item["distance_km"] for item in dados_cep["items"]]
        assert distancias == sorted(distancias)

        # Duas primeiras páginas em rede=todas devem corresponder exatamente à ordem global.
        p1 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "cep": "72210-120", "raio_km": 5.0, "offset": 0, "limite": 4},
        ).json()
        p2 = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "todas",
                "cep": "72210-120",
                "raio_km": 5.0,
                "offset": p1["next_offset"],
                "limite": 4,
            },
        ).json()
        global_top8 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "cep": "72210-120", "raio_km": 5.0, "offset": 0, "limite": 8},
        ).json()
        assert p1["next_offset"] == 4 and p1["has_more"] is True
        ids_p1_p2 = [it.get("establishment_id") or it["cnes"] for it in (p1["items"] + p2["items"])]
        ids_global = [it.get("establishment_id") or it["cnes"] for it in global_top8["items"]]
        assert ids_p1_p2 == ids_global
        assert len(ids_p1_p2) == len(set(ids_p1_p2))

        # "Toda a RA" com CEP sem raio_km: filtra pela RA, mantém verificadas
        # primeiro e pagina sem saltos.
        ra_p1 = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "todas",
                "ra": "Ceilândia",
                "cep": "72210-120",
                "offset": 0,
                "limite": 5,
            },
        ).json()
        ra_p2 = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "todas",
                "ra": "Ceilândia",
                "cep": "72210-120",
                "offset": ra_p1["next_offset"],
                "limite": 5,
            },
        ).json()
        ra_global = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "todas",
                "ra": "Ceilândia",
                "cep": "72210-120",
                "offset": 0,
                "limite": 10,
            },
        ).json()
        assert ra_p1["escopo_aplicado"] == "ra"
        assert ra_p1["raio_km_aplicado"] is None
        assert [
            it.get("establishment_id") or it["cnes"] for it in (ra_p1["items"] + ra_p2["items"])
        ] == [it.get("establishment_id") or it["cnes"] for it in ra_global["items"]]

        # "Todo o DF" sem cep, ra e raio_km também ordena globalmente antes de paginar.
        df_p1 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "offset": 0, "limite": 6},
        ).json()
        df_p2 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "offset": df_p1["next_offset"], "limite": 6},
        ).json()
        df_global = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "offset": 0, "limite": 12},
        ).json()
        assert df_p1["escopo_aplicado"] == "df"
        assert df_p1["raio_km_aplicado"] is None
        ids_df = [
            it.get("establishment_id") or it["cnes"] for it in (df_p1["items"] + df_p2["items"])
        ]
        assert ids_df == [it.get("establishment_id") or it["cnes"] for it in df_global["items"]]
        assert len(ids_df) == len(set(ids_df))

        # CEP sem coordenadas -> fallback por ra_canonica sem inventar distance_km
        # nem escopo de perímetro.
        resolver_sem_coords = ResolveCepToUbsUseCase(
            catalogo,
            _ProvedorCepFake(LocalizacaoCep(fonte="viacep", ra="Planaltina", bairro="Planaltina")),
        )
        monkeypatch.setattr("app.api.routes.pharmacies.get_cep_lookup", lambda: resolver_sem_coords)
        resp_fallback = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "pfpb", "cep": "73330-002", "raio_km": 3.0, "limite": 50},
        )
        assert resp_fallback.status_code == 200
        dados_fb = resp_fallback.json()
        assert dados_fb["ra"] == "Planaltina"
        assert dados_fb["escopo_aplicado"] == "ra"
        assert dados_fb["raio_km_aplicado"] is None
        assert dados_fb["total"] >= 1
        assert all(item["ra_canonica"] == "Planaltina" for item in dados_fb["items"])
        assert all(item["distance_km"] is None for item in dados_fb["items"])
        assert any(item["coord_verified"] is False for item in dados_fb["items"])
        verif_flags = [bool(item["coord_verified"]) for item in dados_fb["items"]]
        assert verif_flags == sorted(verif_flags, reverse=True)

        # CEP sem coordenadas em rede=todas também sinaliza escopo "ra" e mantém páginas alinhadas.
        fb_todas_p1 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "cep": "73330-002", "raio_km": 3.0, "offset": 0, "limite": 4},
        ).json()
        fb_todas_p2 = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "todas",
                "cep": "73330-002",
                "raio_km": 3.0,
                "offset": fb_todas_p1["next_offset"],
                "limite": 4,
            },
        ).json()
        fb_todas_global = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "todas", "cep": "73330-002", "raio_km": 3.0, "offset": 0, "limite": 8},
        ).json()
        assert fb_todas_p1["escopo_aplicado"] == "ra"
        assert fb_todas_p1["raio_km_aplicado"] is None
        assert all(it["distance_km"] is None for it in fb_todas_p1["items"] + fb_todas_p2["items"])
        assert [
            it.get("establishment_id") or it["cnes"]
            for it in (fb_todas_p1["items"] + fb_todas_p2["items"])
        ] == [it.get("establishment_id") or it["cnes"] for it in fb_todas_global["items"]]
        flags_global = [bool(it["coord_verified"]) for it in fb_todas_global["items"]]
        assert flags_global == sorted(flags_global, reverse=True)

        # Filtro explícito de UBS vs. Alto Custo (CEAF) sem quebrar paginação nem total.
        ubs_p1 = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "sus_df", "tipo_sus": "ubs", "offset": 0, "limite": 5},
        ).json()
        ubs_p2 = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "sus_df",
                "tipo_sus": "ubs",
                "offset": ubs_p1["next_offset"],
                "limite": 5,
            },
        ).json()
        assert ubs_p1["tipo_sus"] == "ubs"
        assert ubs_p1["total"] > 0
        ubs_combinados = ubs_p1["items"] + ubs_p2["items"]
        assert len(ubs_combinados) == 10
        assert all((it.get("unit_category") or "").upper() == "UBS" for it in ubs_combinados)

        ceaf_resp = client.get(
            "/api/v1/pharmacies/nearby",
            params={"rede": "sus_df", "tipo_sus": "alto_custo", "limite": 20},
        ).json()
        assert ceaf_resp["tipo_sus"] == "alto_custo"
        assert ceaf_resp["total"] >= 1
        assert all(
            (it.get("unit_category") or "").upper() == "CEAF"
            or "alto custo" in it["pharmacy_type"].lower()
            for it in ceaf_resp["items"]
        )

        # Match exato de `ra_canonica` evita vazamento por substring no endereço.
        monkeypatch.setattr("app.api.routes.pharmacies.get_cep_lookup", lambda: resolver_coords)
        ubs_raio = client.get(
            "/api/v1/pharmacies/nearby",
            params={
                "rede": "sus_df",
                "tipo_sus": "ubs",
                "cep": "72210-120",
                "raio_km": 5.0,
                "limite": 20,
            },
        ).json()
        assert ubs_raio["escopo_aplicado"] == "perimetro"
        assert ubs_raio["total"] >= 1
        assert all(
            it["coord_verified"] is True and (it.get("unit_category") or "").upper() == "UBS"
            for it in ubs_raio["items"]
        )

        assert redigir_query("cep=72210-120&raio_km=2.0") == f"cep={REDIGIDO}&raio_km={REDIGIDO}"


def test_find_nearby_exige_match_exato_quando_ra_canonica_esta_presente(tmp_path: Path) -> None:
    (tmp_path / "df_pharmacies_geolocated.json").write_text(
        json.dumps(
            {
                "pharmacies": [
                    {
                        "cnes": "1000001",
                        "name": "UBS 1 Taguatinga",
                        "address": "QNA 10",
                        "neighborhood_or_ra": "Taguatinga",
                        "ra_canonica": "Taguatinga",
                        "pharmacy_type": "Farmácias das Unidades Básicas de Saúde (UBS)",
                        "unit_category": "UBS",
                        "coord_verified": True,
                        "latitude": -15.83,
                        "longitude": -48.05,
                    },
                    {
                        "cnes": "1000002",
                        "name": "UBS 1 Samambaia",
                        "address": "QS 402 perto de Taguatinga",
                        "neighborhood_or_ra": "Samambaia",
                        "ra_canonica": "Samambaia",
                        "pharmacy_type": "Farmácias das Unidades Básicas de Saúde (UBS)",
                        "unit_category": "UBS",
                        "coord_verified": True,
                        "latitude": -15.87,
                        "longitude": -48.09,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "ceaf_live_stock.json").write_text(json.dumps({"items": []}), encoding="utf-8")
    res = LocalPharmacyStockRepository(data_dir=tmp_path).find_nearby(ra="Taguatinga", limite=10)
    assert [it.cnes for it in res.items] == ["1000001"]
