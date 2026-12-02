"""Erro 500 inesperado: o log diz onde falhou, sem vazar a mensagem da exceção."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import autenticacao as mod_auth
from app.main import app

CPF = "529.982.247-25"
SENHA = "girassol-azul-42"
SEGREDO = "bug-com-cpf-52998224725"


def _falha_de_programacao(*_args: object, **_kwargs: object) -> Any:
    raise RuntimeError(SEGREDO)


def test_log_do_500_tem_local_da_falha_e_nao_tem_a_mensagem(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        monkeypatch.setattr(
            mod_auth.obter_servico().repo, "buscar_por_cpf_hmac", _falha_de_programacao
        )
        with caplog.at_level("ERROR", logger="app.http"):
            resp = client.post("/api/v1/auth/login", json={"cpf": CPF, "senha": SENHA})

    assert resp.status_code == 500
    registros = [r for r in caplog.records if r.getMessage() == "erro interno nao tratado"]
    assert len(registros) == 1
    registro = registros[0]
    onde: list[str] = registro.__dict__["onde"]
    # O último quadro aponta a função que levantou o erro, com arquivo e linha.
    assert onde and "_falha_de_programacao" in onde[-1]
    assert "test_log_erro_interno.py:" in onde[-1]
    # Nada da mensagem (que pode ter dado pessoal) vai para o log.
    texto = repr(registro.__dict__)
    assert SEGREDO not in texto
    assert "52998224725" not in texto
    assert registro.exc_info is None
