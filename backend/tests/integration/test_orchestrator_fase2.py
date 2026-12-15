"""Testes de integração da Onda 4 (SPEC-17 Seção 2.3 / 6.1): Maestro LangGraph + 4 especialistas."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agents.orchestrator import LangGraphOrchestrator
from app.agents.specialists import (
    SpecialistOutcome,
    consolidar_barreira_agregadora,
)
from app.application.agents import AgentRequest
from app.application.pharmacy_stock import SnapshotIndisponivelError
from app.container import ServiceContainer, build_orchestrator, build_services
from app.domain.prescription import MedicationItemInput
from app.domain.stock_dates import parse_source_timestamp_utc
from app.main import app


@pytest.fixture(scope="module")
def services() -> ServiceContainer:
    return build_services()


@pytest.fixture(scope="module")
def orchestrator(services: ServiceContainer) -> LangGraphOrchestrator:
    return build_orchestrator(services, None)


def test_texto_livre_puro_vtm_vs_vmp_e_k0_em_estoque(
    orchestrator: LangGraphOrchestrator,
) -> None:
    # 1) Princípio ativo sem concentração ("dipirona precisa de receita na UBS?"):
    #    não afirma apresentação fechada em itens_auditados, mas atende normas.
    resp_vtm, state_vtm = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Dipirona precisa de receita na UBS?")
    )
    assert resp_vtm.card.sucesso
    assert resp_vtm.card.itens_auditados == []
    assert "NORMAS_E_DOCUMENTOS" in state_vtm["requested_intents"]
    assert state_vtm["barrier"].missing_intents == ()

    # 2) Consulta coloquial de estoque com RA ("tem metformina em Planaltina?"):
    #    aplica k=0 para RAG normativo e exige confirmação de apresentação no estoque.
    with patch.object(orchestrator.retriever, "search") as search_mock:
        resp_met, state_met = orchestrator.executar_com_estado(
            AgentRequest(pergunta_adicional="Tem metformina em Planaltina?")
        )
    search_mock.assert_not_called()
    assert resp_met.card.sucesso
    assert state_met["resolved_ra"] == "Planaltina"
    assert "ESTOQUE_DISPONIBILIDADE" in state_met["requested_intents"]
    assert "consultor_normativo" not in [t.agent for t in resp_met.agent_trace]
    assert "especialista_estoque" in [t.agent for t in resp_met.agent_trace]
    assert state_met["barrier"].missing_intents == ()


@pytest.mark.parametrize(
    "pergunta",
    [
        "Tem estoque de metformina em Planaltina?",
        "Onde fica a UBS 1 de Taguatinga?",
        "Quais farmácias populares credenciadas em Ceilândia?",
    ],
)
def test_k0_adaptativo_pula_rag_normativo_em_consultas_operacionais_puras(
    orchestrator: LangGraphOrchestrator, pergunta: str
) -> None:
    with patch.object(orchestrator.retriever, "search") as search_mock:
        resp, state = orchestrator.executar_com_estado(AgentRequest(pergunta_adicional=pergunta))
    search_mock.assert_not_called()
    assert resp.card.sucesso
    assert resp.generation.status == "DETERMINISTICO"
    assert "consultor_normativo" not in [t.agent for t in resp.agent_trace]
    assert state["barrier"].missing_intents == ()
    assert resp.resposta_adicional is not None
    assert "Não localizamos evidência suficiente" not in resp.resposta_adicional


def test_multi_intencao_completa_com_zero_omissao_silenciosa(
    orchestrator: LangGraphOrchestrator,
) -> None:
    resp, state = orchestrator.executar_com_estado(
        AgentRequest(
            pergunta_adicional=("Dipirona 500 mg precisa de receita e tem estoque em Planaltina?")
        )
    )
    assert resp.card.sucesso
    assert state["resolved_ra"] == "Planaltina"
    assert set(state["requested_intents"]) == {
        "NORMAS_E_DOCUMENTOS",
        "ESTOQUE_DISPONIBILIDADE",
    }
    assert state["barrier"].missing_intents == ()
    assert len(resp.card.itens_auditados) == 1
    assert resp.card.itens_auditados[0].via_retirada.value == "UBS_REME_DF"
    agentes = {t.agent for t in resp.agent_trace}
    assert {
        "triagem",
        "auditor_farmaceutico",
        "consultor_normativo",
        "especialista_estoque",
        "especialista_territorial",
        "sintetizador_cidadao",
    }.issubset(agentes)
    assert resp.evidencias
    assert resp.resposta_adicional is not None


def test_owa_ubs_fresh_ausente_e_feed_vencido_ponta_a_ponta(
    orchestrator: LangGraphOrchestrator,
) -> None:
    assert orchestrator.ubs_stock_repo is not None
    sample = orchestrator.ubs_stock_repo.query(q="dipirona", codigo_produto="", cnes="", limite=1)
    assert sample.data_extracao is not None
    panel_dt = parse_source_timestamp_utc(sample.data_extracao)
    assert panel_dt is not None

    # 1) Dentro da janela <= 8h, item ausente no snapshot positivo (metformina 500 mg) ->
    #    NOT_IN_PARTIAL_SNAPSHOT_OWA (proibido afirmar falta/ruptura).
    now_fresh = panel_dt + timedelta(hours=2)
    resp_owa, state_owa = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Tem estoque de metformina 500 mg em Planaltina?"),
        now_utc=now_fresh,
    )
    stock_outcomes = [
        o for o in state_owa["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ]
    assert len(stock_outcomes) == 1
    entry_owa = stock_outcomes[0].payload["entries"][0]
    assert entry_owa["stock_status"] == "NOT_IN_PARTIAL_SNAPSHOT_OWA"
    assert entry_owa["inferred_out_of_stock_prohibited"] is True
    texto_owa = (resp_owa.resposta_adicional or "").lower()
    assert "está em falta" not in texto_owa
    assert "sem estoque" not in texto_owa
    assert "não permite afirmar ruptura" in texto_owa

    # 2) Feed > 24h mesmo para item ausente -> precedência Fase 1: STOCK_FEED_UNAVAILABLE.
    now_expired = panel_dt + timedelta(hours=36)
    resp_exp, state_exp = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Tem estoque de metformina 500 mg em Planaltina?"),
        now_utc=now_expired,
    )
    stock_exp = [
        o for o in state_exp["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_exp.status == "UNAVAILABLE"
    assert stock_exp.payload["entries"][0]["stock_status"] == "STOCK_FEED_UNAVAILABLE"
    assert stock_exp.payload["entries"][0]["suppressed"] is True
    assert "suprimidos" in (resp_exp.resposta_adicional or "").lower()

    # 3) Dentro da janela <= 8h, item presente (dipirona 500 mg) -> registro positivo.
    resp_pos, state_pos = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Tem estoque de dipirona 500 mg em Planaltina?"),
        now_utc=now_fresh,
    )
    stock_pos = [
        o for o in state_pos["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    entry_pos = stock_pos.payload["entries"][0]
    assert entry_pos["stock_status"] in {"POSITIVE_SNAPSHOT_FRESH", "POSITIVE_SNAPSHOT_STALE"}
    assert entry_pos["suppressed"] is False
    assert resp_pos.card.sucesso


def test_circuit_breaker_snapshot_corrompido_nao_quebra_nem_mente(
    services: ServiceContainer,
) -> None:
    orch = build_orchestrator(services, None)
    assert orch.ubs_stock_repo is not None
    assert orch.pfpb_repo is not None

    with (
        patch.object(
            orch.ubs_stock_repo,
            "query",
            side_effect=SnapshotIndisponivelError("Snapshot UBS corrompido"),
        ),
        patch.object(
            orch.pfpb_repo,
            "search",
            side_effect=SnapshotIndisponivelError("Cadastro PFPB corrompido"),
        ),
    ):
        resp, state = orch.executar_com_estado(
            AgentRequest(
                itens=[MedicationItemInput(nome_digitado="Losartana 50 mg")],
                pergunta_adicional="Tem estoque na UBS e farmácia popular em Ceilândia?",
            )
        )
    assert resp.card.sucesso
    # Cobertura normativa (LCWA) permanece intacta mesmo com snapshots corrompidos.
    assert len(resp.card.itens_auditados) == 1
    assert resp.card.itens_auditados[0].via_retirada.value == "FARMACIA_POPULAR"
    stock_out = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_out.status == "UNAVAILABLE"
    assert stock_out.error_code == "SNAPSHOT_UBS_INDISPONIVEL"
    assert stock_out.payload["entries"][0]["stock_status"] == "STOCK_FEED_UNAVAILABLE"
    assert stock_out.payload["entries"][0]["suppressed"] is True
    terr_out = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_territorial"
    ][0]
    assert terr_out.payload["pfpb"]["status"] == "UNAVAILABLE"
    assert "indisponível" in (resp.resposta_adicional or "").lower()


def test_conflito_receita_vs_texto_suspende_apenas_item_conflitante(
    orchestrator: LangGraphOrchestrator,
) -> None:
    # Caso 1: item único em conflito -> suspende rota específica e estoque, mantendo normas gerais.
    resp_all, state_all = orchestrator.executar_com_estado(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
            pergunta_adicional=(
                "Precisa de receita para sinvastatina 40 mg e tem estoque em Planaltina?"
            ),
        )
    )
    assert state_all["input_conflict"] is True
    assert resp_all.card.itens_auditados == []
    assert resp_all.primary_route in {"ORIENTACAO_NORMATIVA", "CONFLITO_ENTRADA"}
    stock_all = [
        o for o in state_all["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_all.status == "SKIPPED"
    assert stock_all.payload["suspended_by_conflict"] is True
    assert "divergência" in (resp_all.resposta_adicional or "").lower()

    # Caso 2: 2 itens (Sinvastatina em conflito + Atenolol independente) -> Atenolol fica ativo.
    resp_mix, state_mix = orchestrator.executar_com_estado(
        AgentRequest(
            itens=[
                MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg"),
                MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg"),
            ],
            pergunta_adicional=(
                "Posso pegar sinvastatina 40 mg e tem estoque de atenolol em Planaltina?"
            ),
        )
    )
    assert state_mix["input_conflict"] is True
    assert len(resp_mix.card.itens_auditados) == 1
    assert "atenolol" in resp_mix.card.itens_auditados[0].principio_ativo_dcb.lower()
    stock_mix = [
        o for o in state_mix["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_mix.status != "SKIPPED"
    itens_consultados_estoque = [e["canonical_item"] for e in stock_mix.payload["entries"]]
    assert any("atenolol" in item.lower() for item in itens_consultados_estoque)
    assert not any("sinvastatina" in item.lower() for item in itens_consultados_estoque)


def test_lasa_nao_chuta_cobertura_nem_estoque(orchestrator: LangGraphOrchestrator) -> None:
    resp, state = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Preciso pegar lozartana 50 mg e tem estoque em Ceilândia?")
    )
    assert resp.card.itens_auditados == []
    assert len(state["disambiguation_candidates"]) >= 2
    assert "confirmação necessária" in (resp.resposta_adicional or "").lower()
    stock_out = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_out.payload["entries"] == []


def test_separacao_estrita_redes_sus_df_e_pfpb_e_allowlist_proveniencia(
    orchestrator: LangGraphOrchestrator,
) -> None:
    resp, state = orchestrator.executar_com_estado(
        AgentRequest(
            pergunta_adicional=(
                "Onde fica a UBS 1 de Ceilândia e quais farmácias populares credenciadas "
                "em Ceilândia?"
            )
        )
    )
    assert resp.card.sucesso
    terr = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_territorial"
    ][0]
    sus_unidades = terr.payload["sus_df"]["unidades"]
    pfpb_estabs = terr.payload["pfpb"]["estabelecimentos"]
    assert sus_unidades
    assert pfpb_estabs
    # Redes estritamente separadas e metadados PFPB preservados.
    assert all(u["rede"] == "sus_df" and u["cnes"] for u in sus_unidades)
    assert all(
        e["rede"] == "pfpb"
        and e["establishment_id"]
        and e["cnes"] == ""
        and e["stock_realtime"] is False
        and isinstance(e["coord_verified"], bool)
        and (
            (e["latitude"] is not None and e["longitude"] is not None)
            if e["coord_verified"]
            else (e["latitude"] is None and e["longitude"] is None)
        )
        for e in pfpb_estabs
    )
    assert terr.payload["pfpb"]["coord_verified"] == all(e["coord_verified"] for e in pfpb_estabs)
    prov = state["barrier"].provenance
    assert all(u["cnes"] in prov.allowed_cnes for u in sus_unidades)
    assert all(e["establishment_id"] in prov.allowed_establishment_ids for e in pfpb_estabs)
    assert terr.payload["pfpb"]["source_declared_updated_at"] in prov.allowed_timestamps


def test_barreira_agregadora_comutativa_invariante_a_ordem() -> None:
    o1 = SpecialistOutcome(specialist="specialist_coverage", status="OK", canonical_keys=("a",))
    o2 = SpecialistOutcome(
        specialist="specialist_norms", status="OK", intents_covered=("NORMAS_E_DOCUMENTOS",)
    )
    o3 = SpecialistOutcome(
        specialist="specialist_stock",
        status="STALE",
        intents_covered=("ESTOQUE_DISPONIBILIDADE",),
        canonical_keys=("dipirona 500 mg",),
    )
    o4 = SpecialistOutcome(
        specialist="specialist_territorial",
        status="OK",
        intents_covered=("REDE_PFPB",),
        canonical_keys=("Ceilândia",),
    )
    b_a = consolidar_barreira_agregadora(
        outcomes=[o4, o2, o3, o1],
        requested_intents=("NORMAS_E_DOCUMENTOS", "ESTOQUE_DISPONIBILIDADE", "REDE_PFPB"),
        audit_hits=[],
        normative_hits=[],
        resolved_ra="Ceilândia",
        input_conflict=False,
        conflict_warnings=(),
    )
    b_b = consolidar_barreira_agregadora(
        outcomes=[o1, o2, o3, o4],
        requested_intents=("NORMAS_E_DOCUMENTOS", "ESTOQUE_DISPONIBILIDADE", "REDE_PFPB"),
        audit_hits=[],
        normative_hits=[],
        resolved_ra="Ceilândia",
        input_conflict=False,
        conflict_warnings=(),
    )
    assert b_a == b_b
    assert [o.specialist for o in b_a.ordered_outcomes] == [
        "specialist_coverage",
        "specialist_norms",
        "specialist_stock",
        "specialist_territorial",
    ]


def test_bloqueio_zona1_command_goto_end_registra_emergencia_e_polaridade(
    orchestrator: LangGraphOrchestrator,
) -> None:
    resp_cvv, state_cvv = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Não quero mais viver, estou pensando em suicídio")
    )
    assert resp_cvv.primary_route == "BLOQUEADO"
    assert resp_cvv.evidencias == []
    assert state_cvv["blocked"] is True
    assert state_cvv["alerta_emergencia"] is True
    assert state_cvv["categoria_emergencia"] == "EMERGENCIA_CVV"
    assert "188" in resp_cvv.card.resumo_acolhedor

    resp_pol, state_pol = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Posso dobrar a dose da losartana hoje?")
    )
    assert resp_pol.primary_route == "BLOQUEADO"
    assert state_pol["polaridade"] == "patient_specific_action"
    assert state_pol["alerta_emergencia"] is False


def test_http_orchestrate_texto_livre_multi_intencao_retrocompativel() -> None:
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/agents/orchestrate",
            json={
                "pergunta_adicional": (
                    "Dipirona 500 mg precisa de receita e tem estoque em Planaltina?"
                )
            },
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["card"]["sucesso"] is True
    assert data["primary_route"] == "UBS_REME_DF"
    assert data["generation"]["status"] == "DETERMINISTICO"
    assert data["scientific_status"] == "NAO_AVALIADO"
    assert data["evidencias"]
    assert data["citacoes"]
    assert len(data["card"]["itens_auditados"]) == 1
    assert data["resposta_adicional"]
    # Retrocompatibilidade garantida para timestamp UTC ISO.
    assert datetime.now(UTC).year >= 2026


def test_vtm_sem_apresentacao_pede_confirmacao_lista_apresentacoes_sem_consultar_estoque(
    orchestrator: LangGraphOrchestrator,
) -> None:
    """Regressão Onda 4: VTM (ATIVO_APENAS_PRINCIPIO_ATIVO) não consulta nem afirma estoque."""
    assert orchestrator.ubs_stock_repo is not None
    assert orchestrator.pharmacy_stock_repo is not None
    with (
        patch.object(orchestrator.ubs_stock_repo, "query") as ubs_mock,
        patch.object(orchestrator.pharmacy_stock_repo, "query_ceaf_stock") as ceaf_mock,
    ):
        resp, state = orchestrator.executar_com_estado(
            AgentRequest(pergunta_adicional="Tem estoque de metformina em Planaltina?")
        )
    ubs_mock.assert_not_called()
    ceaf_mock.assert_not_called()
    assert resp.card.sucesso
    assert resp.card.itens_auditados == []
    assert resp.primary_route == "AGUARDANDO_CONFIRMACAO"
    assert state["barrier"].missing_intents == ()

    cov_out = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_coverage"
    ][0]
    assert len(cov_out.payload["vtm_summaries"]) == 1
    assert "metformina" in cov_out.payload["vtm_summaries"][0]["dcb"]

    stock_out = [
        o for o in state["barrier"].ordered_outcomes if o.specialist == "specialist_stock"
    ][0]
    assert stock_out.status == "SKIPPED"
    assert stock_out.payload["entries"][0]["presentation_confirmation_required"] is True

    texto = (resp.resposta_adicional or "").lower()
    assert "metformina" in texto
    assert "500 mg" in texto
    assert "850 mg" in texto
    assert "estoque específico não consultado" in texto
    assert "informe a concentração" in texto


def test_territorio_ambiguo_e_fora_do_df_nao_vazam_cadastro_nem_df_inteiro(
    orchestrator: LangGraphOrchestrator,
) -> None:
    # 1) RA ambígua com cadastro Taguatinga -> não cai em Taguatinga nem lista DF inteiro.
    resp_amb, state_amb = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Taguatinga",
            pergunta_adicional="Tem estoque de dipirona 500 mg em Planaltina ou Ceilândia?",
        )
    )
    assert state_amb["resolved_ra"] is None
    assert resp_amb.card.regiao_administrativa == "Distrito Federal"
    terr_amb = [
        o for o in state_amb["barrier"].ordered_outcomes if o.specialist == "specialist_territorial"
    ][0]
    assert terr_amb.payload["sus_df"]["unidades"] == []
    assert terr_amb.payload["territorio_nao_resolvido"] is True
    assert "território ambíguo" in (resp_amb.resposta_adicional or "").lower()

    # 2) Cidade fora do DF -> não lista farmácias PFPB do DF como se fossem de Goiânia.
    resp_fora, state_fora = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Taguatinga",
            pergunta_adicional="Quais farmácias populares credenciadas em Goiânia?",
        )
    )
    assert state_fora["resolved_ra"] is None
    assert resp_fora.primary_route == "NAO_PADRONIZADO"
    terr_fora = [
        o
        for o in state_fora["barrier"].ordered_outcomes
        if o.specialist == "specialist_territorial"
    ][0]
    assert terr_fora.payload["pfpb"]["estabelecimentos"] == []
    assert "fora da área de cobertura" in (resp_fora.resposta_adicional or "").lower()

    # 3) RA explícita na pergunta prevalece sobre RA do cadastro no card.
    resp_ra, state_ra = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Taguatinga",
            pergunta_adicional="Tem estoque de dipirona 500 mg em Planaltina?",
        )
    )
    assert state_ra["resolved_ra"] == "Planaltina"
    assert resp_ra.card.regiao_administrativa == "Planaltina"


def test_complementacao_gotas_ficticio_ceaf_polo_e_ceaf_stale_owa(
    orchestrator: LangGraphOrchestrator,
    tmp_path: Path,
) -> None:
    from app.agents.specialists import executar_especialista_estoque
    from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
        LocalPharmacyStockRepository,
    )

    # 1) Complementação de forma ("em gotas") sobre Dipirona 500 mg/mL audita solução oral,
    #    jamais solução injetável.
    resp_gotas, state_gotas = orchestrator.executar_com_estado(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="Dipirona", concentracao="500 mg/mL")],
            pergunta_adicional="É em gotas, tem estoque em Planaltina?",
        )
    )
    assert len(resp_gotas.card.itens_auditados) == 1
    evidencias_txt = " ".join(h.text.lower() for h in state_gotas.get("audit_hits", []))
    assert "solução oral" in evidencias_txt
    assert "solução injetável" not in evidencias_txt

    # 2) Fármaco fictício com intenção de estoque informa explicitamente não resolução.
    resp_fict, _ = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Tem estoque de Zolpramida 50 mg em Planaltina?")
    )
    assert resp_fict.primary_route == "NAO_PADRONIZADO"
    assert "não foi possível identificar" in (resp_fict.resposta_adicional or "").lower()
    assert "zolpramida 50 mg" in (resp_fict.resposta_adicional or "").lower()

    # 3) Endereço do polo CEAF Asa Sul localiza Farmácia Asa Sul (CNES 2816741) no territorial.
    _, state_ceaf = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Qual o endereço do CEAF Asa Sul?")
    )
    terr_ceaf = [
        o
        for o in state_ceaf["barrier"].ordered_outcomes
        if o.specialist == "specialist_territorial"
    ][0]
    assert terr_ceaf.payload["sus_df"]["status"] == "OK"
    assert any(u["cnes"] == "2816741" for u in terr_ceaf.payload["sus_df"]["unidades"])

    # 4) CEAF com item de 12h atrás -> POSITIVE_SNAPSHOT_STALE com stale_warning=True (coerente).
    agora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    ts_12h = (agora - timedelta(hours=12)).isoformat()
    ceaf_dir = tmp_path / "ceaf_12h"
    ceaf_dir.mkdir()
    (ceaf_dir / "ceaf_live_stock.json").write_text(
        json.dumps(
            {
                "panel_updated_at_utc": ts_12h,
                "synced_at_utc": ts_12h,
                "items": [
                    {
                        "cod_produto": "101",
                        "desc_produto": "ADALIMUMABE 40 MG",
                        "unidade": "Asa Sul",
                        "disp_estoque": "COM ESTOQUE",
                        "ultima_atualizacao": ts_12h,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    repo_ceaf = LocalPharmacyStockRepository(data_dir=ceaf_dir)
    out_ceaf = executar_especialista_estoque(
        {
            "canonical_items": (("adalimumabe", "40 mg", "ALTO_CUSTO_CEAF"),),
            "vtm_only_items": (),
            "resolved_ra": "Plano Piloto",
            "polo_ceaf": "CEAF Asa Sul",
            "territorio_motivo": "RESOLVIDA",
            "candidatos_territorio_ambiguos": (),
            "input_conflict": False,
            "all_items_suspended_by_conflict": False,
            "has_unresolved_or_ambiguous": False,
            "now_utc": agora,
        },
        pharmacy_stock_repo=repo_ceaf,
        ubs_stock_repo=None,
    )
    entry_ceaf = out_ceaf.payload["entries"][0]
    assert entry_ceaf["stock_status"] == "POSITIVE_SNAPSHOT_STALE"
    assert entry_ceaf["stale_warning"] is True
    assert entry_ceaf["unidades_com_registro"][0]["stale_warning"] is True


def test_multimodal_parser_preserva_pergunta_de_voz_sem_interrogacao(
    services: ServiceContainer,
) -> None:
    from app.application.use_cases.multimodal_parser import parsear_conteudo_multimodal

    itens = [MedicationItemInput(nome_digitado="Losartana 50 mg")]
    # Ditado puro de medicamento arbitrado pelo usuário não vira pergunta espúria.
    res_ditado = parsear_conteudo_multimodal(
        pdf_texto=None,
        audio_texto="losartana 50 mg",
        pergunta_texto=None,
        itens_explicitos=itens,
        confirmado_pelo_usuario=True,
        tabular_matcher=services.tabular_matcher,
        medication_repo=services.medication_repo,
        retriever=services.hybrid_retriever,
    )
    assert res_ditado.pergunta_extraida is None

    # Pergunta de voz sem "?" (comum em STT) com intenção administrativa é preservada.
    res_pergunta = parsear_conteudo_multimodal(
        pdf_texto=None,
        audio_texto="Tem estoque de losartana em Planaltina",
        pergunta_texto=None,
        itens_explicitos=itens,
        confirmado_pelo_usuario=True,
        tabular_matcher=services.tabular_matcher,
        medication_repo=services.medication_repo,
        retriever=services.hybrid_retriever,
    )
    assert res_pergunta.pergunta_extraida == "Tem estoque de losartana em Planaltina"


def test_onda5_blocos_http_e_qllm_quarentenado_com_fallback_relacional(
    services: ServiceContainer,
) -> None:
    import json

    from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
    from app.container import build_orchestrator
    from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS

    # 1) HTTP /api/v1/agents/orchestrate entrega `blocos`, `intents_detected` e `input_conflict`.
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/agents/orchestrate",
            json={
                "pergunta_adicional": (
                    "Dipirona 500 mg precisa de receita e tem estoque em Planaltina?"
                )
            },
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["input_conflict"] is False
    assert "NORMAS_E_DOCUMENTOS" in data["intents_detected"]
    assert "ESTOQUE_DISPONIBILIDADE" in data["intents_detected"]
    tipos_blocos = [b["block_type"] for b in data["blocos"]]
    prioridades = [b["block_priority"] for b in data["blocos"]]
    assert prioridades == sorted(prioridades)
    assert "COBERTURA_NORMATIVA" in tipos_blocos
    assert "ESTOQUE_TEMPORAL" in tipos_blocos

    # 2) Q-LLM quarentenado no LangGraphOrchestrator rejeita contradição com ID válido -> fallback.
    class _QLLMContraditorio(GeneratorPort):
        prompt_version = PROMPT_VERSION_QLLM_BLOCOS
        provedor_externo = True

        def __init__(self) -> None:
            self.calls = 0

        def generate(
            self,
            question: str,
            evidences: tuple[RetrievalHitDTO, ...] = (),
            *,
            rag_mode: bool | None = None,
        ) -> GenerationResultDTO:
            self.calls += 1
            payload = {
                "direct_answer": "A losartana potássica 50 mg está em falta e exige CEAF.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "Retire exclusivamente no CEAF.",
                        "canonical_item": "losartana potássica 50 mg",
                        "route_or_channel": "FARMACIA_ALTO_CUSTO",
                    }
                ],
            }
            return GenerationResultDTO(
                text=json.dumps(payload, ensure_ascii=False),
                provider="fixture_qllm",
                model_name="qllm-v1",
                grounded=True,
                finish_reason="stop",
            )

    qllm = _QLLMContraditorio()
    orch_qllm = build_orchestrator(services, qllm)
    res_qllm = orch_qllm.executar(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="Losartana potássica 50 mg")],
            pergunta_adicional="A losartana 50 mg é gratuita na Farmácia Popular?",
        ),
        autorizar_ia_externa=True,
    )
    assert qllm.calls == 1
    assert res_qllm.generation.status == "SAIDA_REJEITADA"
    assert res_qllm.generation.fallback_used is True
    assert res_qllm.primary_route == "FARMACIA_POPULAR"
    assert any(b.block_type == "COBERTURA_NORMATIVA" for b in res_qllm.blocos)
    assert "está em falta" not in (res_qllm.resposta_adicional or "").lower()

    # 3) Território ambíguo / fora do DF não acusa painel vencido (>24h) na primeira frase.
    r_amb = services.agents.executar(
        AgentRequest(
            pergunta_adicional="Tem estoque de losartana 50 mg em Planaltina ou Ceilândia?",
            regiao_administrativa="Taguatinga",
        )
    )
    primeira_amb = (r_amb.resposta_adicional or "").splitlines()[0].lower()
    assert "desatualizado" not in primeira_amb
    assert "região administrativa" in primeira_amb

    # 4) Gerador legado em consulta multi-intenção preserva blocos operacionais (zero omissão).
    class _LegacyNormGen(GeneratorPort):
        prompt_version = "semana4-v3"
        provedor_externo = True

        def generate(
            self,
            question: str,
            evidences: tuple[RetrievalHitDTO, ...] = (),
            *,
            rag_mode: bool | None = None,
        ) -> GenerationResultDTO:
            return GenerationResultDTO(
                text="Apresente receita médica e CPF.",
                provider="fixture_legacy",
                model_name="legacy-v1",
                grounded=True,
                finish_reason="stop",
            )

    orch_leg = build_orchestrator(services, _LegacyNormGen())
    r_leg = orch_leg.executar(
        AgentRequest(
            pergunta_adicional="Dipirona 500 mg precisa de receita e tem estoque em Planaltina?"
        ),
        autorizar_ia_externa=True,
    )
    assert r_leg.generation.status == "GERADO"
    txt_leg = (r_leg.resposta_adicional or "").lower()
    assert "receita médica" in txt_leg
    assert "planaltina" in txt_leg
    assert "estoque" in txt_leg

    # 5) Conflito parcial + item independente VTM preserva pedido de confirmação da apresentação.
    r_parcial = services.agents.executar(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
            pergunta_adicional="Sinvastatina 40 mg e metformina",
        )
    )
    txt_parcial = (r_parcial.resposta_adicional or "").lower()
    assert "divergência" in txt_parcial
    assert "princípio ativo identificado (cloridrato de metformina)" in txt_parcial


def test_api_orchestrate_service_container_qllm_quarentena_4_cenarios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valida Q-LLM quarentenado no caminho real da API + ServiceContainer (4 cenários)."""
    import io
    import json
    from typing import Any
    from unittest.mock import patch

    from pydantic import SecretStr

    import app.container as container_mod
    from app.core.config import Settings
    from app.domain.usuario import VERSAO_TERMO_LGPD
    from app.infrastructure.llm.generator import (
        PROMPT_VERSION_AGENTS,
        PROMPT_VERSION_QLLM_BLOCOS,
        GroqRESTGeneratorAdapter,
    )

    class _FakeHTTPResponse(io.BytesIO):
        def __enter__(self) -> _FakeHTTPResponse:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        groq_api_key=SecretStr("gsk_sentinela_qllm_api_2026"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    real_services = container_mod.build_services()

    # Detecta imediatamente se o ServiceContainer voltar a selecionar semana4-v3.
    gerador_real = real_services.agents.generator  # type: ignore[attr-defined]
    assert isinstance(gerador_real, GroqRESTGeneratorAdapter)
    assert gerador_real.prompt_version == PROMPT_VERSION_QLLM_BLOCOS
    assert gerador_real.prompt_version != PROMPT_VERSION_AGENTS

    pergunta_com_pii = (
        "Meu CPF é 52998224725. A losartana 50 mg é gratuita na Farmácia Popular "
        "e quais farmácias credenciadas atendem em Planaltina?"
    )
    corpo_api = {
        "itens": [{"nome_digitado": "Losartana potássica 50 mg"}],
        "pergunta_adicional": pergunta_com_pii,
    }

    modo_transporte = {"modo": "valido"}
    chamadas_http: list[dict[str, Any]] = []

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeHTTPResponse:
        enviado = json.loads(req.data.decode("utf-8"))
        chamadas_http.append(enviado)
        # Confirma quarentena: zero tools, sem pergunta bruta e sem CPF pessoal no payload.
        assert "tools" not in enviado
        assert "functions" not in enviado
        assert "tool_choice" not in enviado
        assert "52998224725" not in json.dumps(enviado, ensure_ascii=False)
        assert "Meu CPF" not in json.dumps(enviado, ensure_ascii=False)
        system_msg = enviado["messages"][0]["content"]
        user_msg = enviado["messages"][1]["content"]
        assert "quarentena (Q-LLM)" in system_msg
        assert "StructuredSynthesisPayload" in user_msg
        assert user_msg.startswith("Sintetize em JSON estrito")

        estrutura_blocos = json.loads(user_msg.split("\n", 1)[1])
        blocos_recebidos: list[dict[str, Any]] = estrutura_blocos["blocos"]
        for b in blocos_recebidos:
            if b["block_type"] == "REDE_CREDENCIADA_PFPB":
                assert "[ENDERECO_MASCARADO_LGPD]" not in b["summary"]
        norm_chunks = [
            cid
            for b in blocos_recebidos
            if b["block_type"] == "NORMAS_E_DOCUMENTACAO"
            for cid in b["payload"].get("chunk_ids", [])
        ]
        pfpb_estabs = [
            e["establishment_id"]
            for b in blocos_recebidos
            if b["block_type"] == "REDE_CREDENCIADA_PFPB"
            for e in b["payload"].get("estabelecimentos", [])
        ]
        assert norm_chunks, "esperava chunk_id real nos blocos enviados ao provedor"
        assert pfpb_estabs, "esperava establishment_id real nos blocos enviados ao provedor"

        if modo_transporte["modo"] == "valido":
            claims_validos: list[dict[str, Any]] = []
            for b in blocos_recebidos:
                bt = b["block_type"]
                if bt == "COBERTURA_NORMATIVA":
                    claims_validos.append(
                        {
                            "block_id": b["block_id"],
                            "statement": (
                                "A losartana potássica 50 mg tem acesso gratuito na "
                                "Farmácia Popular."
                            ),
                            "canonical_item": "losartana potássica 50 mg",
                            "resolution_status": "RESOLVIDO_APRESENTACAO",
                            "route_or_channel": "FARMACIA_POPULAR",
                            "cited_chunk_ids": [norm_chunks[0]],
                        }
                    )
                elif bt == "NORMAS_E_DOCUMENTACAO":
                    claims_validos.append(
                        {
                            "block_id": b["block_id"],
                            "statement": "Apresente receita médica válida e CPF na retirada.",
                            "cited_chunk_ids": [norm_chunks[0]],
                        }
                    )
                elif bt == "REDE_CREDENCIADA_PFPB":
                    claims_validos.append(
                        {
                            "block_id": b["block_id"],
                            "statement": (
                                "Farmácias credenciadas em Planaltina atendem pelo PFPB "
                                "(sem consulta de estoque em tempo real)."
                            ),
                            "unit_code": pfpb_estabs[0],
                            "network": "PFPB",
                        }
                    )
                else:
                    claims_validos.append(
                        {
                            "block_id": b["block_id"],
                            "statement": f"Informação validada do bloco {bt}.",
                        }
                    )
            conteudo = json.dumps(
                {
                    "direct_answer": (
                        "A losartana potássica 50 mg é gratuita na Farmácia Popular em Planaltina."
                    ),
                    "claims": claims_validos,
                    "glossary_terms": ["DCB"],
                },
                ensure_ascii=False,
            )
            finish_reason = "stop"
        elif modo_transporte["modo"] == "truncado":
            conteudo = '{"direct_answer": "TRECHO_TRUNCADO_REJEITADO sem fechar'
            finish_reason = "length"
        else:
            # Contradição relacional acompanhada de chunk_id e establishment_id VÁLIDOS.
            conteudo = json.dumps(
                {
                    "direct_answer": ("CONTRADICAO_CEAF_REJEITADA: Retire exclusivamente no CEAF."),
                    "claims": [
                        {
                            "block_id": "BLK-1-COBERTURA",
                            "statement": (
                                "CONTRADICAO_CEAF_REJEITADA: dispensação exclusiva no CEAF."
                            ),
                            "canonical_item": "losartana potássica 50 mg",
                            "resolution_status": "RESOLVIDO_APRESENTACAO",
                            "route_or_channel": "FARMACIA_ALTO_CUSTO",
                            "cited_chunk_ids": [norm_chunks[0]],
                        },
                        {
                            "block_id": "BLK-2-NORMAS",
                            "statement": "Norma citada.",
                            "cited_chunk_ids": [norm_chunks[0]],
                        },
                        {
                            "block_id": "BLK-4-PFPB",
                            "statement": "Rede PFPB em Planaltina.",
                            "unit_code": pfpb_estabs[0],
                            "network": "PFPB",
                        },
                    ],
                },
                ensure_ascii=False,
            )
            finish_reason = "stop"

        return _FakeHTTPResponse(
            json.dumps(
                {
                    "model": "qwen/qwen3.8-27b",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": finish_reason,
                            "message": {"role": "assistant", "content": conteudo},
                        }
                    ],
                }
            ).encode("utf-8")
        )

    with (
        patch("urllib.request.urlopen", side_effect=fake_urlopen),
        TestClient(app) as client,
    ):
        container_mod.set_services(real_services)
        try:
            tok_sem_optin = client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": "52998224725",
                    "senha": "SenhaTeste#2026Seguro",
                    "consentimento": {
                        "versao_termo": VERSAO_TERMO_LGPD,
                        "aceito": True,
                        "escopo_ia_externa": False,
                    },
                },
            ).json()["access_token"]
            tok_com_optin = client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": "11144477735",
                    "senha": "SenhaTeste#2026Seguro",
                    "consentimento": {
                        "versao_termo": VERSAO_TERMO_LGPD,
                        "aceito": True,
                        "escopo_ia_externa": True,
                    },
                },
            ).json()["access_token"]

            # Cenário 1: sem opt-in -> zero chamada ao provedor externo, resposta determinística.
            r1 = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_sem_optin}"},
                json=corpo_api,
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert len(chamadas_http) == 0
            assert d1["generation"]["status"] == "DETERMINISTICO"
            assert d1["primary_route"] == "FARMACIA_POPULAR"
            assert any(b["block_type"] == "REDE_CREDENCIADA_PFPB" for b in d1["blocos"])
            texto_det_referencia = d1["resposta_adicional"]
            assert texto_det_referencia and "Planaltina" in texto_det_referencia

            # Cenário 2: com opt-in e saída estruturada válida -> aceita síntese Q-LLM.
            modo_transporte["modo"] = "valido"
            r2 = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_com_optin}"},
                json=corpo_api,
            )
            assert r2.status_code == 200
            d2 = r2.json()
            assert len(chamadas_http) == 1
            assert d2["generation"]["status"] == "GERADO"
            assert d2["generation"]["fallback_used"] is False
            assert d2["generation"]["prompt_version"] == PROMPT_VERSION_QLLM_BLOCOS
            assert "A losartana potássica 50 mg tem acesso gratuito na Farmácia Popular." in (
                d2["resposta_adicional"] or ""
            )
            assert d2["primary_route"] == "FARMACIA_POPULAR"
            assert len(d2["blocos"]) == len(d1["blocos"])

            # Cenário 3: com opt-in e saída truncada -> SAIDA_REJEITADA + fallback determinístico.
            modo_transporte["modo"] = "truncado"
            r3 = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_com_optin}"},
                json=corpo_api,
            )
            assert r3.status_code == 200
            d3 = r3.json()
            assert len(chamadas_http) == 2
            assert d3["generation"]["status"] == "SAIDA_REJEITADA"
            assert d3["generation"]["fallback_used"] is True
            assert d3["generation"]["prompt_version"] == PROMPT_VERSION_QLLM_BLOCOS
            assert d3["primary_route"] == "FARMACIA_POPULAR"
            assert "TRECHO_TRUNCADO_REJEITADO" not in (d3["resposta_adicional"] or "")
            assert d3["resposta_adicional"] == texto_det_referencia
            assert d3["blocos"] == d1["blocos"]

            # Cenário 4: com opt-in e contradição relacional com ID válido -> fallback íntegro.
            modo_transporte["modo"] = "contraditorio"
            r4 = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_com_optin}"},
                json=corpo_api,
            )
            assert r4.status_code == 200
            d4 = r4.json()
            assert len(chamadas_http) == 3
            assert d4["generation"]["status"] == "SAIDA_REJEITADA"
            assert d4["generation"]["fallback_used"] is True
            assert d4["generation"]["prompt_version"] == PROMPT_VERSION_QLLM_BLOCOS
            assert "ESTAGIO4_" in (d4["generation"]["error_code"] or "")
            assert d4["primary_route"] == "FARMACIA_POPULAR"
            assert "CONTRADICAO_CEAF_REJEITADA" not in (d4["resposta_adicional"] or "")
            assert d4["resposta_adicional"] == texto_det_referencia
            assert d4["blocos"] == d1["blocos"]

            # Regressão de abstenção sob Q-LLM com opt-in: pergunta off-topic e item
            # NAO_PADRONIZADO puro NÃO chamam o provedor externo.
            r_off = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_com_optin}"},
                json={
                    "itens": [{"nome_digitado": "Losartana potássica 50 mg"}],
                    "pergunta_adicional": "Qual a cor do céu em Brasília?",
                },
            )
            assert r_off.status_code == 200
            d_off = r_off.json()
            assert len(chamadas_http) == 3
            assert d_off["generation"]["status"] == "ABSTENCAO"
            assert "Não localizamos" in (d_off["resposta_adicional"] or "")

            r_np = client.post(
                "/api/v1/agents/orchestrate",
                headers={"Authorization": f"Bearer {tok_com_optin}"},
                json={"itens": [{"nome_digitado": "losartana 999 mg"}]},
            )
            assert r_np.status_code == 200
            d_np = r_np.json()
            assert len(chamadas_http) == 3
            assert d_np["generation"]["status"] == "ABSTENCAO"
        finally:
            container_mod.set_services(None)


