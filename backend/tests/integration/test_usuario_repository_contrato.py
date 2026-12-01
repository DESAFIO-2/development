"""Contrato do repositório de usuários: memória e Postgres precisam se comportar igual.

O Postgres só roda com APP_TESTE_DATABASE_URL definido (no CI, um serviço
Postgres efêmero; localmente, `make db-up`). Cada teste usa um schema próprio
e o apaga no fim: nunca toca nas tabelas de uso real.
"""

from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from app.application.autenticacao import UsuarioRepositoryPort
from app.domain.usuario import SessaoRefresh, Usuario
from app.infrastructure.persistence.repositories.usuario_repository import (
    MemoriaUsuarioRepository,
    PostgresUsuarioRepository,
)

DSN_TESTE = os.environ.get("APP_TESTE_DATABASE_URL", "")
AGORA = datetime.now(UTC).replace(microsecond=0)


def _postgres() -> Iterator[PostgresUsuarioRepository]:
    if not DSN_TESTE:
        pytest.skip("APP_TESTE_DATABASE_URL não definido")
    schema = f"teste_{uuid.uuid4().hex[:12]}"
    import psycopg

    with psycopg.connect(DSN_TESTE, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    dsn = f"{DSN_TESTE}{'&' if '?' in DSN_TESTE else '?'}options=-csearch_path%3D{schema}"
    repo = PostgresUsuarioRepository(dsn, min_size=1, max_size=4)
    repo.criar_schema()
    try:
        yield repo
    finally:
        repo.fechar()
        with psycopg.connect(DSN_TESTE, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


@pytest.fixture(params=["memoria", "postgres"])
def repo(request: pytest.FixtureRequest) -> Iterator[UsuarioRepositoryPort]:
    if request.param == "memoria":
        yield MemoriaUsuarioRepository()
    else:
        yield from _postgres()


def _usuario(cpf_hmac: bytes = b"h" * 32) -> Usuario:
    return Usuario(id=uuid.uuid4(), cpf_hmac=cpf_hmac, senha_hash="$argon2id$x", criado_em=AGORA)


def _sessao(usuario_id: uuid.UUID, familia: uuid.UUID, dias: int = 30) -> SessaoRefresh:
    return SessaoRefresh(
        id=uuid.uuid4(),
        usuario_id=usuario_id,
        familia=familia,
        token_hash=uuid.uuid4().bytes * 2,
        expira_em=AGORA + timedelta(days=dias),
    )


def test_rotacoes_concorrentes_revogam_todos_os_sucessores(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    original = _sessao(u.id, uuid.uuid4())
    repo.salvar_sessao(original)
    novos = [_sessao(u.id, original.familia) for _ in range(2)]
    barreira = threading.Barrier(2)

    def trocar(nova: SessaoRefresh) -> bool:
        barreira.wait(timeout=10)
        return repo.trocar_sessao(original.token_hash, nova, AGORA)

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(trocar, novos))
    assert sorted(resultados) == [False, True]
    for nova in novos:
        sessao = repo.buscar_sessao_por_hash(nova.token_hash)
        assert sessao is None or sessao.revogado_em is not None


def test_logout_concorrente_nao_deixa_sucessor(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    original = _sessao(u.id, uuid.uuid4())
    outro_aparelho = _sessao(u.id, uuid.uuid4())
    repo.salvar_sessao(original)
    repo.salvar_sessao(outro_aparelho)
    nova = _sessao(u.id, original.familia)
    barreira = threading.Barrier(2)

    def trocar() -> bool:
        barreira.wait(timeout=10)
        return repo.trocar_sessao(original.token_hash, nova, AGORA)

    def sair() -> None:
        barreira.wait(timeout=10)
        repo.revogar_familia(original.familia, AGORA)

    with ThreadPoolExecutor(max_workers=2) as executor:
        troca, saida = executor.submit(trocar), executor.submit(sair)
        troca.result(timeout=15)
        saida.result(timeout=15)
    atual = repo.buscar_sessao_por_hash(nova.token_hash)
    assert atual is None or atual.revogado_em is not None
    assert repo.buscar_sessao_por_hash(outro_aparelho.token_hash) == outro_aparelho


def test_troca_recusa_token_expirado_e_familia_incorreta(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    original = _sessao(u.id, uuid.uuid4(), dias=1)
    repo.salvar_sessao(original)
    nova = _sessao(u.id, original.familia)
    assert not repo.trocar_sessao(original.token_hash, nova, AGORA + timedelta(days=2))
    assert not repo.trocar_sessao(original.token_hash, _sessao(u.id, uuid.uuid4()), AGORA)
    assert repo.buscar_sessao_por_hash(nova.token_hash) is None
    assert repo.buscar_sessao_por_hash(original.token_hash) == original


def test_criar_e_buscar(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    assert repo.criar(u)
    assert repo.buscar_por_cpf_hmac(u.cpf_hmac) == u
    assert repo.buscar_por_id(u.id) == u
    assert repo.buscar_por_cpf_hmac(b"x" * 32) is None
    assert repo.buscar_por_id(uuid.uuid4()) is None


def test_falha_de_insert_na_rotacao_reverte_consumo_postgres(repo: UsuarioRepositoryPort) -> None:
    if not isinstance(repo, PostgresUsuarioRepository):
        pytest.skip("rollback transacional é contrato específico do PostgreSQL")
    from psycopg.errors import UniqueViolation

    u = _usuario()
    repo.criar(u)
    original = _sessao(u.id, uuid.uuid4())
    repo.salvar_sessao(original)
    # ID duplicado força erro depois do UPDATE: a transação precisa voltar inteira.
    with pytest.raises(UniqueViolation):
        repo.trocar_sessao(original.token_hash, original, AGORA)
    assert repo.buscar_sessao_por_hash(original.token_hash) == original


def test_cpf_duplicado_devolve_false(repo: UsuarioRepositoryPort) -> None:
    assert repo.criar(_usuario())
    assert not repo.criar(_usuario())


def test_falhas_bloqueiam_no_maximo_e_zeram(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    ate = AGORA + timedelta(minutes=15)
    repo.registrar_falha(u.id, max_tentativas=3, bloquear_ate=ate)
    repo.registrar_falha(u.id, max_tentativas=3, bloquear_ate=ate)
    atual = repo.buscar_por_id(u.id)
    assert atual is not None and atual.tentativas_falhas == 2 and atual.bloqueado_ate is None
    repo.registrar_falha(u.id, max_tentativas=3, bloquear_ate=ate)
    atual = repo.buscar_por_id(u.id)
    assert atual is not None and atual.tentativas_falhas == 0 and atual.bloqueado_ate == ate
    repo.zerar_falhas(u.id)
    atual = repo.buscar_por_id(u.id)
    assert atual is not None and atual.bloqueado_ate is None


def test_falhas_simultaneas_nao_se_perdem(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    ate = AGORA + timedelta(minutes=15)
    threads = [
        threading.Thread(
            target=repo.registrar_falha,
            args=(u.id,),
            kwargs={"max_tentativas": 100, "bloquear_ate": ate},
        )
        for _ in range(20)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    atual = repo.buscar_por_id(u.id)
    assert atual is not None and atual.tentativas_falhas == 20


def test_atualizar_senha_hash(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    repo.atualizar_senha_hash(u.id, "$argon2id$novo")
    atual = repo.buscar_por_id(u.id)
    assert atual is not None and atual.senha_hash == "$argon2id$novo"


def test_sessao_revoga_uma_vez_so(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    s = _sessao(u.id, uuid.uuid4())
    repo.salvar_sessao(s)
    assert repo.buscar_sessao_por_hash(s.token_hash) == s
    assert repo.revogar_sessao(s.id, AGORA)
    assert not repo.revogar_sessao(s.id, AGORA)
    revogada = repo.buscar_sessao_por_hash(s.token_hash)
    assert revogada is not None and revogada.revogado_em == AGORA


def test_revogacao_simultanea_so_um_vence(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    s = _sessao(u.id, uuid.uuid4())
    repo.salvar_sessao(s)
    resultados: list[bool] = []
    lock = threading.Lock()

    def tentar() -> None:
        r = repo.revogar_sessao(s.id, AGORA)
        with lock:
            resultados.append(r)

    threads = [threading.Thread(target=tentar) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert resultados.count(True) == 1


def test_revogar_familia_so_afeta_a_familia(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    repo.criar(u)
    familia, outra = uuid.uuid4(), uuid.uuid4()
    a, b, c = _sessao(u.id, familia), _sessao(u.id, familia), _sessao(u.id, outra)
    for s in (a, b, c):
        repo.salvar_sessao(s)
    repo.revogar_familia(familia, AGORA)
    assert all(
        (x := repo.buscar_sessao_por_hash(s.token_hash)) is not None and x.revogado_em
        for s in (a, b)
    )
    restante = repo.buscar_sessao_por_hash(c.token_hash)
    assert restante is not None and restante.revogado_em is None


def test_registrar_e_revogar_consentimento_lgpd(repo: UsuarioRepositoryPort) -> None:
    u = _usuario()
    assert repo.criar(u)
    aceito = repo.registrar_consentimento(
        u.id,
        termo_versao="2026-12-01-v1",
        consentido_em=AGORA,
        consentimento_ia=True,
        revogado_em=None,
    )
    assert aceito is not None
    assert aceito.termo_versao == "2026-12-01-v1"
    assert aceito.consentido_em == AGORA
    assert aceito.consentimento_ia is True
    assert aceito.consentimento_revogado_em is None

    revogado_em = AGORA + timedelta(minutes=5)
    revogado = repo.registrar_consentimento(
        u.id,
        termo_versao="2026-12-01-v1",
        consentido_em=AGORA,
        consentimento_ia=False,
        revogado_em=revogado_em,
    )
    assert revogado is not None
    assert revogado.consentimento_ia is False
    assert revogado.consentimento_revogado_em == revogado_em
