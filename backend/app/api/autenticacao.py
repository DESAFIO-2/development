"""Rotas /api/v1/auth, composição do serviço e a dependência que protege as rotas.

Exigência de login (APP_AUTH_OBRIGATORIA, automático = fora do local):
- ligada: rota protegida sem token válido recebe 401;
- desligada (local): sem token passa como anônimo, mas um token presente e
  inválido continua recebendo 401 — o app vê o mesmo comportamento nos dois modos.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool
from pydantic_core import PydanticCustomError

from app.api.schemas.erro import (
    CORPO_GRANDE,
    CORPO_MALFORMADO,
    MUITAS_REQUISICOES,
    NAO_AUTENTICADO,
    SERVICO_INDISPONIVEL,
    _resposta,
)
from app.application.autenticacao import (
    AutenticacaoService,
    CadastroIndisponivel,
    ConfigAutenticacao,
    CredenciaisInvalidas,
    TokenInvalido,
    UsuarioRepositoryPort,
)
from app.core.config import Settings, settings
from app.domain.usuario import (
    SENHA_MAX,
    VERSAO_TERMO_LGPD,
    CpfInvalido,
    SenhaFraca,
    TermoDesatualizado,
    avaliar_consentimento,
)
from app.infrastructure.persistence.repositories.usuario_repository import (
    MemoriaUsuarioRepository,
    PostgresUsuarioRepository,
)

logger = logging.getLogger("app.auth")

MENSAGEM_CREDENCIAIS = "CPF ou senha inválidos."
CABECALHO_BEARER = {"WWW-Authenticate": "Bearer"}

# --- Composição -----------------------------------------------------------------


def construir_autenticacao(cfg: Settings) -> tuple[AutenticacaoService, UsuarioRepositoryPort]:
    """Monta o serviço. Fora do local, falha na subida se faltar banco ou segredo."""
    jwt_secret = cfg.auth_jwt_secret.get_secret_value().encode()
    pepper = cfg.auth_cpf_pepper.get_secret_value().encode()
    dsn = cfg.database_url.get_secret_value()

    if not cfg.ambiente_local:
        faltando = [
            nome
            for nome, valor in (
                ("APP_DATABASE_URL", dsn),
                ("APP_AUTH_JWT_SECRET", jwt_secret),
                ("APP_AUTH_CPF_PEPPER", pepper),
            )
            if not valor
        ]
        if faltando:
            raise RuntimeError(
                "Autenticação sem configuração obrigatória fora do local: " + ", ".join(faltando)
            )
    if not jwt_secret:
        logger.warning("APP_AUTH_JWT_SECRET vazio: chave aleatória só desta subida (local)")
        jwt_secret = secrets.token_bytes(32)
    if not pepper:
        logger.warning("APP_AUTH_CPF_PEPPER vazio: pimenta aleatória só desta subida (local)")
        pepper = secrets.token_bytes(32)

    repo: UsuarioRepositoryPort
    if dsn:
        postgres = PostgresUsuarioRepository(dsn)
        postgres.criar_schema()
        repo = postgres
    else:
        logger.warning("APP_DATABASE_URL vazio: usuários em memória, somem ao reiniciar (local)")
        repo = MemoriaUsuarioRepository()

    config = ConfigAutenticacao(
        jwt_secret=jwt_secret,
        cpf_pepper=pepper,
        issuer=cfg.auth_issuer,
        audience=cfg.auth_audience,
        access_ttl=timedelta(minutes=cfg.auth_access_ttl_min),
        refresh_ttl=timedelta(days=cfg.auth_refresh_ttl_dias),
        max_tentativas=cfg.auth_max_tentativas,
        bloqueio=timedelta(minutes=cfg.auth_bloqueio_min),
    )
    return AutenticacaoService(repo, config), repo


_servico: AutenticacaoService | None = None
# Vale desde a importação: mesmo sem lifespan (TestClient sem `with`), a exigência
# segue o ambiente. Fora do local, sem serviço configurado, a rota responde 401/503.
_exigida: bool = settings.auth_exigida


def configurar(servico: AutenticacaoService | None, *, exigida: bool) -> None:
    global _servico, _exigida
    _servico = servico
    _exigida = exigida


def obter_servico() -> AutenticacaoService:
    if _servico is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Autenticação indisponível")
    return _servico


# --- Dependência das rotas protegidas -----------------------------------------------

_bearer = HTTPBearer(auto_error=False, description="Access token de /api/v1/auth/login")


def exigir_usuario(
    request: Request,
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> UUID | None:
    """Id do usuário autenticado, ou None quando o login não é exigido e não há token."""
    if credenciais is None:
        # O HTTPBearer devolve None também para "Basic ...", "Bearer" sem token etc.
        # Cabeçalho presente e malformado é credencial inválida, nunca acesso anônimo
        # (achado ST401 do Schemathesis).
        if "authorization" in request.headers:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
            )
        if _exigida:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "Login necessário", headers=CABECALHO_BEARER
            )
        return None
    try:
        return obter_servico().validar_access(credenciais.credentials)
    except TokenInvalido:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
        ) from None


ROTA_COM_LOGIN = [Depends(exigir_usuario)]

# --- Rotas ------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/auth", tags=["autenticacao"])


class _Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid")


_PADRAO_VERSAO_TERMO = r"^[A-Za-z0-9._-]{1,40}$"


class CredenciaisDTO(_Entrada):
    cpf: str = Field(min_length=11, max_length=14, description="Com ou sem pontuação")
    senha: str = Field(min_length=1, max_length=SENHA_MAX)


def _exigir_booleano(valor: Any) -> Any:
    if not isinstance(valor, bool):
        raise PydanticCustomError("bool_type", "Input should be a valid boolean")
    return valor


class ConsentimentoEntradaDTO(_Entrada):
    model_config = ConfigDict(extra="forbid", strict=True)

    versao_termo: str = Field(
        default=VERSAO_TERMO_LGPD,
        min_length=1,
        max_length=40,
        pattern=_PADRAO_VERSAO_TERMO,
    )
    aceito: Annotated[Literal[True], BeforeValidator(_exigir_booleano)]
    escopo_ia_externa: StrictBool = False


class CadastroDTO(CredenciaisDTO):
    consentimento: ConsentimentoEntradaDTO | None = None


class ConsentimentoAtualizacaoDTO(_Entrada):
    model_config = ConfigDict(extra="forbid", strict=True)

    versao_termo: str = Field(
        default=VERSAO_TERMO_LGPD,
        min_length=1,
        max_length=40,
        pattern=_PADRAO_VERSAO_TERMO,
    )
    aceito: StrictBool
    escopo_ia_externa: StrictBool = False


class ConsentimentoEstadoDTO(BaseModel):
    versao_ativa: str = VERSAO_TERMO_LGPD
    registrado: bool
    termo_vigente: bool = False
    ativo: bool
    versao_termo: str | None = None
    consentido_em: datetime | None = None
    escopo_ia_externa: bool = False
    revogado_em: datetime | None = None


class RefreshDTO(_Entrada):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokensDTO(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Validade do access token, em segundos")


class EuDTO(BaseModel):
    id: UUID


_ERROS_AUTH: dict[int | str, dict[str, Any]] = {
    **CORPO_MALFORMADO,
    **MUITAS_REQUISICOES,
    **SERVICO_INDISPONIVEL,
    401: _resposta("CPF ou senha inválidos (mensagem única, sem dizer qual)"),
}


@router.post(
    "/cadastro",
    response_model=TokensDTO,
    status_code=status.HTTP_201_CREATED,
    responses={
        **CORPO_MALFORMADO,
        **MUITAS_REQUISICOES,
        **SERVICO_INDISPONIVEL,
        409: _resposta("Não foi possível concluir o cadastro com este CPF"),
        # Substitui o 422 padrão: além da lista de erros de validação, a política
        # de CPF/senha devolve uma mensagem em texto (achado ST108 do Schemathesis).
        422: _resposta("CPF inválido, senha fora da política ou campos inválidos"),
    },
)
def cadastrar(payload: CadastroDTO) -> TokensDTO:
    """Cria a conta guardando HMAC do CPF, Argon2id da senha e metadado de consentimento."""
    try:
        tokens = obter_servico().cadastrar(
            payload.cpf,
            payload.senha,
            termo_versao=payload.consentimento.versao_termo if payload.consentimento else None,
            consentimento_ia=(
                payload.consentimento.escopo_ia_externa if payload.consentimento else False
            ),
        )
    except (CpfInvalido, SenhaFraca, TermoDesatualizado) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except CadastroIndisponivel:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Não foi possível concluir o cadastro com este CPF."
        ) from None
    logger.info("cadastro concluido")
    return TokensDTO(**tokens.__dict__)


@router.post("/login", response_model=TokensDTO, responses=_ERROS_AUTH)
def login(payload: CredenciaisDTO) -> TokensDTO:
    try:
        tokens = obter_servico().entrar(payload.cpf, payload.senha)
    except CredenciaisInvalidas:
        logger.info("login recusado")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, MENSAGEM_CREDENCIAIS, headers=CABECALHO_BEARER
        ) from None
    return TokensDTO(**tokens.__dict__)


@router.post("/refresh", response_model=TokensDTO, responses=_ERROS_AUTH)
def renovar(payload: RefreshDTO) -> TokensDTO:
    """Troca o refresh por um par novo. O refresh usado deixa de valer na hora."""
    try:
        tokens = obter_servico().renovar(payload.refresh_token)
    except CredenciaisInvalidas:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sessão expirada. Entre de novo.",
            headers=CABECALHO_BEARER,
        ) from None
    return TokensDTO(**tokens.__dict__)


@router.post(
    "/sair",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**CORPO_MALFORMADO, **MUITAS_REQUISICOES, **SERVICO_INDISPONIVEL},
)
def sair(payload: RefreshDTO) -> None:
    """Encerra a sessão deste aparelho (idempotente)."""
    obter_servico().sair(payload.refresh_token)


@router.get(
    "/eu",
    response_model=EuDTO,
    responses={**NAO_AUTENTICADO, **MUITAS_REQUISICOES, **SERVICO_INDISPONIVEL},
)
def eu(
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> EuDTO:
    """Confere o token. Exige token mesmo quando o login não é obrigatório."""
    return EuDTO(id=_usuario_obrigatorio(credenciais))


def _estado_consentimento(usuario_id: UUID) -> ConsentimentoEstadoDTO:
    usuario = obter_servico().obter_consentimento(usuario_id)
    avaliacao = avaliar_consentimento(usuario)
    return ConsentimentoEstadoDTO(
        registrado=avaliacao.registrado,
        termo_vigente=avaliacao.termo_vigente,
        ativo=avaliacao.ativo,
        versao_termo=usuario.termo_versao,
        consentido_em=usuario.consentido_em,
        escopo_ia_externa=avaliacao.autoriza_ia_externa,
        revogado_em=usuario.consentimento_revogado_em,
    )


def consentimento_ia_externa_ativo(usuario_id: UUID | None) -> bool:
    """Autoriza IA externa apenas para conta autenticada com termo vigente e opt-in ativo.

    Falha fechado: token ausente, conta removida (401), versão desatualizada, revogação,
    opt-in falso ou indisponibilidade na leitura nunca liberam envio a terceiros.
    """
    if usuario_id is None:
        return False
    try:
        usuario = obter_servico().obter_consentimento(usuario_id)
    except TokenInvalido:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
        ) from None
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(
            "consentimento indisponivel; ia externa bloqueada",
            extra={"erro_tipo": type(exc).__name__},
        )
        return False
    return avaliar_consentimento(usuario).autoriza_ia_externa


def _usuario_obrigatorio(
    credenciais: HTTPAuthorizationCredentials | None,
) -> UUID:
    if credenciais is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Login necessário", headers=CABECALHO_BEARER
        )
    try:
        return obter_servico().validar_access(credenciais.credentials)
    except TokenInvalido:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
        ) from None


@router.get(
    "/consentimento",
    response_model=ConsentimentoEstadoDTO,
    responses={**CORPO_GRANDE, **NAO_AUTENTICADO, **MUITAS_REQUISICOES, **SERVICO_INDISPONIVEL},
)
def consultar_consentimento(
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> ConsentimentoEstadoDTO:
    """Consulta versão, data e revogação do consentimento LGPD desta conta (auditoria A05)."""
    usuario_id = _usuario_obrigatorio(credenciais)
    try:
        return _estado_consentimento(usuario_id)
    except TokenInvalido:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
        ) from None


@router.put(
    "/consentimento",
    response_model=ConsentimentoEstadoDTO,
    responses={
        **CORPO_MALFORMADO,
        **CORPO_GRANDE,
        **NAO_AUTENTICADO,
        **MUITAS_REQUISICOES,
        **SERVICO_INDISPONIVEL,
        422: _resposta("Dados de consentimento inválidos"),
    },
)
def atualizar_consentimento(
    payload: ConsentimentoAtualizacaoDTO,
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> ConsentimentoEstadoDTO:
    """Registra aceite de termo atualizado ou revogação LGPD pelo titular autenticado."""
    usuario_id = _usuario_obrigatorio(credenciais)
    try:
        obter_servico().atualizar_consentimento(
            usuario_id,
            aceito=payload.aceito,
            termo_versao=payload.versao_termo,
            escopo_ia_externa=payload.escopo_ia_externa,
        )
        return _estado_consentimento(usuario_id)
    except TermoDesatualizado as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except TokenInvalido:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Token inválido ou expirado", headers=CABECALHO_BEARER
        ) from None
