"""Respostas de erro documentadas no OpenAPI.

A API já devolvia estes códigos corretamente, mas o contrato só declarava o 200
(e o 422 automático do FastAPI). Achado do Schemathesis (ST103), ver
docs/security/dast.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field

_CAMPOS_PUBLICOS = frozenset(
    {
        "body",
        "query",
        "path",
        "header",
        "cpf",
        "senha",
        "refresh_token",
        "consentimento",
        "versao_termo",
        "aceito",
        "escopo_ia_externa",
        "itens",
        "nome_digitado",
        "principio_ativo_dcb",
        "concentracao",
        "forma_farmaceutica",
        "quantidade_prescrita",
        "posologia",
        "data_emissao",
        "tipo_prescritor",
        "pergunta_adicional",
        "regiao_administrativa",
        "confirmado_pelo_usuario",
        "itens_json",
        "q",
        "ra",
        "lat",
        "lng",
        "limite",
        "unidade",
    }
)


MENSAGEM_VALIDACAO_GENERICA = "Campo inválido. Confira o formato e os limites informados."

# Tipos de erro do Pydantic/FastAPI (conjunto fixo da biblioteca, nunca vindo do
# usuário) com a mensagem que o cidadão vê. Tipo fora do catálogo vira genérico.
_MENSAGENS_POR_TIPO = {
    "missing": "Campo obrigatório.",
    "extra_forbidden": "Campo não permitido.",
    "string_too_short": "Texto abaixo do tamanho mínimo.",
    "string_too_long": "Texto acima do tamanho permitido.",
    "string_pattern_mismatch": "Formato inválido.",
    "string_type": "Informe um texto.",
    "int_type": "Informe um número inteiro.",
    "int_parsing": "Informe um número inteiro.",
    "float_type": "Informe um número.",
    "float_parsing": "Informe um número.",
    "finite_number": "Informe um número finito.",
    "bool_type": "Informe verdadeiro ou falso.",
    "bool_parsing": "Informe verdadeiro ou falso.",
    "date_type": "Informe uma data no formato AAAA-MM-DD.",
    "date_parsing": "Informe uma data no formato AAAA-MM-DD.",
    "greater_than": "Valor abaixo do mínimo permitido.",
    "greater_than_equal": "Valor abaixo do mínimo permitido.",
    "less_than": "Valor acima do máximo permitido.",
    "less_than_equal": "Valor acima do máximo permitido.",
    "too_short": "Poucos itens informados.",
    "too_long": "Itens demais informados.",
    "list_type": "Informe uma lista.",
    "json_invalid": "JSON malformado.",
}

# Mensagens de regra de negócio levantadas como `ValueError` constante pelo nosso
# código (nunca interpolam a entrada). O Pydantic as entrega com o prefixo abaixo.
# A chave é o texto exato da exceção; o valor é o que o cidadão lê. Texto fora
# desta tabela pode carregar entrada do usuário e vira mensagem genérica.
_PREFIXO_VALUE_ERROR = "Value error, "
_MENSAGENS_CONTROLADAS = {
    "A data de emissão deve ser hoje ou anterior": "A data de emissão deve ser hoje ou anterior.",
    "data deve estar no formato AAAA-MM-DD": "Informe a data no formato AAAA-MM-DD.",
    "Informe itens ou pergunta_adicional": "Informe itens ou pergunta_adicional.",
    "Informe itens, pergunta_adicional, pdf ou audio": (
        "Informe itens, pergunta_adicional, pdf ou audio."
    ),
    "confirmado_pelo_usuario deve ser 'true' ou 'false'": (
        "Informe confirmado_pelo_usuario como 'true' ou 'false'."
    ),
}


def _tipo_e_mensagem(erro: Any) -> tuple[str, str]:
    tipo = str(erro.get("type", ""))
    if tipo == "value_error":
        texto = str(erro.get("msg", "")).removeprefix(_PREFIXO_VALUE_ERROR)
        if texto in _MENSAGENS_CONTROLADAS:
            return "value_error", _MENSAGENS_CONTROLADAS[texto]
    elif tipo in _MENSAGENS_POR_TIPO:
        return tipo, _MENSAGENS_POR_TIPO[tipo]
    return "value_error", MENSAGEM_VALIDACAO_GENERICA


def erros_validacao_seguros(erros: Sequence[Any]) -> list[dict[str, Any]]:
    """Devolve só campos conhecidos e mensagens de um catálogo controlado.

    Nunca repassa valor, contexto, chave arbitrária nem texto de exceção que não
    esteja no catálogo: a mensagem é escolhida por nós, não copiada da entrada.
    """
    seguros: list[dict[str, Any]] = []
    for erro in erros:
        tipo, msg = _tipo_e_mensagem(erro)
        loc = [
            parte
            if (isinstance(parte, int) or isinstance(parte, str) and parte in _CAMPOS_PUBLICOS)
            else "campo"
            for parte in erro.get("loc", ())
        ]
        seguros.append({"type": tipo, "loc": loc, "msg": msg})
    return seguros


class ErroDTO(BaseModel):
    """Formato padrão de erro do FastAPI: `detail` é uma mensagem ou a lista de erros."""

    detail: str | list[dict[str, Any]] = Field(
        description="Mensagem do erro ou lista de erros de validação",
    )


def _resposta(descricao: str) -> dict[str, Any]:
    return {"model": ErroDTO, "description": descricao}


CORPO_MALFORMADO: dict[int | str, dict[str, Any]] = {
    400: _resposta("Corpo da requisição malformado (JSON inválido ou codificação inválida)"),
}

# Respostas das proteções de borda (app/api/protecao.py) e da autenticação.
CORPO_GRANDE: dict[int | str, dict[str, Any]] = {
    413: _resposta("Corpo da requisição acima do limite"),
}
MUITAS_REQUISICOES: dict[int | str, dict[str, Any]] = {
    429: _resposta("Muitas requisições deste IP; veja o cabeçalho Retry-After"),
}
NAO_AUTENTICADO: dict[int | str, dict[str, Any]] = {
    401: _resposta("Token de acesso ausente, inválido ou expirado"),
}
SERVICO_INDISPONIVEL: dict[int | str, dict[str, Any]] = {
    503: _resposta("Serviço ou dependência operacional temporariamente indisponível"),
}
# Rotas protegidas: JSON malformado, corpo grande, rate limit e token.
ROTA_PROTEGIDA: dict[int | str, dict[str, Any]] = {
    **CORPO_MALFORMADO,
    **CORPO_GRANDE,
    **MUITAS_REQUISICOES,
    **NAO_AUTENTICADO,
}

ERROS_MULTIMODAL: dict[int | str, dict[str, Any]] = {
    400: _resposta("Multipart malformado"),
    413: _resposta("Arquivo ou campo acima do limite em memória"),
    415: _resposta("Content-Type diferente de multipart/form-data ou x-www-form-urlencoded"),
    422: _resposta("Campos inválidos ou nenhum conteúdo (itens, pergunta, PDF ou áudio)"),
}
