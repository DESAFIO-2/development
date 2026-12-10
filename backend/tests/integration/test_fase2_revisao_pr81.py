"""Regressões da revisão do PR #81 (Maestro Fase 2A): bloqueio administrativo, estoque e RA."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.agents.orchestrator import LangGraphOrchestrator
from app.agents.specialists import (
    _ceaf_com_estoque,
    _ceaf_sem_estoque,
    _consultar_ubs_apresentacao,
    _filtrar_linhas_ubs_por_ra,
    _serializar_item_ceaf,
)
from app.application.agents import AgentRequest
from app.application.pharmacy_stock import CeafStockItemDTO, UbsStockRow
from app.container import ServiceContainer, build_orchestrator, build_services
from app.domain.prescription import MedicationItemInput
from app.guardrails.clinical import ClinicalGuardrail
from app.infrastructure.persistence.repositories.ubs_stock_repository import (
    LocalUbsStockRepository,
)
from app.seguranca.saida import detectar_violacao_owa_texto


@pytest.fixture(scope="module")
def services() -> ServiceContainer:
    return build_services()


@pytest.fixture(scope="module")
def orchestrator(services: ServiceContainer) -> LangGraphOrchestrator:
    return build_orchestrator(services, None)


# --- Guardrail: perguntas administrativas não viram ação clínica ------------------------


@pytest.mark.parametrize(
    "pergunta",
    [
        "Preciso ajustar os meus dados no cadastro?",
        "A UBS pode reduzir o tempo de espera?",
        "Posso alterar meu telefone no cadastro?",
    ],
)
def test_pergunta_administrativa_nao_e_bloqueada(pergunta: str) -> None:
    assert not ClinicalGuardrail().inspecionar(pergunta).bloqueado


@pytest.mark.parametrize(
    "pergunta",
    [
        "Devo suspender a sinvastatina?",
        "Posso reduzir a metformina?",
        "Posso ajustar a minha dose de insulina?",
    ],
)
def test_ajuste_de_tratamento_continua_bloqueado(pergunta: str) -> None:
    assert ClinicalGuardrail().inspecionar(pergunta).bloqueado


def test_crise_de_asma_continua_emergencia_pela_spec17() -> None:
    # Decisão da equipe (SPEC-17 § 2.1 / ADR 0014): segue interceptado pelo SAMU 192.
    resultado = ClinicalGuardrail().inspecionar(
        "bombinha sulfato de salbutamol 100 mcg/dose para crise de asma"
    )
    assert resultado.bloqueado
    assert resultado.motivo == "EMERGENCIA_MEDICA"


# --- Estoque CEAF: bloco positivo só nomeia polos com estoque ----------------------------


def _ceaf(unidade: str, disp: str) -> CeafStockItemDTO:
    return CeafStockItemDTO(
        cod_produto="1",
        desc_produto="ADALIMUMABE 40 MG",
        unidade=unidade,
        disp_estoque=disp,
        updated_at=None,
        stale_warning=False,
    )


@pytest.mark.parametrize(
    ("disp", "com", "sem"),
    [
        ("COM ESTOQUE", True, False),
        ("PROGRAMADO - COM ESTOQUE", True, False),
        ("SEM ESTOQUE", False, True),
        ("PROGRAMADO - SEM ESTOQUE", False, True),
        ("SEM DEMANDA", False, True),
        ("INDISPONÍVEL", False, True),
        ("RECÉM PADRONIZADO", False, False),
        ("Disponível", True, False),
        ("12", True, False),
        ("0", False, True),
    ],
)
def test_status_ceaf_classificado_pelos_valores_reais(disp: str, com: bool, sem: bool) -> None:
    assert _ceaf_com_estoque(_ceaf("Gama", disp)) is com
    assert _ceaf_sem_estoque(_ceaf("Gama", disp)) is sem


def test_situacao_do_polo_chega_ao_compositor() -> None:
    assert _serializar_item_ceaf(_ceaf("Gama", "SEM ESTOQUE"))["situacao"] == "SEM ESTOQUE"


# --- Estoque UBS: RA exata e nada cortado antes dos filtros -------------------------------


def _ubs(unidade: str, ra: str) -> UbsStockRow:
    return UbsStockRow(
        codigo_produto="1",
        medicamento="DIPIRONA 500MG",
        quantidade=10,
        unidade=unidade,
        cnes="0000001",
        ra=ra,
        updated_at="2026-12-10T00:00:00+00:00",
    )


def test_ra_nao_mistura_variante_numerada() -> None:
    linhas = [
        _ubs("FARMÁCIA - UBS 1 SOBRADINHO", "Sobradinho"),
        _ubs("FARMÁCIA - UBS 2 SOBRADINHO II", "Sobradinho II"),
        _ubs("FARMÁCIA - UBS 3 SOBRADINHO II", ""),
    ]
    filtradas = _filtrar_linhas_ubs_por_ra(linhas, "Sobradinho", set())
    assert [r.unidade for r in filtradas] == ["FARMÁCIA - UBS 1 SOBRADINHO"]


def test_estoque_ubs_nao_corta_antes_do_filtro_de_ra() -> None:
    repo = LocalUbsStockRepository()
    total_no_snapshot = sum(len(linhas) for linhas in repo._load().values())
    limites: list[int] = []
    consulta_original = repo.query

    def espiar(**kwargs: object) -> object:
        limites.append(int(kwargs["limite"]))  # type: ignore[call-overload]
        return consulta_original(**kwargs)  # type: ignore[arg-type]

    with patch.object(repo, "query", side_effect=espiar):
        _consultar_ubs_apresentacao(repo, dcb="dipirona", concentracao="500 mg", now_utc=None)
    # Antes: limite=200 cortava a lista antes dos filtros de dose e de RA.
    assert limites and min(limites) >= total_no_snapshot


# --- Orquestrador: "tem" solto e itens só estruturados não pulam as normas ----------------


def test_tem_solto_com_ra_do_cadastro_nao_vira_estoque(orchestrator: LangGraphOrchestrator) -> None:
    resp, state = orchestrator.executar_com_estado(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="losartana potássica 50 mg")],
            pergunta_adicional="Minha mãe tem 80 anos, ela pode retirar por mim?",
            regiao_administrativa="Ceilândia",
        )
    )
    assert state["requested_intents"] != ("ESTOQUE_DISPONIBILIDADE",)
    assert "consultor_normativo" in [t.agent for t in resp.agent_trace]


def test_estoque_coloquial_com_ra_na_pergunta_segue_funcionando(
    orchestrator: LangGraphOrchestrator,
) -> None:
    with patch.object(orchestrator.retriever, "search") as search_mock:
        _, state = orchestrator.executar_com_estado(
            AgentRequest(pergunta_adicional="Tem metformina em Planaltina?")
        )
    search_mock.assert_not_called()
    assert "ESTOQUE_DISPONIBILIDADE" in state["requested_intents"]


def test_duvida_sobre_o_painel_com_item_estruturado_mantem_normas(
    orchestrator: LangGraphOrchestrator,
) -> None:
    resp, _ = orchestrator.executar_com_estado(
        AgentRequest(
            itens=[MedicationItemInput(nome_digitado="losartana potássica 50 mg")],
            pergunta_adicional=(
                "como consultar na tabela do painel se aparece com estoque ou sem estoque?"
            ),
        )
    )
    assert "consultor_normativo" in [t.agent for t in resp.agent_trace]


# --- Território: sem RA, pede a RA em vez de listar o DF inteiro --------------------------


def test_farmacia_popular_sem_ra_pede_a_regiao(orchestrator: LangGraphOrchestrator) -> None:
    resp, state = orchestrator.executar_com_estado(
        AgentRequest(pergunta_adicional="Onde tem farmácia popular?")
    )
    barreira = state["barrier"]
    assert "REDE_PFPB" in barreira.missing_intents
    texto = " ".join(barreira.abstention_notices)
    assert "Informe a Região Administrativa" in texto


# --- Saída OWA: negação de disponibilidade também é afirmação de ruptura -------------------


@pytest.mark.parametrize(
    "texto",
    [
        "A losartana não está disponível no estoque da UBS 5.",
        "Não consta no estoque da unidade.",
        "Não tem mais na UBS.",
        "Não temos mais o remédio.",
        "Não tem mais losartana na farmácia.",
    ],
)
def test_negacao_de_disponibilidade_viola_owa(texto: str) -> None:
    motivos = detectar_violacao_owa_texto(texto, {"NOT_IN_PARTIAL_SNAPSHOT_OWA"})
    assert "ESTAGIO4_VIOLACAO_OWA_RUPTURA" in motivos


@pytest.mark.parametrize(
    "texto",
    [
        "O estoque não é em tempo real; confirme na unidade.",
        # "Não há/tem mais" sem local nem item de estoque não afirma ruptura.
        "Não há mais informações sobre esse medicamento no registro consultado.",
        "Se não tem mais receita, procure a UBS.",
        "Não há mais informações.",
    ],
)
def test_aviso_legitimo_nao_viola_owa(texto: str) -> None:
    assert detectar_violacao_owa_texto(texto, {"NOT_IN_PARTIAL_SNAPSHOT_OWA"}) == []
