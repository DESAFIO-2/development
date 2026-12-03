"""Política de LLM fora do local e cota diária do Gemini (OWASP LLM02, LLM07, LLM10)."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.politica_llm import PoliticaLLMViolada, validar_politica_llm
from app.infrastructure.llm.generator import (
    CotaDiaria,
    GeminiRESTGeneratorAdapter,
    GroqRESTGeneratorAdapter,
    OllamaRESTGeneratorAdapter,
    build_generator,
)

# --- Política ---------------------------------------------------------------------


@pytest.mark.parametrize("provedor", ["deterministic", "ollama", "gemini", "groq"])
def test_local_libera_qualquer_provedor(provedor: str) -> None:
    validar_politica_llm(Settings(_env_file=None, environment="local", agents_provider=provedor))


def test_producao_deterministica_nao_exige_nada() -> None:
    validar_politica_llm(
        Settings(_env_file=None, environment="producao", agents_provider="deterministic")
    )


def test_producao_com_ollama_exige_geracao_liberada() -> None:
    with pytest.raises(PoliticaLLMViolada, match="APP_GERACAO_LIBERADA") as erro:
        validar_politica_llm(
            Settings(_env_file=None, environment="producao", agents_provider="ollama")
        )
    assert "GEMINI" not in str(erro.value)
    assert "GROQ" not in str(erro.value)
    validar_politica_llm(
        Settings(
            _env_file=None, environment="producao", agents_provider="ollama", geracao_liberada=True
        )
    )


def test_producao_com_gemini_exige_as_duas_declaracoes() -> None:
    with pytest.raises(PoliticaLLMViolada) as erro:
        validar_politica_llm(
            Settings(_env_file=None, environment="producao", agents_provider="gemini")
        )
    assert "APP_GERACAO_LIBERADA" in str(erro.value)
    assert "APP_GEMINI_PLANO_PAGO_CONFIRMADO" in str(erro.value)
    with pytest.raises(PoliticaLLMViolada, match="PLANO_PAGO"):
        validar_politica_llm(
            Settings(
                _env_file=None,
                environment="producao",
                agents_provider="gemini",
                geracao_liberada=True,
            )
        )
    validar_politica_llm(
        Settings(
            _env_file=None,
            environment="producao",
            agents_provider="gemini",
            geracao_liberada=True,
            gemini_plano_pago_confirmado=True,
        )
    )


def test_producao_com_groq_exige_liberacao_termo_e_chave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("APP_GROQ_API_KEY", "APP_GERACAO_LIBERADA", "APP_GROQ_TERMO_CONFIRMADO"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(PoliticaLLMViolada) as erro:
        validar_politica_llm(
            Settings(_env_file=None, environment="staging", agents_provider="groq")
        )
    msg = str(erro.value)
    assert "APP_GERACAO_LIBERADA" in msg
    assert "APP_GROQ_TERMO_CONFIRMADO" in msg
    assert "APP_GROQ_API_KEY" in msg

    with pytest.raises(PoliticaLLMViolada, match="APP_GROQ_API_KEY"):
        validar_politica_llm(
            Settings(
                _env_file=None,
                environment="producao",
                agents_provider="groq",
                geracao_liberada=True,
                groq_termo_confirmado=True,
            )
        )

    validar_politica_llm(
        Settings(
            _env_file=None,
            environment="producao",
            agents_provider="groq",
            geracao_liberada=True,
            groq_termo_confirmado=True,
            groq_api_key=SecretStr("gsk_sentinela_teste"),
        )
    )


def test_mensagem_aponta_a_saida_segura() -> None:
    with pytest.raises(PoliticaLLMViolada, match="APP_AGENTS_PROVIDER=deterministic"):
        validar_politica_llm(
            Settings(_env_file=None, environment="homolog", agents_provider="ollama")
        )


# --- Cota diária ---------------------------------------------------------------------


class Relogio:
    def __init__(self) -> None:
        self.dia = date(2026, 11, 29)

    def __call__(self) -> date:
        return self.dia


def test_cota_consome_ate_o_limite_e_reinicia_no_dia_seguinte() -> None:
    relogio = Relogio()
    cota = CotaDiaria(2, hoje=relogio)
    assert [cota.consumir() for _ in range(3)] == [True, True, False]
    relogio.dia = date(2026, 11, 30)
    assert cota.consumir() is True
    assert cota.usadas == 1


def test_cota_zero_bloqueia_tudo() -> None:
    assert CotaDiaria(0).consumir() is False


def test_cota_negativa_e_recusada() -> None:
    with pytest.raises(ValueError):
        CotaDiaria(-1)


def test_cota_esgotada_nao_chama_a_rede(monkeypatch: pytest.MonkeyPatch) -> None:
    def proibido(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("com a cota esgotada nenhuma chamada pode sair")

    monkeypatch.setattr("urllib.request.urlopen", proibido)
    gerador = build_generator("gemini", model_name="gemini-teste", cota_diaria=0)
    resultado = gerador.generate("Onde retiro losartana?", rag_mode=False)
    assert resultado.error_code == "COTA_DIARIA_ESGOTADA"
    assert resultado.text == ""


def test_cota_so_vale_para_o_gemini() -> None:
    gemini = build_generator("gemini", model_name="m", cota_diaria=10)
    ollama = build_generator("ollama", model_name="m", cota_diaria=10)
    groq = build_generator("groq", model_name="m", cota_diaria=10)
    assert isinstance(gemini, GeminiRESTGeneratorAdapter) and gemini.cota is not None
    assert isinstance(ollama, OllamaRESTGeneratorAdapter) and ollama.cota is None
    assert isinstance(groq, GroqRESTGeneratorAdapter) and groq.cota is None


def test_sem_cota_os_experimentos_seguem_iguais() -> None:
    # Runners de avaliação chamam build_generator sem cota: nenhum teto aplicado.
    assert build_generator("gemini", model_name="m").cota is None  # type: ignore[attr-defined]


def test_classificacao_conservadora_adaptadores_llm_e_stt() -> None:
    from app.application.ports import adaptador_usa_terceiro_externo
    from app.infrastructure.multimodal.audio_transcriber import (
        FasterWhisperTranscriberAdapter,
        GroqWhisperSTTAdapter,
        WhisperHTTPTranscriberAdapter,
        build_audio_transcriber,
    )

    class _AdaptadorDesconhecido:
        pass

    assert adaptador_usa_terceiro_externo(None) is False
    assert adaptador_usa_terceiro_externo(_AdaptadorDesconhecido()) is True
    assert build_generator("gemini", model_name="m").provedor_externo is True
    assert build_generator("groq", model_name="m").provedor_externo is True
    # Loopback sozinho não libera Ollama nem Whisper HTTP sem confirmação explícita.
    assert OllamaRESTGeneratorAdapter(base_url="http://localhost:11434").provedor_externo is True
    assert WhisperHTTPTranscriberAdapter(base_url="http://127.0.0.1:8001").provedor_externo is True
    assert GroqWhisperSTTAdapter(api_key="sentinela", model_name="m").provedor_externo is True
    assert FasterWhisperTranscriberAdapter(permitir_download=False).provedor_externo is False

    ollama_verificado = build_generator(
        "ollama", base_url="http://localhost:11434", model_name="m", provedor_externo=False
    )
    stt_verificado = build_audio_transcriber(
        "whisper_http",
        model_name="whisper-1",
        base_url="http://127.0.0.1:8001",
        timeout_seconds=5,
        provedor_externo=False,
    )
    assert ollama_verificado.provedor_externo is False
    assert stt_verificado is not None and getattr(stt_verificado, "provedor_externo", True) is False


def test_politica_stt_isolada_bloqueia_producao_sem_termo_ou_chave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.politica_llm import validar_politica_stt

    for var in (
        "APP_GROQ_API_KEY",
        "APP_STT_EXTERNO_LIBERADO",
        "APP_GROQ_TERMO_CONFIRMADO",
        "APP_GERACAO_LIBERADA",
    ):
        monkeypatch.delenv(var, raising=False)

    # Em local ou com STT desligado/local verificado, passa mesmo determinístico.
    validar_politica_stt(Settings(_env_file=None, environment="local", stt_provider="groq_whisper"))
    validar_politica_stt(Settings(_env_file=None, environment="producao", stt_provider="disabled"))
    validar_politica_stt(
        Settings(
            _env_file=None,
            environment="producao",
            stt_provider="whisper_http",
            stt_local_verificado=True,
        )
    )

    # Em produção com geração determinística, groq_whisper exige APP_STT_EXTERNO_LIBERADO,
    # APP_GROQ_TERMO_CONFIRMADO e APP_GROQ_API_KEY, sem exigir APP_GERACAO_LIBERADA.
    with pytest.raises(PoliticaLLMViolada) as erro:
        validar_politica_stt(
            Settings(
                _env_file=None,
                environment="producao",
                agents_provider="deterministic",
                stt_provider="groq_whisper",
            )
        )
    msg = str(erro.value)
    assert "APP_STT_EXTERNO_LIBERADO" in msg
    assert "APP_GROQ_TERMO_CONFIRMADO" in msg
    assert "APP_GROQ_API_KEY" in msg

    validar_politica_stt(
        Settings(
            _env_file=None,
            environment="producao",
            agents_provider="deterministic",
            stt_provider="groq_whisper",
            stt_externo_liberado=True,
            groq_termo_confirmado=True,
            groq_api_key=SecretStr("gsk_sentinela_stt"),
        )
    )
