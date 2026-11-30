"""Fora do local o STT não baixa modelo em execução (OWASP LLM04, cadeia de suprimentos)."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from app.infrastructure.multimodal.audio_transcriber import (
    FasterWhisperTranscriberAdapter,
    build_audio_transcriber,
)


class _WhisperFalso:
    chamadas: list[bool] = []

    def __init__(self, nome: str, *, local_files_only: bool, **_: Any) -> None:
        _WhisperFalso.chamadas.append(local_files_only)
        if local_files_only:
            raise OSError("modelo não encontrado no cache local")


@pytest.fixture
def whisper_sem_cache(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    _WhisperFalso.chamadas = []
    modulo = types.ModuleType("faster_whisper")
    modulo.WhisperModel = _WhisperFalso  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", modulo)
    return _WhisperFalso.chamadas


def test_sem_permissao_falha_sem_tentar_baixar(whisper_sem_cache: list[bool]) -> None:
    stt = FasterWhisperTranscriberAdapter(model_name="small", permitir_download=False)
    resultado = stt.transcrever(b"RIFF....WAVE", formato="wav")
    assert resultado.error_code == "STT_INDISPONIVEL"
    assert resultado.text == ""
    assert whisper_sem_cache == [True]  # só a tentativa local; nenhum download


def test_no_local_ainda_pode_baixar(whisper_sem_cache: list[bool]) -> None:
    stt = FasterWhisperTranscriberAdapter(model_name="small", permitir_download=True)
    stt._carregar_modelo()
    assert whisper_sem_cache == [True, False]


def test_fabrica_repassa_a_permissao() -> None:
    stt = build_audio_transcriber(
        "faster_whisper",
        model_name="small",
        base_url="",
        timeout_seconds=5,
        permitir_download=False,
    )
    assert isinstance(stt, FasterWhisperTranscriberAdapter)
    assert stt.permitir_download is False
