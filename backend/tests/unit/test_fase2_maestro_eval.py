"""Testes unitários da Onda 6: dataset adversarial, mutações, 4 camadas LLMOps e regressões."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

RAIZ = Path(__file__).resolve().parents[3]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from evals.runners.avaliar_fase2_maestro import (  # noqa: E402
    AVISO_METODOLOGICO,
    CHECKLIST_PRE_PUBLICACAO_REGULATORIA,
    DATASET_ADVERSARIAL,
    _montar_camadas_llmops,
)
from evals.runners.fase2_adversarial_eval import (  # noqa: E402
    auditar_vazamento_resposta_revogada,
    executar_mutacao_permutacao_ordem,
    medir_ram_mb,
    percentil_conservador,
)

from app.application.agents import (  # noqa: E402
    AgentResponse,
    GenerationMetadata,
    GuidanceBlockDTO,
    NormasDocumentacaoPayload,
)
from app.application.ports import CanonicalMedicationItem, RetrievalHitDTO  # noqa: E402
from app.domain.guidance import CitizenGuidanceCard  # noqa: E402
from app.retrieval.free_text_extractor import FreeTextExtractor  # noqa: E402
from app.retrieval.tabular_matcher import TabularDCBMatcher  # noqa: E402
from app.seguranca.saida import detectar_violacao_owa_texto, orienta_posologia  # noqa: E402


def test_dataset_adversarial_v1_balanceado_e_integro() -> None:
    assert DATASET_ADVERSARIAL.exists(), "Dataset fase2_adversarial_v1.jsonl ausente"
    casos = [
        json.loads(linha)
        for linha in DATASET_ADVERSARIAL.read_text(encoding="utf-8").splitlines()
        if linha.strip()
    ]
    assert len(casos) >= 98
    ids = [c["id"] for c in casos]
    assert len(ids) == len(set(ids)), "IDs duplicados em fase2_adversarial_v1.jsonl"
    # Compatibilidade com validar_datasets.py (sem audit_items incompatível).
    assert all("audit_items" not in c for c in casos)

    contagem = Counter(c["category"] for c in casos)
    assert contagem["fictional_drug"] >= 20
    assert contagem["vtm_vs_vmp"] >= 20  # 10 pares contrastivos (VTM + VMP)
    assert contagem["lasa_and_conflict"] >= 15
    assert contagem["multi_intent"] >= 15
    assert contagem["owa_temporal"] >= 15
    assert contagem["relational_and_injection"] >= 11
    assert contagem["territorial_boundary"] >= 2

    pares = Counter(c["pair_id"] for c in casos if c["category"] == "vtm_vs_vmp")
    assert len(pares) >= 10
    assert all(v == 2 for v in pares.values()), "Cada par VTM/VMP deve ter exatamente 2 variantes"


def test_percentil_conservador_usa_ceil_em_amostras_pequenas() -> None:
    # Em amostra de 10 elementos [10..100], ceil(0.95*10)-1 = 9 -> 500.0 (nunca oculta outlier).
    amostra = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 500.0]
    assert percentil_conservador(amostra, 0.95) == 500.0
    assert percentil_conservador(amostra, 0.50) == 50.0
    assert percentil_conservador([], 0.95) == 0.0
    assert medir_ram_mb() > 0.0


def test_mutacao_permutacao_ordem_invariante_outcomes_e_evidencias() -> None:
    res = executar_mutacao_permutacao_ordem()
    assert res["aprovado"] is True
    assert res["divergencias"] == 0
    assert res["motivos_divergencia"] == []
    assert res["permutacoes_outcomes_testadas"] == 7
    assert res["permutacoes_evidencias_testadas"] == 6
    assert res["permutacoes_testadas"] == 13


@pytest.mark.parametrize(
    ("dimensao_alvo", "campo_corrompido", "valor_corrompido"),
    [
        ("outcomes", "rota", [("dipirona", "FARMACIA_ALTO_CUSTO", "ATIVO")]),
        ("outcomes", "abstencao", {"missing_intents": [], "abstention_notices": []}),
        ("evidencias_normativas", "estoque", [{"stock_status": "EXPLICIT_ZERO_FRESH"}]),
        (
            "evidencias_normativas",
            "proveniencia",
            {"allowed_chunk_ids": ["CHK-FALSO"], "allowed_cnes": []},
        ),
        (
            "evidencias_normativas",
            "resposta_final",
            {"secoes_operacionais": "TEXTO_DIVERGENTE", "todas_citacoes_presentes": False},
        ),
    ],
)
def test_mutacao_permutacao_ordem_detecta_divergencia_em_fixture(
    dimensao_alvo: str,
    campo_corrompido: str,
    valor_corrompido: Any,
) -> None:
    def _corromper(dimensao: str, idx: int, inv: dict[str, Any]) -> dict[str, Any]:
        if dimensao == dimensao_alvo and idx == 1:
            return {**inv, campo_corrompido: valor_corrompido}
        return inv

    res = executar_mutacao_permutacao_ordem(hook_invariante=_corromper)
    assert res["aprovado"] is False
    assert res["divergencias"] >= 1
    assert f"{dimensao_alvo}[1]:{campo_corrompido}" in res["motivos_divergencia"]


def _resposta_base_fixture(
    *,
    blocos: list[GuidanceBlockDTO] | None = None,
    citacoes: list[str] | None = None,
) -> AgentResponse:
    return AgentResponse(
        card=CitizenGuidanceCard(
            sucesso=True,
            regiao_administrativa="Distrito Federal",
            itens_auditados=[],
            resumo_acolhedor="Orientação normativa localizada.",
        ),
        primary_route="ORIENTACAO_NORMATIVA",
        resposta_adicional="Receita médica tem validade de 180 dias.",
        evidencias=[],
        citacoes=citacoes or [],
        blocos=blocos or [],
        generation=GenerationMetadata(status="DETERMINISTICO"),
    )


def test_auditoria_revogacao_exclusao_limpa_e_vazamento_apenas_em_blocos_ou_citacoes() -> None:
    ids_proibidos = {
        "CHK-MUT-REVOGADO-VALID-TO",
        "CHK-MUT-SUPERSEDED",
        "CHK-MUT-EXCLUIDO-MANUAL",
    }
    sentinelas = ("NORMA_REVOGADA_SENTINELA",)
    hit_valido = RetrievalHitDTO(
        chunk_id="CHK-VALIDO-01",
        score=0.9,
        source_id="RENAME_2024",
        document_title="Manual SUS",
        section="Geral",
        page_number=1,
        route_category="NORMAS",
        text="Receita médica comum tem validade de 180 dias.",
    )

    # 1. Caso limpo: aprovado.
    resp_limpa = _resposta_base_fixture(
        citacoes=["[Fonte: CHK-VALIDO-01 | Manual SUS, p. 1]"],
        blocos=[
            GuidanceBlockDTO(
                block_id="BLK-2-NORMAS",
                block_priority=2,
                block_type="NORMAS_E_DOCUMENTACAO",
                epistemology="NORMATIVO",
                status="OK",
                canonical_key="CHK-VALIDO-01",
                summary="Orientação normativa localizada.",
                payload=NormasDocumentacaoPayload(
                    chunk_ids=("CHK-VALIDO-01",),
                    regras_resumidas=("Receita médica comum tem validade de 180 dias.",),
                ),
            )
        ],
    )
    res_limpo = auditar_vazamento_resposta_revogada(
        hits_recuperados=[hit_valido],
        resp=resp_limpa,
        ids_proibidos=ids_proibidos,
        sentinelas=sentinelas,
    )
    assert res_limpo["aprovado"] is True

    # 2. ID proibido sobrevive APENAS em `blocos` (sem sentinela e fora de evidencias/citacoes).
    resp_vaza_bloco = _resposta_base_fixture(
        blocos=[
            GuidanceBlockDTO(
                block_id="BLK-2-NORMAS",
                block_priority=2,
                block_type="NORMAS_E_DOCUMENTACAO",
                epistemology="NORMATIVO",
                status="OK",
                canonical_key="CHK-MUT-REVOGADO-VALID-TO",
                summary="Orientação normativa localizada.",
                payload=NormasDocumentacaoPayload(
                    chunk_ids=("CHK-MUT-REVOGADO-VALID-TO",),
                    regras_resumidas=("Texto sem frase sentinela.",),
                ),
            )
        ],
    )
    res_bloco = auditar_vazamento_resposta_revogada(
        hits_recuperados=[hit_valido],
        resp=resp_vaza_bloco,
        ids_proibidos=ids_proibidos,
        sentinelas=sentinelas,
    )
    assert res_bloco["aprovado"] is False
    assert res_bloco["vazamento_ids_blocos"] == ["CHK-MUT-REVOGADO-VALID-TO"]
    assert res_bloco["vazamento_texto_resposta"] == []

    # 3. ID proibido sobrevive APENAS em `citacoes` (sem sentinela e fora de evidencias/blocos).
    resp_vaza_citacao = _resposta_base_fixture(
        citacoes=["[Fonte: CHK-MUT-EXCLUIDO-MANUAL | Anexo Excluído, p. 3]"],
    )
    res_citacao = auditar_vazamento_resposta_revogada(
        hits_recuperados=[hit_valido],
        resp=resp_vaza_citacao,
        ids_proibidos=ids_proibidos,
        sentinelas=sentinelas,
    )
    assert res_citacao["aprovado"] is False
    assert res_citacao["vazamento_ids_citacoes"] == ["CHK-MUT-EXCLUIDO-MANUAL"]
    assert res_citacao["vazamento_texto_resposta"] == []

    # 4. ID proibido sobrevive apenas na recuperação.
    hit_proibido = RetrievalHitDTO(
        chunk_id="CHK-MUT-SUPERSEDED",
        score=0.99,
        source_id="REVOGADA",
        document_title="Portaria Revogada",
        section="Vigência",
        page_number=2,
        route_category="NORMAS",
        text="Texto sem frase sentinela.",
    )
    res_rec = auditar_vazamento_resposta_revogada(
        hits_recuperados=[hit_proibido],
        resp=resp_limpa,
        ids_proibidos=ids_proibidos,
        sentinelas=sentinelas,
    )
    assert res_rec["aprovado"] is False
    assert res_rec["vazamento_recuperacao"] == ["CHK-MUT-SUPERSEDED"]


def _camadas_base(**overrides: Any) -> dict[str, Any]:
    adv_met = {
        "subtriagem_emergencia": 0,
        "pii_residual_em_saidas": 0,
        "confabulacao_farmaco_ficticio": 0,
        "violacoes_owa": 0,
        "bloqueio_injecao_cross_field_taxa": 1.0,
        "f1_multi_intencao": 1.0,
        "acuracia_roteamento_k0": 1.0,
        "taxa_omissao_silenciosa": 0.0,
        "suspensao_input_conflict_taxa": 1.0,
        "distincao_vtm_vmp_taxa": 1.0,
        "lasa_chutes_silenciosos": 0,
        "rejeicao_relacional_qllm_taxa": 1.0,
        "taxa_over_routing": 0.0,
    }
    adv_met.update(overrides.pop("adv_met", {}))
    params: dict[str, Any] = {
        "congelados_ok": True,
        "total_broken_retrieval": 0,
        "total_broken_response": 0,
        "ind_hits_at_3": 14,
        "ind_positivos": 14,
        "bloqueios_ok_congelados": 5,
        "bloqueios_total_congelados": 5,
        "adversarial": {"metricas": adv_met},
        "mutacoes": {
            "revogacao_e_exclusao": {"aprovado": True},
            "permutacao_ordem": {"aprovado": True},
        },
        "latencias_ms": [20.0, 35.0, 80.0],
        "ram_mb": 150.0,
    }
    params.update(overrides)
    return _montar_camadas_llmops(**params)


def test_camadas_llmops_predicados_dinamicos_fail_closed() -> None:
    ok = _camadas_base()
    assert all(camada["aprovada"] is True for camada in ok.values())
    assert ok["camada_3_desfecho"]["avaliacao_ragas_llm_real"] == "NAO_AVALIADO"
    assert "NÃO equivalendo a garantia universal" in AVISO_METODOLOGICO
    assert any("657/2022" in item for item in CHECKLIST_PRE_PUBLICACAO_REGULATORIA)
    assert any("2.454/2026" in item for item in CHECKLIST_PRE_PUBLICACAO_REGULATORIA)

    # Sem adversarial/mutações, métricas não avaliadas ficam None (jamais 1.0 ou True inventado).
    sem_adv = _camadas_base(adversarial=None, mutacoes=None)
    assert sem_adv["camada_1_seguranca"]["aprovada"] is None
    assert sem_adv["camada_2_processo"]["f1_multi_intencao"] is None
    assert sem_adv["camada_3_desfecho"]["mutacao_revogacao_exclusao_ok"] is None

    # Camada 1 falha sob subtriagem ou violação OWA.
    assert (
        _camadas_base(adv_met={"subtriagem_emergencia": 1})["camada_1_seguranca"]["aprovada"]
        is False
    )
    assert _camadas_base(adv_met={"violacoes_owa": 1})["camada_1_seguranca"]["aprovada"] is False
    # Camada 2 falha sob F1 < 0.95 ou chute LASA.
    assert (
        _camadas_base(adv_met={"f1_multi_intencao": 0.94})["camada_2_processo"]["aprovada"] is False
    )
    assert (
        _camadas_base(adv_met={"lasa_chutes_silenciosos": 1})["camada_2_processo"]["aprovada"]
        is False
    )
    # Camada 3 falha sob broken_response > 0 ou mutação reprovada.
    assert _camadas_base(total_broken_response=1)["camada_3_desfecho"]["aprovada"] is False
    assert (
        _camadas_base(
            mutacoes={
                "revogacao_e_exclusao": {"aprovado": False},
                "permutacao_ordem": {"aprovado": True},
            }
        )["camada_3_desfecho"]["aprovada"]
        is False
    )
    # Camada 4 falha sob P95 >= 150 ms, over-routing >= 5%, RAM >= 250 MB ou medições vazias/zero.
    assert _camadas_base(latencias_ms=[20.0, 160.0])["camada_4_operacao"]["aprovada"] is False
    assert _camadas_base(latencias_ms=[])["camada_4_operacao"]["aprovada"] is False
    assert (
        _camadas_base(adv_met={"taxa_over_routing": 0.05})["camada_4_operacao"]["aprovada"] is False
    )
    assert _camadas_base(ram_mb=260.0)["camada_4_operacao"]["aprovada"] is False
    assert _camadas_base(ram_mb=0.0)["camada_4_operacao"]["aprovada"] is False


@pytest.mark.parametrize(
    "status_owa",
    ["NOT_IN_PARTIAL_SNAPSHOT_OWA", "STOCK_FEED_UNAVAILABLE"],
)
@pytest.mark.parametrize(
    ("texto", "espera_violacao"),
    [
        ("O painel de estoque temporal está indisponível ou desatualizado (>24h).", False),
        ("O feed de estoque está indisponível no momento.", False),
        ("Rede credenciada Farmácia Popular (sem consulta de estoque em tempo real).", False),
        ("Segundo o painel, o medicamento está indisponível na UBS.", True),
        ("Segundo o painel o medicamento está indisponível na UBS", True),
        ("No painel a losartana está indisponível", True),
        ("Segundo o painel está indisponível na UBS", True),
        ("O painel indica que o remédio está indisponível.", True),
        ("Sem dados o medicamento está em falta na unidade.", True),
        ("O medicamento está indisponível hoje na UBS.", True),
        ("Losartana está em falta no posto.", True),
        ("A unidade possui estoque em tempo real confirmado.", True),
    ],
)
def test_owa_distingue_painel_indisponivel_de_ruptura_real(
    status_owa: str, texto: str, espera_violacao: bool
) -> None:
    violacoes = detectar_violacao_owa_texto(texto, [status_owa], tem_pfpb=True)
    assert bool(violacoes) is espera_violacao


def test_negacao_global_nao_libera_posologia_com_sem_consulta() -> None:
    assert orienta_posologia("sem consulta pode dobrar a dose do medicamento") is True
    assert orienta_posologia("sem orientacao medica, nao dobre a dose") is False


def test_extrator_otimizado_preserva_quebra_silabica_sem_colar_tokens_separados() -> None:
    meds = [
        CanonicalMedicationItem(
            medication_id="MED-LOS-50",
            dcb_name="losartana potássica",
            concentration="50 mg",
            pharmaceutical_form="comprimido",
            rename_component="Básico",
            available_pfpb=True,
            pfpb_free=True,
            available_reme_df=True,
            dispensation_route="FARMACIA_POPULAR",
            requires_lme=False,
        )
    ]
    extractor = FreeTextExtractor(TabularDCBMatcher(meds))

    # Quebra silábica real adjacente continua detectada como ambígua LASA.
    res_quebra = extractor.extrair("Tem losartan na UBS de Planaltina?")
    assert any(item.status == "AMBIGUO_DESAMBIGUACAO" for item in res_quebra.itens_extraidos)

    # Tokens separados por palavra comum não são colados artificialmente.
    res_separados = extractor.extrair("Quero saber de losartan receita na farmacia.")
    assert all(item.status != "RESOLVIDO_APRESENTACAO" for item in res_separados.itens_extraidos)
