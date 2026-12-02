import threading

from fastapi import APIRouter, HTTPException
from psycopg import InterfaceError, OperationalError
from psycopg_pool import PoolClosed, PoolTimeout, TooManyRequests
from pydantic import BaseModel

from app.api.autenticacao import obter_servico
from app.api.schemas.erro import SERVICO_INDISPONIVEL
from app.application.autenticacao import RepositorioIndisponivel
from app.container import get_services
from app.core.config import settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: str
    version: str
    environment: str
    checks: dict[str, str]


def _verificar_corpus() -> None:
    try:
        services = get_services()
        if (
            not services.medication_repo.listar_todos()
            or not services.chunk_repo.listar_todos()
            or not services.evidence_chunk_repo.listar_todos()
        ):
            raise ValueError("Corpus indisponível")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Corpus não carregado") from exc


@router.get("/health", response_model=HealthResponse, responses=SERVICO_INDISPONIVEL)
def health() -> HealthResponse:
    """Usado pelo Docker e pelo deploy para checar integridade do processo e do corpus."""
    _verificar_corpus()
    return HealthResponse(status="ok", version=settings.version, environment=settings.environment)


def _consultar_autenticacao() -> bool:
    try:
        obter_servico().verificar_disponibilidade(timeout=1.5)
    except (
        HTTPException,
        RepositorioIndisponivel,
        OperationalError,
        InterfaceError,
        PoolTimeout,
        PoolClosed,
        TooManyRequests,
        TimeoutError,
        ConnectionError,
    ):
        return False
    return True


# `/ready` fica fora do rate limit (sondas do orquestrador), mas cada verificação
# ocupa uma conexão do pool de autenticação (max_size=10). Uma verificação por vez:
# chamadas simultâneas reaproveitam o último resultado em vez de abrir conexões,
# então uma enxurrada de GET /ready não tira login/refresh do ar. Chamadas em
# sequência continuam verificando o banco de verdade.
_verificacao_em_curso = threading.Lock()
_ultimo_resultado = False


def _autenticacao_pronta() -> bool:
    global _ultimo_resultado
    if not _verificacao_em_curso.acquire(blocking=False):
        return _ultimo_resultado
    try:
        _ultimo_resultado = _consultar_autenticacao()
        return _ultimo_resultado
    finally:
        _verificacao_em_curso.release()


@router.get("/ready", response_model=ReadinessResponse, responses=SERVICO_INDISPONIVEL)
def ready() -> ReadinessResponse:
    """Readiness operacional: verifica corpus e conectividade com a persistência de autenticação."""
    _verificar_corpus()
    if not _autenticacao_pronta():
        raise HTTPException(status_code=503, detail="Serviço não pronto.")
    return ReadinessResponse(
        status="ok",
        version=settings.version,
        environment=settings.environment,
        checks={"corpus": "ok", "autenticacao": "ok"},
    )
