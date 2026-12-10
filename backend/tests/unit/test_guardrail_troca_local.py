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
