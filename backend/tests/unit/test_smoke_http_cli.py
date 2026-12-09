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


def test_smoke_valida_blocos_texto_livre_aprovado_e_rejeicoes() -> None:
    resposta_valida: dict[str, Any] = {
        "card": {"sucesso": True},
        "input_conflict": False,
        "intents_detected": ["COBERTURA_E_ROTA", "REDE_PFPB"],
        "resposta_adicional": "Dipirona 500 mg está coberta na UBS.",
        "blocos": [
            {
                "block_id": "BLK-1-COBERTURA",
                "block_priority": 1,
                "block_type": "COBERTURA_NORMATIVA",
                "epistemology": "LCWA",
                "status": "OK",
                "canonical_key": "dipirona",
                "payload": {"items": []},
            },
            {
                "block_id": "BLK-4-PFPB",
                "block_priority": 4,
                "block_type": "REDE_CREDENCIADA_PFPB",
                "epistemology": "CATALOGO_PFPB",
                "status": "OK",
                "canonical_key": "Planaltina",
                "payload": {"estabelecimentos": []},
            },
        ],
    }
    smoke.validar_resposta_blocos_texto_livre(resposta_valida)

    # Rejeita blocos vazios.
    sem_blocos = {**resposta_valida, "blocos": []}
    with pytest.raises(AssertionError, match="blocos"):
        smoke.validar_resposta_blocos_texto_livre(sem_blocos)

    # Rejeita blocos fora de ordem canônica.
    fora_de_ordem = {**resposta_valida, "blocos": list(reversed(resposta_valida["blocos"]))}
    with pytest.raises(AssertionError, match="ordem canônica"):
        smoke.validar_resposta_blocos_texto_livre(fora_de_ordem)

    # Rejeita input_conflict inesperado.
    com_conflito = {**resposta_valida, "input_conflict": True}
    with pytest.raises(AssertionError, match="input_conflict"):
        smoke.validar_resposta_blocos_texto_livre(com_conflito)
