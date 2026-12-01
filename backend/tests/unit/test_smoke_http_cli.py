"""O smoke existente aceita Bearer sem expor segredo ou seguir redirecionamento."""

import importlib.util
import io
import json
from pathlib import Path
from typing import Any

import pytest

spec = importlib.util.spec_from_file_location(
    "smoke_cli", Path(__file__).parents[1] / "smoke_http.py"
)
assert spec is not None and spec.loader is not None
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user:pass@example.com",
        "https://example.com?q=x",
        "https://example.com/path",
    ],
)
def test_alvo_inseguro_recusado(url: str) -> None:
    with pytest.raises(ValueError):
        smoke.validar_alvo(url)


def test_bearer_usado_em_json_e_multipart(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    class Response(io.BytesIO):
        status = 200

    def abrir(request: Any) -> Response:
        requests.append(request)
        return Response(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(smoke, "abrir", abrir)
    smoke._requisitar("https://example.com", "/test", token="sentinela")
    smoke._requisitar_multipart(
        "https://example.com",
        "/test",
        arquivo_campo="pdf_file",
        arquivo_nome="teste.pdf",
        arquivo_bytes=b"pdf",
        campos={},
        token="sentinela",
    )
    assert all(r.get_header("Authorization") == "Bearer sentinela" for r in requests)
    assert all("sentinela" not in r.full_url for r in requests)
    assert (
        smoke.SemRedirecionamento().redirect_request(None, None, 302, "", {}, "https://outro")
        is None
    )
