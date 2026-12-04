"""Coleta opt-in do estoque positivo do painel público de farmácias UBS."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.ingestion.infosaude_sync import (
    UBS_RESOURCE_KEY,
    _atomic_write_json,
    decode_powerbi_dsr,
    post_powerbi_query,
)
from app.retrieval.text_normalizer import normalizar_texto_pt

UBS_ENTITY = "st_stage_trak tab_sismateriais_epi"
UBS_DATASET_ID = "ceb0186a-2546-4bfd-814e-5dad49b318cc"
UBS_MODEL_ID = 10723062
PAGE_SIZE = 20000
_COLUMNS = (
    "i_cod_produto",
    "i_desc_produto",
    "i_qtd_rede",
    "i_qtd_central",
    "data_extracao",
    "i_desc_local_estoque",
    "cnes",
    "i_desc_radf",
)
_SOURCE = {"SourceRef": {"Source": "e"}}


def _column(name: str) -> dict[str, Any]:
    return {"Expression": _SOURCE, "Property": name}


def _payload(
    select: list[dict[str, Any]],
    *,
    count: int,
    restart: list[Any] | None = None,
    positive_only: bool = False,
) -> dict[str, Any]:
    query: dict[str, Any] = {
        "Version": 2,
        "From": [{"Name": "e", "Entity": UBS_ENTITY, "Type": 0}],
        "Select": select,
    }
    if positive_only:
        query["Where"] = [
            {
                "Condition": {
                    "Comparison": {
                        "ComparisonKind": 1,
                        "Left": {"Measure": {"Expression": _SOURCE, "Property": "tot rede"}},
                        "Right": {"Literal": {"Value": "0L"}},
                    }
                }
            }
        ]
    window: dict[str, Any] = {"Count": count}
    if restart:
        window["RestartTokens"] = restart
    shape = {
        "Query": query,
        "Binding": {
            "Primary": {"Groupings": [{"Projections": list(range(len(select)))}]},
            "DataReduction": {"DataVolume": 3, "Primary": {"Window": window}},
            "Version": 1,
        },
    }
    return {
        "version": "1.0.0",
        "modelId": UBS_MODEL_ID,
        "cancelQueries": [],
        "queries": [
            {
                "Query": {"Commands": [{"SemanticQueryDataShapeCommand": shape}]},
                "QueryId": "",
                "ApplicationContext": {
                    "DatasetId": UBS_DATASET_ID,
                    "Sources": [{"ReportId": UBS_RESOURCE_KEY}],
                },
            }
        ],
    }


def _fetch(body: dict[str, Any], timeout: float) -> dict[str, Any]:
    raw = post_powerbi_query(UBS_RESOURCE_KEY, body, timeout=timeout)
    block: dict[str, Any] = raw["results"][0]["result"]["data"]["dsr"]["DS"][0]
    return block


def _date(value: Any) -> str | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()
        if isinstance(value, str) and value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def collect_ubs_snapshot(timeout: float = 20) -> dict[str, Any]:
    selects = [{"Column": _column(name), "Name": f"e.{name}"} for name in _COLUMNS]
    restart: list[Any] | None = None
    seen: set[str] = set()
    seen_rows: set[tuple[object, ...]] = set()
    items: list[dict[str, Any]] = []
    for _ in range(20):
        block = _fetch(
            _payload(selects, count=PAGE_SIZE, restart=restart, positive_only=True), timeout
        )
        rows = decode_powerbi_dsr(block)
        for code, name, quantity, _, extracted, unit, cnes, ra in rows:
            location = normalizar_texto_pt(str(unit or ""))
            if "farmacia" not in location.split() or "almoxarifado" in location.split():
                continue
            if (
                not code
                or not name
                or not cnes
                or isinstance(quantity, bool)
                or not isinstance(quantity, int)
                or quantity <= 0
            ):
                raise ValueError("Linha positiva UBS sem identificação ou quantidade válida")
            cnes_normalizado = str(cnes).strip().zfill(7)
            row_key = (code, name, quantity, extracted, unit, cnes_normalizado, ra)
            if row_key in seen_rows:
                continue
            seen_rows.add(row_key)
            items.append(
                {
                    "codigo_produto": str(code),
                    "medicamento": str(name),
                    "quantidade": quantity,
                    "unidade": str(unit),
                    "cnes": cnes_normalizado,
                    "ra": str(ra or ""),
                    "updated_at": _date(extracted),
                }
            )
        token = block.get("RT")
        if not token:
            if block.get("IC") is False or (len(rows) >= PAGE_SIZE and block.get("IC") is not True):
                raise ValueError("Coleta UBS truncada sem RestartTokens")
            break
        if not rows or not isinstance(token, list):
            raise ValueError("Página UBS vazia ou RestartTokens inválido")
        key = json.dumps(token, sort_keys=True)
        if key in seen:
            raise ValueError("RestartTokens repetido durante a coleta UBS")
        seen.add(key)
        restart = token
    else:
        raise ValueError("Limite de páginas UBS excedido")
    if not items:
        raise ValueError("Nenhuma farmácia UBS válida no snapshot")
    date_fields = [
        {
            "Aggregation": {"Expression": {"Column": _column("data_extracao")}, "Function": fn},
            "Name": name,
        }
        for fn, name in ((3, "min_data_extracao"), (4, "max_data_extracao"))
    ]
    metadata = decode_powerbi_dsr(_fetch(_payload(date_fields, count=1), timeout))
    extraction = _date(metadata[0][1]) if metadata else None
    return {
        "complete": True,
        "positive_only": True,
        "data_extracao": extraction,
        "synced_at_utc": datetime.now(UTC).isoformat(),
        "total_records": len(items),
        "items": items,
    }


def write_ubs_snapshot(
    output_dir: Path,
    manifest: Path,
    snapshot: dict[str, Any],
) -> None:
    path = output_dir / "ubs_live_stock.json"
    _atomic_write_json(path, snapshot)
    _atomic_write_json(
        manifest,
        {
            "snapshot_path": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "total_records": snapshot["total_records"],
            "data_extracao": snapshot["data_extracao"],
        },
    )
