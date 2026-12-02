"""Traces não podem guardar localização nem busca de remédio (auditoria A02, LGPD art. 11).

Usa o provider em memória do conftest: é o mesmo caminho dos spans que o
FastAPI exporta para o Jaeger em FASTAPI_OTEL_AUTO_CONFIGURE=true.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.telemetry import REDIGIDO, RedigirQueryString, redigir_query
from app.main import app

SEGREDOS = ("-15.8123", "-48.1234", "insulina", "dolutegravir", "HIV")


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as cliente:
        yield cliente


def _atributos(spans: InMemorySpanExporter) -> list[tuple[str, str, str]]:
    return [
        (s.name, chave, str(valor))
        for s in spans.get_finished_spans()
        for chave, valor in (s.attributes or {}).items()
    ]


def test_trace_nao_guarda_localizacao_nem_busca(
    client: TestClient, spans: InMemorySpanExporter
) -> None:
    client.get(
        "/api/v1/pharmacies/nearby", params={"lat": "-15.8123", "lng": "-48.1234", "q": "insulina"}
    )
    client.get("/api/v1/medications/autocomplete", params={"q": "dolutegravir HIV"})

    atributos = _atributos(spans)
    assert atributos, "nenhum span exportado: o teste não estaria verificando nada"
    vazamentos = [a for a in atributos if any(s in a[2] for s in SEGREDOS)]
    assert vazamentos == []


def test_nomes_dos_parametros_continuam_no_trace(
    client: TestClient, spans: InMemorySpanExporter
) -> None:
    client.get("/api/v1/pharmacies/nearby", params={"lat": "-15.8", "lng": "-48.1"})
    queries = [v for _, chave, v in _atributos(spans) if chave == "url.query"]
    assert queries == [f"lat={REDIGIDO}&lng={REDIGIDO}"]


def test_redigir_query() -> None:
    assert redigir_query("lat=-15.8&q=insulina+NPH") == f"lat={REDIGIDO}&q={REDIGIDO}"
    assert redigir_query("") == ""
    assert redigir_query("flag") == f"{REDIGIDO}={REDIGIDO}"
    assert (
        redigir_query("nome_ficticio_paciente=teste&q=insulina")
        == f"{REDIGIDO}={REDIGIDO}&q={REDIGIDO}"
    )


def test_chave_arbitraria_nao_vaza_nos_spans(
    client: TestClient, spans: InMemorySpanExporter
) -> None:
    client.get(
        "/api/v1/pharmacies/nearby",
        params={"nome_ficticio_paciente": "cpf_12345678900", "q": "insulina"},
    )
    valores = [v for _, _, v in _atributos(spans)]
    assert not any("nome_ficticio_paciente" in v or "cpf_12345678900" in v for v in valores)
    queries = [v for _, chave, v in _atributos(spans) if chave == "url.query"]
    assert queries == [f"{REDIGIDO}={REDIGIDO}&q={REDIGIDO}"]


def test_url_completa_tambem_e_redigida() -> None:
    class SpanFalso:
        def __init__(self) -> None:
            self.attributes = {
                "url.full": "http://api/api/v1/medications/autocomplete?q=HIV",
                "http.target": "/api/v1/pharmacies/nearby?lat=-15.8",
                "url.path": "/api/v1/pharmacies/nearby",
            }

        def set_attribute(self, chave: str, valor: str) -> None:
            self.attributes[chave] = valor

    span = SpanFalso()
    RedigirQueryString().on_start(span)  # type: ignore[arg-type]
    assert span.attributes["url.full"].endswith(f"?q={REDIGIDO}")
    assert span.attributes["http.target"] == f"/api/v1/pharmacies/nearby?lat={REDIGIDO}"
    assert span.attributes["url.path"] == "/api/v1/pharmacies/nearby"
