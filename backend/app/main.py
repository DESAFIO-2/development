import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg import InterfaceError, OperationalError
from psycopg_pool import PoolClosed, PoolTimeout, TooManyRequests
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.autenticacao import configurar as configurar_auth
from app.api.autenticacao import construir_autenticacao
from app.api.autenticacao import router as auth_router
from app.api.health import router as health_router
from app.api.middleware import aplicar_cabecalhos_seguranca, registrar_requisicao
from app.api.protecao import (
    GRUPO_AUTH,
    GRUPO_CEP,
    GRUPO_GERAL,
    GRUPO_PESADO,
    LimiteCorpoMiddleware,
    RateLimitMiddleware,
    avisar_proxy_nao_configurado,
)
from app.api.routes.agents import router as agents_router
from app.api.routes.locations import router as locations_router
from app.api.routes.multimodal import router as multimodal_router
from app.api.routes.pharmacies import router as pharmacies_router
from app.api.routes.prescriptions import router as prescriptions_router
from app.api.schemas.erro import ErroDTO, erros_validacao_seguros
from app.application.autenticacao import RepositorioIndisponivel
from app.application.pharmacy_stock import SnapshotIndisponivelError
from app.container import build_services, set_services
from app.core.config import settings
from app.core.logs import configurar_logs
from app.core.telemetry import instalar_redacao_de_query
from app.infrastructure.persistence.repositories.usuario_repository import (
    PostgresUsuarioRepository,
)

configurar_logs(settings.log_level)
logger = logging.getLogger("app.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Carrega o catálogo e o índice lexical uma única vez na subida da API."""
    # O FastAPI configura o provider de traces antes deste lifespan; o filtro entra
    # já na primeira requisição e tira localização e busca de remédio dos traces.
    instalar_redacao_de_query()
    avisar_proxy_nao_configurado(
        ambiente_local=settings.ambiente_local,
        rate_limit_ligado=settings.rate_limit_ligado,
        cabecalho_ip_configurado=bool(settings.cabecalho_ip_cliente),
    )
    services = build_services()
    app.state.services = services
    set_services(services)
    # Falha na subida (e não na primeira requisição) se faltar banco ou segredo fora do local.
    auth_service, auth_repo = construir_autenticacao(settings)
    configurar_auth(auth_service, exigida=settings.auth_exigida)
    try:
        yield
    finally:
        configurar_auth(None, exigida=settings.auth_exigida)
        if isinstance(auth_repo, PostgresUsuarioRepository):
            auth_repo.fechar()
        set_services(None)


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    lifespan=lifespan,
    # Fora do local, sem Swagger/ReDoc/OpenAPI públicos: não entrega o mapa da API.
    docs_url="/docs" if settings.docs_expostos else None,
    redoc_url="/redoc" if settings.docs_expostos else None,
    openapi_url="/openapi.json" if settings.docs_expostos else None,
    responses={422: {"model": ErroDTO, "description": "Entrada inválida"}},
)


@app.exception_handler(RepositorioIndisponivel)
@app.exception_handler(OperationalError)
@app.exception_handler(InterfaceError)
@app.exception_handler(PoolTimeout)
@app.exception_handler(PoolClosed)
@app.exception_handler(TooManyRequests)
async def erro_banco_autenticacao(request: Request, exc: Exception) -> JSONResponse:
    """Falha operacional conhecida do Postgres/pool: 503 sanitizado sem vazar DSN."""
    rota = getattr(request.scope.get("route"), "path", "desconhecida")
    logger.warning(
        "dependencia de autenticacao indisponivel",
        extra={"rota": rota, "erro_tipo": type(exc).__name__},
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Serviço de autenticação temporariamente indisponível."},
    )


@app.exception_handler(SnapshotIndisponivelError)
async def erro_snapshot_indisponivel(
    request: Request, exc: SnapshotIndisponivelError
) -> JSONResponse:
    """Snapshot local de farmácias ou estoque CEAF ausente ou inválido: 503 sanitizado."""
    rota = getattr(request.scope.get("route"), "path", "desconhecida")
    logger.warning(
        "snapshot local indisponivel",
        extra={"rota": rota, "erro_tipo": type(exc).__name__},
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Base local de farmácias ou estoque temporariamente indisponível."},
    )


@app.exception_handler(RequestValidationError)
async def erro_validacao_seguro(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Não serializa input, contexto, mensagens ou chaves arbitrárias do usuário."""
    return JSONResponse(
        status_code=422,
        content={"detail": erros_validacao_seguros(exc.errors())},
    )


def _metodos_permitidos(rota_molde: str) -> list[str]:
    """Combina métodos de todas as rotas que compartilham o mesmo molde de caminho."""
    metodos: set[str] = set()
    pilha: list[tuple[object, str]] = [(rota, "") for rota in app.routes]
    while pilha:
        item, prefixo = pilha.pop()
        subrouter = getattr(item, "original_router", None)
        if subrouter is not None:
            ctx = getattr(item, "include_context", None)
            subprefixo = prefixo + getattr(ctx, "prefix", "")
            pilha.extend((sr, subprefixo) for sr in getattr(subrouter, "routes", ()))
            continue
        subrotas = getattr(item, "routes", None)
        if subrotas is not None:
            pilha.extend((sr, prefixo) for sr in subrotas)
            continue
        caminho = getattr(item, "path", None)
        if isinstance(caminho, str) and f"{prefixo}{caminho}" == rota_molde:
            metodos.update(getattr(item, "methods", ()))
    return sorted(metodos)


@app.exception_handler(StarletteHTTPException)
async def http_exception_com_allow_completo(
    request: Request, exc: StarletteHTTPException
) -> Response:
    """Garante cabeçalho Allow com todos os métodos do recurso em 405 (ST205)."""
    if exc.status_code == status.HTTP_405_METHOD_NOT_ALLOWED:
        rota_molde = getattr(request.scope.get("route"), "path", None)
        if isinstance(rota_molde, str):
            metodos = _metodos_permitidos(rota_molde)
            if metodos:
                cabecalhos = dict(exc.headers or {})
                cabecalhos["Allow"] = ", ".join(metodos)
                exc = StarletteHTTPException(
                    status_code=exc.status_code, detail=exc.detail, headers=cabecalhos
                )
    return await http_exception_handler(request, exc)


# Ordem: o último middleware registrado é o mais externo. Teto de corpo e rate
# limit ficam por dentro do CORS e dos cabeçalhos, para que um 413/429 também
# saia com CORS (o app web lê o erro) e com os cabeçalhos de segurança.
app.add_middleware(LimiteCorpoMiddleware, max_json_bytes=settings.max_corpo_json_bytes)
if settings.rate_limit_ligado:
    app.add_middleware(
        RateLimitMiddleware,
        limites={
            GRUPO_GERAL: settings.rate_limit_geral_por_minuto,
            GRUPO_PESADO: settings.rate_limit_pesado_por_minuto,
            GRUPO_CEP: settings.rate_limit_cep_por_minuto,
            GRUPO_AUTH: settings.rate_limit_auth_por_minuto,
        },
        cabecalho_ip=settings.cabecalho_ip_cliente,
    )
if settings.cors_origins_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins_list),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        # Token vai no cabeçalho Authorization (nunca em cookie): CSRF não se aplica.
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
app.middleware("http")(registrar_requisicao)
app.middleware("http")(aplicar_cabecalhos_seguranca)
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(prescriptions_router)
app.include_router(pharmacies_router)
app.include_router(locations_router)
app.include_router(agents_router)
app.include_router(multimodal_router)
