"""Contrato estrito sobre um snapshot InfoSaúde-DF recém-baixado.

Valida diretamente a integridade estrutural de `ceaf_live_stock.json` e
`df_pharmacies_geolocated.json` (unicidade de CNES, ausência de IDs legados,
campos obrigatórios, cobertura de `ra_canonica` e tipagem de coordenadas),
além das consultas do consumidor via `LocalPharmacyStockRepository`.

Uso: python orquestracao/tarefas/validar_infosaude.py <pasta_do_snapshot>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

RAIZ_REPO = Path(__file__).resolve().parents[2]
_BACKEND_DIR = RAIZ_REPO / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.application.pharmacy_stock import SnapshotIndisponivelError  # noqa: E402
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (  # noqa: E402
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.ubs_stock_repository import (  # noqa: E402
    LocalUbsStockRepository,
)

_CNES_LEGADOS = frozenset({"CEAF-ASA-SUL", "CEAF-CEILANDIA", "CEAF-GAMA"})
_CAMPOS_ESTOQUE_OBRIGATORIOS = ("cod_produto", "desc_produto", "unidade", "disp_estoque")
_CAMPOS_FARMACIA_OBRIGATORIOS = (
    "cnes",
    "name",
    "address",
    "neighborhood_or_ra",
    "ra_canonica",
    "pharmacy_type",
    "unit_category",
)


def _nao_vazio(valor: Any) -> bool:
    return isinstance(valor, str) and bool(valor.strip())


def _numero_real(valor: Any) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def _carregar_json_dict(caminho: Path, falhas: list[str]) -> dict[str, Any] | None:
    if not caminho.exists():
        falhas.append(f"arquivo ausente: {caminho.name}")
        return None
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        falhas.append(f"JSON inválido em {caminho.name}: {exc}")
        return None
    if not isinstance(dados, dict):
        falhas.append(f"raiz de {caminho.name} deve ser objeto JSON")
        return None
    return dados


def _validar_estoque(dados: dict[str, Any], falhas: list[str]) -> int:
    if not _nao_vazio(dados.get("synced_at_utc")):
        falhas.append("ceaf_live_stock.json sem synced_at_utc")
    itens = dados.get("items")
    if not isinstance(itens, list) or not itens:
        falhas.append("ceaf_live_stock.json sem itens válidos")
        return 0
    total_declarado = dados.get("total_records")
    if total_declarado is not None and (
        not isinstance(total_declarado, int)
        or isinstance(total_declarado, bool)
        or total_declarado != len(itens)
    ):
        falhas.append(f"total_records ({total_declarado}) diverge de len(items) ({len(itens)})")
    for idx, item in enumerate(itens):
        if not isinstance(item, dict):
            falhas.append(f"item de estoque #{idx} não é objeto")
            break
        faltantes = [
            campo for campo in _CAMPOS_ESTOQUE_OBRIGATORIOS if not _nao_vazio(item.get(campo))
        ]
        if faltantes:
            falhas.append(f"item de estoque #{idx} sem campos obrigatórios: {', '.join(faltantes)}")
            break
    return len(itens)


def _validar_farmacias(dados: dict[str, Any], falhas: list[str]) -> int:
    farmacias = dados.get("pharmacies")
    if not isinstance(farmacias, list) or not farmacias:
        falhas.append("df_pharmacies_geolocated.json sem lista de farmácias válida")
        return 0
    total_declarado = dados.get("total_establishments")
    if total_declarado is not None and (
        not isinstance(total_declarado, int)
        or isinstance(total_declarado, bool)
        or total_declarado != len(farmacias)
    ):
        falhas.append(
            f"total_establishments ({total_declarado}) != len(pharmacies) ({len(farmacias)})"
        )

    cnes_vistos: set[str] = set()
    duplicados: set[str] = set()
    legados: set[str] = set()
    sem_ra = 0
    campos_invalidos = 0
    coords_invalidas = 0

    for item in farmacias:
        if not isinstance(item, dict):
            campos_invalidos += 1
            continue
        cnes = str(item.get("cnes") or "").strip()
        if not cnes:
            campos_invalidos += 1
        else:
            if cnes in _CNES_LEGADOS or cnes.startswith("CEAF-"):
                legados.add(cnes)
            if cnes in cnes_vistos:
                duplicados.add(cnes)
            cnes_vistos.add(cnes)

        if not _nao_vazio(item.get("ra_canonica")):
            sem_ra += 1
        if any(not _nao_vazio(item.get(campo)) for campo in _CAMPOS_FARMACIA_OBRIGATORIOS):
            campos_invalidos += 1
        if "coord_verified" in item and not isinstance(item.get("coord_verified"), bool):
            coords_invalidas += 1

        lat = item.get("latitude")
        lng = item.get("longitude")
        if (lat is None) != (lng is None):
            coords_invalidas += 1
        elif lat is not None and (
            not _numero_real(lat)
            or not _numero_real(lng)
            or not (-90.0 <= float(lat) <= 90.0 and -180.0 <= float(lng) <= 180.0)
        ):
            coords_invalidas += 1

    if legados:
        falhas.append(f"CNES legados detectados no snapshot: {sorted(legados)}")
    if duplicados:
        falhas.append(f"CNES duplicados no snapshot: {sorted(duplicados)}")
    if sem_ra > 0:
        falhas.append(f"{sem_ra} unidade(s) sem ra_canonica preenchida")
    if campos_invalidos > 0:
        falhas.append(f"{campos_invalidos} unidade(s) com campos obrigatórios ausentes/inválidos")
    if coords_invalidas > 0:
        falhas.append(f"{coords_invalidas} unidade(s) com coordenadas ou coord_verified inválidos")
    return len(farmacias)


def validar_snapshot_infosaude(pasta: Path, *, exigir_ubs: bool = False) -> tuple[bool, str]:
    """Executa validação estrutural dos JSONs e contrato de leitura do repositório."""
    falhas: list[str] = []
    estoque_json = _carregar_json_dict(pasta / "ceaf_live_stock.json", falhas)
    farmacias_json = _carregar_json_dict(pasta / "df_pharmacies_geolocated.json", falhas)

    total_estoque = _validar_estoque(estoque_json, falhas) if estoque_json is not None else 0
    total_farmacias = (
        _validar_farmacias(farmacias_json, falhas) if farmacias_json is not None else 0
    )

    stale_warning = False
    if estoque_json is not None and farmacias_json is not None and not falhas:
        try:
            repo = LocalPharmacyStockRepository(pasta)
            estoque = repo.query_ceaf_stock()
            farmacias = repo.find_nearby(limite=max(total_farmacias, 500))
            stale_warning = estoque.stale_warning
            if estoque.total != total_estoque:
                falhas.append(
                    f"repositório retornou {estoque.total} itens CEAF, esperado {total_estoque}"
                )
            if estoque.cobertura_ubs_disponivel is not False:
                falhas.append("cobertura_ubs_disponivel deveria ser False (CEAF não cobre UBS)")
            if farmacias.total != total_farmacias:
                falhas.append(
                    f"repositório retornou {farmacias.total} farmácias, esperado {total_farmacias}"
                )
        except SnapshotIndisponivelError as exc:
            falhas.append(f"repositório rejeitou snapshot: {exc}")

    sufixo_ubs = ""
    if exigir_ubs or (pasta / "ubs_live_stock.json").exists():
        try:
            ubs = LocalUbsStockRepository(pasta).query(q="", codigo_produto="", cnes="", limite=1)
            sufixo_ubs = f"; {ubs.total} registros UBS; stale_warning_ubs={ubs.stale_warning}"
        except SnapshotIndisponivelError as exc:
            falhas.append(str(exc))

    if falhas:
        return False, "REPROVADO: " + "; ".join(falhas)
    return (
        True,
        f"Fonte real validada: {total_estoque} registros CEAF, {total_farmacias} farmácias; "
        f"stale_warning={stale_warning}{sufixo_ubs}",
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pasta", type=Path)
    parser.add_argument("--exigir-ubs", action="store_true")
    args = parser.parse_args(argv[1:])
    aprovado, mensagem = validar_snapshot_infosaude(args.pasta, exigir_ubs=args.exigir_ubs)
    print(mensagem)
    return 0 if aprovado else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
