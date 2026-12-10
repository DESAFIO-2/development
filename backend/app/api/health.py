import hmac
import threading
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from psycopg import InterfaceError, OperationalError
from psycopg_pool import PoolClosed, PoolTimeout, TooManyRequests
from pydantic import BaseModel

from app.api.autenticacao import ROTA_COM_LOGIN, obter_servico
from app.api.schemas.erro import ROTA_PROTEGIDA, SERVICO_INDISPONIVEL
from app.application.autenticacao import RepositorioIndisponivel
from app.container import get_services
from app.core.config import settings
from app.core.runtime_metrics import RuntimeMetricsResponse, get_runtime_metrics_snapshot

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
# Antes da primeira verificação terminar não há resultado para reaproveitar: quem chega
# nessa hora espera a verificação em curso (limitada ao timeout do banco + folga) em vez
# de responder 503 com o serviço saudável.
_verificacao_em_curso = threading.Lock()
_ultimo_resultado: bool | None = None
_ESPERA_PRIMEIRA_VERIFICACAO_S = 2.0


def _autenticacao_pronta() -> bool:
    global _ultimo_resultado
    if not _verificacao_em_curso.acquire(blocking=False):
        if _ultimo_resultado is None and _verificacao_em_curso.acquire(
            timeout=_ESPERA_PRIMEIRA_VERIFICACAO_S
        ):
            _verificacao_em_curso.release()
        return bool(_ultimo_resultado)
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


@router.get(
    "/api/v1/observability/metrics",
    response_model=RuntimeMetricsResponse,
    responses=ROTA_PROTEGIDA,
    dependencies=ROTA_COM_LOGIN,
)
def observability_metrics(
    x_observabilidade_token: Annotated[str | None, Header()] = None,
) -> RuntimeMetricsResponse:
    """Métricas agregadas de latência, fallback, drift de estoque e alertas (zero PII).

    Fora do local exige, além do login, o cabeçalho `X-Observabilidade-Token` igual a
    `APP_OBSERVABILIDADE_TOKEN`. Sem o token configurado a rota fica fechada. Responde
    404 (e não 403) para não anunciar a rota a quem não é da equipe.
    """
    if not settings.ambiente_local:
        esperado = settings.observabilidade_token.get_secret_value()
        recebido = x_observabilidade_token or ""
        if not esperado or not hmac.compare_digest(recebido.encode(), esperado.encode()):
            raise HTTPException(status_code=404, detail="Not Found")
    ceaf_stale: bool | None = None
    ubs_stale: bool | None = None
    try:
        services = get_services()
        if services.pharmacy_stock_repo is not None:
            ceaf_stale = services.pharmacy_stock_repo.query_ceaf_stock(q="", limite=1).stale_warning
        if services.ubs_stock_repo is not None:
            ubs_stale = services.ubs_stock_repo.query(
                q="", codigo_produto="", cnes="", limite=1
            ).stale_warning
    except Exception:
        ceaf_stale = None
        ubs_stale = None
    return get_runtime_metrics_snapshot(
        ceaf_stale_warning=ceaf_stale,
        ubs_stale_warning=ubs_stale,
    )
