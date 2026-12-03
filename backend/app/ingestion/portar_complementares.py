"""Adapter determinístico para portação de `complementares-v1` (`data-engineering`).

Converte os 118 chunks filhos e 36 seções-pai curados em `data/staging/complementares_v1/`
para o contrato `NormativeChunkDTO` sem substituir os chunks base que ancoram os Golden Sets
e sem incorporar itens rejeitados (`exclusions.jsonl` / `C10-S01`).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.retrieval.tabular_matcher import TabularDCBMatcher
from app.seguranca.esteira import Canal, inspecionar_entrada
from app.seguranca.saida import validar_saida

RAIZ_REPO = Path(__file__).resolve().parents[3]

_CANAL_PARA_ROTA: dict[str, str] = {
    "farmacia_popular": "FARMACIA_POPULAR",
    "ceaf": "ALTO_CUSTO_CEAF",
    "ubs": "UBS_ATENCAO_PRIMARIA",
    "atencao_secundaria": "UBS_ATENCAO_PRIMARIA",
    "cbaf": "UBS_ATENCAO_PRIMARIA",
    "cesaf": "UBS_ATENCAO_PRIMARIA",
}


def ler_bytes_lf(caminho: Path) -> bytes:
    """Lê bytes normalizando CRLF para LF para conferência determinística de SHA-256."""
    return caminho.read_bytes().replace(b"\r\n", b"\n")


def _carregar_jsonl(caminho: Path) -> list[dict[str, Any]]:
    return [
        json.loads(linha)
        for linha in ler_bytes_lf(caminho).decode("utf-8").splitlines()
        if linha.strip()
    ]


def carregar_complementares_v1(
    raiz: Path = RAIZ_REPO,
    *,
    matcher: TabularDCBMatcher | None = None,
) -> list[dict[str, Any]]:
    """Valida hashes LF, exclui `exclusions.jsonl` e converte os 118 chunks aprovados."""
    staging_dir = raiz / "data" / "staging" / "complementares_v1"
    manifesto_origem = raiz / "data" / "manifests" / "complementares_source.json"
    origem = json.loads(manifesto_origem.read_text(encoding="utf-8"))
    esperados: dict[str, str] = origem["artifacts_sha256_lf"]

    for arquivo in ("parent_sections.jsonl", "chunks.jsonl", "exclusions.jsonl"):
        caminho = staging_dir / arquivo
        if not caminho.exists():
            raise FileNotFoundError(f"Artefato de staging ausente: {caminho}")
        sha_real = hashlib.sha256(ler_bytes_lf(caminho)).hexdigest()
        if sha_real != esperados[arquivo]:
            raise ValueError(f"Hash divergente para {arquivo}: {sha_real} != {esperados[arquivo]}")

    exclusoes = {
        str(item["section_id"]) for item in _carregar_jsonl(staging_dir / "exclusions.jsonl")
    }
    secoes = {
        str(item["section_id"]): item
        for item in _carregar_jsonl(staging_dir / "parent_sections.jsonl")
    }
    chunks = _carregar_jsonl(staging_dir / "chunks.jsonl")

    if matcher is None:
        meds_path = raiz / "data" / "processed" / "medicamentos_sus_canonical.json"
        meds = LocalCanonicalMedicationRepository(meds_path).listar_todos()
        matcher = TabularDCBMatcher(meds)

    adaptados: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for chunk in chunks:
        parent_id = str(chunk["parent_section_id"])
        if parent_id in exclusoes:
            raise ValueError(f"Chunk de seção excluída detectado em chunks.jsonl: {parent_id}")
        if chunk.get("review_status") not in ("approved", "corrected"):
            raise ValueError(f"Chunk sem aprovação Gold: {chunk.get('chunk_id')}")
        secao = secoes[parent_id]
        canal = str(chunk["canal_servico"])
        rota = _CANAL_PARA_ROTA.get(canal, "GERAL")
        texto_limpo = " ".join(str(chunk["clean_body"]).strip().split())
        if not texto_limpo:
            raise ValueError(f"Chunk sem clean_body: {chunk.get('chunk_id')}")
        # Chunks com endereços, telefones, e-mails ou nomes de chefias de unidades devem ser
        # servidos pela rota estruturada (/api/v1/pharmacies/nearby), não via texto livre
        # sujeito às travas OWASP LLM02 de `validar_saida()` / `PublicContextRegistry`.
        if (
            inspecionar_entrada(texto_limpo, Canal.PDF).bloqueado
            or not validar_saida(texto_limpo).aprovada
            or not validar_saida(str(secao["title"])).aprovada
            or not validar_saida(str(secao["section_heading"])).aprovada
        ):
            continue
        chunk_id = f"CHK-COMP-{chunk['chunk_id']}"
        if chunk_id in vistos:
            raise ValueError(f"chunk_id duplicado em complementares_v1: {chunk_id}")
        vistos.add(chunk_id)

        dcb_mentions = sorted({med.dcb_name.lower() for _, med in matcher.casar(texto_limpo)})
        adaptados.append(
            {
                "chunk_id": chunk_id,
                "source_id": f"{chunk['source_id']}_{chunk.get('instituicao', 'SUS')}",
                "document_title": str(secao["title"]),
                "section": str(secao["section_heading"]),
                # Fontes web/portarias HTML sem paginação física: None evita citação falsa (p. 0).
                "page_number": None,
                "text": texto_limpo,
                "dcb_mentions": dcb_mentions,
                "route_category": rota,
                "sha256": hashlib.sha256(texto_limpo.encode("utf-8")).hexdigest(),
            }
        )
    return adaptados


def aplicar_portacao_complementares(raiz: Path = RAIZ_REPO) -> dict[str, Any]:
    """Atualiza `data/processed/normative_chunks.json` e `data/manifests/manifest.json`."""
    from app.ingestion.consolidate_curated_corpus import (
        atualizar_manifesto,
        consolidar_normative_chunks,
    )

    caminho_norm = raiz / "data" / "processed" / "normative_chunks.json"
    caminho_meds = raiz / "data" / "processed" / "medicamentos_sus_canonical.json"
    caminho_ev_chunks = raiz / "data" / "processed" / "evidence_chunks_v3.json"
    caminho_occ = raiz / "data" / "staging" / "curated_occurrences_v10.jsonl"
    caminho_ev = raiz / "data" / "staging" / "curated_evidencias_v10.jsonl"
    caminho_origem = raiz / "data" / "manifests" / "corpus_v10_source.json"
    caminho_manifest = raiz / "data" / "manifests" / "manifest.json"

    origem = json.loads(caminho_origem.read_text(encoding="utf-8"))
    meds_total = len(json.loads(caminho_meds.read_text(encoding="utf-8")))
    ev_chunks_total = len(json.loads(caminho_ev_chunks.read_text(encoding="utf-8")))
    occ_total = sum(1 for linha in ler_bytes_lf(caminho_occ).splitlines() if linha.strip())

    base = consolidar_normative_chunks(caminho_norm)
    complementares = carregar_complementares_v1(raiz)
    combinados = [*base, *complementares]
    caminho_norm.write_text(
        json.dumps(combinados, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return atualizar_manifesto(
        caminho_manifesto=caminho_manifest,
        caminho_meds=caminho_meds,
        caminho_norm_chunks=caminho_norm,
        caminho_evidence_chunks=caminho_ev_chunks,
        caminho_staging_occ=caminho_occ,
        caminho_staging_ev=caminho_ev,
        total_meds=meds_total,
        total_norm_chunks=len(combinados),
        total_evidence_chunks=ev_chunks_total,
        total_occurrences=occ_total,
        origem=origem,
    )


if __name__ == "__main__":
    resultado = aplicar_portacao_complementares()
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
