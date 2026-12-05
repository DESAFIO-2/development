"""Sincronizador público InfoSaúde-DF (CEAF + Estabelecimentos SES-DF) via Power BI DSR.

Portado e adaptado de Data-Science (`infosaude_client.py`) e data-engineering (`infosaude_live.py`)
usando apenas biblioteca padrão Python (`urllib.request`) com validação estrita de HTTPS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.domain.stock_dates import parse_source_timestamp_utc

POWERBI_QUERY_ENDPOINT = (
    "https://wabi-brazil-south-api.analysis.windows.net/public/reports/querydata?synchronous=true"
)

CEAF_RESOURCE_KEY = "a665320c-1f2b-43cd-8380-6d39f535daf9"
CEAF_MODEL_ID = 10730466
CEAF_DATASET_ID = "424ade14-3f72-4830-a4dc-ab612ad877ee"

DOC_MAPS_RESOURCE_KEY = "d77b9ba0-317a-4041-88a0-3241c35384ac"
DOC_MAPS_MODEL_ID = 10722913
DOC_MAPS_DATASET_ID = "c021e607-7580-407e-bbab-4312c5c14cd9"

CEAF_SOURCE_URL = (
    "https://info.saude.df.gov.br/saude-do-cidadao/"
    "painel-infosaude-farmacias-de-alto-custo/estoque-de-medicamentos/"
)
MAPS_SOURCE_URL = "https://info.saude.df.gov.br/como-garantir-seu-medicamento/"

_CEAF_LEGACY_CNES_ALIASES: dict[str, str] = {
    "CEAF-ASA-SUL": "2816741",
    "CEAF-CEILANDIA": "6926967",
    "CEAF-GAMA": "9317368",
}

_CEAF_POLOS: tuple[dict[str, Any], ...] = (
    {
        "cnes": "2816741",
        "name": "Farmácia Asa Sul",
        "address": "Estação 102 Sul do Metrô - Subsolo, Asa Sul, Brasília - DF",
        "neighborhood_or_ra": "Plano Piloto (Asa Sul)",
        "ra_canonica": "Plano Piloto",
        "subarea": "Asa Sul",
        "pharmacy_type": "Farmácias do Componente Especializado (Alto Custo - CEAF)",
        "unit_category": "CEAF",
        "latitude": -15.805559821788533,
        "longitude": -47.89002923432857,
        "coord_precision": "infosaude_oficial",
        "coord_source": "infosaude_df",
        "coord_verified": True,
        "google_maps_url": (
            "https://www.google.com/maps/search/?api=1&query=-15.805559821788533,-47.89002923432857"
        ),
        "google_maps_embed": (
            "https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d286.72761747631563"
            "!2d-47.89002923432857!3d-15.805559821788533!2m3!1f0!2f0!3f0!3m2!1i1024!2i768"
            "!4f13.1!3m3!1m2!1s0x935a3adb7bd1d10b%3A0xb17bca81dd027fa6"
            "!2sFARMACIA%20DE%20MEDICAMENTOS%20EXCEPCIONAIS%20GDF!5e1!3m2!1spt-BR!2sbr"
            "!4v1766426434963!5m2!1spt-BR!2sbr"
        ),
        "covered_ras": [
            "Asa Norte",
            "Asa Sul",
            "Cruzeiro",
            "Guará",
            "Itapoã",
            "Jardim Botânico",
            "Lago Norte",
            "Lago Sul",
            "Noroeste",
            "Núcleo Bandeirante",
            "Paranoá",
            "Planaltina",
            "São Sebastião",
            "Sobradinho",
            "Sudoeste",
            "Varjão",
        ],
    },
    {
        "cnes": "6926967",
        "name": "Farmácia de Ceilândia",
        "address": "EQNN 18/20 Bloco B, Praça do Cidadão, Ceilândia Sul - DF",
        "neighborhood_or_ra": "Ceilândia",
        "ra_canonica": "Ceilândia",
        "subarea": None,
        "pharmacy_type": "Farmácias do Componente Especializado (Alto Custo - CEAF)",
        "unit_category": "CEAF",
        "latitude": -15.81326621527724,
        "longitude": -48.103544303105835,
        "coord_precision": "infosaude_oficial",
        "coord_source": "infosaude_df",
        "coord_verified": True,
        "google_maps_url": (
            "https://www.google.com/maps/search/?api=1&query=-15.81326621527724,-48.103544303105835"
        ),
        "google_maps_embed": (
            "https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d2222.59206681104"
            "!2d-48.103544303105835!3d-15.81326621527724!2m3!1f0!2f0!3f0!3m2!1i1024!2i768"
            "!4f13.1!3m3!1m2!1s0x935bcc94d1dd09c7%3A0x277e0824b592cd8"
            "!2sFarm%C3%A1cia%20de%20Alto%20Custo%20-%20N%C3%BAcleo%20de%20Farm%C3%A1cia%20do%20Componente%20Especializado%20em%20Ceil%C3%A2ndia"
            "!5e1!3m2!1spt-BR!2sbr!4v1766429117621!5m2!1spt-BR!2sbr"
        ),
        "covered_ras": [
            "Águas Claras",
            "Arniqueira",
            "Brazlândia",
            "Candangolândia",
            "Ceilândia",
            "Estrutural",
            "Park Way",
            "Recanto das Emas",
            "Riacho Fundo I",
            "Riacho Fundo II",
            "Samambaia",
            "Sol Nascente/Pôr do Sol",
            "Taguatinga",
            "Vicente Pires",
        ],
    },
    {
        "cnes": "9317368",
        "name": "Farmácia do Gama",
        "address": "Praça 1, Setor Leste (ao lado da Rodoviária), Gama - DF",
        "neighborhood_or_ra": "Gama",
        "ra_canonica": "Gama",
        "subarea": None,
        "pharmacy_type": "Farmácias do Componente Especializado (Alto Custo - CEAF)",
        "unit_category": "CEAF",
        "latitude": -16.017227608050273,
        "longitude": -48.05926166661034,
        "coord_precision": "infosaude_oficial",
        "coord_source": "infosaude_df",
        "coord_verified": True,
        "google_maps_url": (
            "https://www.google.com/maps/search/?api=1&query=-16.017227608050273,-48.05926166661034"
        ),
        "google_maps_embed": (
            "https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d1620.2689645415064"
            "!2d-48.05926166661034!3d-16.017227608050273!2m3!1f0!2f0!3f0!3m2!1i1024!2i768"
            "!4f13.1!3m3!1m2!1s0x935981007db4f46d%3A0x6aed65bd356d2a67"
            "!2sFarm%C3%A1cia%20de%20Alto%20Custo%20do%20Gama!5e1!3m2!1spt-BR!2sbr"
            "!4v1766425996159!5m2!1spt-BR!2sbr"
        ),
        "covered_ras": ["Gama", "Santa Maria"],
    },
)


UBS_RESOURCE_KEY = "5ccba871-5230-4333-86f6-7fc3a29b5d5b"


def decode_powerbi_dsr(ds_block: dict[str, Any]) -> list[list[Any]]:
    """Descomprime o bloco DSR do Power BI aplicando máscaras `R`, `Ø` e `ValueDicts`."""
    ph_list = ds_block.get("PH", [])
    if not ph_list or "DM0" not in ph_list[0]:
        return []
    dm0 = ph_list[0]["DM0"]
    if not dm0:
        return []

    vdicts: dict[str, list[Any]] = ds_block.get("ValueDicts", {})
    schema = dm0[0].get("S", [])
    col_dicts = [col_spec.get("DN") for col_spec in schema]
    n_cols = len(schema)

    prev_row: list[Any] = [None] * n_cols
    decoded: list[list[Any]] = []
    for item in dm0:
        c_vals = item.get("C", [])
        r_mask = int(item.get("R", 0))
        null_mask = int(item.get("Ø", 0))
        row: list[Any] = [None] * n_cols
        c_idx = 0

        for col_i in range(n_cols):
            if (r_mask >> col_i) & 1:
                row[col_i] = prev_row[col_i]
            elif (null_mask >> col_i) & 1:
                row[col_i] = None
            else:
                raw_val = c_vals[c_idx] if c_idx < len(c_vals) else None
                c_idx += 1
                dict_name = col_dicts[col_i]
                if (
                    dict_name
                    and raw_val is not None
                    and isinstance(raw_val, int)
                    and not isinstance(raw_val, bool)
                    and dict_name in vdicts
                    and 0 <= raw_val < len(vdicts[dict_name])
                ):
                    row[col_i] = vdicts[dict_name][raw_val]
                else:
                    row[col_i] = raw_val
        prev_row = row
        decoded.append(row)
    return decoded


def build_ceaf_query_payload() -> dict[str, Any]:
    """Monta a consulta SemanticQueryDataShapeCommand para `estoque_geral_ceaf`."""
    props = (
        "cod_produto2",
        "desc_produto",
        "unidade",
        "disp_estoque",
        "Origem do Abastecimento",
        "Texto Info",
        "psicotropico",
        "ultima_atualizacao",
    )
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {
                    "Commands": [
                        {
                            "SemanticQueryDataShapeCommand": {
                                "Query": {
                                    "Version": 2,
                                    "From": [
                                        {"Name": "e", "Entity": "estoque_geral_ceaf", "Type": 0}
                                    ],
                                    "Select": [
                                        {
                                            "Column": {
                                                "Expression": {"SourceRef": {"Source": "e"}},
                                                "Property": prop,
                                            },
                                            "Name": f"e.{prop}",
                                        }
                                        for prop in props
                                    ],
                                },
                                "Binding": {
                                    "Primary": {
                                        "Groupings": [{"Projections": list(range(len(props)))}]
                                    },
                                    "DataReduction": {
                                        "DataVolume": 6,
                                        "Primary": {"Window": {"Count": 30000}},
                                    },
                                    "Version": 1,
                                },
                                "ExecutionMetricsKind": 1,
                            }
                        }
                    ]
                },
                "QueryId": "query_stock_ceaf_clean",
                "ApplicationContext": {"DatasetId": CEAF_DATASET_ID},
            }
        ],
        "cancelQueries": [],
        "modelId": CEAF_MODEL_ID,
    }


def build_establishments_query_payload() -> dict[str, Any]:
    """Monta a consulta Power BI para a tabela `Estabelecimentos`."""
    props = (
        "cnes",
        "nome_fanta",
        "logradouro",
        "numero",
        "complement",
        "bairro",
        "latitude",
        "longitude",
        "tipo_farmacia",
    )
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {
                    "Commands": [
                        {
                            "SemanticQueryDataShapeCommand": {
                                "Query": {
                                    "Version": 2,
                                    "From": [
                                        {"Name": "e", "Entity": "Estabelecimentos", "Type": 0}
                                    ],
                                    "Select": [
                                        {
                                            "Column": {
                                                "Expression": {"SourceRef": {"Source": "e"}},
                                                "Property": prop,
                                            },
                                            "Name": f"e.{prop}",
                                        }
                                        for prop in props
                                    ],
                                },
                                "Binding": {
                                    "Primary": {
                                        "Groupings": [{"Projections": list(range(len(props)))}]
                                    },
                                    "DataReduction": {
                                        "DataVolume": 3,
                                        "Primary": {"Window": {"Count": 1000}},
                                    },
                                    "Version": 1,
                                },
                            }
                        }
                    ]
                },
                "QueryId": "",
                "ApplicationContext": {
                    "DatasetId": DOC_MAPS_DATASET_ID,
                    "Sources": [{"ReportId": DOC_MAPS_RESOURCE_KEY}],
                },
            }
        ],
        "cancelQueries": [],
        "modelId": DOC_MAPS_MODEL_ID,
    }


def post_powerbi_query(
    resource_key: str,
    payload: dict[str, Any],
    *,
    endpoint: str = POWERBI_QUERY_ENDPOINT,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Executa POST em endpoint HTTPS do Power BI validando o esquema antes da chamada."""
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme != "https":
        raise ValueError(f"Endpoint InfoSaúde exige HTTPS: {endpoint!r}")
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-PowerBI-ResourceKey": resource_key,
            "User-Agent": "SUSCidadao-Backend/0.1",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        body: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        return body


