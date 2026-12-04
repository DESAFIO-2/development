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
        json.loads(line)["establishment_id"]
        for line in (audit / "exclusions.jsonl").read_bytes().splitlines()
    }
    repo = LocalPfpbRepository(data / "processed")
    rows = repo.search(ra="", q="")
    assert len(exclusions) == 84
    assert len(rows) == 328
    assert len({row.ra_canonica for row in rows}) == 30
    assert not (exclusions & {row.establishment_id for row in rows})
    assert all(
        row.distance_km is None
        and row.stock_realtime is False
        and row.coordinates_verified is False
        for row in rows
    )
    match = rows[0]
    assert match in repo.search(ra=match.ra_canonica or "", q=match.name)
