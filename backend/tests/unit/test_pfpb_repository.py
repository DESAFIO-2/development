"""Contrato do catálogo Gold e fronteira entre auditoria e consumo."""

import hashlib
import json
from pathlib import Path

from app.infrastructure.persistence.repositories.pfpb_repository import LocalPfpbRepository


def test_release_pfpb_separa_exclusoes_e_preserva_transparencia() -> None:
    data = Path(__file__).resolve().parents[3] / "data"
    release = json.loads((data / "processed/pfpb_v1/release.json").read_bytes())
    audit = data / "staging/pfpb_v1"
    for name in ("chunks.jsonl", "exclusions.jsonl", "domain_review.json"):
        raw = (audit / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(raw).hexdigest() == release["artifacts"][name]
    exclusions = {
        json.loads(line)["establishment_id"]: json.loads(line)
        for line in (audit / "exclusions.jsonl").read_bytes().splitlines()
    }
    repo = LocalPfpbRepository(data / "processed")
    rows = repo.search(ra="", q="")
    assert len(exclusions) == 89
    assert len(rows) == 323
    assert len({row.ra_canonica for row in rows if row.ra_canonica}) == 30
    assert not (set(exclusions) & {row.establishment_id for row in rows if row.establishment_id})

    verificadas = [row for row in rows if row.coord_verified is True]
    nao_verificadas = [row for row in rows if row.coord_verified is False]
    assert len(verificadas) == 110
    assert len(nao_verificadas) == 213
    assert len({row.ra_canonica for row in verificadas if row.ra_canonica}) == 25

    assert all(
        row.stock_realtime is False
        and row.distance_km is None
        and row.coordinates_verified is True
        and row.latitude is not None
        and row.longitude is not None
        and row.cep is not None
        and bool(row.google_maps_url)
        for row in verificadas
    )
    assert all(
        row.stock_realtime is False
        and row.distance_km is None
        and row.coordinates_verified is False
        and row.latitude is None
        and row.longitude is None
        for row in nao_verificadas
    )

    rejeitados_excluidos = {
        "00547992000171",
        "07767624000188",
        "03283251000119",
        "07250291000115",
        "23195696000154",
    }
    cnpjs_excluidos = {str(item["cnpj_digits"]) for item in exclusions.values()}
    assert rejeitados_excluidos <= cnpjs_excluidos
    for cnpj_rejeitado in sorted(rejeitados_excluidos):
        assert repo.search(ra="", q="", cnpj=cnpj_rejeitado) == []

    # 01276256001918 permanece ativo em Águas Claras, porém sem coordenadas verificadas.
    retido = repo.search(ra="", q="", cnpj="01276256001918")
    assert len(retido) == 1
    assert retido[0].ra_canonica == "Águas Claras"
    assert retido[0].coord_verified is False
    assert retido[0].latitude is None
    assert retido[0].longitude is None
    assert retido[0].distance_km is None

    # Busca por perímetro calcula distância apenas em coord_verified=True e não inventa coordenadas.
    amostra = verificadas[0]
    assert amostra.latitude is not None and amostra.longitude is not None
    proximas_sem_raio = repo.search(
        ra="",
        q="",
        lat=amostra.latitude,
        lng=amostra.longitude,
    )
    assert proximas_sem_raio[0].establishment_id == amostra.establishment_id
    assert proximas_sem_raio[0].distance_km == 0.0
    assert all(
        item.distance_km is None for item in proximas_sem_raio if item.coord_verified is False
    )

    proximas_2km = repo.search(
        ra="",
        q="",
        lat=amostra.latitude,
        lng=amostra.longitude,
        raio_km=2.0,
    )
    assert proximas_2km
    assert all(
        item.coord_verified is True and item.distance_km is not None and item.distance_km <= 2.0
        for item in proximas_2km
    )

    match = rows[0]
    assert match in repo.search(ra=match.ra_canonica or "", q=match.name)