def _latest_source_timestamp_utc(items: list[dict[str, str]]) -> str | None:
    """Extrai o timestamp UTC mais recente a partir de `ultima_atualizacao` das linhas."""
    parsed = [
        dt
        for item in items
        if (dt := parse_source_timestamp_utc(item.get("ultima_atualizacao"))) is not None
    ]
    return max(parsed).isoformat() if parsed else None


def parse_ceaf_stock_payload(
    raw_stock: dict[str, Any], *, synced_at_utc: str | None = None
) -> dict[str, Any]:
    """Converte resposta DSR do CEAF no contrato consumido por `LocalPharmacyStockRepository`."""
    ds_stock = raw_stock["results"][0]["result"]["data"]["dsr"]["DS"][0]
    rows = decode_powerbi_dsr(ds_stock)
    if not rows:
        raise ValueError("Painel CEAF retornou conjunto vazio.")

    items: list[dict[str, str]] = []
    for row in rows:
        updated = str(row[7]) if row[7] is not None else ""
        items.append(
            {
                "cod_produto": str(row[0] or ""),
                "desc_produto": str(row[1] or ""),
                "unidade": str(row[2] or ""),
                "disp_estoque": str(row[3] or "SEM INFORMAÇÃO"),
                "origem_abastecimento": str(row[4] or "SES-DF"),
                "psicotropico": str(row[6] or "Outros"),
                "ultima_atualizacao": updated,
            }
        )

    by_status = dict(Counter(i["disp_estoque"] for i in items))
    by_unit = {
        unit: dict(Counter(i["disp_estoque"] for i in items if i["unidade"] == unit))
        for unit in ("Asa Sul", "Ceilândia", "Gama")
    }
    collected_at = synced_at_utc or datetime.now(UTC).isoformat()
    source_updated_at = _latest_source_timestamp_utc(items)
    return {
        "source_url": CEAF_SOURCE_URL,
        "powerbi_api_endpoint": POWERBI_QUERY_ENDPOINT,
        "resource_key": CEAF_RESOURCE_KEY,
        "panel_updated_at_utc": source_updated_at,
        "synced_at_utc": collected_at,
        "update_schedule": "Diária (00:00 BRT e atualização intradiária ~13:45-14:37 BRT)",
        "total_records": len(items),
        "distinct_medications": len({i["desc_produto"] for i in items if i["desc_produto"]}),
        "stock_by_status": by_status,
        "stock_by_unit": by_unit,
        "items": items,
    }


