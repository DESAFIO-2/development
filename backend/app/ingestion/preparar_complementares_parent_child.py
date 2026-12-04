"""Materializa o derivado do recuperador sem alterar o staging ou corpus legado."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.ingestion.portar_complementares import carregar_complementares_v1, ler_bytes_lf
from app.retrieval.complementary_retriever import (
    MANIFESTO_CONSUMO,
    MANIFESTO_SANITIZACAO,
    PASTA_DERIVADO,
    PREFIXO_FILHO,
    SANITIZAVEIS,
    sha256,
    texto_aprovado,
)
from app.retrieval.tabular_matcher import TabularDCBMatcher

_REGRAS = {
    "C04-S03-C03": (
        "ee0ec87455fe54f8d0aad86eb6679e45d59bdfe120ae18d86798e3a3f9aaffe9",
        "Entre em contato pelo telefone (61) 3029-8080 ou busque informações direto com a "
        "Farmácia do Componente Especializado a qual foi cadastrado o paciente para poder "
        "receber seu medicamento em casa.",
        "Para saber como receber seu medicamento em casa, busque informações diretamente "
        "com a Farmácia do Componente Especializado onde o paciente está cadastrado.",
    ),
    "C07-S04-C01": (
        "bbd7c17c457a746120de65ea719795367b18d9fd2fcba54a9b1dc271a8293f2d",
        "Para o recebimento do medicamento das farmácias de alto custo em casa, o paciente "
        "deve ligar todo mês no telefone (61) 3029-8080 ou aguardar que a empresa entre em "
        "contato para agendar o dia e hora para receber o medicamento.",
        "Para receber em casa o medicamento das farmácias de alto custo, o paciente deve "
        "entrar em contato mensalmente com a Farmácia do Componente Especializado onde está "
        "cadastrado ou aguardar que a empresa entre em contato para agendar a entrega.",
    ),
}


def _linhas(path: Path) -> list[dict[str, Any]]:
    return [json.loads(linha) for linha in ler_bytes_lf(path).splitlines() if linha.strip()]


def _json(dados: Any) -> bytes:
    return (json.dumps(dados, ensure_ascii=False, sort_keys=True) + "\n").encode()


def arquivos_derivados(raiz: Path) -> dict[Path, bytes]:
    data = raiz / "data"
    staging = data / "staging/complementares_v1"
    manifests = data / "manifests"
    matcher = TabularDCBMatcher(
        LocalCanonicalMedicationRepository(
            data / "processed/medicamentos_sus_canonical.json"
        ).listar_todos()
    )
    # O importador vigente valida os três hashes de staging e as exclusões antes de converter.
    legado = carregar_complementares_v1(raiz, matcher=matcher)
    aprovados = {c["chunk_id"]: c for c in legado}
    pais = {p["section_id"]: p for p in _linhas(staging / "parent_sections.jsonl")}
    origem = json.loads((manifests / "complementares_source.json").read_bytes())
    filhos = []
    auditoria = []
    for raw in _linhas(staging / "chunks.jsonl"):
        raw_id = raw["chunk_id"]
        pai_id = raw["parent_section_id"]
        chunk_id = f"{PREFIXO_FILHO}{raw_id}"
        if raw_id in _REGRAS:
            digest, antes, depois = _REGRAS[raw_id]
            texto = " ".join(raw["clean_body"].split())
            if sha256(texto.encode()) != digest or texto.count(antes) != 1:
                raise ValueError(f"Fonte da sanitização divergente: {raw_id}")
            limpo = texto.replace(antes, depois)
            if not texto_aprovado(limpo):
                raise ValueError(f"Sanitização reprovada: {raw_id}")
            pai = pais[pai_id]
            filho = {
                "chunk_id": chunk_id,
                "source_id": f"{raw['source_id']}_{raw.get('instituicao', 'SUS')}",
                "document_title": pai["title"],
                "section": f"{pai['section_heading']} (adaptação sanitizada)",
                "page_number": None,
                "text": limpo,
                "dcb_mentions": sorted({med.dcb_name.lower() for _, med in matcher.casar(limpo)}),
                "route_category": "ALTO_CUSTO_CEAF",
                "sha256": sha256(limpo.encode()),
            }
            auditoria.append(
                {
                    "chunk_id": raw_id,
                    "rule": "Reescrever a frase de contato e omitir o telefone institucional.",
                    "before_sha256": digest,
                    "after_sha256": filho["sha256"],
                }
            )
        elif chunk_id in aprovados:
            filho = aprovados[chunk_id]
        else:
            continue
        if not all(texto_aprovado(filho[k]) for k in ("text", "document_title", "section")):
            raise ValueError(f"Filho reprovado para promoção: {raw_id}")
        filhos.append({**filho, "parent_section_id": pai_id, "sanitized": raw_id in _REGRAS})

    if {r["chunk_id"] for r in auditoria} != SANITIZAVEIS:
        raise ValueError("Sanitização incompleta")
    dados = b"".join(_json(f) for f in filhos)
    sanitizacao = _json({"schema_version": 1, "rules": auditoria})
    consumo = _json(
        {
            "origin_main_commit": origem["origin_main_commit"],
            "release_id": origem["release_id"],
            "children_sha256": sha256(dados),
            "children_count": len(filhos),
            "sanitization_sha256": sha256(sanitizacao),
        }
    )
    return {
        data / "processed" / PASTA_DERIVADO / "children.jsonl": dados,
        manifests / MANIFESTO_SANITIZACAO: sanitizacao,
        manifests / MANIFESTO_CONSUMO: consumo,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, conteudo in arquivos_derivados(args.root).items():
        if args.check:
            if ler_bytes_lf(path) != conteudo:
                raise ValueError(f"Derivado fora de sincronia: {path.name}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(conteudo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
