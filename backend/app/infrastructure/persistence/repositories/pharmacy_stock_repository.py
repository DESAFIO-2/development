"""Repositório local para farmácias geolocalizadas e snapshot de estoque CEAF (InfoSaúde-DF)."""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.application.pharmacy_stock import (
    STALE_AFTER_HOURS,
    CeafStockItemDTO,
    CeafStockResponseDTO,
    NearbyPharmaciesResponseDTO,
    PharmacyLocationDTO,
    PharmacyStockRepositoryPort,
    SnapshotIndisponivelError,
)
from app.core.config import settings
from app.domain.stock_dates import classificar_estado_estoque_owa, parse_source_timestamp_utc
from app.retrieval.text_normalizer import normalizar_texto_pt

logger = logging.getLogger("app.snapshots")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância geodésica aproximada em quilômetros entre duas coordenadas."""
    r_earth = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    return 2.0 * r_earth * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _is_snapshot_stale(updated_at_raw: str | None, *, now_utc: datetime | None = None) -> bool:
    if not updated_at_raw or not updated_at_raw.strip():
        return True
    try:
        parsed = datetime.fromisoformat(updated_at_raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    ref = now_utc or datetime.now(UTC)
    return parsed > ref or (ref - parsed) > timedelta(hours=STALE_AFTER_HOURS)


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _texto_obrigatorio(row: dict[str, Any], chaves: tuple[str, ...], *, tipo: str) -> str:
    selecionado: str | None = None
    for chave in chaves:
        if chave in row and row[chave] is not None and not isinstance(row[chave], str):
            raise SnapshotIndisponivelError(f"Campo '{chave}' inválido no snapshot de {tipo}.")
        valor = row.get(chave)
        if selecionado is None and isinstance(valor, str) and valor.strip():
            selecionado = valor
    if selecionado is None:
        raise SnapshotIndisponivelError(
            f"Campo obrigatório '{chaves[0]}' ausente ou vazio no snapshot de {tipo}."
        )
    return selecionado


_CEAF_ABREVIACOES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bp/\s*"), "para "),
    (re.compile(r"\bsusp\b"), "suspensao"),
    (re.compile(r"\bsol\b"), "solucao"),
    (re.compile(r"\binj\b"), "injetavel"),
    (re.compile(r"\boft\b"), "oftalmica"),
    (re.compile(r"\bnas\b"), "nasal"),
    (re.compile(r"\binal\b"), "inalacao"),
    (re.compile(r"\bcomp\b"), "comprimido"),
    (re.compile(r"\brev\b"), "revestido"),
    (re.compile(r"\bliof\b"), "liofilizado"),
)
_DOSE_UNIDADE_RE = re.compile(r"(\d)(mcg|mg|ui|ml|g)\b")
_UBS_NUM_RE = re.compile(r"\bubs\s+0+(\d+)\b")


def _normalizar_termos_ceaf(texto: str) -> str:
    """Expande abreviações sintáticas do painel CEAF sem inferir equivalência clínica."""
    norm = _DOSE_UNIDADE_RE.sub(r"\1 \2", normalizar_texto_pt(texto))
    for padrao, substituto in _CEAF_ABREVIACOES:
        norm = padrao.sub(substituto, norm)
    return " ".join(norm.split())


def _texto_opcional(row: dict[str, Any], chave: str, *, tipo: str) -> str:
    if chave not in row or row[chave] is None:
        return ""
    valor = row[chave]
    if not isinstance(valor, str):
        raise SnapshotIndisponivelError(f"Campo '{chave}' inválido no snapshot de {tipo}.")
    return valor


def _texto_opcional_ou_none(row: dict[str, Any], chave: str, *, tipo: str) -> str | None:
    if chave not in row or row[chave] is None:
        return None
    valor = row[chave]
    if not isinstance(valor, str):
        raise SnapshotIndisponivelError(f"Campo '{chave}' inválido no snapshot de {tipo}.")
    limpo = valor.strip()
    return limpo or None


def _bool_opcional(row: dict[str, Any], chave: str, *, tipo: str) -> bool | None:
    if chave not in row or row[chave] is None:
        return None
    valor = row[chave]
    if not isinstance(valor, bool):
        raise SnapshotIndisponivelError(f"Campo booleano '{chave}' inválido no snapshot de {tipo}.")
    return valor


def _numero_opcional(row: dict[str, Any], chave: str, *, tipo: str) -> None:
    if chave not in row or row[chave] is None:
        return
    valor = row[chave]
    # Número em texto ("-15.80") é aceito, como na leitura (`_optional_float`).
    if isinstance(valor, bool) or not isinstance(valor, int | float | str):
        raise SnapshotIndisponivelError(f"Campo numérico '{chave}' inválido no snapshot de {tipo}.")
    if _optional_float(valor) is None:
        raise SnapshotIndisponivelError(f"Campo numérico '{chave}' inválido no snapshot de {tipo}.")


def _lista_str_opcional(row: dict[str, Any], chave: str, *, tipo: str) -> None:
    if chave not in row or row[chave] is None:
        return
    valor = row[chave]
    if not isinstance(valor, list) or not all(isinstance(item, str) for item in valor):
        raise SnapshotIndisponivelError(f"Lista '{chave}' inválida no snapshot de {tipo}.")


def _validar_farmacia(row: dict[str, Any]) -> None:
    for campo in ("cnes", "name", "address", "neighborhood_or_ra", "pharmacy_type"):
        _texto_obrigatorio(row, (campo,), tipo="farmácias")
    for campo in ("latitude", "longitude"):
        _numero_opcional(row, campo, tipo="farmácias")
    _lista_str_opcional(row, "covered_ras", tipo="farmácias")
    for campo in (
        "google_maps_url",
        "google_maps_embed",
        "contact_email",
        "ra_canonica",
        "subarea",
        "cep",
        "cep_digits",
        "phone",
        "unit_category",
        "coord_precision",
        "coord_source",
        "cnes_data_atualizacao",
    ):
        _texto_opcional(row, campo, tipo="farmácias")
    _bool_opcional(row, "coord_verified", tipo="farmácias")


def _validar_item_estoque(row: dict[str, Any]) -> None:
    for chaves in (
        ("cod_produto", "cod_produto2"),
        ("desc_produto", "medicamento"),
        ("unidade", "farmacia"),
        ("disp_estoque",),
    ):
        _texto_obrigatorio(row, chaves, tipo="estoque CEAF")
    for campo in ("ultima_atualizacao", "origem_abastecimento", "psicotropico"):
        _texto_opcional(row, campo, tipo="estoque CEAF")


def _carregar_snapshot(
    caminho: Path,
    *,
    campo_lista: str,
    tipo: str,
    validador_item: Callable[[dict[str, Any]], None],
    metadados_texto: tuple[str, ...] = (),
) -> dict[str, Any]:
    if not caminho.exists():
        raise SnapshotIndisponivelError(f"Snapshot de {tipo} ausente.")
    try:
        bruto = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SnapshotIndisponivelError(f"Snapshot de {tipo} ilegível ou inválido.") from exc
    if not isinstance(bruto, dict):
        raise SnapshotIndisponivelError(f"Estrutura inválida no snapshot de {tipo}.")
    for campo in metadados_texto:
        _texto_opcional(bruto, campo, tipo=tipo)
    linhas = bruto.get(campo_lista)
    if not isinstance(linhas, list) or not all(isinstance(row, dict) for row in linhas):
        raise SnapshotIndisponivelError(f"Lista '{campo_lista}' inválida no snapshot de {tipo}.")
    # Linha inválida sai da resposta; o arquivo só fica indisponível se nenhuma
    # linha sobrar. A sincronização grava campo nulo do painel como "", e uma
    # única linha assim não pode derrubar Farmácias/CEAF para todo mundo.
    validas: list[dict[str, Any]] = []
    for row in linhas:
        try:
            validador_item(row)
        except SnapshotIndisponivelError:
            continue
        validas.append(row)
    if linhas and not validas:
        raise SnapshotIndisponivelError(f"Nenhum registro válido no snapshot de {tipo}.")
    descartadas = len(linhas) - len(validas)
    if descartadas:
        logger.warning(
            "registros invalidos descartados do snapshot",
            extra={"snapshot": tipo, "descartados": descartadas, "total": len(linhas)},
        )
    return {**bruto, campo_lista: validas}


class LocalPharmacyStockRepository(PharmacyStockRepositoryPort):
    """Lê snapshots JSON de `df_pharmacies_geolocated.json` e `ceaf_live_stock.json`."""

    def __init__(self, data_dir: Path | None = None) -> None:
        base = data_dir if data_dir is not None else settings.data_processed_dir
        self._pharmacies_path = base / "df_pharmacies_geolocated.json"
        self._stock_path = base / "ceaf_live_stock.json"
        self._pharmacies_raw: dict[str, Any] | None = None
        self._stock_raw: dict[str, Any] | None = None

    def _load_pharmacies(self) -> dict[str, Any]:
        if self._pharmacies_raw is None:
            self._pharmacies_raw = _carregar_snapshot(
                self._pharmacies_path,
                campo_lista="pharmacies",
                tipo="farmácias",
                validador_item=_validar_farmacia,
                metadados_texto=("update_schedule",),
            )
        return self._pharmacies_raw

    def _load_stock(self) -> dict[str, Any]:
        if self._stock_raw is None:
            self._stock_raw = _carregar_snapshot(
                self._stock_path,
                campo_lista="items",
                tipo="estoque CEAF",
                validador_item=_validar_item_estoque,
                metadados_texto=("panel_updated_at_utc", "synced_at_utc", "update_schedule"),
            )
        return self._stock_raw

    def find_nearby(
        self,
        *,
        ra: str = "",
        q: str = "",
        lat: float | None = None,
        lng: float | None = None,
        limite: int = 8,
    ) -> NearbyPharmaciesResponseDTO:
        raw = self._load_pharmacies()
        rows: list[dict[str, Any]] = list(raw.get("pharmacies", []))
        schedule = str(raw.get("update_schedule")) if raw.get("update_schedule") else None
        if not rows:
            return NearbyPharmaciesResponseDTO(
                ra=ra or "Distrito Federal",
                total=0,
                update_schedule=schedule,
                items=[],
            )

        clean_ra = normalizar_texto_pt(ra.replace(" - DF", ""))
        clean_q = _UBS_NUM_RE.sub(r"ubs \1", normalizar_texto_pt(q))
        scored: list[tuple[float, PharmacyLocationDTO]] = []

        for row in rows:
            cnes = _texto_obrigatorio(row, ("cnes",), tipo="farmácias")
            name = _texto_obrigatorio(row, ("name",), tipo="farmácias")
            address = _texto_obrigatorio(row, ("address",), tipo="farmácias")
            neighborhood = _texto_obrigatorio(row, ("neighborhood_or_ra",), tipo="farmácias")
            pharmacy_type = _texto_obrigatorio(row, ("pharmacy_type",), tipo="farmácias")
            google_maps_url = _texto_opcional(row, "google_maps_url", tipo="farmácias")
            ra_canonica = _texto_opcional_ou_none(row, "ra_canonica", tipo="farmácias")
            subarea = _texto_opcional_ou_none(row, "subarea", tipo="farmácias")
            cep = _texto_opcional_ou_none(row, "cep", tipo="farmácias")
            phone = _texto_opcional_ou_none(row, "phone", tipo="farmácias")
            unit_category = _texto_opcional_ou_none(row, "unit_category", tipo="farmácias")
            coord_verified = _bool_opcional(row, "coord_verified", tipo="farmácias")
            covered_raw = row.get("covered_ras")
            covered = (
                [str(x) for x in covered_raw if str(x).strip()]
                if isinstance(covered_raw, list)
                else None
            )
            hay = _UBS_NUM_RE.sub(
                r"ubs \1",
                normalizar_texto_pt(
                    " ".join(
                        [
                            cnes,
                            name,
                            address,
                            neighborhood,
                            ra_canonica or "",
                            subarea or "",
                            pharmacy_type,
                            " ".join(covered or []),
                        ]
                    )
                ),
            )
            score = 0.0
            if clean_ra:
                ra_norm = normalizar_texto_pt(ra_canonica or "")
                covered_norm = [normalizar_texto_pt(c) for c in (covered or [])]
                if ra_norm:
                    if clean_ra != ra_norm and clean_ra not in covered_norm:
                        continue
                elif clean_ra not in hay:
                    continue
                score += 5.0
            if clean_q:
                if clean_q not in hay:
                    continue
                score += 4.0
            if "alto custo" in pharmacy_type.lower():
                score += 1.0

            row_lat = _optional_float(row.get("latitude"))
            row_lng = _optional_float(row.get("longitude"))
            dist_km: float | None = None
            if lat is not None and lng is not None and row_lat is not None and row_lng is not None:
                dist_km = round(haversine_km(lat, lng, row_lat, row_lng), 2)
                score += max(0.0, 4.0 - dist_km * 0.1)

            scored.append(
                (
                    score,
                    PharmacyLocationDTO(
                        cnes=cnes,
                        name=name,
                        address=address,
                        neighborhood_or_ra=neighborhood,
                        pharmacy_type=pharmacy_type,
                        latitude=row_lat,
                        longitude=row_lng,
                        google_maps_url=google_maps_url,
                        covered_ras=covered,
                        distance_km=dist_km,
                        ra_canonica=ra_canonica,
                        subarea=subarea,
                        cep=cep,
                        phone=phone,
                        unit_category=unit_category,
                        coord_verified=coord_verified,
                    ),
                )
            )

        if not scored:
            return NearbyPharmaciesResponseDTO(
                ra=ra or "Distrito Federal",
                total=0,
                update_schedule=schedule,
                items=[],
            )

        has_gps = lat is not None and lng is not None
        if has_gps:
            scored.sort(
                key=lambda pair: (
                    pair[1].distance_km is None,
                    pair[1].distance_km if pair[1].distance_km is not None else float("inf"),
                    -pair[0],
                    pair[1].name,
                    pair[1].cnes,
                )
            )
        else:
            scored.sort(key=lambda pair: (-pair[0], pair[1].name, pair[1].cnes))
        return NearbyPharmaciesResponseDTO(
            ra=ra or "Distrito Federal",
            total=len(scored),
            update_schedule=schedule,
            items=[item for _, item in scored[:limite]],
        )

    def query_ceaf_stock(
        self,
        *,
        q: str = "",
        unidade: str = "",
        limite: int = 15,
        now_utc: datetime | None = None,
    ) -> CeafStockResponseDTO:
        raw = self._load_stock()
        panel_updated_at_raw = (
            str(raw["panel_updated_at_utc"])
            if raw.get("panel_updated_at_utc") is not None
            else None
        )
        synced_at_utc = str(raw["synced_at_utc"]) if raw.get("synced_at_utc") is not None else None
        rows: list[dict[str, Any]] = list(raw.get("items", []))
        norm_q = _normalizar_termos_ceaf(q)
        tokens_q = [t for t in norm_q.split() if len(t) > 1]
        norm_u = normalizar_texto_pt(unidade)

        matched: list[CeafStockItemDTO] = []
        for row in rows:
            cod_produto = _texto_obrigatorio(
                row, ("cod_produto", "cod_produto2"), tipo="estoque CEAF"
            )
            desc = _texto_obrigatorio(row, ("desc_produto", "medicamento"), tipo="estoque CEAF")
            unit = _texto_obrigatorio(row, ("unidade", "farmacia"), tipo="estoque CEAF")
            disp_estoque = _texto_obrigatorio(row, ("disp_estoque",), tipo="estoque CEAF")
            ultima_atualizacao = _texto_opcional(row, "ultima_atualizacao", tipo="estoque CEAF")
            norm_desc = _normalizar_termos_ceaf(desc)
            norm_unit = normalizar_texto_pt(unit)
            if tokens_q and not all(tok in norm_desc for tok in tokens_q):
                continue
            if norm_u and norm_u not in norm_unit:
                continue
            source_date = parse_source_timestamp_utc(ultima_atualizacao)
            item_updated_at = source_date.isoformat() if source_date else None
            matched.append(
                CeafStockItemDTO(
                    cod_produto=cod_produto,
                    desc_produto=desc,
                    unidade=unit,
                    disp_estoque=disp_estoque,
                    origem_abastecimento=_texto_opcional(
                        row, "origem_abastecimento", tipo="estoque CEAF"
                    ),
                    psicotropico=_texto_opcional(row, "psicotropico", tipo="estoque CEAF"),
                    ultima_atualizacao=ultima_atualizacao,
                    updated_at=item_updated_at,
                    stale_warning=_is_snapshot_stale(item_updated_at, now_utc=now_utc),
                )
            )

        # Resumo conservador de TODOS os resultados, inclusive além do limite da página.
        dates = [item.updated_at for item in matched if item.updated_at is not None]
        updated_at = min(dates) if matched and len(dates) == len(matched) else None
        stale = not matched or any(item.stale_warning for item in matched)

        todos_zero = bool(matched) and all(
            any(
                marcador in normalizar_texto_pt(item.disp_estoque)
                for marcador in ("sem estoque", "indisponivel", "zerado")
            )
            or normalizar_texto_pt(item.disp_estoque) == "0"
            for item in matched
        )
        # Fase 1 OWA usa estritamente a data global real do painel (nunca synced_at_utc local).
        owa = classificar_estado_estoque_owa(
            panel_updated_at=panel_updated_at_raw,
            item_updated_at=updated_at,
            positive_only=False,
            has_record=bool(matched),
            is_explicit_zero=todos_zero,
            now_utc=now_utc,
        )
        return CeafStockResponseDTO(
            query=q,
            unidade=unidade or "Todas",
            updated_at=updated_at,
            synced_at_utc=synced_at_utc,
            stale_warning=stale,
            total=len(matched),
            items=matched[:limite],
            stock_status=owa.stock_status,
            age_hours=owa.age_hours,
            panel_updated_at_utc=owa.panel_updated_at_utc,
            suppressed=owa.suppressed,
        )