def _formatar_endereco(logradouro: str, numero: str, complemento: str) -> str:
    """Compõe endereço evitando repetir número/complemento já presentes ou idênticos."""
    logr = " ".join(logradouro.split())
    partes: list[str] = [logr] if logr else []
    vistos: set[str] = {logr.casefold()} if logr else set()
    for bruto in (numero, complemento):
        extra = " ".join(bruto.split())
        if not extra or extra.casefold() in vistos:
            continue
        padrao_token = rf"(?<!\w){re.escape(extra)}(?!\w)"
        if partes and re.search(padrao_token, " ".join(partes), flags=re.IGNORECASE):
            vistos.add(extra.casefold())
            continue
        partes.append(extra)
        vistos.add(extra.casefold())
    return ", ".join(partes)


def parse_establishments_payload(
    raw_estab: dict[str, Any], *, synced_at_utc: str | None = None
) -> dict[str, Any]:
    """Converte resposta DSR de `Estabelecimentos` deduplicando as 3 unidades CEAF-DF."""
    ds_estab = raw_estab["results"][0]["result"]["data"]["dsr"]["DS"][0]
    rows = decode_powerbi_dsr(ds_estab)
    if not rows:
        raise ValueError("Painel de estabelecimentos retornou conjunto vazio.")

    pharmacies: list[dict[str, Any]] = [dict(p) for p in _CEAF_POLOS]
    seen_cnes = {str(p["cnes"]) for p in pharmacies}
    for row in rows:
        cnes_raw = str(row[0] or "").strip()
        cnes = _CEAF_LEGACY_CNES_ALIASES.get(cnes_raw, cnes_raw)
        if cnes and cnes in seen_cnes:
            continue
        if cnes:
            seen_cnes.add(cnes)
        name = str(row[1] or "")
        logradouro = str(row[2] or "")
        numero = str(row[3] or "")
        complemento = str(row[4] or "")
        bairro = str(row[5] or "")
        lat = float(row[6]) if row[6] is not None else None
        lng = float(row[7]) if row[7] is not None else None
        ptype = str(row[8] or "")
        address = _formatar_endereco(logradouro, numero, complemento)
        if lat is not None and lng is not None:
            maps_url = f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"
        else:
            maps_url = f"https://www.google.com/maps/search/?api=1&query={name}+{bairro}+DF"
        pharmacies.append(
            {
                "cnes": cnes,
                "name": name,
                "address": address or bairro,
                "neighborhood_or_ra": bairro,
                "pharmacy_type": ptype,
                "latitude": lat,
                "longitude": lng,
                "google_maps_url": maps_url,
            }
        )

    geolocated_count = sum(
        1 for p in pharmacies if p.get("latitude") is not None and p.get("longitude") is not None
    )
    collected_at = synced_at_utc or datetime.now(UTC).isoformat()
    return {
        "source_url": MAPS_SOURCE_URL,
        "powerbi_api_endpoint": POWERBI_QUERY_ENDPOINT,
        "ceaf_resource_key": CEAF_RESOURCE_KEY,
        "establishments_resource_key": DOC_MAPS_RESOURCE_KEY,
        "synced_at_utc": collected_at,
        "update_schedule": "Semanal (Segundas-feiras às 00:19 BRT)",
        "total_establishments": len(pharmacies),
        "geolocated_with_lat_lng": geolocated_count,
        "pharmacies": pharmacies,
    }


