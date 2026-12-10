"""GET /ready fora do rate limit não pode esgotar o pool de conexões da autenticação."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app.api import health


class _BancoLento:
    def __init__(self) -> None:
        self.ativas = 0
        self.pico = 0
        self.chamadas = 0
        self._trava = threading.Lock()

    def verificar_disponibilidade(self, *, timeout: float = 1.5) -> None:
        with self._trava:
            self.ativas += 1
            self.chamadas += 1
            self.pico = max(self.pico, self.ativas)
        time.sleep(0.2)
        with self._trava:
            self.ativas -= 1


def test_enxurrada_de_ready_usa_no_maximo_uma_conexao(monkeypatch: pytest.MonkeyPatch) -> None:
    banco = _BancoLento()
    monkeypatch.setattr(health, "obter_servico", lambda: banco)
    monkeypatch.setattr(health, "_verificar_corpus", lambda: None)
    # Última verificação conhecida: banco ok (raising=False: só existe com a correção).
    monkeypatch.setattr(health, "_ultimo_resultado", True, raising=False)

    def chamar() -> int:
        try:
            health.ready()
        except HTTPException as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(max_workers=20) as pool:
        status = list(pool.map(lambda _: chamar(), range(20)))

    assert banco.pico == 1
    assert banco.chamadas < 20
    assert set(status) == {200}


def test_sondas_simultaneas_antes_da_primeira_verificacao_nao_dao_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Início do processo: ainda não há resultado. A sonda que chega durante a primeira
    # verificação espera por ela em vez de responder 503 com o banco saudável.
    banco = _BancoLento()
    monkeypatch.setattr(health, "obter_servico", lambda: banco)
    monkeypatch.setattr(health, "_verificar_corpus", lambda: None)
    monkeypatch.setattr(health, "_ultimo_resultado", None)

    def chamar() -> int:
        try:
            health.ready()
        except HTTPException as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(max_workers=5) as pool:
        status = list(pool.map(lambda _: chamar(), range(5)))

    assert set(status) == {200}
    assert banco.pico == 1


def test_chamadas_em_sequencia_verificam_o_banco_de_novo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    respostas = iter([None, ConnectionError("fora")])

    class _Banco:
        def verificar_disponibilidade(self, *, timeout: float = 1.5) -> None:
            erro = next(respostas)
            if erro:
                raise erro

    monkeypatch.setattr(health, "obter_servico", _Banco)
    monkeypatch.setattr(health, "_verificar_corpus", lambda: None)

    assert health.ready().status == "ok"
    with pytest.raises(HTTPException) as exc:
        health.ready()
    assert exc.value.status_code == 503
