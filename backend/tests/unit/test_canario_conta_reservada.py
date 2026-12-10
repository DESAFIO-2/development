"""O canário usa só a conta reservada: nunca cria conta e nunca deixa a IA externa ligada."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from evals.runners import canario_producao


def test_sem_conta_reservada_o_canario_nao_roda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANARIO_CPF", raising=False)
    monkeypatch.delenv("CANARIO_SENHA", raising=False)
    chamadas: list[str] = []

    def registrar(request: httpx.Request) -> httpx.Response:
        chamadas.append(request.url.path)
        return httpx.Response(200, json={})

    def fake_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(registrar)
        return real_client(*args, **kwargs)

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", fake_client)

    with pytest.raises(canario_producao.ContaCanarioAusente):
        canario_producao.executar_canario(base_url="https://x.local", out_dir=tmp_path)
    assert chamadas == [], "sem conta não pode nem tocar a API"


def test_conta_lida_do_ambiente_e_nao_aparece_em_texto() -> None:
    conta = canario_producao.conta_do_ambiente(
        {"CANARIO_CPF": "11144477735", "CANARIO_SENHA": "segredo-do-canario"}
    )
    assert conta.cpf == "11144477735"
    assert "11144477735" not in repr(conta)
    assert "segredo-do-canario" not in repr(conta)


def test_falha_no_meio_ainda_desliga_a_ia_externa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    escopos: list[bool] = []
    caminhos: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        caminhos.append(request.url.path)
        if request.url.path in {"/health", "/ready"}:
            return httpx.Response(200, json={"status": "ok", "environment": "producao"})
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.url.path == "/api/v1/auth/consentimento":
            import json

            escopos.append(bool(json.loads(request.content)["escopo_ia_externa"]))
            return httpx.Response(200, json={})
        if request.url.path == "/api/v1/agents/orchestrate":
            return httpx.Response(500, json={"detail": "falha simulada"})
        raise AssertionError(request.url.path)

    real_client = httpx.Client

    def fake_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)

    with pytest.raises(httpx.HTTPStatusError):
        canario_producao.executar_canario(
            base_url="https://x.local",
            out_dir=tmp_path,
            intervalo_segundos=0.0,
            conta=canario_producao.ContaCanario(cpf="11144477735", senha="s"),
        )
    assert "/api/v1/auth/cadastro" not in caminhos
    assert escopos[-1] is False, "a conta não pode ficar com IA externa ligada"
