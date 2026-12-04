"""BM25 sobre filhos elegíveis, com promoção de seções montadas no consumidor."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from app.application.ports import RetrievalHitDTO
from app.guardrails.adapter import LocalGuardrailAdapter
from app.retrieval.lexical_retrievers import BM25Retriever
from app.retrieval.schemas import NormativeChunkDTO
from app.retrieval.text_normalizer import tokenizar_com_ngrams
from app.seguranca.esteira import Canal, inspecionar_entrada
from app.seguranca.saida import validar_saida

PASTA_DERIVADO = "complementares_parent_child"
MANIFESTO_CONSUMO = "complementares_parent_child_source.json"
MANIFESTO_SANITIZACAO = "complementares_sanitizacao_v1.json"
PREFIXO_FILHO = "CHK-COMP-"
PREFIXO_PAI = "CHK-COMP-PARENT-"
SECOES_BLOQUEADAS = frozenset({"C10-S01"})
MIN_SCORE = 0.15
SANITIZAVEIS = frozenset({"C04-S03-C03", "C07-S04-C01"})


def texto_aprovado(texto: str) -> bool:
    return bool(texto.strip()) and (
        not inspecionar_entrada(texto, Canal.PDF).bloqueado and validar_saida(texto).aprovada
    )


def sha256(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


@dataclass(frozen=True)
class SecaoRecuperada:
    evidencia: RetrievalHitDTO
    child_ids: tuple[str, ...]
    filhos_sanitizados: tuple[str, ...]


@dataclass(frozen=True)
class _Filho:
    pai_id: str
    dto: NormativeChunkDTO
    sanitizado: bool


class ComplementaryLexicalRetriever:
    def __init__(self, filhos: list[_Filho]) -> None:
        self._filhos = {f.dto.chunk_id: f for f in filhos}
        self._guardrail = LocalGuardrailAdapter()
        self._bm25 = BM25Retriever([f.dto for f in filhos])
        por_pai: dict[str, list[_Filho]] = {}
        for filho in filhos:
            por_pai.setdefault(filho.pai_id, []).append(filho)
        self._pais: dict[str, SecaoRecuperada] = {}
        for pai_id, grupo in por_pai.items():
            primeiro = grupo[0].dto
            texto = " ".join(f.dto.text for f in grupo)
            if not texto_aprovado(texto):
                # A junção pode introduzir um padrão que não existia nos filhos isolados.
                continue
            sanitizados = tuple(f.dto.chunk_id for f in grupo if f.sanitizado)
            secao = primeiro.section.removesuffix(" (adaptação sanitizada)")
            if sanitizados:
                secao += " (inclui adaptação sanitizada)"
            evidencia = RetrievalHitDTO(
                chunk_id=f"{PREFIXO_PAI}{pai_id}",
                score=0.0,
                source_id=primeiro.source_id,
                document_title=primeiro.document_title,
                section=secao,
                page_number=None,
                route_category=primeiro.route_category,
                text=texto,
                retriever_name="complementary_parent_child",
            )
            self._pais[pai_id] = SecaoRecuperada(
                evidencia, tuple(f.dto.chunk_id for f in grupo), sanitizados
            )

    @classmethod
    def carregar(cls, data_dir: Path) -> ComplementaryLexicalRetriever:
        manifests = data_dir.parent / "manifests"
        origem = json.loads((manifests / "complementares_source.json").read_bytes())
        consumo = json.loads((manifests / MANIFESTO_CONSUMO).read_bytes())
        if (
            consumo["release_id"] != origem["release_id"]
            or consumo["origin_main_commit"] != origem["origin_main_commit"]
        ):
            raise ValueError("Origem do pacote Complementares divergente")
        sanit = _ler_validado(manifests / MANIFESTO_SANITIZACAO, consumo["sanitization_sha256"])
        dados = _ler_validado(
            data_dir / PASTA_DERIVADO / "children.jsonl", consumo["children_sha256"]
        )
        regras = {r["chunk_id"]: r for r in json.loads(sanit)["rules"]}
        if set(regras) != SANITIZAVEIS:
            raise ValueError("Manifesto de sanitização Complementares divergente")
        bloqueados = set(origem["excluded_chunks_llm02_contact_directory"]) | set(
            origem["excluded_chunks_strict_pii_guardrail"]
        )
        filhos = []
        vistos = set()
        for linha in dados.splitlines():
            item = json.loads(linha)
            filho = _validar_filho(item, bloqueados, regras)
            if filho.dto.chunk_id in vistos:
                raise ValueError("ID duplicado no pacote Complementares")
            vistos.add(filho.dto.chunk_id)
            filhos.append(filho)
        if len(filhos) != consumo["children_count"] or not filhos:
            raise ValueError("Cardinalidade do pacote Complementares divergente")
        return cls(filhos)

    def filhos(self, query: str, top_k: int = 3) -> list[RetrievalHitDTO]:
        if (
            top_k <= 0
            or not texto_aprovado(query)
            or self._guardrail.verificar_ato_medico(query).bloqueado
        ):
            return []
        return self._bm25.search(query, top_k=top_k, min_score=MIN_SCORE)

    def search(self, query: str, top_k: int = 3) -> list[SecaoRecuperada]:
        """Abstém quando nenhum filho seguro supera o limiar lexical."""
        if top_k <= 0:
            return []
        termos = set(tokenizar_com_ngrams(query, max_ngram=1))
        minimo = min(2, len(termos))
        vistos: set[str] = set()
        promovidos: list[SecaoRecuperada] = []
        for filho in self.filhos(query, top_k=len(self._filhos)):
            suporte = set(
                tokenizar_com_ngrams(
                    f"{filho.document_title} {filho.section} {filho.text}", max_ngram=1
                )
            )
            if len(termos & suporte) < minimo:
                continue
            pai_id = self._filhos[filho.chunk_id].pai_id
            secao = self._pais.get(pai_id)
            if secao is None or pai_id in vistos:
                continue
            vistos.add(pai_id)
            promovidos.append(replace(secao, evidencia=replace(secao.evidencia, score=filho.score)))
            if len(promovidos) == top_k:
                break
        return promovidos

    def evidencias_publicas(self) -> list[RetrievalHitDTO]:
        return [secao.evidencia for secao in self._pais.values()]


def _ler_validado(path: Path, esperado: str) -> bytes:
    dados = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(dados) != esperado:
        raise ValueError(f"Hash inválido de {path.name}")
    return dados


def _validar_filho(item: dict[str, Any], bloqueados: set[str], regras: dict[str, Any]) -> _Filho:
    dto = NormativeChunkDTO.from_dict(item)
    pai = item["parent_section_id"]
    raw_id = dto.chunk_id.removeprefix(PREFIXO_FILHO)
    regra = regras.get(raw_id)
    sanitizado = item["sanitized"]
    digest = sha256(dto.text.encode())
    if (
        not re.fullmatch(r"C[0-9]{2}-(?:S|Q)[0-9]{2}", pai)
        or pai in SECOES_BLOQUEADAS
        or not re.fullmatch(rf"{pai}-C[0-9]{{2}}", raw_id)
        or dto.chunk_id != f"{PREFIXO_FILHO}{raw_id}"
        or dto.page_number is not None
        or digest != dto.sha256
        or type(sanitizado) is not bool
        or (not sanitizado and raw_id in bloqueados)
        or (sanitizado is True and (regra is None or digest != regra["after_sha256"]))
        or not all(texto_aprovado(t) for t in (dto.text, dto.document_title, dto.section))
    ):
        raise ValueError("Filho inelegível no pacote Complementares")
    return _Filho(pai, dto, sanitizado is True)
