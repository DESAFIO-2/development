"""Regressões da estabilização (PR 1): A1, M1 (503/500), M2 (/ready) e B1 (manifesto)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from app.api import autenticacao as mod_auth
from app.api.middleware import CABECALHOS_SEGURANCA
from app.api.routes import multimodal as mod_multi
from app.application.autenticacao import RepositorioIndisponivel
from app.main import app

CPF = "529.982.247-25"
SENHA = "girassol-azul-42"
RAIZ = Path(__file__).resolve().parents[3]


def _assert_cabecalhos_seguros(resp: Any) -> None:
    assert len(resp.headers["X-Request-ID"]) == 32
    for nome, valor in CABECALHOS_SEGURANCA.items():
        assert resp.headers[nome] == valor


def test_multimodal_consentimento_nao_bloqueia_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    iniciou = threading.Event()
    liberado = threading.Event()
    thread_consentimento: list[int] = []

    def consentimento_lento(usuario_id: object) -> bool:
        thread_consentimento.append(threading.get_ident())
        iniciou.set()
        assert liberado.wait(timeout=2.0)
        return False

    monkeypatch.setattr(mod_multi, "consentimento_ia_externa_ativo", consentimento_lento)

    async def executar() -> None:
        thread_loop = threading.get_ident()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                task_multi = asyncio.create_task(
                    client.post(
                        "/api/v1/agents/multimodal",
                        data={"pergunta_adicional": "Onde retiro losartana?"},
                    )
                )
                assert await asyncio.to_thread(iniciou.wait, 2.0)
                resp_health = await client.get("/health")
                assert resp_health.status_code == 200
                assert not task_multi.done()
                liberado.set()
                resp_multi = await task_multi
                assert resp_multi.status_code == 200
        assert thread_consentimento and thread_consentimento[0] != thread_loop

    asyncio.run(executar())


@pytest.mark.parametrize(
    "erro_factory",
    [
        lambda: OperationalError("postgresql://user:segredo_dsn@10.0.0.1/db down"),
        lambda: RepositorioIndisponivel("segredo_pool_esgotado"),
    ],
)
def test_falha_operacional_auth_retorna_503_sanitizado_com_cabecalhos(
    monkeypatch: pytest.MonkeyPatch,
    erro_factory: Any,
) -> None:
    with TestClient(app) as client:
        cadastro = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": SENHA})
        assert cadastro.status_code == 201
        tokens = cadastro.json()
        repo = mod_auth.obter_servico().repo

        def quebrar(*_args: object, **_kwargs: object) -> Any:
            raise erro_factory()

        monkeypatch.setattr(repo, "buscar_por_cpf_hmac", quebrar)
        monkeypatch.setattr(repo, "buscar_sessao_por_hash", quebrar)
        monkeypatch.setattr(repo, "buscar_por_id", quebrar)

        chamadas = [
            client.post("/api/v1/auth/login", json={"cpf": CPF, "senha": SENHA}),
            client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}),
            client.get(
                "/api/v1/auth/consentimento",
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            ),
        ]
        for resp in chamadas:
            assert resp.status_code == 503
            assert resp.json() == {
                "detail": "Serviço de autenticação temporariamente indisponível."
            }
            assert "segredo" not in resp.text
            assert "postgresql://" not in resp.text
            _assert_cabecalhos_seguros(resp)


def test_erro_interno_inesperado_retorna_500_sanitizado_com_cabecalhos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        repo = mod_auth.obter_servico().repo

        def bug_programacao(*_args: object, **_kwargs: object) -> Any:
            raise RuntimeError("bug-programacao-segredo")

        monkeypatch.setattr(repo, "buscar_por_cpf_hmac", bug_programacao)
        resp = client.post("/api/v1/auth/login", json={"cpf": CPF, "senha": SENHA})

        assert resp.status_code == 500
        assert resp.json() == {"detail": "Erro interno do servidor."}
        assert "bug-programacao-segredo" not in resp.text
        _assert_cabecalhos_seguros(resp)


def test_health_e_ready_separam_liveness_e_readiness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app) as client:
        ok_health = client.get("/health")
        assert ok_health.status_code == 200

        ok_ready = client.get("/ready")
        assert ok_ready.status_code == 200
        assert ok_ready.json()["checks"] == {"corpus": "ok", "autenticacao": "ok"}

        repo = mod_auth.obter_servico().repo

        def banco_fora(*, timeout: float = 1.5) -> None:
            raise RepositorioIndisponivel("dsn-secreto-indisponivel")

        monkeypatch.setattr(repo, "verificar_disponibilidade", banco_fora)

        liveness_mantida = client.get("/health")
        assert liveness_mantida.status_code == 200

        readiness_falha = client.get("/ready")
        assert readiness_falha.status_code == 503
        assert readiness_falha.json() == {"detail": "Serviço não pronto."}
        assert "dsn-secreto" not in readiness_falha.text
        _assert_cabecalhos_seguros(readiness_falha)


def test_openapi_documenta_503_nas_rotas_dependentes() -> None:
    paths = app.openapi()["paths"]
    esperadas = [
        ("/ready", "get"),
        ("/api/v1/auth/cadastro", "post"),
        ("/api/v1/auth/login", "post"),
        ("/api/v1/auth/refresh", "post"),
        ("/api/v1/auth/sair", "post"),
        ("/api/v1/auth/eu", "get"),
        ("/api/v1/auth/consentimento", "get"),
        ("/api/v1/auth/consentimento", "put"),
        ("/api/v1/pharmacies/nearby", "get"),
        ("/api/v1/ceaf-stock", "get"),
    ]
    for rota, metodo in esperadas:
        assert "503" in paths[rota][metodo]["responses"], (rota, metodo)


def test_manifestos_ceaf_preservam_historico_e_identificam_atual() -> None:
    historico = json.loads(
        (RAIZ / "data/manifests/ceaf_snapshot_source.json").read_text(encoding="utf-8")
    )
    atual = json.loads(
        (RAIZ / "data/manifests/ceaf_snapshot_current.json").read_text(encoding="utf-8")
    )
    sha_real = hashlib.sha256(
        (RAIZ / "data/processed/ceaf_live_stock.json").read_bytes()
    ).hexdigest()

    assert historico["historical_record"] is True
    assert historico["sha256"] == "20c9c563f46c98284ada1eb23793274e7ccc8c4f6d5f7f0320c8d9def8521371"
    assert atual["sha256"] == sha_real
    assert atual["consumer_endpoint"] == "GET /api/v1/ceaf-stock"
