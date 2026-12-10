"""Métricas operacionais fora do local: só com o token da equipe, além do login."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from app.main import app

ROTA = "/api/v1/observability/metrics"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as cliente:
        yield cliente


def test_fora_do_local_sem_token_configurado_a_rota_fica_fechada(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "environment", "producao")
    monkeypatch.setattr(settings, "observabilidade_token", SecretStr(""))
    resp = client.get(ROTA, headers={"X-Observabilidade-Token": "qualquer"})
    assert resp.status_code == 404


def test_fora_do_local_exige_o_token_certo(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "environment", "producao")
    monkeypatch.setattr(settings, "observabilidade_token", SecretStr("token-da-equipe-123"))

    assert client.get(ROTA).status_code == 404
    assert client.get(ROTA, headers={"X-Observabilidade-Token": "errado"}).status_code == 404
    certo = client.get(ROTA, headers={"X-Observabilidade-Token": "token-da-equipe-123"})
    assert certo.status_code == 200
    assert "orchestrate_total" in certo.json()


def test_no_local_continua_aberta_para_desenvolvimento(client: TestClient) -> None:
    assert settings.ambiente_local
    assert client.get(ROTA).status_code == 200
