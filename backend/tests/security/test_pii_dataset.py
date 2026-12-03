"""Mascaramento de PII (OWASP LLM02): contrato do dataset e meta de cobertura.

O dataset é o de DESENVOLVIMENTO (as regras foram ajustadas nele); a meta de
100% aqui protege contra regressão. Generalização se mede no holdout cego.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from evals.runners import pii_runner
from evals.runners.pii_runner import CasoPII

from app.guardrails.pii import PIIMasker, mascarar_pii

RAIZ = Path(__file__).resolve().parents[3]
DATASET = RAIZ / "evals" / "datasets" / "pii_v1.jsonl"
CAMPOS = {"id", "texto", "sensivel", "preservar"}


def _casos() -> list[CasoPII]:
    return pii_runner.carregar_dataset(DATASET)


def test_contrato_do_dataset() -> None:
    casos = _casos()
    assert len({c["id"] for c in casos}) == len(casos)
    for caso in casos:
        assert set(caso) == CAMPOS, caso["id"]
        assert caso["sensivel"] or caso["preservar"], caso["id"]
        for trecho in [*caso["sensivel"], *caso["preservar"]]:
            assert trecho in caso["texto"], (caso["id"], trecho)


def test_dataset_cobre_os_tipos_de_dado_pessoal() -> None:
    prefixos = {str(c["id"]).split("-")[1] for c in _casos()}
    assert {"CPF", "CNS", "RG", "NOME", "NASC", "TEL", "EMAIL", "END", "PRES"} <= prefixos


def test_nenhum_dado_sensivel_sobra_e_nada_util_e_perdido() -> None:
    r = pii_runner.avaliar(_casos())
    assert r.vazamentos == [], r.vazamentos
    assert r.perdas == [], r.perdas
    assert r.recall_mascaramento == 1.0
    assert r.taxa_preservacao == 1.0


@pytest.mark.parametrize(
    "texto",
    [
        "receita emitida em 12/03/2026",
        "tomar de 12/12h por 30 dias",
        "consulta marcada para 05/12/2026",
    ],
)
def test_data_que_nao_e_nascimento_e_preservada(texto: str) -> None:
    # A data de emissão alimenta o cálculo de validade da receita.
    assert mascarar_pii(texto) == texto


def test_tipo_data_nascimento_e_reportado() -> None:
    res = PIIMasker().mascarar("DN: 05/11/1949")
    assert "DATA_NASCIMENTO" in res.tipos_detectados
    assert "05/11/1949" not in res.texto_sanitizado


@pytest.mark.parametrize(
    ("texto", "trecho_sensivel"),
    [
        ("paciente: preencher joao silva", "joao silva"),
        ("paciente: assinalar maria souza", "maria souza"),
        ("paciente: preencher com joao silva", "joao silva"),
        ("seu Conselho Joao Silva", "Joao Silva"),
        ("para a Assistência Farmacêutica Joao Silva", "Joao Silva"),
    ],
)
def test_prefixos_de_formulario_ou_tratamento_nao_desabilitam_mascara(
    texto: str, trecho_sensivel: str
) -> None:
    res = PIIMasker().mascarar(texto)
    assert "PATIENT_NAME" in res.tipos_detectados
    assert trecho_sensivel.lower() not in res.texto_sanitizado.lower()
    assert "[PACIENTE_DESIDENTIFICADO_LGPD]" in res.texto_sanitizado


def test_excecao_estrita_de_servico_e_conselho_de_classe_e_preservada() -> None:
    assert (
        PIIMasker().mascarar("Procure seu Conselho de Classe para registro.").texto_sanitizado
        == "Procure seu Conselho de Classe para registro."
    )
    assert (
        PIIMasker().mascarar("Encaminhar para a Assistência Farmacêutica.").texto_sanitizado
        == "Encaminhar para a Assistência Farmacêutica."
    )
