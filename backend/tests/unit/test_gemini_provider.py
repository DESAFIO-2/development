"""Testes unitários offline para resolução de modelo, SecretStr e builder Gemini."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

import app.container as container_mod
import app.infrastructure.llm.generator as gen_mod
from app.application.ports import adaptador_usa_terceiro_externo
from app.core.config import Settings
from app.infrastructure.llm.generator import GeminiRESTGeneratorAdapter, build_generator


def test_build_generator_gemini_respeita_precedencia_e_fallback_de_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        google_api_key=SecretStr("SENTINELA_AMB"),
    )
    monkeypatch.setattr(gen_mod, "settings", cfg)

    explicito = build_generator(
        "gemini",
        api_key="SENTINELA_ARG",
        model_name="modelo-fixture",
    )
    assert isinstance(explicito, GeminiRESTGeneratorAdapter)
    assert explicito.api_key == "SENTINELA_ARG"
    assert explicito.model_name == "modelo-fixture"

    padrao_settings = build_generator("gemini", model_name="modelo-fixture")
    assert isinstance(padrao_settings, GeminiRESTGeneratorAdapter)
    assert padrao_settings.api_key == "SENTINELA_AMB"


def test_build_generator_gemini_chave_vazia_explicita_falha_fechado_sem_rede(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        google_api_key=SecretStr("SENTINELA_AMB"),
    )
    monkeypatch.setattr(gen_mod, "settings", cfg)

    def _rede_proibida(*args: object, **kwargs: object) -> object:
        raise AssertionError("Não deve abrir conexão HTTP quando api_key está vazia")

    monkeypatch.setattr(gen_mod, "abrir_url_com_deadline", _rede_proibida)

    gerador = build_generator(
        "gemini",
        api_key="",
        model_name="modelo-fixture",
        skip_input_guardrail=True,
    )
    assert isinstance(gerador, GeminiRESTGeneratorAdapter)
    assert gerador.api_key == ""
    resultado = gerador.generate("Onde retiro adalimumabe?", rag_mode=False)
    assert resultado.error_code == "CONFIGURACAO_OU_RESPOSTA_INVALIDA"


def test_settings_e_container_gemini_isolam_llm_model_name_e_protegem_secretstr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="gemini",
        llm_model_name="qwen3.5:4b",
        google_api_key=SecretStr("SENTINELA_AMB"),
    )
    assert cfg.resolver_agents_model() == "gemini-2.5-flash"
    assert "SENTINELA_AMB" not in repr(cfg)
    assert "SENTINELA_AMB" not in str(cfg)

    monkeypatch.setattr(gen_mod, "settings", cfg)
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()
    gerador = services.agents.generator  # type: ignore[attr-defined]
    assert isinstance(gerador, GeminiRESTGeneratorAdapter)
    assert gerador.api_key == "SENTINELA_AMB"
    assert gerador.model_name == "gemini-2.5-flash"
    assert adaptador_usa_terceiro_externo(gerador) is True


def test_resolver_agents_model_gemini_respeita_modelo_customizado() -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="gemini",
        agents_model="gemini-custom",
        llm_model_name="qwen3.5:4b",
        google_api_key=SecretStr("SENTINELA_AMB"),
    )
    assert cfg.resolver_agents_model() == "gemini-custom"
