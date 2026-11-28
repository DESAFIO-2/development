"""Reprodução coordenada da janela entre consumo e emissão de refresh."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event, current_thread, main_thread
from uuid import UUID

import pytest
from argon2 import PasswordHasher

from app.application.autenticacao import (
    AutenticacaoService,
    ConfigAutenticacao,
    CredenciaisInvalidas,
    Tokens,
)
from app.infrastructure.persistence.repositories.usuario_repository import MemoriaUsuarioRepository


@pytest.mark.parametrize("acao", ["reuso", "logout"])
def test_revogacao_nao_deixa_sucessor_ativo(monkeypatch: pytest.MonkeyPatch, acao: str) -> None:
    repo = MemoriaUsuarioRepository()
    config = ConfigAutenticacao(
        jwt_secret=b"s" * 32,
        cpf_pepper=b"p" * 32,
        issuer="teste",
        audience="teste",
        access_ttl=timedelta(minutes=15),
        refresh_ttl=timedelta(days=30),
        max_tentativas=5,
        bloqueio=timedelta(minutes=15),
    )
    service = AutenticacaoService(
        repo, config, hasher=PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
    )
    initial = service.cadastrar("52998224725", "senha-teste-42")
    consumido, continuar = Event(), Event()
    original = service._emitir

    def emitir_pausado(usuario_id: UUID, *, familia: UUID, anterior: bytes | None = None) -> Tokens:
        if current_thread() is not main_thread():
            consumido.set()
            assert continuar.wait(5), "coordenador não liberou emissão"
        return original(usuario_id, familia=familia, anterior=anterior)

    monkeypatch.setattr(service, "_emitir", emitir_pausado)
    novo = None
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(service.renovar, initial.refresh_token)
        try:
            assert consumido.wait(5), "consumo não observado"
            if acao == "logout":
                service.sair(initial.refresh_token)
            else:
                novo = service.renovar(initial.refresh_token)
        finally:
            continuar.set()
        with pytest.raises(CredenciaisInvalidas):
            future.result(timeout=5)
    if novo is not None:
        with pytest.raises(CredenciaisInvalidas):
            service.renovar(novo.refresh_token)