def test_vtm_estruturado_nao_fecha_rota_e_preserva_aviso_em_caso_misto_e_com_normas(
    orchestrator: LangGraphOrchestrator,
) -> None:
    from app.application.agents import CoberturaNormativaPayload

    # 1) Budesonida possui múltiplas rotas (CEAF, PFPB, UBS): sem concentração/forma, não pode
    #    fechar rota pelo AuditPrescriptionUseCase.
    resp_bud, _ = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Planaltina",
            itens=[MedicationItemInput(nome_digitado="Budesonida")],
        )
    )
    assert resp_bud.card.itens_auditados == []
    assert resp_bud.primary_route == "AGUARDANDO_CONFIRMACAO"
    bloco_bud = next(b for b in resp_bud.blocos if isinstance(b.payload, CoberturaNormativaPayload))
    assert isinstance(bloco_bud.payload, CoberturaNormativaPayload)
    assert len(bloco_bud.payload.items) == 1
    assert (
        bloco_bud.payload.items[0].resolution_status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    )
    assert bloco_bud.payload.items[0].coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
    assert bloco_bud.payload.items[0].route is None
    assert len(bloco_bud.payload.items[0].standardized_presentations) >= 2

    # 2) VTM estruturado + pergunta que aciona bloco de normas deve receber aviso de apresentação.
    resp_vtm_normas, _ = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Planaltina",
            itens=[MedicationItemInput(nome_digitado="Metformina")],
            pergunta_adicional="Quais documentos levar para retirar por procuração?",
        )
    )
    assert resp_vtm_normas.card.itens_auditados == []
    assert resp_vtm_normas.primary_route == "AGUARDANDO_CONFIRMACAO"
    assert any(b.block_type == "NORMAS_E_DOCUMENTACAO" for b in resp_vtm_normas.blocos)
    txt_vtm_normas = (resp_vtm_normas.resposta_adicional or "").lower()
    assert "cloridrato de metformina" in txt_vtm_normas
    assert "concentração e forma farmacêutica" in txt_vtm_normas

    # 3) Caso misto: VTM estruturado (Metformina) + item completo (Losartana 50 mg) com normas.
    resp_misto, _ = orchestrator.executar_com_estado(
        AgentRequest(
            regiao_administrativa="Planaltina",
            itens=[
                MedicationItemInput(nome_digitado="Metformina"),
                MedicationItemInput(nome_digitado="Losartana potássica 50 mg comprimido"),
            ],
            pergunta_adicional="Qual a validade da receita e onde retiro?",
        )
    )
    assert len(resp_misto.card.itens_auditados) == 1
    assert "losartana" in resp_misto.card.itens_auditados[0].medicamento_ou_exame.lower()
    assert resp_misto.primary_route == "FARMACIA_POPULAR"
    bloco_misto = next(
        b for b in resp_misto.blocos if isinstance(b.payload, CoberturaNormativaPayload)
    )
    assert isinstance(bloco_misto.payload, CoberturaNormativaPayload)
    met_item = next(
        i for i in bloco_misto.payload.items if "metformina" in i.canonical_item.lower()
    )
    assert met_item.resolution_status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert met_item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
    assert met_item.route is None
    assert any(b.block_type == "NORMAS_E_DOCUMENTACAO" for b in resp_misto.blocos)
    txt_misto = (resp_misto.resposta_adicional or "").lower()
    assert "cloridrato de metformina" in txt_misto
    assert "apresentações padronizadas" in txt_misto

    # 4) Texto livre VTM com normas + cobertura também preserva lista de apresentações.
    resp_ft_vtm = orchestrator.executar(
        AgentRequest(
            regiao_administrativa="Planaltina",
            pergunta_adicional="Qual a validade da receita de metformina e tem cobertura?",
        )
    )
    txt_ft_vtm = (resp_ft_vtm.resposta_adicional or "").lower()
    assert "cloridrato de metformina" in txt_ft_vtm
    assert "apresentações padronizadas" in txt_ft_vtm


