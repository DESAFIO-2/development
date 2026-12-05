"""Avaliação fixa de filhos e pais promovidos no conjunto independente Complementares.

Top 3 para cada ranking. Um pai acerta se cobrir um ID relevante. Recall é a
união de filhos relevantes cobertos dividida pelos filhos relevantes do caso.
MRR e precisão@1 dos pais usam a posição do pai, e não a posição dos filhos.

Orçamento (ADR 0004): 3 pais cobrem todos os filhos das suas seções, então
devolvem mais texto que 3 filhos. `bm25_filhos_mesmo_orcamento` refaz o BM25 de
filhos com o mesmo número de filhos que os pais cobriram no caso, e
`orcamento_filhos` dá o tamanho médio do resultado de cada modo. Ganho de
`pais_promovidos` sobre `bm25_filhos` só conta como melhora de recuperação se
também aparecer contra `bm25_filhos_mesmo_orcamento`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import mean
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
for pasta in (RAIZ, RAIZ / "backend"):
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))

from app.retrieval.complementary_retriever import ComplementaryLexicalRetriever  # noqa: E402
from evals.runners.avaliar_recuperacao_complementares import (  # noqa: E402
    DATASET_INDEPENDENTE,
    executar_avaliacao_complementares,
)

TOP_K = 3
REGRESSAO = frozenset(
    {
        "COMP-IND-001",
        "COMP-IND-004",
        "COMP-IND-005",
        "COMP-IND-009",
        "COMP-IND-013",
    }
)


def _medir(unidades: list[set[str]], relevantes: set[str]) -> dict[str, float]:
    primeira = next((i for i, unidade in enumerate(unidades, 1) if unidade & relevantes), None)
    cobertos = relevantes.intersection(set().union(*unidades))
    return {
        "hit_at_3": float(bool(cobertos)),
        "recall_at_3": len(cobertos) / len(relevantes),
        "mrr": 1 / primeira if primeira else 0.0,
        "precision_at_1": float(primeira == 1),
    }


def executar_avaliacao_parent_child() -> dict[str, Any]:
    retriever = ComplementaryLexicalRetriever.carregar(RAIZ / "data/processed")
    baseline = executar_avaliacao_complementares()
    casos = [
        json.loads(linha)
        for linha in DATASET_INDEPENDENTE.read_text(encoding="utf-8").splitlines()
        if linha.strip()
    ]
    detalhes = []
    for caso in casos:
        filhos = retriever.filhos(caso["query"], top_k=TOP_K)
        pais = retriever.search(caso["query"], top_k=TOP_K)
        ids_filhos = [h.chunk_id for h in filhos]
        detalhe: dict[str, Any] = {
            "id": caso["id"],
            "regressao_sem_retorno_no_baseline": caso["id"] in REGRESSAO,
            "filhos": ids_filhos,
            "pais": [{"id": p.evidencia.chunk_id, "child_ids": p.child_ids} for p in pais],
        }
        relevantes = set(caso["relevant_chunk_ids"])
        cobertos_pais = set().union(*[set(p.child_ids) for p in pais])
        orcamento = len(cobertos_pais)
        ids_mesmo_orcamento = (
            [h.chunk_id for h in retriever.filhos(caso["query"], top_k=orcamento)]
            if orcamento
            else []
        )
        detalhe["orcamento_filhos"] = {
            "bm25_filhos": len(ids_filhos),
            "pais_promovidos": orcamento,
            "bm25_filhos_mesmo_orcamento": len(ids_mesmo_orcamento),
        }
        if relevantes:
            detalhe["bm25_filhos"] = _medir([{h} for h in ids_filhos], relevantes)
            detalhe["pais_promovidos"] = _medir([set(p.child_ids) for p in pais], relevantes)
            detalhe["bm25_filhos_mesmo_orcamento"] = _medir(
                [{h} for h in ids_mesmo_orcamento], relevantes
            )
        else:
            detalhe["absteve_filhos"] = not ids_filhos
            detalhe["absteve_pais"] = not pais
        detalhes.append(detalhe)
    agregados = {}
    for modo in ("bm25_filhos", "pais_promovidos", "bm25_filhos_mesmo_orcamento"):
        positivos = [d[modo] for d in detalhes if modo in d]
        agregados[modo] = {
            nome: round(mean(m[nome] for m in positivos), 4) for nome in positivos[0]
        }
        agregados[modo]["orcamento_medio_filhos"] = round(
            mean(d["orcamento_filhos"][modo] for d in detalhes if modo in d), 2
        )
    return {
        "total_casos": len(casos),
        "positivos": baseline["positivos"],
        "top_k": TOP_K,
        "hibrido_filhos": {
            k: baseline[k] for k in ("hit_rate_at_3", "recall_at_3", "mrr", "precision_at_1")
        },
        **agregados,
        "detalhes": detalhes,
    }


if __name__ == "__main__":
    print(json.dumps(executar_avaliacao_parent_child(), ensure_ascii=False, indent=2))
