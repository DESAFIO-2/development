"""IP do cliente por cabeçalho da borda (Railway: X-Real-IP) no rate limit.

Sem isso, atrás da borda todo cliente teria o mesmo IP (o do proxy) e o limite
de 5 logins/min valeria para o app inteiro (auditoria A26).
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.protecao import (
    GRUPO_AUTH,
    GRUPO_GERAL,
    GRUPO_PESADO,
    RateLimitMiddleware,
    avisar_proxy_nao_configurado,
)
from app.core.config import Settings

LOGIN = "/api/v1/auth/login"


def _app(cabecalho_ip: str) -> TestClient:
    interno = FastAPI()

    @interno.post(LOGIN)
    def _login() -> dict[str, str]:
        return {"ok": "sim"}

    interno.add_middleware(
        RateLimitMiddleware,
        limites={GRUPO_GERAL: 100, GRUPO_PESADO: 100, GRUPO_AUTH: 1},
        cabecalho_ip=cabecalho_ip,
    )
    return TestClient(interno)


def test_com_cabecalho_cada_cliente_tem_o_proprio_limite() -> None:
    c = _app("X-Real-IP")
    assert c.post(LOGIN, headers={"X-Real-IP": "203.0.113.1"}).status_code == 200
    assert c.post(LOGIN, headers={"X-Real-IP": "203.0.113.1"}).status_code == 429
    # Outra pessoa, mesma conexão do proxy: não é bloqueada pelo erro da primeira.
    assert c.post(LOGIN, headers={"X-Real-IP": "198.51.100.7"}).status_code == 200


def test_sem_cabecalho_configurado_todos_dividem_o_ip_da_conexao() -> None:
    c = _app("")
    assert c.post(LOGIN, headers={"X-Real-IP": "203.0.113.1"}).status_code == 200
    # O cabeçalho é ignorado: o segundo "cliente" cai no mesmo limite.
    assert c.post(LOGIN, headers={"X-Real-IP": "198.51.100.7"}).status_code == 429


def test_cabecalho_ausente_volta_para_o_ip_da_conexao() -> None:
    c = _app("X-Real-IP")
    assert c.post(LOGIN).status_code == 200
    assert c.post(LOGIN).status_code == 429


def test_lista_de_ips_usa_o_primeiro_e_corta_valor_gigante() -> None:
    c = _app("X-Real-IP")
    assert c.post(LOGIN, headers={"X-Real-IP": "203.0.113.9, 10.0.0.1"}).status_code == 200
    assert c.post(LOGIN, headers={"X-Real-IP": "203.0.113.9"}).status_code == 429
    gigante = "a" * 5000
    assert c.post(LOGIN, headers={"X-Real-IP": gigante}).status_code == 200
    assert c.post(LOGIN, headers={"X-Real-IP": gigante[:64]}).status_code == 429


@pytest.mark.parametrize("valor", ["X-Real-IP", "", "x-forwarded-for"])
def test_config_aceita_nome_de_cabecalho(valor: str) -> None:
    assert Settings(cabecalho_ip_cliente=valor).cabecalho_ip_cliente == valor


@pytest.mark.parametrize("valor", ["X Real IP", "X-Real-IP\r\nInjetado", "a:b"])
def test_config_recusa_nome_invalido(valor: str) -> None:
    with pytest.raises(ValueError):
        Settings(cabecalho_ip_cliente=valor)


def test_cabecalho_configurado_dispensa_o_aviso_de_proxy() -> None:
    assert not avisar_proxy_nao_configurado(
        ambiente_local=False, rate_limit_ligado=True, cabecalho_ip_configurado=True, env={}
    )
