"""Contratos de resolução territorial e privacidade do CEP."""

import asyncio
import gzip
import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import context

from app.api.protecao import GRUPO_CEP, RateLimitMiddleware
from app.api.routes.locations import router
from app.application.cep_lookup import LocalizacaoCep, ResolveCepToUbsUseCase
from app.container import get_cep_lookup
from app.core.logs import OmitirAcessoCep
from app.core.telemetry import redigir_query
from app.infrastructure.external.cep_client import HttpxCepProvider
from app.infrastructure.persistence.repositories.public_units_catalog import carregar_catalogo_ubs


def test_geoserver_utiliza_cnes_oficial_do_catalogo() -> None:
    catalogo = carregar_catalogo_ubs()
    cnes = catalogo.unidades[0].cnes

    def responder(request: httpx.Request) -> httpx.Response:
        camada = request.url.params["typeName"]
        if camada == "mapas_df:CEPS_2024":
            assert request.url.params["CQL_FILTER"] == "CEP=72225000"
            props = {"Y_FINAL": -15.81, "X_FINAL": -48.11}
        else:
            assert camada == "dgie:ubs_sesdf_area"
            assert "POINT(-15.81 -48.11)" in request.url.params["CQL_FILTER"]
            props = {"cnes": int(cnes)}
        return httpx.Response(200, json={"features": [{"properties": props}]})

    resolver = ResolveCepToUbsUseCase(
        catalogo, HttpxCepProvider(transport=httpx.MockTransport(responder))
    )
    resultado = asyncio.run(resolver.resolver("72225-000"))
    assert resultado is not None
    assert resultado.criterio == "referencia_territorial"
    assert resultado.unidades[0].cnes == cnes
    assert len(resultado.unidades) == 3
    assert len({u.cnes for u in resultado.unidades}) == 3
    assert "72225" not in resultado.model_dump_json()


def test_fallback_bloqueia_redirect_excesso_e_logs(caplog: pytest.LogCaptureFixture) -> None:
    hosts: list[str] = []

    class CorpoGrande(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(17):
                yield b"x" * 8192

    def responder(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        assert context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)
        assert "cookie" not in request.headers and "authorization" not in request.headers
        if request.url.host == "infomapas.saude.df.gov.br":
            return httpx.Response(302, headers={"Location": "https://example.invalid/"})
        if request.url.host == "brasilapi.com.br":
            return httpx.Response(200, stream=CorpoGrande())
        return httpx.Response(
            200, json={"uf": "DF", "bairro": "Ceilândia", "localidade": "Brasília"}
        )

    with caplog.at_level(logging.INFO, logger="httpx"):
        provider = HttpxCepProvider(transport=httpx.MockTransport(responder))
        local = asyncio.run(provider.consultar("72225000"))
    assert local is not None and local.fonte == "viacep"
    assert hosts == ["infomapas.saude.df.gov.br", "brasilapi.com.br", "viacep.com.br"]
    assert "72225000" not in caplog.text
    assert redigir_query("cep=72225-000") == "cep=REDACTED"


def test_centroid_nao_dispara_busca_de_area_e_https_timeout_faz_fallback() -> None:
    calls: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "infomapas.saude.df.gov.br":
            assert request.url.params["typeName"] == "mapas_df:CEPS_2024"
            return httpx.Response(
                200,
                json={"features": [{"properties": {"Y_FINAL": -15.77972, "X_FINAL": -47.92972}}]},
            )
        if request.url.host == "brasilapi.com.br":
            raise httpx.ReadTimeout("simulado", request=request)
        return httpx.Response(200, json={"uf": "DF", "bairro": "Ceilândia"})

    provider = HttpxCepProvider(transport=httpx.MockTransport(responder))
    assert asyncio.run(provider.consultar("72225000")) == LocalizacaoCep(
        "viacep", bairro="Ceilândia"
    )
    assert calls == ["infomapas.saude.df.gov.br", "brasilapi.com.br", "viacep.com.br"]


def test_rota_publica_cache_e_rate_limit() -> None:
    class Provider:
        chamadas = 0

        async def consultar(self, cep: str) -> LocalizacaoCep:
            self.chamadas += 1
            return LocalizacaoCep("viacep", bairro="Ceilândia")

    provider = Provider()
    now = [0.0]
    resolver = ResolveCepToUbsUseCase(carregar_catalogo_ubs(), provider, relogio=lambda: now[0])
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_cep_lookup] = lambda: resolver
    app.add_middleware(RateLimitMiddleware, limites={GRUPO_CEP: 3})
    with TestClient(app) as client:
        query = "/api/v1/locations/cep?cep=72225-000"
        first = client.get(query)
        assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
        assert first.json()["ra_canonica"] == "Ceilândia"
        assert client.get(query.replace("-", "")).json() == first.json()
        assert provider.chamadas == 1
        assert all(isinstance(key, bytes) and len(key) == 32 for key in resolver._cache)
        now[0] = 86400
        assert client.get(query).status_code == 200
        assert provider.chamadas == 2
        assert client.get(query).status_code == 429


def test_acesso_uvicorn_nao_registra_cep() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", "/api/v1/locations/cep/?cep=72225000", "1.1", 200),
        None,
    )
    assert not OmitirAcessoCep().filter(record)
    record.args = ("127.0.0.1", "GET", "/health", "1.1", 200)
    assert OmitirAcessoCep().filter(record)


def test_brasilapi_aceita_gzip_e_descarta_zstd_ou_encoding_invalido() -> None:
    payload = gzip.compress(
        json.dumps(
            {
                "state": "DF",
                "city": "Brasília",
                "neighborhood": "Ceilândia Norte",
                "location": {"coordinates": {"latitude": "-15.8134", "longitude": "-48.1049"}},
            }
        ).encode("utf-8")
    )

    def responder_gzip(request: httpx.Request) -> httpx.Response:
        assert "gzip" in request.headers.get("accept-encoding", "").lower()
        if request.url.host == "brasilapi.com.br":
            return httpx.Response(
                200,
                content=payload,
                headers={"Content-Encoding": "gzip"},
            )
        return httpx.Response(404, json={})

    provider = HttpxCepProvider(transport=httpx.MockTransport(responder_gzip))
    local = asyncio.run(provider.consultar("72210120"))
    assert local is not None
    assert local.fonte == "brasilapi"
    assert local.bairro == "Ceilândia Norte"
    assert local.latitude == -15.8134
    assert local.longitude == -48.1049
