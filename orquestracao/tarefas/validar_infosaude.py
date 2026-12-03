"""Contrato do consumidor sobre um snapshot InfoSaúde recém-baixado.

Mesmas verificações do job `validar-fonte-real` (.github/workflows/infosaude-stock-sync.yml),
apontando para a pasta da execução em vez de data/processed.

Uso: python orquestracao/tarefas/validar_infosaude.py <pasta_do_snapshot>
"""

from __future__ import annotations

import sys
from pathlib import Path

from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    pasta = Path(argv[1])
    repo = LocalPharmacyStockRepository(pasta)
    estoque = repo.query_ceaf_stock()
    farmacias = repo.find_nearby()
    falhas = []
    if estoque.total <= 0:
        falhas.append("estoque CEAF vazio")
    if not estoque.synced_at_utc:
        falhas.append("snapshot sem synced_at_utc")
    if estoque.cobertura_ubs_disponivel is not False:
        falhas.append("cobertura_ubs_disponivel deveria ser False (CEAF não cobre UBS)")
    if farmacias.total <= 0:
        falhas.append("nenhuma farmácia no snapshot")
    cnes_legados = {"CEAF-ASA-SUL", "CEAF-CEILANDIA", "CEAF-GAMA"}
    legados_encontrados = repo.find_nearby(q="CEAF-", limite=25)
    if any(item.cnes in cnes_legados for item in legados_encontrados.items):
        falhas.append("CNES legado duplicado de CEAF presente no snapshot")
    if repo.find_nearby(ra="Brazlândia", limite=5).total <= 0:
        falhas.append("enriquecimento territorial ra_canonica ausente no snapshot")
    if falhas:
        print("REPROVADO: " + "; ".join(falhas))
        return 1
    print(
        f"Fonte real validada: {estoque.total} registros CEAF, {farmacias.total} farmácias; "
        f"stale_warning={estoque.stale_warning}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