_CURATED_FIELDS: tuple[str, ...] = (
    "ra_canonica",
    "subarea",
    "unit_category",
    "cep",
    "cep_digits",
    "phone",
    "contact_email",
    "covered_ras",
    "cnes_data_atualizacao",
)

_COORD_META_FIELDS: tuple[str, ...] = (
    "coord_precision",
    "coord_source",
    "coord_verified",
    "google_maps_embed",
)


def _coords_iguais(
    lat_a: Any,
    lng_a: Any,
    lat_b: Any,
    lng_b: Any,
    *,
    tol: float = 1e-6,
) -> bool:
    return (
        lat_a is not None
        and lng_a is not None
        and lat_b is not None
        and lng_b is not None
        and abs(float(lat_a) - float(lat_b)) <= tol
        and abs(float(lng_a) - float(lng_b)) <= tol
    )


def _aplicar_metadados_coord_curados(atual: dict[str, Any], curado: dict[str, Any]) -> None:
    if curado.get("google_maps_url"):
        atual["google_maps_url"] = curado["google_maps_url"]
    for campo in _COORD_META_FIELDS:
        if campo in curado and (atual.get(campo) is None or atual.get(campo) == ""):
            atual[campo] = curado[campo]


def mesclar_curadoria_estabelecimentos(
    maps_out: dict[str, Any], curadoria_existente: dict[str, Any]
) -> dict[str, Any]:
    """Preserva enriquecimento territorial/CNES por CNES ao sincronizar estabelecimentos."""
    por_cnes: dict[str, dict[str, Any]] = {}
    for item in curadoria_existente.get("pharmacies", []):
        if not isinstance(item, dict):
            continue
        cnes_raw = str(item.get("cnes") or "").strip()
        if not cnes_raw:
            continue
        cnes = _CEAF_LEGACY_CNES_ALIASES.get(cnes_raw, cnes_raw)
        por_cnes[cnes] = item

    if not por_cnes:
        return maps_out

    candidatos = [
        _CEAF_LEGACY_CNES_ALIASES.get(cnes, cnes)
        for row in maps_out.get("pharmacies", [])
        if (cnes := str(row.get("cnes") or "").strip())
    ]
    contagem = Counter(candidatos)
    ausentes = sorted(por_cnes.keys() - contagem.keys())
    duplicados = sorted(cnes for cnes, total in contagem.items() if total > 1)
    if ausentes or duplicados:
        raise ValueError(
            f"Reconciliação CNES reprovada: ausentes={ausentes}; duplicados={duplicados}"
        )

    mescladas: list[dict[str, Any]] = []
    for row in maps_out.get("pharmacies", []):
        atual = dict(row)
        cnes_raw = str(atual.get("cnes") or "").strip()
        cnes = _CEAF_LEGACY_CNES_ALIASES.get(cnes_raw, cnes_raw)
        curado = por_cnes.get(cnes)
        if curado is not None:
            for campo in _CURATED_FIELDS:
                if campo in curado and (atual.get(campo) is None or atual.get(campo) == ""):
                    atual[campo] = curado[campo]
            for texto_san in ("name", "address", "neighborhood_or_ra"):
                valor_atual = str(atual.get(texto_san) or "")
                valor_curado = curado.get(texto_san)
                if "\ufffd" in valor_atual and isinstance(valor_curado, str) and valor_curado:
                    atual[texto_san] = valor_curado
            endereco_curado = curado.get("address")
            if (
                isinstance(endereco_curado, str)
                and endereco_curado.strip()
                and "\ufffd" not in endereco_curado
            ):
                atual["address"] = endereco_curado
            atual_lat, atual_lng = atual.get("latitude"), atual.get("longitude")
            curado_lat, curado_lng = curado.get("latitude"), curado.get("longitude")
            if (atual_lat is None or atual_lng is None) and (
                curado_lat is not None and curado_lng is not None
            ):
                atual["latitude"] = curado_lat
                atual["longitude"] = curado_lng
                _aplicar_metadados_coord_curados(atual, curado)
            elif _coords_iguais(atual_lat, atual_lng, curado_lat, curado_lng):
                _aplicar_metadados_coord_curados(atual, curado)
            elif atual_lat is None or atual_lng is None:
                _aplicar_metadados_coord_curados(atual, curado)
            elif atual_lat is not None and atual_lng is not None:
                atual.setdefault("coord_verified", False)
                atual.setdefault("coord_source", "infosaude_df")
        mescladas.append(atual)

    geolocated_count = sum(
        1 for p in mescladas if p.get("latitude") is not None and p.get("longitude") is not None
    )
    resultado = {
        **maps_out,
        "total_establishments": len(mescladas),
        "geolocated_with_lat_lng": geolocated_count,
        "pharmacies": mescladas,
    }
    if curadoria_existente.get("release_version") and "release_version" not in resultado:
        resultado["release_version"] = curadoria_existente["release_version"]
    return resultado


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".sync-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _manifesto_atual(manifest_path: Path, stock_out: dict[str, Any]) -> dict[str, Any]:
    atual: dict[str, Any] = {}
    if manifest_path.exists():
        atual = json.loads(manifest_path.read_text(encoding="utf-8"))
    snapshot = json.dumps(stock_out, ensure_ascii=False, indent=2) + "\n"
    atual.update(
        {
            "sha256": hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
            "panel_updated_at_utc": stock_out["panel_updated_at_utc"],
            "synced_at_utc": stock_out["synced_at_utc"],
            "total_records": stock_out["total_records"],
            "distinct_medications": stock_out["distinct_medications"],
        }
    )
    return atual


