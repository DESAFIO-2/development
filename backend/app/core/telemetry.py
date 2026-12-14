import logging
import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from opentelemetry import trace
from opentelemetry.context import Context

try:  # O SDK chega na imagem pelo exportador OTLP; sem ele não há exportação.
    from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor
except ImportError:  # pragma: no cover - ambiente sem SDK
    SpanProcessor = object  # type: ignore[misc,assignment]
    ReadableSpan = Span = Any  # type: ignore[misc,assignment]

logger = logging.getLogger("app.telemetria")
tracer = trace.get_tracer("app.telemetria")

REDIGIDO = "REDACTED"
# Atributos HTTP que podem carregar a query string (convenções novas e antigas).
_ATRIBUTOS_URL_COMPLETA = ("url.full", "http.url", "http.target")
# Apenas nomes reais de parâmetros aceitos pela API permanecem no trace; chaves
# arbitrárias enviadas pelo cliente podem carregar dado pessoal (M3 / LGPD art. 11).
PARAMETROS_QUERY_PERMITIDOS = frozenset(
    {
        "q",
        "limite",
        "ra",
        "lat",
        "lng",
        "unidade",
        "rede",
        "offset",
        "cnpj",
        "codigo_produto",
        "cnes",
        "cep",
        "raio_km",
    }
)


def redigir_query(query: str) -> str:
    """Mantém só nomes de parâmetros permitidos; valores e chaves arbitrárias viram REDACTED."""
    return urlencode(
        [
            (chave if chave in PARAMETROS_QUERY_PERMITIDOS else REDIGIDO, REDIGIDO)
            for chave, _ in parse_qsl(query, keep_blank_values=True)
        ]
    )


class RedigirQueryString(SpanProcessor):
    """Tira os valores da query string dos spans antes de qualquer exportação.

    A instrumentação HTTP grava `url.query` com localização (`lat`/`lng`) e o
    remédio buscado (`q`), que revela diagnóstico (LGPD, art. 11). O span é
    reescrito no `on_start`, então nenhum exportador vê o valor original.
    Os nomes dos parâmetros ficam: ajudam no diagnóstico sem expor ninguém.
    """

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        atributos: Any = span.attributes or {}
        query = atributos.get("url.query")
        if isinstance(query, str) and query:
            span.set_attribute("url.query", redigir_query(query))
        for chave in _ATRIBUTOS_URL_COMPLETA:
            valor = atributos.get(chave)
            if isinstance(valor, str) and "?" in valor:
                partes = urlsplit(valor)
                span.set_attribute(
                    chave, urlunsplit(partes._replace(query=redigir_query(partes.query)))
                )

    def on_end(self, span: ReadableSpan) -> None:
        return None

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


_providers_com_redacao: set[int] = set()


def instalar_redacao_de_query() -> bool:
    """Registra o RedigirQueryString no provider global (uma vez por provider).

    Devolve False quando não há provider do SDK (telemetria desligada): aí nada é exportado.
    """
    provider = trace.get_tracer_provider()
    adicionar = getattr(provider, "add_span_processor", None)
    if adicionar is None:
        return False
    if id(provider) not in _providers_com_redacao:
        adicionar(RedigirQueryString())
        _providers_com_redacao.add(id(provider))
    return True


@contextmanager
def trace_operation(operation_name: str) -> Generator[None, None, None]:
    """Mede uma etapa (ex.: "retrieval", "llm") como span do trace e registra no log."""
    inicio = time.perf_counter()
    with tracer.start_as_current_span(operation_name):
        try:
            yield
        finally:
            logger.info(
                "operacao concluida",
                extra={
                    "operacao": operation_name,
                    "duracao_ms": round((time.perf_counter() - inicio) * 1000, 2),
                },
            )
