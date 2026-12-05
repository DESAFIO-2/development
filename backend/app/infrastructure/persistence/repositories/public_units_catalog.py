"""Carrega e verifica os artefatos territoriais empacotados com o backend."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.application.pharmacy_stock import SnapshotIndisponivelError
from app.core.config import settings
from app.domain.cep_ubs import FaixaCep, PublicUnitsCatalog, Territorio, Unidade
from app.retrieval.text_normalizer import normalizar_texto_pt


def carregar_catalogo_ubs(data_dir: Path | None = None) -> PublicUnitsCatalog:
    base = data_dir or settings.data_processed_dir
    try:
        return _carregar(base)
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise SnapshotIndisponivelError("Catálogo territorial SUS-DF indisponível.") from exc


def _carregar(base: Path) -> PublicUnitsCatalog:
    manifesto = json.loads((base.parent / "manifests/unidades_sus_df_source.json").read_bytes())

    def ler(nome: str) -> bytes:
        dados = (base / nome).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(dados).hexdigest() != manifesto["cep_consumer_artifacts_sha256_lf"][nome]:
            raise ValueError("Hash territorial divergente")
        return dados

    release = json.loads(ler("unidades_sus_df_v1/release.json"))
    raw = [json.loads(linha) for linha in ler("unidades_sus_df_v1/units.jsonl").splitlines()]
    canonico = json.dumps(
        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    checksum = hashlib.sha256(canonico).hexdigest()
    if (
        checksum != release["canonical_dataset_sha256"]
        or checksum != manifesto["canonical_dataset_sha256"]
        or release["release_fingerprint"] != manifesto["release_fingerprint"]
    ):
        raise ValueError("Release territorial divergente")
    vocab = json.loads(ler("vocab/df_ra_territorio.json"))
    pfpb = json.loads(ler("vocab/pfpb_ra_aliases.json"))
    unidades = tuple(
        Unidade(
            cnes=r["cnes"],
            nome=r["name"],
            endereco=r["address"],
            territorio=_territorio(r),
            cep_digits=r["cep_digits"],
            latitude=r["latitude"],
            longitude=r["longitude"],
            coordenada_verificada=r["coord_verified"],
        )
        for r in raw
        if r["unit_category"] == "UBS"
    )
    if not unidades or len({u.cnes for u in unidades}) != len(unidades):
        raise ValueError("Catálogo UBS vazio ou duplicado")
    aliases = {normalizar_texto_pt(r["ra_canonica"]): Territorio(r["ra_canonica"]) for r in raw}
    aliases.update({k: _territorio(v) for k, v in pfpb["aliases"].items() if v.get("ra")})
    aliases.update({k: _territorio(v) for k, v in vocab["unit_aliases"].items() if v.get("ra")})
    faixas = tuple(
        FaixaCep(r["prefix_start"], r["prefix_end"], _territorio(r))
        for r in vocab["cep_prefix_fallbacks"]
    )
    return PublicUnitsCatalog(unidades, aliases, faixas)


def _territorio(dados: dict[str, Any]) -> Territorio:
    return Territorio(str(dados.get("ra") or dados["ra_canonica"]), dados.get("subarea"))
