"""Entradas não confiáveis não podem voltar em erros ou IDs de correlação."""

import logging
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.schemas.erro import erros_validacao_seguros
from app.main import app


@pytest.mark.parametrize(
    ("route", "payload", "campo", "mensagem"),
    [
        (
            "prescriptions/audit",
            {"itens": [{"nome_digitado": "losartana", "quantidade_prescrita": "SENTINELA" * 30}]},
            "quantidade_prescrita",
            "Texto acima do tamanho permitido.",
        ),
        (
            "prescriptions/audit",
            {
                "itens": [{"nome_digitado": "losartana"}],
                "data_emissao": (date.today() + timedelta(days=1)).isoformat(),
            },
            "data_emissao",
            "A data de emissão deve ser hoje ou anterior.",
        ),
        ("agents/orchestrate", {}, "body", "Informe itens ou pergunta_adicional."),
    ],
)
def test_validacao_preserva_orientacao_sem_entrada(
    route: str, payload: dict[str, object], campo: str, mensagem: str
) -> None:
    response = TestClient(app).post(f"/api/v1/{route}", json=payload)
    assert response.status_code == 422
    assert any(campo in e["loc"] and e["msg"] == mensagem for e in response.json()["detail"])
    assert "SENTINELA" not in response.text


def test_mensagem_desconhecida_e_contexto_nao_sao_refletidos() -> None:
    erros = erros_validacao_seguros(
        [
            {
                "loc": ("body", "SENTINELA"),
                "type": "value_error",
                "msg": "Value error, A data de emissão deve ser hoje ou anterior SENTINELA",
                "ctx": {"error": ValueError("SENTINELA")},
                "input": "SENTINELA",
            },
        ]
    )
    assert erros[0]["loc"] == ["body", "campo"]
    assert erros[0]["msg"] == "Campo inválido. Confira o formato e os limites informados."
    assert "SENTINELA" not in str(erros)


@pytest.mark.parametrize(
    ("rota", "payload"),
    [
        ("login", {"cpf": "CPF_SENTINELA", "senha": "SENHA_SENTINELA" * 20}),
        ("refresh", {"refresh_token": "TOKEN_SENTINELA"}),
        ("cadastro", {"cpf": "52998224725", "senha": "senha-teste-42", "PII_SENTINELA": {}}),
    ],
)
def test_validacao_nao_ecoa_entrada(
    rota: str, payload: dict[str, object], caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="app"):
        response = client.post(f"/api/v1/auth/{rota}", json=payload)
    assert response.status_code == 422
    assert "SENTINELA" not in response.text
    assert "SENTINELA" not in caplog.text
    assert isinstance(response.json()["detail"], list)
    assert all(set(erro) == {"loc", "type", "msg"} for erro in response.json()["detail"])


def test_json_invalido_nao_ecoa_contexto() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/login",
            content='{"CPF_SENTINELA":',
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 422
    assert "SENTINELA" not in response.text


@pytest.mark.parametrize("entrada", ["PII_SENTINELA", "a" * 4096, "abc123"])
def test_id_publico_sempre_gerado_pelo_servidor(
    entrada: str, caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="app"):
        first = client.get("/health", headers={"X-Request-ID": entrada})
        second = client.get("/health", headers={"X-Request-ID": entrada})
    identifier = first.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", identifier)
    assert identifier != entrada
    assert identifier != second.headers["X-Request-ID"]
    assert entrada not in caplog.text