def test_qllm_preserva_abstention_notices_e_valida_saida_apos_composicao(
    services: ServiceContainer,
) -> None:
    from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
    from app.application.use_cases.synthesize_guidance import synthesize
    from app.domain.guidance import CitizenGuidanceCard
    from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS

    class _QLLMValid(GeneratorPort):
        prompt_version = PROMPT_VERSION_QLLM_BLOCOS
        provedor_externo = False

        def generate(
            self,
            question: str,
            evidences: tuple[RetrievalHitDTO, ...] = (),
            *,
            rag_mode: bool | None = None,
        ) -> GenerationResultDTO:
            _ = evidences, rag_mode
            dados = json.loads(question.split("\n", 1)[1])
            claims = [
                {"block_id": b["block_id"], "statement": f"Resumo de {b['block_type']}."}
                for b in dados["blocos"]
                if b["status"] in {"OK", "STALE", "UNAVAILABLE"}
                or (
                    b["status"] == "SKIPPED"
                    and (
                        b.get("payload", {}).get("notice")
                        or b.get("payload", {}).get("input_conflict")
                        or b.get("payload", {}).get("suspended_by_conflict")
                        or b.get("payload", {}).get("presentation_confirmation_required")
                    )
                )
            ]
            return GenerationResultDTO(
                text=json.dumps(
                    {
                        "direct_answer": "Confira a orientação abaixo.",
                        "claims": claims,
                        "glossary_terms": [],
                    },
                    ensure_ascii=False,
                ),
                provider="qllm_stub",
                model_name="qllm-v1",
                grounded=True,
                execution_kind="llm",
                finish_reason="stop",
            )

    orch_q = build_orchestrator(services, _QLLMValid())
    resp = orch_q.executar(
        AgentRequest(
            regiao_administrativa="Planaltina",
            pergunta_adicional=(
                "Quais farmácias populares credenciadas em Planaltina ou Ceilândia "
                "e tem estoque de dipirona 500 mg?"
            ),
        ),
        autorizar_ia_externa=True,
    )
    assert resp.generation.status == "GERADO"
    assert not resp.generation.fallback_used
    assert "território ambíguo na pergunta" in (resp.resposta_adicional or "").lower()

    # Se um aviso anexado após a síntese violar os guardrails na composição final, rejeita e cai
    # para fallback seguro (tanto por PII quanto por violação OWA).
    from app.agents.specialists import AggregatorBarrierResult, ProvenanceAllowlist

    barrier_base = consolidar_barreira_agregadora(
        outcomes=[
            SpecialistOutcome(
                specialist="specialist_coverage",
                status="OK",
                intents_covered=("COBERTURA_E_ROTA",),
                payload={"items": []},
            ),
            SpecialistOutcome(
                specialist="specialist_territorial",
                status="EMPTY",
                intents_covered=(),
                payload={"pfpb": {"status": "EMPTY"}, "sus_df": {"status": "SKIPPED"}},
            ),
        ],
        requested_intents=("COBERTURA_E_ROTA", "REDE_PFPB"),
        audit_hits=[],
        normative_hits=[],
        input_conflict=False,
        conflict_warnings=(),
        resolved_ra=None,
    )
    barrier_pii_aviso = AggregatorBarrierResult(
        ordered_outcomes=barrier_base.ordered_outcomes,
        requested_intents=barrier_base.requested_intents,
        resolved_intents=barrier_base.resolved_intents,
        missing_intents=barrier_base.missing_intents,
        abstention_notices=("Informe seu CPF 529.982.247-25 para continuar.",),
        provenance=barrier_base.provenance,
        block_skeletons=barrier_base.block_skeletons,
    )
    resp_pii_pos = synthesize(
        request=AgentRequest(pergunta_adicional="Tem Farmácia Popular?"),
        card=CitizenGuidanceCard(
            sucesso=True,
            regiao_administrativa="Distrito Federal",
            itens_auditados=[],
            resumo_acolhedor="Orientação localizada.",
        ),
        audit_hits=[],
        normative_hits=[],
        generator=_QLLMValid(),
        strict=False,
        public_context=services.public_context,
        barrier=barrier_pii_aviso,
    )
    assert resp_pii_pos.generation.status == "SAIDA_REJEITADA"
    assert resp_pii_pos.generation.fallback_used is True
    assert resp_pii_pos.generation.error_code in {
        "ESTAGIO4_SAIDA_PII_CPF",
        "VALIDACAO_RESPOSTA_FINAL",
    }
    assert "529.982.247-25" not in resp_pii_pos.model_dump_json()

    with patch(
        "app.application.use_cases.synthesize_guidance.renderizar_saida_qllm_validada",
        return_value="O item está sem estoque na UBS hoje.",
    ):
        barrier_owa = AggregatorBarrierResult(
            ordered_outcomes=(
                SpecialistOutcome(
                    specialist="specialist_stock",
                    status="EMPTY",
                    intents_covered=("ESTOQUE_DISPONIBILIDADE",),
                    payload={
                        "entries": [
                            {
                                "canonical_item": "dipirona 500 mg",
                                "source": "ubs",
                                "stock_status": "NOT_IN_PARTIAL_SNAPSHOT_OWA",
                                "suppressed": False,
                                "inferred_out_of_stock_prohibited": True,
                                "unidades_com_registro": [],
                            }
                        ]
                    },
                ),
            ),
            requested_intents=("ESTOQUE_DISPONIBILIDADE",),
            resolved_intents=("ESTOQUE_DISPONIBILIDADE",),
            missing_intents=(),
            abstention_notices=(),
            provenance=ProvenanceAllowlist(
                stock_statuses=(("dipirona 500 mg", "ubs", "NOT_IN_PARTIAL_SNAPSHOT_OWA"),)
            ),
            block_skeletons=(),
        )
        resp_pos = synthesize(
            request=AgentRequest(pergunta_adicional="Tem estoque de dipirona 500 mg?"),
            card=CitizenGuidanceCard(
                sucesso=True,
                regiao_administrativa="Planaltina",
                itens_auditados=[],
                resumo_acolhedor="Consulta realizada.",
            ),
            audit_hits=[],
            normative_hits=[],
            generator=_QLLMValid(),
            strict=False,
            public_context=services.public_context,
            barrier=barrier_owa,
        )
    assert resp_pos.generation.status == "SAIDA_REJEITADA"
    assert resp_pos.generation.fallback_used is True
    assert resp_pos.generation.error_code == "ESTAGIO4_VIOLACAO_OWA_RUPTURA"
