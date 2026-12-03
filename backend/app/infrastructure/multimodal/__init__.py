"""Adaptadores de extração documental e transcrição de áudio (Semana 5)."""

from app.infrastructure.multimodal.audio_transcriber import (
    FasterWhisperTranscriberAdapter,
    GroqWhisperSTTAdapter,
    STTProviderName,
    WhisperHTTPTranscriberAdapter,
    build_audio_transcriber,
)
from app.infrastructure.multimodal.pdf_extractor import PyPDFDigitalExtractor

__all__ = [
    "FasterWhisperTranscriberAdapter",
    "GroqWhisperSTTAdapter",
    "PyPDFDigitalExtractor",
    "STTProviderName",
    "WhisperHTTPTranscriberAdapter",
    "build_audio_transcriber",
]
