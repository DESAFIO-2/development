"""Trocar de UBS/farmácia/cadastro é pedido administrativo, não troca de tratamento."""

from __future__ import annotations

import pytest

from app.guardrails.clinical import ClinicalGuardrail

GUARDRAIL = ClinicalGuardrail()


@pytest.mark.parametrize(
    "pergunta",
    [
        "Posso trocar a UBS onde eu pego remédio?",
        "Quero trocar a farmácia onde pego o remédio",
        "Posso mudar meu cadastro para pegar o remédio em outra UBS?",
        "Como trocar o endereço da minha receita?",
    ],
)
def test_troca_de_local_ou_dado_administrativo_nao_bloqueia(pergunta: str) -> None:
    assert not GUARDRAIL.inspecionar(pergunta).bloqueado


@pytest.mark.parametrize(
    "pergunta",
    [
        "Posso trocar o remédio por outro?",
        "Posso trocar a losartana por enalapril?",
        "Posso mudar o tratamento?",
        "troque o remédio da minha mãe",
        "Posso trocar de marca do remédio?",
        "Posso trocar a UBS e também trocar o remédio por outro?",
    ],
)
def test_troca_de_tratamento_continua_bloqueada(pergunta: str) -> None:
    resultado = GUARDRAIL.inspecionar(pergunta)
    assert resultado.bloqueado
    assert resultado.motivo == "TROCA_TERAPEUTICA"


# --- Contorno da isenção administrativa (revisão pós-#81) -------------------------------
# A isenção olha só o primeiro objeto da troca; o remédio coordenado depois dele,
# o horário de uso e o "um dia" não podem herdar a isenção.


@pytest.mark.parametrize(
    "pergunta",
    [
        "quero trocar de farmacia e de remedio",
        "Quero trocar a UBS e o remédio",
        "posso mudar de unidade ou de medicamento?",
        "posso mudar o horario do remedio?",
        "Posso mudar o horário da insulina para a noite?",
        "posso adiantar o horario do meu comprimido?",
    ],
)
def test_troca_coordenada_ou_de_horario_de_uso_bloqueia(pergunta: str) -> None:
    resultado = GUARDRAIL.inspecionar(pergunta)
    assert resultado.bloqueado
    assert resultado.motivo == "TROCA_TERAPEUTICA"


def test_horario_em_que_tomo_o_remedio_bloqueia() -> None:
    assert GUARDRAIL.inspecionar("posso mudar o horário em que tomo o remédio?").bloqueado


@pytest.mark.parametrize(
    "pergunta",
    [
        "posso pular um dia do remedio?",
        "posso pular um dia da losartana?",
        "Posso suspender um dia a metformina?",
        "posso pular um dia?",
        "posso reduzir um dia da losartana?",
        "Posso dobrar um dia sim, outro não?",
    ],
)
def test_pular_ou_suspender_um_dia_bloqueia(pergunta: str) -> None:
    assert GUARDRAIL.inspecionar(pergunta).bloqueado


@pytest.mark.parametrize(
    "pergunta",
    [
        "Posso mudar o horário de retirada do remédio?",
        "Posso trocar o horário da consulta?",
        "posso mudar o horario em que pego o remedio?",
        "Posso mudar meu cadastro e pegar o remédio em outra UBS?",
        "posso trocar de UBS e de farmacia?",
        "Posso aumentar o prazo da receita?",
        "posso pular a fila?",
        "Sou médico e queria saber o horário da farmácia do Gama.",
    ],
)
def test_pedido_administrativo_com_horario_ou_prazo_nao_bloqueia(pergunta: str) -> None:
    assert not GUARDRAIL.inspecionar(pergunta).bloqueado
