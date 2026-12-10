"""Q-LLM v2: prompt com o contrato do Estágio 3; a falha de schema diz o campo, não o valor."""

from __future__ import annotations

import json
import logging
from typing import Any, get_args

import pytest

from app.application.agents import ResolutionStatusContract
from app.application.ports import GenerationResultDTO
from app.domain.stock_dates import StockStatusCode
from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS, PROMPTS
from app.seguranca.saida import validar_sintese_4_estagios

PROMPT = PROMPTS[PROMPT_VERSION_QLLM_BLOCOS]


def test_versao_nova_do_prompt() -> None:
    assert PROMPT_VERSION_QLLM_BLOCOS == "fase2-qllm-v2"


@pytest.mark.parametrize("valor", [*get_args(ResolutionStatusContract), *get_args(StockStatusCode)])
def test_prompt_lista_todos_os_valores_fechados_do_schema(valor: str) -> None:
    assert valor in PROMPT


def test_prompt_avisa_os_limites_de_tamanho() -> None:
    assert "500 caracteres" in PROMPT
    assert "25 claims" in PROMPT


def _resultado(payload: dict[str, Any]) -> GenerationResultDTO:
    return GenerationResultDTO(
        text=json.dumps(payload, ensure_ascii=False),
        provider="stub",
        model_name="stub",
        grounded=True,
        execution_kind="llm",
        finish_reason="stop",
    )


def test_falha_de_schema_aponta_o_campo_sem_vazar_o_texto(
    caplog: pytest.LogCaptureFixture,
) -> None:
    segredo = "TEXTO-GERADO-QUE-NAO-PODE-IR-PARA-O-LOG"
    payload: dict[str, Any] = {
        "direct_answer": "Confira.",
        "claims": [
            {
                "block_id": "BLK-2-NORMAS",
                "statement": segredo + " " + "x" * 700,
                "stock_status": "COM ESTOQUE",
            }
        ],
        "glossary_terms": [],
    }
    with caplog.at_level(logging.WARNING, logger="app.seguranca"):
        resultado = validar_sintese_4_estagios(
            _resultado(payload), blocos=[], provenance=None, input_conflict=False
        )
    assert not resultado.aprovada
    assert resultado.estagio_falha == 3
    assert resultado.motivos[0] == "ESTAGIO3_SCHEMA_PYDANTIC"
    assert "claims.*.statement:string_too_long" in resultado.motivos
    assert "claims.*.stock_status:literal_error" in resultado.motivos
    registros = [r for r in caplog.records if r.getMessage() == "estagio3_schema_pydantic"]
    assert registros
    assert segredo not in repr(registros[0].__dict__)
    assert all(segredo not in m for m in resultado.motivos)
