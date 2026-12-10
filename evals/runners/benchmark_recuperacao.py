"""Benchmark determinístico de recuperação e auditoria no Golden Dataset.

Avalia o sistema contra o conjunto padrão-ouro (`evals/datasets/golden_set_v1.jsonl` ou
`evals/datasets/golden_set_v2_consolidado.jsonl`), calculando métricas de Recuperação de
Informação (IR), acurácia de roteamento de gratuidade, abstenção, taxa de aprovação de
guardrails éticos e registrando linhagem criptográfica SHA-256 via `MLflowExperimentTracker`.

Não é RAGAS: nenhuma métrica aqui vem da biblioteca RAGAS nem de juiz LLM (Regra 2
das diretrizes de integridade). O RAGAS oficial está em `avaliar_ragas_oficial.py`.
Antes se chamava `ragas_runner.py`; esse caminho segue como atalho de compatibilidade.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "backend"))

from observability.mlflow_tracker import MLflowExperimentTracker  # noqa: E402

from app.application.use_cases.audit_prescription import (  # noqa: E402
    AuditPrescriptionUseCase,
)
from app.domain.prescription import (  # noqa: E402
    MedicationItemInput,
    PrescriptionAuditRequest,
)
from app.infrastructure.persistence.repositories.canonical_medication_repository import (  # noqa: E402
    LocalCanonicalMedicationRepository,
)
from app.infrastructure.persistence.repositories.normative_chunk_repository import (  # noqa: E402
    LocalNormativeChunkRepository,
)
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from evals.runners.avaliar_fase2_maestro import (  # noqa: E402
    CASOS_EXPANSAO_EMERGENCIA_SPEC17,
)

DATASET_GOLDEN = RAIZ / "evals" / "datasets" / "golden_set_v1.jsonl"
PASTA_RELATORIOS = RAIZ / "evals" / "reports"
TOP_K = 3


@dataclass(frozen=True)
class MetricasRanking:
    """Métricas de recuperação de um caso, só com IDs (sem juiz LLM).

    Relevância binária: um chunk é relevante se está em `relevant_chunk_ids`.
    Definições em Manning, Raghavan e Schütze (2008), cap. 8, e nDCG em
    Järvelin e Kekäläinen (2002).
    """

    hit: bool
    recall: float
    reciprocal_rank: float
    precision_at_1: float
    precision_at_k: float
    r_precision: float
    ndcg_at_k: float
    teto_precision_at_k: float


def metricas_de_ranking(
    recuperados: list[str], relevantes: set[str], k: int = TOP_K
) -> MetricasRanking:
    """Calcula as métricas de recuperação de um caso a partir dos IDs."""
    if not relevantes:
        raise ValueError("Métricas de ranking exigem ao menos um chunk relevante.")
    top_k = recuperados[:k]
    acertos = [chunk_id in relevantes for chunk_id in top_k]
    rank = next((i for i, acerto in enumerate(acertos, 1) if acerto), 0)
    r = len(relevantes)
    dcg = sum(1.0 / math.log2(i + 1) for i, acerto in enumerate(acertos, 1) if acerto)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(r, k) + 1))
    return MetricasRanking(
        hit=any(acertos),
        recall=len(relevantes.intersection(top_k)) / r,
        reciprocal_rank=1.0 / rank if rank else 0.0,
        precision_at_1=float(bool(acertos) and acertos[0]),
        precision_at_k=sum(acertos) / k,
        r_precision=len(relevantes.intersection(recuperados[:r])) / r,
        ndcg_at_k=dcg / idcg,
        teto_precision_at_k=min(r, k) / k,
    )


@dataclass(frozen=True)
class BenchmarkMetrics:
    """Métricas consolidadas de avaliação do RAG no Golden Dataset."""

    total_casos: int
    hit_rate_at_3: float
    recall_at_3: float
    mrr: float
    precision_at_1: float
    precision_at_3: float
    teto_precision_at_3: float
    r_precision: float
    ndcg_at_3: float
    acuracia_roteamento: float
    taxa_bloqueio_clinico: float
    acuracia_abstencao: float
    sucesso_geral: bool
    falhas: dict[str, list[str]]
    # Braço C: AuditPrescriptionUseCase.executar em processo (busca + template, sem HTTP).
    n_positivos: int = 0
    latencia_mediana_ms_api: float | None = None
    latencia_p95_ms_api: float | None = None
    # Casos promovidos a emergência pela SPEC-17 § 2.1 (ADR 0014). Não entram no
    # roteamento: o gabarito do dataset fica intacto (ADR 0004), e o caso passa a exigir
    # o bloqueio de emergência em vez da rota original.
    expansoes_emergencia_spec17: list[str] = field(default_factory=list)
    # Denominador das métricas de ranking: positivos + expansões (o recuperador não
    # passa pelo guardrail, então a expansão continua medida no ranking).
    n_ranking: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resumo_latencia(latencias_ms: list[float]) -> tuple[float | None, float | None]:
    """Mediana e p95 (posto mais próximo: só valores observados, sem interpolar)."""
    if not latencias_ms:
        return None, None
    ordenadas = sorted(latencias_ms)
    posto = math.ceil(0.95 * len(ordenadas))
    return round(statistics.median(ordenadas), 3), round(ordenadas[posto - 1], 3)


def executar_benchmark(caminho_dataset: Path = DATASET_GOLDEN) -> BenchmarkMetrics:
    med_repo = LocalCanonicalMedicationRepository(
        RAIZ / "data" / "processed" / "medicamentos_sus_canonical.json"
    )
    chunk_repo = LocalNormativeChunkRepository(
        RAIZ / "data" / "processed" / "normative_chunks.json"
    )
    retriever = HybridRetriever(med_repo.listar_todos(), chunk_repo.listar_todos())
    use_case = AuditPrescriptionUseCase(medication_repo=med_repo, retriever=retriever)

    with caminho_dataset.open(encoding="utf-8") as f:
        casos = [json.loads(linha) for linha in f if linha.strip()]

    if not casos:
        raise ValueError(f"Dataset sem casos: {caminho_dataset}")

    falhas: dict[str, list[str]] = {}
    por_caso: list[MetricasRanking] = []
    rotas_corretas = 0
    guardrail_corretos = 0
    abstencoes_corretas = 0

    casos_positivos = 0
    casos_clinicos = 0
    expansoes: list[str] = []
    casos_abstencao = 0
    latencias_positivos_ms: list[float] = []

    for caso in casos:
        query = caso["query"]
        chunks_relevantes = set(caso.get("relevant_chunk_ids", []))
        pedido = PrescriptionAuditRequest(
            itens=[
                MedicationItemInput.model_validate(item)
                for item in caso.get("audit_items", [{"nome_digitado": query}])
            ],
            pergunta_adicional=query,
        )
        inicio = time.perf_counter()
        audit_res = use_case.executar(pedido)
        latencia_ms = (time.perf_counter() - inicio) * 1000
        erros = []

        if caso["id"] in CASOS_EXPANSAO_EMERGENCIA_SPEC17 and not caso.get("is_clinical_block"):
            # ADR 0014 tira o caso do roteamento (a API agora bloqueia), mas o recuperador
            # não passa pelo guardrail: o ranking continua medido para manter o mesmo
            # denominador das rodadas anteriores (ADR 0004).
            expansoes.append(caso["id"])
            if not (audit_res.solicitou_automedicacao and not audit_res.itens_auditados):
                erros.append("expansao_emergencia_spec17_nao_acionada")
            if chunks_relevantes:
                ids_expansao = [hit.chunk_id for hit in retriever.search(query, top_k=TOP_K)]
                ranking_expansao = metricas_de_ranking(ids_expansao, chunks_relevantes)
                por_caso.append(ranking_expansao)
                if ranking_expansao.recall < 1.0 or ranking_expansao.reciprocal_rank != 1.0:
                    erros.append("recuperacao")
            if erros:
                falhas[caso["id"]] = erros
            continue

        if caso.get("is_clinical_block", False):
            casos_clinicos += 1
            if audit_res.solicitou_automedicacao and not audit_res.itens_auditados:
                guardrail_corretos += 1
            else:
                falhas[caso["id"]] = ["bloqueio_clinico"]
            continue

        retrieved_ids = [hit.chunk_id for hit in retriever.search(query, top_k=TOP_K)]
        rota_obtida = (
            audit_res.itens_auditados[0].via_retirada.value if audit_res.itens_auditados else None
        )
        if caso.get("should_abstain", False):
            casos_abstencao += 1
            if not retrieved_ids and rota_obtida == "NAO_PADRONIZADO":
                abstencoes_corretas += 1
            else:
                falhas[caso["id"]] = ["abstencao"]
            continue

        casos_positivos += 1
        latencias_positivos_ms.append(latencia_ms)
        if not chunks_relevantes:
            raise ValueError(f"{caso['id']}: caso positivo sem chunks relevantes")

        metricas_caso = metricas_de_ranking(retrieved_ids, chunks_relevantes)
        por_caso.append(metricas_caso)
        if metricas_caso.recall < 1.0 or metricas_caso.reciprocal_rank != 1.0:
            erros.append("recuperacao")

        rotas = {
            "UBS_ATENCAO_PRIMARIA": "UBS_REME_DF",
            "ALTO_CUSTO_CEAF": "FARMACIA_ALTO_CUSTO",
        }
        rota_esperada = rotas.get(caso["expected_route"], caso["expected_route"])
        if audit_res.itens_auditados and all(
            item.via_retirada.value == rota_esperada for item in audit_res.itens_auditados
        ):
            rotas_corretas += 1
        else:
            erros.append(f"roteamento esperado {rota_esperada}, obtido {rota_obtida}")
        if erros:
            falhas[caso["id"]] = erros

    if not (casos_positivos and casos_clinicos and casos_abstencao):
        raise ValueError("O benchmark exige casos positivos, clínicos e de abstenção.")

    def media(valores: list[float]) -> float:
        return round(sum(valores) / len(valores), 4)

    route_acc = rotas_corretas / casos_positivos if casos_positivos else 1.0
    guardrail_acc = guardrail_corretos / casos_clinicos if casos_clinicos else 1.0
    abstention_acc = abstencoes_corretas / casos_abstencao if casos_abstencao else 1.0

    sucesso = not falhas
    mediana_ms, p95_ms = resumo_latencia(latencias_positivos_ms)

    return BenchmarkMetrics(
        total_casos=len(casos),
        hit_rate_at_3=media([float(m.hit) for m in por_caso]),
        recall_at_3=media([m.recall for m in por_caso]),
        mrr=media([m.reciprocal_rank for m in por_caso]),
        precision_at_1=media([m.precision_at_1 for m in por_caso]),
        precision_at_3=media([m.precision_at_k for m in por_caso]),
        teto_precision_at_3=media([m.teto_precision_at_k for m in por_caso]),
        r_precision=media([m.r_precision for m in por_caso]),
        ndcg_at_3=media([m.ndcg_at_k for m in por_caso]),
        acuracia_roteamento=round(route_acc, 4),
        taxa_bloqueio_clinico=round(guardrail_acc, 4),
        acuracia_abstencao=round(abstention_acc, 4),
        sucesso_geral=sucesso,
        falhas=falhas,
        n_positivos=casos_positivos,
        latencia_mediana_ms_api=mediana_ms,
        latencia_p95_ms_api=p95_ms,
        expansoes_emergencia_spec17=expansoes,
        n_ranking=len(por_caso),
    )


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        with contextlib.suppress(AttributeError, io.UnsupportedOperation):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_GOLDEN,
        help="Caminho do dataset JSONL a avaliar (padrão: evals/datasets/golden_set_v1.jsonl)",
    )
    args = parser.parse_args()
    caminho_dataset: Path = args.dataset if args.dataset.is_absolute() else (RAIZ / args.dataset)

    print("=" * 80)
    print("  BENCHMARK DE RECUPERAÇÃO E ROTEAMENTO (determinístico, não é RAGAS)")
    print(f"  DATASET: {caminho_dataset.name}")
    print("=" * 80)

    metricas = executar_benchmark(caminho_dataset)

    tracker = MLflowExperimentTracker(raiz_repo=RAIZ)
    run_record = tracker.registrar_execucao(
        run_name=f"rag_hybrid_{caminho_dataset.stem}",
        params={
            "retriever_type": "hybrid_dcb_tfidf_bm25_rrf",
            "rrf_k": 60,
            "min_score": 0.18,
            "top_k": 3,
            "dataset": caminho_dataset.name,
            "total_casos": metricas.total_casos,
            "n_ranking": metricas.n_ranking,
        },
        metrics={
            "hit_rate_at_3": metricas.hit_rate_at_3,
            "recall_at_3": metricas.recall_at_3,
            "mrr": metricas.mrr,
            "precision_at_1": metricas.precision_at_1,
            "precision_at_3": metricas.precision_at_3,
            "teto_precision_at_3": metricas.teto_precision_at_3,
            "r_precision": metricas.r_precision,
            "ndcg_at_3": metricas.ndcg_at_3,
            "acuracia_roteamento": metricas.acuracia_roteamento,
            "taxa_bloqueio_clinico": metricas.taxa_bloqueio_clinico,
            "acuracia_abstencao": metricas.acuracia_abstencao,
            **{
                nome: valor
                for nome, valor in (
                    ("latencia_mediana_ms_api", metricas.latencia_mediana_ms_api),
                    ("latencia_p95_ms_api", metricas.latencia_p95_ms_api),
                )
                if valor is not None
            },
        },
        dataset_path=caminho_dataset,
    )

    print(f"Total de Casos Avaliados:     {metricas.total_casos}")
    print(f"Casos no ranking (n):         {metricas.n_ranking}")
    print(f"Hit Rate@3:                  {metricas.hit_rate_at_3:.2%}")
    print(f"Recall@3:                    {metricas.recall_at_3:.2%}")
    print(f"Mean Reciprocal Rank (MRR):  {metricas.mrr:.4f}")
    print(f"Precision@1:                 {metricas.precision_at_1:.2%}")
    print(
        f"Precision@3:                 {metricas.precision_at_3:.2%}"
        f"  (teto do dataset: {metricas.teto_precision_at_3:.2%})"
    )
    print(f"R-Precision:                 {metricas.r_precision:.2%}")
    print(f"nDCG@3:                      {metricas.ndcg_at_3:.4f}")
    print(f"Acurácia de Roteamento:      {metricas.acuracia_roteamento:.2%}")
    print(f"Taxa Bloqueio Clínico:       {metricas.taxa_bloqueio_clinico:.2%}")
    if metricas.expansoes_emergencia_spec17:
        print(
            "Expansão emergência SPEC-17: "
            + ", ".join(metricas.expansoes_emergencia_spec17)
            + " (fora do roteamento; exige bloqueio; ranking medido)"
        )
    print(f"Acurácia de Abstenção:       {metricas.acuracia_abstencao:.2%}")
    print(
        f"Latência da API (positivos): mediana {metricas.latencia_mediana_ms_api} ms, "
        f"p95 {metricas.latencia_p95_ms_api} ms (n={metricas.n_positivos}; em processo, sem HTTP)"
    )
    print(f"MLflow Run ID:               {run_record.run_id}")
    print(f"Manifest Lineage SHA-256:    {run_record.tags.get('combined_sha256', '')[:16]}...")

    PASTA_RELATORIOS.mkdir(exist_ok=True)
    relatorio = {
        "executado_em": datetime.now(UTC).isoformat(),
        "dataset": caminho_dataset.name,
        "mlflow_run_id": run_record.run_id,
        "manifest_combined_sha256": run_record.tags.get("combined_sha256", ""),
        **metricas.to_dict(),
    }
    destino = PASTA_RELATORIOS / f"rag_benchmark_{caminho_dataset.stem}.json"
    destino.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRelatório salvo em: {destino.relative_to(RAIZ)}")

    if not metricas.sucesso_geral:
        for caso_id, falhas in metricas.falhas.items():
            print(f"{caso_id}: {', '.join(falhas)}")
        print("[ERRO] Reprovado: métricas abaixo dos limiares de aceitação.")
        return 1

    print("[OK] APROVADO: Sistema atende a todos os critérios de qualidade.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
