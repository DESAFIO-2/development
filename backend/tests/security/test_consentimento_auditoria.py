"""Trilha de auditoria do consentimento LGPD (A05): datas não são reescritas sem motivo."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.domain.usuario import VERSAO_TERMO_LGPD
from app.main import app

CPF = "529.982.247-25"
SENHA = "girassol-azul-42"
ROTA = "/api/v1/auth/consentimento"


@pytest.fixture
def client() -> Iterator[TestClient]:
    # Um client por teste: o lifespan cria um repositório em memória novo a cada vez.
    with TestClient(app) as cliente:
        yield cliente


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _cadastrar(
    client: TestClient, consentimento: dict[str, object] | None = None
) -> dict[str, str]:
    corpo: dict[str, object] = {"cpf": CPF, "senha": SENHA}
    if consentimento is not None:
        corpo["consentimento"] = consentimento
    r = client.post("/api/v1/auth/cadastro", json=corpo)
    assert r.status_code == 201, r.text
    return _bearer(r.json()["access_token"])


def test_mudar_so_o_escopo_de_ia_preserva_a_data_do_aceite(client: TestClient) -> None:
    headers = _cadastrar(client, {"versao_termo": VERSAO_TERMO_LGPD, "aceito": True})
    aceito_em = client.get(ROTA, headers=headers).json()["consentido_em"]
    assert aceito_em is not None

    ligado = client.put(
        ROTA,
        headers=headers,
        json={"versao_termo": VERSAO_TERMO_LGPD, "aceito": True, "escopo_ia_externa": True},
    ).json()
    assert ligado["escopo_ia_externa"] is True
    assert ligado["consentido_em"] == aceito_em


def test_revogar_de_novo_nao_reescreve_a_data_da_revogacao(client: TestClient) -> None:
    headers = _cadastrar(client, {"versao_termo": VERSAO_TERMO_LGPD, "aceito": True})
    revogar = {"versao_termo": VERSAO_TERMO_LGPD, "aceito": False}

    primeira = client.put(ROTA, headers=headers, json=revogar).json()
    segunda = client.put(ROTA, headers=headers, json=revogar).json()

    assert primeira["revogado_em"] is not None
    assert segunda["revogado_em"] == primeira["revogado_em"]


def test_aceitar_depois_de_revogar_e_um_aceite_novo(client: TestClient) -> None:
    headers = _cadastrar(client, {"versao_termo": VERSAO_TERMO_LGPD, "aceito": True})
    aceito_em = client.get(ROTA, headers=headers).json()["consentido_em"]
    client.put(ROTA, headers=headers, json={"versao_termo": VERSAO_TERMO_LGPD, "aceito": False})

    novo = client.put(
        ROTA, headers=headers, json={"versao_termo": VERSAO_TERMO_LGPD, "aceito": True}
    ).json()
    assert novo["ativo"] is True
    assert novo["revogado_em"] is None
    assert novo["consentido_em"] != aceito_em


def test_revogar_sem_aceite_nao_cria_registro(client: TestClient) -> None:
    headers = _cadastrar(client)
    r = client.put(ROTA, headers=headers, json={"versao_termo": VERSAO_TERMO_LGPD, "aceito": False})
    assert r.status_code == 200
    dados = r.json()
    assert dados["registrado"] is False
    assert dados["versao_termo"] is None
    assert dados["revogado_em"] is None