def sync_infosaude_files(
    output_dir: Path,
    *,
    sync_maps: bool = True,
    timeout: float = 20.0,
    manifest_path: Path | None = None,
    curated_maps_path: Path | None = None,
) -> dict[str, Any]:
    """Sincroniza estoque CEAF e (opcionalmente) estabelecimentos para `output_dir`."""
    # Curadoria pedida e ausente: falha antes de qualquer chamada ao painel. Seguir
    # sem ela publicaria estabelecimentos sem as coordenadas e endereços curados.
    if sync_maps and curated_maps_path is not None and not curated_maps_path.is_file():
        raise FileNotFoundError(
            f"Curadoria de estabelecimentos não encontrada: {curated_maps_path}. "
            "Restaure o arquivo curado ou rode sem --curated-maps."
        )
    collected_at = datetime.now(UTC).isoformat()
    raw_stock = post_powerbi_query(CEAF_RESOURCE_KEY, build_ceaf_query_payload(), timeout=timeout)
    stock_out = parse_ceaf_stock_payload(raw_stock, synced_at_utc=collected_at)
    maps_target = output_dir / "df_pharmacies_geolocated.json"
    maps_out: dict[str, Any] | None = None
    if sync_maps:
        fonte_curada = curated_maps_path or (maps_target if maps_target.exists() else None)
        curadoria_existente = (
            json.loads(fonte_curada.read_text(encoding="utf-8")) if fonte_curada else None
        )
        raw_estab = post_powerbi_query(
            DOC_MAPS_RESOURCE_KEY, build_establishments_query_payload(), timeout=timeout
        )
        maps_out = parse_establishments_payload(raw_estab, synced_at_utc=collected_at)
        if curadoria_existente is not None:
            maps_out = mesclar_curadoria_estabelecimentos(maps_out, curadoria_existente)

    manifesto = _manifesto_atual(manifest_path, stock_out) if manifest_path is not None else None
    _atomic_write_json(output_dir / "ceaf_live_stock.json", stock_out)
    if maps_out is not None:
        _atomic_write_json(maps_target, maps_out)
    if manifest_path is not None and manifesto is not None:
        _atomic_write_json(manifest_path, manifesto)

    return {
        "panel_updated_at_utc": stock_out["panel_updated_at_utc"],
        "synced_at_utc": stock_out["synced_at_utc"],
        "stock_records": stock_out["total_records"],
        "distinct_medications": stock_out["distinct_medications"],
        "total_establishments": int(maps_out["total_establishments"])
        if maps_out is not None
        else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed"),
        help="Diretório de saída dos snapshots (padrão: data/processed)",
    )
    parser.add_argument(
        "--no-maps",
        action="store_true",
        help="Atualiza somente ceaf_live_stock.json sem consultar Estabelecimentos",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Manifesto do snapshot corrente a atualizar junto (ex.: "
        "data/manifests/ceaf_snapshot_current.json)",
    )
    parser.add_argument(
        "--curated-maps",
        type=Path,
        default=None,
        help=(
            "Arquivo JSON curado (somente leitura) para preservar campos CNES/RA ao gravar "
            "em outra pasta"
        ),
    )
    parser.add_argument("--sync-ubs", action="store_true")
    parser.add_argument(
        "--ubs-manifest", type=Path, default=Path("data/manifests/ubs_snapshot_current.json")
    )
    args = parser.parse_args()
    if args.sync_ubs:
        from app.ingestion.infosaude_ubs import collect_ubs_snapshot, write_ubs_snapshot

        snapshot = collect_ubs_snapshot()
        write_ubs_snapshot(args.output_dir, args.ubs_manifest, snapshot)
        print(json.dumps({k: v for k, v in snapshot.items() if k != "items"}, ensure_ascii=False))
        return 0
    summary = sync_infosaude_files(
        args.output_dir,
        sync_maps=not args.no_maps,
        manifest_path=args.manifest,
        curated_maps_path=args.curated_maps,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
