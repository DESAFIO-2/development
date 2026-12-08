"""Testes unitários da Onda 3 (SPEC-17 Seção 3): slots protegidos, pós-expansão e k=0."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.agents import AgentRequest
from app.application.ports import RetrievalHitDTO, RetrieverPort
from app.application.use_cases.consult_norms import consult_norms
from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.infrastructure.persistence.repositories.normative_chunk_repository import (
    LocalNormativeChunkRepository,
)
from app.retrieval.complementary_retriever import ComplementaryLexicalRetriever
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.normative_union_retriever import NormativeUnionRetriever

RAIZ = Path(__file__).resolve().parents[3]
DATA_DIR = RAIZ / "data" / "processed"


@pytest.fixture(scope="module")
def hybrid_retriever() -> HybridRetriever:
    meds = LocalCanonicalMedicationRepository(
        DATA_DIR / "medicamentos_sus_canonical.json"
    ).listar_todos()
    chunks = LocalNormativeChunkRepository(DATA_DIR / "normative_chunks.json").listar_todos()
    return HybridRetriever(meds, chunks)


@pytest.fixture(scope="module")
def complementary_retriever() -> ComplementaryLexicalRetriever:
    return ComplementaryLexicalRetriever.carregar(DATA_DIR)


@pytest.fixture(scope="module")
def union_retriever(
    hybrid_retriever: HybridRetriever,
    complementary_retriever: ComplementaryLexicalRetriever,
) -> NormativeUnionRetriever:
    return NormativeUnionRetriever(
        hybrid_retriever,
        complementary_retriever,
        k_base=3,
        k_pc=2,
    )


def test_slots_protegidos_preservam_ordem_legada_e_consolidam_pai_filho(
    hybrid_retriever: HybridRetriever,
    complementary_retriever: ComplementaryLexicalRetriever,
    union_retriever: NormativeUnionRetriever,
) -> None:
    mapa_pais = {
        secao.evidencia.chunk_id: set(secao.child_ids)
        for secao in complementary_retriever._pais.values()
    }
    # GOLD-001: slots base preservados integralmente na posição original.
    q_gold1 = "losartana potássica 50 mg comprimido para pressão alta onde pegar de graça"
    base_hits = hybrid_retriever.search(q_gold1, top_k=3)
    union_hits = union_retriever.search(q_gold1, top_k=5)
    assert [h.chunk_id for h in union_hits[: len(base_hits)]] == [h.chunk_id for h in base_hits]

    # GOLD-017: CHK-COMP-PFPB-003 permanece no rank 1 e o filho CHK-COMP-C01-S02-C02 no rank 2
    # é consolidado in-place pelo pai CHK-COMP-PARENT-C01-S02 sem duplicação.
    q_gold17 = (
        "fralda geriátrica para idoso acamado com procuração e assinatura eletrônica "
        "no Farmácia Popular"
    )
    hits_17 = union_retriever.search(q_gold17, top_k=5)
    ids_17 = [h.chunk_id for h in hits_17]
    assert ids_17[0] == "CHK-COMP-PFPB-003"
    assert ids_17[1] == "CHK-COMP-PARENT-C01-S02"
    assert "CHK-COMP-C01-S02-C02" in mapa_pais["CHK-COMP-PARENT-C01-S02"]
    assert "CHK-COMP-C01-S02-C02" not in ids_17
    assert len(set(ids_17)) == len(ids_17)

    # GOLD-008: chunk oficial legado CHK-RENAME-002 (com endereço institucional CEAF) não pode
    # ser descartado dos slots base protegidos.
    q_gold8 = (
        "adalimumabe 40 mg injetável para artrite reumatoide da minha mãe "
        "na Farmácia de Alto Custo DF"
    )
    base_8 = [h.chunk_id for h in hybrid_retriever.search(q_gold8, top_k=3)]
    union_8 = [h.chunk_id for h in union_retriever.search(q_gold8, top_k=5)]
    assert "CHK-RENAME-002" in base_8
    assert union_8[: len(base_8)] == base_8


def test_uniao_protegida_recupera_14_de_14_no_conjunto_independente_e_abstem_fora_elenco(
    complementary_retriever: ComplementaryLexicalRetriever,
    union_retriever: NormativeUnionRetriever,
) -> None:
    mapa_pais = {
        secao.evidencia.chunk_id: set(secao.child_ids)
        for secao in complementary_retriever._pais.values()
    }
    casos = [
        json.loads(line)
        for line in (RAIZ / "evals/datasets/complementares_independente_v1.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    positivos = [c for c in casos if not c.get("should_abstain") and not c.get("is_clinical_block")]
    assert len(positivos) == 14

    acertos = 0
    for caso in positivos:
        hits = union_retriever.search(caso["query"], top_k=3)
        cobertos: set[str] = set()
        for h in hits:
            cobertos.add(h.chunk_id)
            cobertos.update(mapa_pais.get(h.chunk_id, set()))
        if cobertos & set(caso["relevant_chunk_ids"]):
            acertos += 1
    assert acertos == 14

    # Abstenções fora de elenco (GOLD-013, GOLD-014, COMP-IND-015) preservadas intactas.
    assert (
        union_retriever.search(
            "tirzepatida 5 mg solução injetável caneta para emagrecimento estético "
            "com receita médica na farmácia",
            top_k=5,
        )
        == []
    )
    assert (
        union_retriever.search(
            "minoxidil 5% comprimido cápsula tratamento capilar estético retirar com CPF "
            "e receita na UBS do DF",
            top_k=5,
        )
        == []
    )
    assert (
        union_retriever.search(
            "suplemento whey protein e harmonização facial estética gratuita na rede pública",
            top_k=5,
        )
        == []
    )


class _FakeBaseRetriever(RetrieverPort):
    def __init__(self, hits: list[RetrievalHitDTO]) -> None:
        self._hits = hits
        self.calls = 0

    def search(self, query: str, top_k: int = 5, min_score: float = 0.18) -> list[RetrievalHitDTO]:
        self.calls += 1
        return self._hits[:top_k]


def test_filtro_pos_expansao_c10_exclusoes_e_revogacao_bitemporal(
    hybrid_retriever: HybridRetriever,
    complementary_retriever: ComplementaryLexicalRetriever,
) -> None:
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    hits_mock = [
        RetrievalHitDTO(
            chunk_id="CHK-COMP-C10-S01-C01",
            score=0.95,
            source_id="C10",
            document_title="Diretório bloqueado",
            section="C10-S01",
            page_number=None,
            route_category="ALTO_CUSTO_CEAF",
            text="Seção bloqueada que não pode vazar.",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-REVOGADA-001",
            score=0.90,
            source_id="PORTARIA_ANTIGA",
            document_title="Portaria Revogada",
            section="Art 1",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Regra revogada por norma posterior.",
            superseded_by="PORTARIA_2026",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-EXPIRADA-002",
            score=0.88,
            source_id="PORTARIA_2024",
            document_title="Portaria Expirada",
            section="Art 2",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Regra com validade encerrada em 2025.",
            valid_from="2024-01-01T00:00:00+00:00",
            valid_to="2025-12-31T23:59:59+00:00",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-VIGENTE-003",
            score=0.85,
            source_id="PORTARIA_2026",
            document_title="Portaria Vigente",
            section="Art 3",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Regra vigente para dispensação no CEAF.",
            valid_from="2026-01-01T00:00:00+00:00",
            valid_to="2027-12-31T23:59:59+00:00",
            recorded_at="2026-01-02T00:00:00+00:00",
        ),
    ]
    retriever_bitemporal = NormativeUnionRetriever(
        _FakeBaseRetriever(hits_mock),
        complementary_retriever=None,
        reference_utc=agora,
    )
    filtrados = retriever_bitemporal.search("regra vigente CEAF", top_k=5)
    assert [h.chunk_id for h in filtrados] == ["CHK-VIGENTE-003"]

    # Mutação de exclusão: excluir um filho de C02-S01 bloqueia a promoção do pai C02-S01.
    retriever_excluido = NormativeUnionRetriever(
        hybrid_retriever,
        complementary_retriever,
        excluded_chunk_ids={"CHK-COMP-C02-S01-C03"},
    )
    hits_mut = retriever_excluido.search(
        "criança menor de 12 anos desacompanhada pode retirar remédio controlado "
        "na farmácia da UBS",
        top_k=5,
    )
    assert "CHK-COMP-PARENT-C02-S01" not in [h.chunk_id for h in hits_mut]


def test_k_zero_adaptativo_evita_recuperacao_em_consult_norms_e_union() -> None:
    fake = _FakeBaseRetriever(
        [
            RetrievalHitDTO(
                chunk_id="CHK-REGRA-UBS-001",
                score=0.9,
                source_id="SESDF",
                document_title="Regra UBS",
                section="Geral",
                page_number=1,
                route_category="UBS_ATENCAO_PRIMARIA",
                text="Retirada na UBS com CPF e CNS.",
            )
        ]
    )
    union = NormativeUnionRetriever(fake, complementary_retriever=None)
    assert union.search("onde fica a UBS 1 de Taguatinga?", top_k=0) == []
    assert fake.calls == 0

    req = AgentRequest(
        regiao_administrativa="Taguatinga",
        itens=[],
        pergunta_adicional="Onde fica a UBS 1 de Taguatinga?",
    )
    assert consult_norms(req, union, skip_retrieval=True) == []
    assert consult_norms(req, union, top_k=0) == []
    assert fake.calls == 0


def test_bitemporal_fail_closed_percentual_normativo_e_exclusao_por_id_curto(
    hybrid_retriever: HybridRetriever,
    complementary_retriever: ComplementaryLexicalRetriever,
    union_retriever: NormativeUnionRetriever,
) -> None:
    agora = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    hits_mock = [
        RetrievalHitDTO(
            chunk_id="CHK-DATA-CORROMPIDA-001",
            score=0.95,
            source_id="PORTARIA_X",
            document_title="Portaria com valid_to inválido",
            section="Art 1",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Texto com data de vigência corrompida.",
            valid_to="data-invalida",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-DATA-HOJE-002",
            score=0.90,
            source_id="PORTARIA_Y",
            document_title="Portaria vigente até hoje",
            section="Art 2",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Norma válida durante todo o último dia de vigência.",
            valid_from="2026-01-01",
            valid_to="2026-12-08",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-EXCLUIDO-003",
            score=0.88,
            source_id="PORTARIA_Z",
            document_title="Norma excluída",
            section="Art 3",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Norma removida por exclusão explícita.",
        ),
        RetrievalHitDTO(
            chunk_id="CHK-REPOSICAO-004",
            score=0.80,
            source_id="PORTARIA_W",
            document_title="Norma de reposição",
            section="Art 4",
            page_number=1,
            route_category="ALTO_CUSTO_CEAF",
            text="Norma válida que repõe slot após exclusão.",
        ),
    ]
    ret = NormativeUnionRetriever(
        _FakeBaseRetriever(hits_mock),
        complementary_retriever=None,
        k_base=2,
        excluded_chunk_ids={"CHK-EXCLUIDO-003"},
        reference_utc=agora,
    )
    filtrados = ret.search("norma CEAF", top_k=2)
    assert [h.chunk_id for h in filtrados] == ["CHK-DATA-HOJE-002", "CHK-REPOSICAO-004"]

    # Consulta normativa legítima contendo "100%" não pode ser tratada como fármaco fora do SUS.
    hits_pct = union_retriever.search(
        "por quantos anos a farmácia do Programa Farmácia Popular 100% gratuito deve guardar "
        "os documentos e registros",
        top_k=5,
    )
    assert any(h.chunk_id == "CHK-COMP-PARENT-C17-S02" for h in hits_pct)

    # Exclusão por ID curto (formato do manifesto complementares_source.json) bloqueia o pai.
    ret_curto = NormativeUnionRetriever(
        hybrid_retriever,
        complementary_retriever,
        excluded_chunk_ids={"C02-S01-C03"},
    )
    hits_curto = ret_curto.search(
        "criança menor de 12 anos desacompanhada pode retirar remédio controlado "
        "na farmácia da UBS",
        top_k=5,
    )
    assert "CHK-COMP-PARENT-C02-S01" not in [h.chunk_id for h in hits_curto]
