"""Contrato da cadeia de proxy; não substitui verificação da rede Railway."""

from typing import cast

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.types import ASGIApp
from uvicorn._types import ASGI3Application
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware


def test_apenas_proxy_configurado_pode_informar_ip() -> None:
    app = FastAPI()

    @app.get("/")
    def cliente(request: Request) -> dict[str, str]:
        assert request.client is not None
        return {"ip": request.client.host, "scheme": request.url.scheme}

    # Uvicorn e Starlette tipam o mesmo protocolo ASGI com aliases distintos.
    wrapped = cast(
        ASGIApp,
        ProxyHeadersMiddleware(cast(ASGI3Application, app), trusted_hosts=["10.0.0.2"]),
    )
    headers = {"X-Forwarded-For": "198.51.100.10", "X-Forwarded-Proto": "https"}
    with TestClient(wrapped, client=("203.0.113.1", 1234)) as direto:
        assert direto.get("/", headers=headers).json() == {"ip": "203.0.113.1", "scheme": "http"}
    with TestClient(wrapped, client=("10.0.0.2", 1234)) as proxy:
        assert proxy.get("/", headers=headers).json() == {"ip": "198.51.100.10", "scheme": "https"}
        headers["X-Forwarded-For"] = "198.51.100.11"
        assert proxy.get("/", headers=headers).json()["ip"] == "198.51.100.11"
