"""Catálogo Gold PFPB, carregado somente a partir dos artefatos de consumo."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any

from app.application.pharmacy_stock import PharmacyLocationDTO, SnapshotIndisponivelError
from app.core.config import settings
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    _optional_float,
    haversine_km,
)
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

    def search(
        self,
        *,
        ra: str,
        q: str,
        cnpj: str = "",
        lat: float | None = None,
        lng: float | None = None,
        raio_km: float | None = None,
    ) -> list[PharmacyLocationDTO]:
        rows, index, updated_at = self._load()
        has_q = bool(normalizar_texto_pt(q))
        ids = (
            [hit.chunk_id for hit in index.search(q, top_k=len(rows), min_score=0.01)]
            if has_q
            else sorted(rows, key=lambda key: (normalizar_texto_pt(rows[key]["name"]), key))
        )
        ordem_busca = {key: idx for idx, key in enumerate(ids)}
        ra_normalizada = normalizar_texto_pt(ra.removesuffix(" - DF"))
        has_gps = lat is not None and lng is not None
        resultados: list[PharmacyLocationDTO] = []
        for key in ids:
            row = rows[key]
            if cnpj and row["cnpj_digits"] != cnpj:
                continue
            if ra_normalizada and normalizar_texto_pt(row["ra_canonica"] or "") != ra_normalizada:
                continue
            row_lat = _optional_float(row.get("latitude"))
            row_lng = _optional_float(row.get("longitude"))
            verified = (
                bool(row.get("coord_verified")) and row_lat is not None and row_lng is not None
            )
            if not verified:
                row_lat = None
                row_lng = None
            dist_km: float | None = None
            if (
                lat is not None
                and lng is not None
                and verified
                and row_lat is not None
                and row_lng is not None
            ):
                dist_km = round(haversine_km(lat, lng, row_lat, row_lng), 2)
            if has_gps and raio_km is not None and (dist_km is None or dist_km > raio_km):
                continue
            cep_val = row.get("cep")
            phone_val = row.get("phone")
            maps_val = row.get("google_maps_url")
            resultados.append(
                PharmacyLocationDTO(
                    cnes="",
                    establishment_id=key,
                    rede="pfpb",
                    name=row["name"],
                    address=row["address"],
                    neighborhood_or_ra=row["bairro_original"] or row["ra_canonica"] or "",
                    pharmacy_type="Farmácia Popular",
                    latitude=row_lat,
                    longitude=row_lng,
                    google_maps_url=maps_val if isinstance(maps_val, str) else "",
                    distance_km=dist_km,
                    ra_canonica=row["ra_canonica"],
                    subarea=row["subarea"],
                    cep=cep_val if isinstance(cep_val, str) and cep_val else None,
                    phone=phone_val if isinstance(phone_val, str) and phone_val else None,
                    coord_verified=verified,
                    coordinates_verified=verified,
                    stock_realtime=False,
                    source_declared_updated_at=updated_at,
                )
            )
        if has_gps:
            resultados.sort(
                key=lambda item: (
                    item.distance_km is None,
                    item.distance_km if item.distance_km is not None else float("inf"),
                    not bool(item.coord_verified),
                    normalizar_texto_pt(item.name),
                    item.establishment_id or "",
                )
            )
        else:
            resultados.sort(
                key=lambda item: (
                    not bool(item.coord_verified),
                    ordem_busca.get(item.establishment_id or "", len(ids)) if has_q else 0,
                    normalizar_texto_pt(item.name),
                    item.establishment_id or "",
                )
            )
        return resultados
