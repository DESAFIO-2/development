"""Leitura local indexada do snapshot positivo UBS."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.application.pharmacy_stock import SnapshotIndisponivelError, UbsStockResponse, UbsStockRow
from app.core.config import settings
from app.domain.stock_dates import classificar_estado_estoque_owa
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import _is_snapshot_stale
from app.retrieval.text_normalizer import normalizar_texto_pt


def _casa_palavra(token: str, palavras: frozenset[str]) -> bool:
    """O termo começa uma palavra do nome ("dipir" -> "dipirona", "500" -> "500mg").

    Antes era "aparece em qualquer lugar do nome": "500" casava com "1500" e "5000".
    Um número não casa com um número maior que começa igual.
    """
    for palavra in palavras:
        if not palavra.startswith(token):
            continue
        resto = palavra[len(token) :]
        if not (token.isdigit() and resto[:1].isdigit()):
            return True
    return False


class LocalUbsStockRepository:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or settings.data_processed_dir
        self._index: dict[str, list[UbsStockRow]] | None = None
        self._date: str | None = None
        self._names: dict[str, frozenset[str]] = {}

    def _load(self) -> dict[str, list[UbsStockRow]]:
        if self._index is not None:
            return self._index
        try:
            data = (self.data_dir / "ubs_live_stock.json").read_bytes().replace(b"\r\n", b"\n")
            manifest = json.loads(
                (self.data_dir.parent / "manifests/ubs_snapshot_current.json").read_bytes()
            )
            stock = json.loads(data)
            if (
                hashlib.sha256(data).hexdigest() != manifest["sha256"]
                or stock["complete"] is not True
                or stock["positive_only"] is not True
                or stock["total_records"] != manifest["total_records"]
                or stock["total_records"] != len(stock["items"])
                or not stock["items"]
                or stock["data_extracao"] != manifest["data_extracao"]
            ):
                raise ValueError("Manifesto UBS divergente")
            rows = [UbsStockRow.model_validate(row) for row in stock["items"]]
        except (OSError, KeyError, TypeError, ValueError, ValidationError) as exc:
            raise SnapshotIndisponivelError("Snapshot UBS indisponível ou inválido.") from exc
        index: dict[str, list[UbsStockRow]] = defaultdict(list)
        for row in rows:
            index[row.codigo_produto].append(row)
        self._names = {
            key: frozenset(
                palavra
                for row in matches
                for palavra in normalizar_texto_pt(row.medicamento).split()
            )
            for key, matches in index.items()
        }
        self._date = stock["data_extracao"]
        self._index = index
        return index

    def query(
        self,
        *,
        q: str,
        codigo_produto: str,
        cnes: str,
        limite: int,
        now_utc: datetime | None = None,
    ) -> UbsStockResponse:
        index = self._load()
        # Uma letra solta casaria com quase tudo; equivale a não filtrar pelo nome.
        tokens = [t for t in normalizar_texto_pt(q).split() if len(t) > 1]
        codes = [codigo_produto] if codigo_produto else sorted(index)
        rows = [
            row
            for code in codes
            if all(_casa_palavra(token, self._names.get(code, frozenset())) for token in tokens)
            for row in index.get(code, [])
            if not cnes or row.cnes == cnes
        ]
        rows.sort(key=lambda row: (row.medicamento, row.unidade, row.cnes, row.codigo_produto))
        item_dates = [row.updated_at for row in rows if row.updated_at is not None]
        oldest_item_date = min(item_dates) if rows and len(item_dates) == len(rows) else None
        owa = classificar_estado_estoque_owa(
            panel_updated_at=self._date,
            item_updated_at=oldest_item_date,
            positive_only=True,
            has_record=bool(rows),
            is_explicit_zero=False,
            now_utc=now_utc,
        )
        return UbsStockResponse(
            data_extracao=self._date,
            total=len(rows),
            stale_warning=(
                _is_snapshot_stale(self._date, now_utc=now_utc)
                or not rows
                or any(_is_snapshot_stale(row.updated_at, now_utc=now_utc) for row in rows)
            ),
            items=[
                row.model_copy(
                    update={"stale_warning": _is_snapshot_stale(row.updated_at, now_utc=now_utc)}
                )
                for row in rows[:limite]
            ],
            stock_status=owa.stock_status,
            age_hours=owa.age_hours,
            panel_updated_at_utc=owa.panel_updated_at_utc,
            suppressed=owa.suppressed,
        )
