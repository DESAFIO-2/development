"""Catálogo Gold PFPB, carregado somente a partir dos artefatos de consumo."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any

from app.application.pharmacy_stock import PharmacyLocationDTO, SnapshotIndisponivelError
from app.core.config import settings
from app.retrieval.lexical_retrievers import BM25Retriever
from app.retrieval.schemas import NormativeChunkDTO
from app.retrieval.text_normalizer import normalizar_texto_pt

_CONTENT_FIELDS = (
    "cnpj_digits",
    "name",
    "razao_social",
    "address",
    "bairro_original",
    "ra_canonica",
    "subarea",
    "ra_resolution_method",
    "ra_rule_reference",
    "cep_digits",
    "cep",
    "phone",
    "latitude",
    "longitude",
    "coord_precision",
    "coord_source",
    "coord_verified",
    "active",
    "google_maps_url",
    "google_maps_url_kind",
)


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def content(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: " ".join(unicodedata.normalize("NFC", value).split())
        if isinstance(value := row.get(key), str)
        else value
        for key in _CONTENT_FIELDS
    }


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class LocalPfpbRepository:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or settings.data_processed_dir
        self._catalog: tuple[dict[str, dict[str, Any]], BM25Retriever, str] | None = None

    def _load(self) -> tuple[dict[str, dict[str, Any]], BM25Retriever, str]:
        if self._catalog is None:
            try:
                self._catalog = self._read_catalog()
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
                raise SnapshotIndisponivelError("Cadastro PFPB indisponível ou inválido.") from exc
        return self._catalog

    def _read_catalog(self) -> tuple[dict[str, dict[str, Any]], BM25Retriever, str]:
        folder = self.data_dir / "pfpb_v1"
        source = json.loads((self.data_dir.parent / "manifests/pfpb_v1_source.json").read_bytes())
        release_raw = (folder / "release.json").read_bytes().replace(b"\r\n", b"\n")
        catalog_raw = (folder / "establishments.jsonl").read_bytes().replace(b"\r\n", b"\n")
        release = json.loads(release_raw)
        unsigned = {key: val for key, val in release.items() if key != "release_fingerprint"}
        checksum = digest(catalog_raw)
        if (
            release["architecture"] != "pfpb-medallion-gold"
            or digest(canonical(unsigned)) != release["release_fingerprint"]
            or release["release_fingerprint"] != source["release_fingerprint"]
            or release["canonical_dataset_sha256"] != source["canonical_dataset_sha256"]
            or checksum != release["artifacts"]["establishments.jsonl"]
            or checksum != source["consumer_sha256_lf"]["establishments.jsonl"]
            or digest(release_raw) != source["consumer_sha256_lf"]["release.json"]
        ):
            raise ValueError("Manifesto PFPB divergente")
        rows: dict[str, dict[str, Any]] = {}
        documents = []
        for line in catalog_raw.splitlines():
            row = json.loads(line)
            key = row["establishment_id"]
            if (
                key in rows
                or row["review_status"] not in {"approved", "corrected"}
                or digest(canonical(content(row))) != row["content_sha256"]
            ):
                raise ValueError("Estabelecimento PFPB inválido")
            rows[key] = row
            documents.append(
                NormativeChunkDTO(
                    chunk_id=key,
                    source_id="PFPB",
                    document_title=row["name"],
                    section=row["ra_canonica"] or "",
                    page_number=None,
                    text=" ".join(row.get(f) or "" for f in ("address", "razao_social", "subarea")),
                    dcb_mentions=[],
                    route_category="FARMACIA_POPULAR",
                )
            )
        if (
            len(rows) != release["counts"]["approved"]
            or digest(canonical(sorted((content(row) for row in rows.values()), key=canonical)))
            != release["canonical_dataset_sha256"]
        ):
            raise ValueError("Catálogo PFPB divergente")
        return rows, BM25Retriever(documents), release["source"]["source_declared_updated_at"]

    def search(self, *, ra: str, q: str, cnpj: str = "") -> list[PharmacyLocationDTO]:
        rows, index, updated_at = self._load()
        ids = (
            [hit.chunk_id for hit in index.search(q, top_k=len(rows), min_score=0.01)]
            if normalizar_texto_pt(q)
            else sorted(rows, key=lambda key: (normalizar_texto_pt(rows[key]["name"]), key))
        )
        ra_normalizada = normalizar_texto_pt(ra.removesuffix(" - DF"))
        return [
            PharmacyLocationDTO(
                cnes="",
                establishment_id=key,
                rede="pfpb",
                name=row["name"],
                address=row["address"],
                neighborhood_or_ra=row["bairro_original"] or row["ra_canonica"] or "",
                pharmacy_type="Farmácia Popular",
                ra_canonica=row["ra_canonica"],
                subarea=row["subarea"],
                coord_verified=False,
                coordinates_verified=False,
                stock_realtime=False,
                source_declared_updated_at=updated_at,
            )
            for key in ids
            if (row := rows[key])
            and (not cnpj or row["cnpj_digits"] == cnpj)
            and (
                not ra_normalizada
                or normalizar_texto_pt(row["ra_canonica"] or "") == ra_normalizada
            )
        ]
