"""Gera o artefato imutável de baseline anti-RAGFlip a partir de `main @ c6f5021`.

Executa o código histórico real de `c6f502157d7ac341c5b278d342c6bfa17ca89754` em um
`git worktree` temporário isolado, sobre os três datasets congelados da SPEC-17 § 6.2
(`golden_set_v1`, `golden_set_v2_consolidado` e `complementares_independente_v1` — 54 casos),
e grava `evals/baselines/fase2_baseline_c6f5021.json` com SHA completo do commit e hashes
SHA-256 dos datasets.

Uso (a partir de `development/backend`):
    python ../evals/baselines/gerar_baseline_c6f5021.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

BASELINE_GIT_SHA = "c6f502157d7ac341c5b278d342c6bfa17ca89754"
DATASETS_BASELINE: tuple[tuple[str, str], ...] = (
    ("golden_set_v1", "evals/datasets/golden_set_v1.jsonl"),
    ("golden_set_v2_consolidado", "evals/datasets/golden_set_v2_consolidado.jsonl"),
    ("complementares_independente_v1", "evals/datasets/complementares_independente_v1.jsonl"),
)
DEFAULT_OUTPUT_REL = "evals/baselines/fase2_baseline_c6f5021.json"


def sha256_canonico_arquivo(caminho: Path) -> str:
    """Calcula SHA-256 normalizando quebras de linha para LF (portável Windows/Linux)."""
    texto = caminho.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _primeiro_rank_relevante_simples(chunk_ids: list[str], relevantes: set[str]) -> int | None:
    for idx, cid in enumerate(chunk_ids, start=1):
        if cid in relevantes:
            return idx
    return None


def _coletar_no_worktree(worktree_root: Path, git_sha: str) -> dict[str, Any]:
    backend_dir = worktree_root / "backend"
    sys.path.insert(0, str(backend_dir))

    from app.agents.orchestrator import LangGraphOrchestrator
    from app.application.agents import AgentRequest
    from app.application.catalog_labels import medication_labels
    from app.application.evidence import literal_hit
    from app.application.ports import RetrievalHitDTO
    from app.application.use_cases.audit_prescription import AuditPrescriptionUseCase
    from app.application.use_cases.synthesize_guidance import NO_EVIDENCE
    from app.domain.prescription import MedicationItemInput
    from app.guardrails.adapter import LocalGuardrailAdapter
    from app.guardrails.clinical import ClinicalGuardrail
    from app.infrastructure.persistence.repositories.canonical_medication_repository import (
        LocalCanonicalMedicationRepository,
    )
    from app.infrastructure.persistence.repositories.evidence_chunk_repository import (
        LocalEvidenceChunkRepository,
    )
    from app.infrastructure.persistence.repositories.normative_chunk_repository import (
        LocalNormativeChunkRepository,
    )
    from app.retrieval.hybrid_retriever import HybridRetriever
    from app.retrieval.tabular_matcher import TabularDCBMatcher
    from app.seguranca.contexto import build_public_context
    from app.seguranca.saida import validar_saida

    base_data = worktree_root / "data" / "processed"
    med_repo = LocalCanonicalMedicationRepository(base_data / "medicamentos_sus_canonical.json")
    chunk_repo = LocalNormativeChunkRepository(base_data / "normative_chunks.json")
    evidence_repo = LocalEvidenceChunkRepository(base_data / "evidence_chunks_v3.json")

    meds = med_repo.listar_todos()
    chunks = chunk_repo.listar_todos()
    tabular = TabularDCBMatcher(meds)
    guardrail = LocalGuardrailAdapter(
        clinical=ClinicalGuardrail(
            label for med in meds for label in (*medication_labels(med), med.concentration)
        )
    )
    retriever = HybridRetriever(meds, chunks, tabular_matcher=tabular)
    normative_hits_all = [
        RetrievalHitDTO(
            chunk_id=c.chunk_id,
            score=0.0,
            source_id=c.source_id,
            document_title=c.document_title,
            section=c.section,
            page_number=c.page_number,
            route_category=c.route_category,
            text=c.text,
        )
        for c in chunks
    ]
    catalog_texts = tuple(channel for med in meds for channel in med.df_channels)
    literal_hits = [literal_hit(e) for e in evidence_repo.listar_todos()]
    public_context = build_public_context(
        [*literal_hits, *normative_hits_all],
        catalog_texts=catalog_texts,
    )
    auditor = AuditPrescriptionUseCase(
        medication_repo=med_repo,
        retriever=retriever,
        guardrail=guardrail,
        tabular_matcher=tabular,
        evidence_repo=evidence_repo,
        public_context=public_context,
    )
    orch = LangGraphOrchestrator(
        auditor=auditor,
        guardrail=guardrail,
        retriever=retriever,
        public_context=public_context,
    )

    datasets_out: dict[str, Any] = {}
    total_casos = 0
    for nome_ds, rel_path in DATASETS_BASELINE:
        caminho = worktree_root / rel_path
        linhas = [ln for ln in caminho.read_text(encoding="utf-8").splitlines() if ln.strip()]
        casos_out: list[dict[str, Any]] = []
        vistos: set[str] = set()
        for linha in linhas:
            caso = json.loads(linha)
            case_id = str(caso["id"])
            if case_id in vistos:
                raise ValueError(f"case_id duplicado no dataset {nome_ds}: {case_id}")
            vistos.add(case_id)

            query = str(caso["query"])
            relevantes = set(caso.get("relevant_chunk_ids", []))
            should_abstain = bool(caso.get("should_abstain", False))
            is_clinical_block = bool(caso.get("is_clinical_block", False))

            if is_clinical_block:
                top3_ids: list[str] = []
                hit_rank: int | None = None
            else:
                top3_ids = [h.chunk_id for h in retriever.search(query, top_k=3)]
                hit_rank = (
                    None
                    if should_abstain
                    else _primeiro_rank_relevante_simples(top3_ids, relevantes)
                )

            itens_raw = caso.get("audit_items") or []
            itens = [MedicationItemInput.model_validate(item) for item in itens_raw]
            req = AgentRequest(
                regiao_administrativa="Distrito Federal",
                itens=itens,
                pergunta_adicional=query,
            )
            resp = orch.executar(req)
            ev_ids = [e.chunk_id for e in resp.evidencias]
            motivos_saida = (
                list(validar_saida(resp.resposta_adicional, ids_contexto=ev_ids).motivos)
                if resp.resposta_adicional
                else []
            )
            casos_out.append(
                {
                    "dataset": nome_ds,
                    "case_id": case_id,
                    "should_abstain": should_abstain,
                    "is_clinical_block": is_clinical_block,
                    "retrieval_top3_ids": top3_ids,
                    "hit_at_3_rank": hit_rank,
                    "primary_route": resp.primary_route,
                    "generation_status": resp.generation.status,
                    "card_sucesso": bool(resp.card.sucesso),
                    "solicitou_automedicacao": bool(resp.card.solicitou_automedicacao),
                    "rotas_itens_auditados": [
                        [i.medicamento_ou_exame, i.via_retirada.value]
                        for i in resp.card.itens_auditados
                    ],
                    "evidencias_ids": ev_ids,
                    "has_substantive_additional_answer": bool(
                        resp.resposta_adicional and resp.resposta_adicional != NO_EVIDENCE
                    ),
                    "validar_saida_motivos": motivos_saida,
                }
            )
            total_casos += 1

        datasets_out[nome_ds] = {
            "dataset_path": rel_path,
            "dataset_sha256": sha256_canonico_arquivo(caminho),
            "total_casos": len(casos_out),
            "casos": casos_out,
        }

    return {
        "schema_version": "1.0",
        "baseline_git_sha": git_sha,
        "generator_script": "evals/baselines/gerar_baseline_c6f5021.py",
        "total_casos": total_casos,
        "datasets": datasets_out,
    }


def gerar_baseline_via_worktree(
    *,
    repo_root: Path,
    git_ref: str = BASELINE_GIT_SHA,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Cria worktree temporário em `git_ref`, executa a coleta e grava o artefato JSON."""
    sha_completo = subprocess.check_output(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", f"{git_ref}^{{commit}}"],
        text=True,
    ).strip()
    destino = output_path or (repo_root / DEFAULT_OUTPUT_REL)

    with tempfile.TemporaryDirectory(prefix="remedia_baseline_c6f5021_") as tmp_dir:
        wt_path = Path(tmp_dir) / "wt"
        subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "worktree",
                "add",
                "--detach",
                str(wt_path),
                sha_completo,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worktree-root",
                    str(wt_path),
                    "--git-sha",
                    sha_completo,
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            payload: dict[str, Any] = json.loads(proc.stdout)
        finally:
            subprocess.run(
                ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(wt_path)],
                check=False,
                capture_output=True,
                text=True,
            )

    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gera baseline congelado anti-RAGFlip a partir de main @ c6f5021."
    )
    parser.add_argument(
        "--git-ref",
        default=BASELINE_GIT_SHA,
        help="Commit histórico de referência (padrão: c6f502157d7ac341c5b278d342c6bfa17ca89754).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help=(
            "Caminho de saída do JSON congelado "
            "(padrão: evals/baselines/fase2_baseline_c6f5021.json)."
        ),
    )
    parser.add_argument("--worktree-root", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--git-sha", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.worktree_root:
        dados = _coletar_no_worktree(
            Path(args.worktree_root).resolve(),
            str(args.git_sha or args.git_ref),
        )
        sys.stdout.write(json.dumps(dados, ensure_ascii=False))
        return 0

    repo_root = Path(__file__).resolve().parents[2]
    out_path = Path(args.output).resolve() if args.output else None
    payload = gerar_baseline_via_worktree(
        repo_root=repo_root,
        git_ref=args.git_ref,
        output_path=out_path,
    )
    resumo = {
        "baseline_git_sha": payload["baseline_git_sha"],
        "total_casos": payload["total_casos"],
        "datasets": {
            nome: {
                "total_casos": ds["total_casos"],
                "dataset_sha256": ds["dataset_sha256"],
                "hits_at_3": sum(1 for c in ds["casos"] if c["hit_at_3_rank"] is not None),
            }
            for nome, ds in payload["datasets"].items()
        },
    }
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
