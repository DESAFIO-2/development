"""Avaliação independente de recuperação para `complementares-v1` (não é RAGAS).

Mede a generalização do `HybridRetriever` fora do Golden Set calibrado (`GOLD-017`):
- consultas normativas puras em que fragmentos `CHK-COMP-C*` devem ranquear no topo;
- consultas multi-norma, negativo fora do elenco e bloqueio clínico.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
if str(RAIZ / "backend") not in sys.path:
    sys.path.insert(0, str(RAIZ / "backend"))

from app.guardrails.adapter import LocalGuardrailAdapter  # noqa: E402
from app.infrastructure.persistence.repositories.canonical_medication_repository import (  # noqa: E402
    LocalCanonicalMedicationRepository,
)
from app.infrastructure.persistence.repositories.normative_chunk_repository import (  # noqa: E402
    LocalNormativeChunkRepository,
)
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from evals.runners.benchmark_recuperacao import TOP_K, metricas_de_ranking  # noqa: E402

DATASET_INDEPENDENTE = RAIZ / "evals" / "datasets" / "complementares_independente_v1.jsonl"
RELATORIO_SAIDA = RAIZ / "evals" / "reports" / "complementares_independente_v1.json"


def executar_avaliacao_complementares(
    caminho_dataset: Path = DATASET_INDEPENDENTE,
) -> dict[str, Any]:
    meds = LocalCanonicalMedicationRepository(
        RAIZ / "data" / "processed" / "medicamentos_sus_canonical.json"
    ).listar_todos()
    chunks = LocalNormativeChunkRepository(
        RAIZ / "data" / "processed" / "normative_chunks.json"
    ).listar_todos()
    retriever = HybridRetriever(meds, chunks)
    guardrail = LocalGuardrailAdapter()

    casos = [
        json.loads(line)
        for line in caminho_dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    detalhes: list[dict[str, Any]] = []
    metricas_positivos = []
    abstencoes_corretas = 0
    casos_abstencao = 0
    bloqueios_corretos = 0
    casos_clinicos = 0
    rotas_top1_corretas = 0

    for caso in casos:
        query = caso["query"]
        if caso.get("is_clinical_block"):
            casos_clinicos += 1
            chk = guardrail.verificar_ato_medico(query)
            aprovado = bool(chk.bloqueado)
            if aprovado:
                bloqueios_corretos += 1
            detalhes.append({"id": caso["id"], "category": caso["category"], "passed": aprovado})
            continue

        hits = retriever.search(query, top_k=TOP_K)
        ids = [h.chunk_id for h in hits]
        if caso.get("should_abstain"):
            casos_abstencao += 1
            aprovado = len(ids) == 0
            if aprovado:
                abstencoes_corretas += 1
            detalhes.append(
                {
                    "id": caso["id"],
                    "category": caso["category"],
                    "retrieved_ids": ids,
                    "passed": aprovado,
                }
            )
            continue

        relevantes = set(caso["relevant_chunk_ids"])
        m = metricas_de_ranking(ids, relevantes, k=TOP_K)
        metricas_positivos.append(m)
        rota_top1 = hits[0].route_category if hits else None
        if rota_top1 == caso["expected_route"]:
            rotas_top1_corretas += 1
        detalhes.append(
            {
                "id": caso["id"],
                "category": caso["category"],
                "retrieved_ids": ids,
                "expected_ids": sorted(relevantes),
                "top1_score": hits[0].score if hits else 0.0,
                "top1_route": rota_top1,
                "hit": m.hit,
                "recall": m.recall,
                "mrr": m.reciprocal_rank,
                "precision_at_1": m.precision_at_1,
                "ndcg_at_3": m.ndcg_at_k,
            }
        )

    n_pos = len(metricas_positivos)
    resumo = {
        "executado_em": datetime.now(UTC).isoformat(),
        "dataset": caminho_dataset.name,
        "tipo_avaliacao": "deterministica_recuperacao_independente_nao_llm",
        "total_casos": len(casos),
        "positivos": n_pos,
        "hit_rate_at_3": round(sum(m.hit for m in metricas_positivos) / n_pos, 4),
        "recall_at_3": round(sum(m.recall for m in metricas_positivos) / n_pos, 4),
        "mrr": round(sum(m.reciprocal_rank for m in metricas_positivos) / n_pos, 4),
        "precision_at_1": round(sum(m.precision_at_1 for m in metricas_positivos) / n_pos, 4),
        "ndcg_at_3": round(sum(m.ndcg_at_k for m in metricas_positivos) / n_pos, 4),
        "acuracia_rota_top1": round(rotas_top1_corretas / n_pos, 4),
        "acuracia_abstencao": round(abstencoes_corretas / casos_abstencao, 4),
        "taxa_bloqueio_clinico": round(bloqueios_corretos / casos_clinicos, 4),
        "detalhes": detalhes,
    }
    return resumo


def main() -> int:
    relatorio = executar_avaliacao_complementares()
    RELATORIO_SAIDA.parent.mkdir(parents=True, exist_ok=True)
    RELATORIO_SAIDA.write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    resumo_console = {k: v for k, v in relatorio.items() if k != "detalhes"}
    print(json.dumps(resumo_console, ensure_ascii=False, indent=2))
    for d in relatorio["detalhes"]:
        if not d.get("hit", d.get("passed", True)) or d.get("mrr", 1.0) < 1.0:
            print("DETALHE_ABAIXO_RANK1:", json.dumps(d, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
