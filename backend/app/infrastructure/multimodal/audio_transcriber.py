"""Adaptadores plugáveis de transcrição de áudio (STT) em memória."""

from __future__ import annotations

import http.client
import importlib
import io
import json
import logging
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Literal

from app.application.multimodal import AudioTranscriberPort, AudioTranscriptionDTO
from app.core.config import settings
from app.seguranca.arquivos import MAX_DURACAO_AUDIO_SEGUNDOS
from app.seguranca.http_limits import (
    RespostaHTTPExcedidaError,
    abrir_url_com_deadline,
    ler_resposta_limitada,
)

logger = logging.getLogger("app.multimodal.stt")

STTProviderName = Literal["disabled", "faster_whisper", "whisper_http", "groq_whisper"]
_MAX_PCM16_BYTES = int((MAX_DURACAO_AUDIO_SEGUNDOS + 0.05) * 16_000) * 2
MAX_STT_RESPONSE_BYTES = 2 * 1024 * 1024


class _AudioLongoDemaisError(ValueError):
    def __init__(self, duracao_segundos: float) -> None:
        super().__init__("AUDIO_LONGO_DEMAIS")
        self.duracao_segundos = duracao_segundos


def _decodificar_audio_16k_mono(conteudo: bytes) -> tuple[Any, float] | None:
    """Decodifica áudio via PyAV + NumPy em 16 kHz mono float32 com corte de duração em stream.

    Evita incompatibilidade do `faster-whisper` com `PyAV >= 19`, interrompe a decodificação
    assim que ultrapassar `MAX_DURACAO_AUDIO_SEGUNDOS` (~1,9 MB de PCM) e retorna `None`
    quando as dependências opcionais (`av`, `numpy`) não estão presentes no ambiente.
    """
    try:
        av = importlib.import_module("av")
        np = importlib.import_module("numpy")
    except ImportError:
        return None

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16_000)
    raw_buffer = io.BytesIO()
    bytes_acumulados = 0
    with av.open(io.BytesIO(conteudo), mode="r") as container:
        duracao_container = getattr(container, "duration", None)
        if isinstance(duracao_container, int | float) and duracao_container > 0:
            duracao_seg = duracao_container / 1_000_000.0
            if duracao_seg > MAX_DURACAO_AUDIO_SEGUNDOS:
                raise _AudioLongoDemaisError(round(duracao_seg, 3))
        for frame in container.decode(audio=0):
            for rframe in resampler.resample(frame):
                bloco = rframe.to_ndarray().tobytes()
                bytes_acumulados += len(bloco)
                if bytes_acumulados > _MAX_PCM16_BYTES:
                    raise _AudioLongoDemaisError(round(bytes_acumulados / (16_000 * 2), 3))
                raw_buffer.write(bloco)
        for rframe in resampler.resample(None):
            bloco = rframe.to_ndarray().tobytes()
            bytes_acumulados += len(bloco)
            if bytes_acumulados > _MAX_PCM16_BYTES:
                raise _AudioLongoDemaisError(round(bytes_acumulados / (16_000 * 2), 3))
            raw_buffer.write(bloco)

    audio = np.frombuffer(raw_buffer.getbuffer(), dtype=np.int16).astype(np.float32) / 32768.0
    duracao = round(len(audio) / 16_000.0, 3)
    return audio, duracao


class FasterWhisperTranscriberAdapter(AudioTranscriberPort):
    """Transcrição local em CPU via faster-whisper (extra opcional `stt`)."""

    provedor_externo: bool = False

    def __init__(
        self,
        *,
        model_name: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        beam_size: int = 1,
        language: str = "pt",
        permitir_download: bool = True,
    ) -> None:
        self.model_name = model_name
        # Fora do local é False: o modelo precisa já estar na máquina (OWASP LLM04).
        self.permitir_download = permitir_download
        self.device = device
        self.compute_type = compute_type
        self.beam_size = beam_size
        self.language = language
        self._modelo: Any | None = None
        self._lock = threading.Lock()

    def _carregar_modelo(self) -> Any:
        if self._modelo is not None:
            return self._modelo
        with self._lock:
            if self._modelo is None:
                modulo = importlib.import_module("faster_whisper")
                whisper_cls = modulo.WhisperModel
                try:
                    self._modelo = whisper_cls(
                        self.model_name,
                        device=self.device,
                        compute_type=self.compute_type,
                        local_files_only=True,
                    )
                except Exception:
                    if not self.permitir_download:
                        # Sem cópia local fora do desenvolvimento: falha explícita
                        # (STT_INDISPONIVEL), nunca download de modelo sem versão fixa.
                        raise
                    self._modelo = whisper_cls(
                        self.model_name,
                        device=self.device,
                        compute_type=self.compute_type,
                        local_files_only=False,
                    )
        return self._modelo

    def transcrever(self, conteudo: bytes, *, formato: str) -> AudioTranscriptionDTO:
        inicio = time.perf_counter()
        try:
            modelo = self._carregar_modelo()
        except ImportError:
            latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
            return AudioTranscriptionDTO(
                text="",
                language=self.language,
                duration_seconds=None,
                provider="faster_whisper",
                model_name=self.model_name,
                latency_ms=latencia_ms,
                error_code="STT_DEPENDENCIA_AUSENTE",
            )
        except Exception as exc:
            logger.warning("stt_init_error", extra={"erro_tipo": type(exc).__name__})
            latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
            return AudioTranscriptionDTO(
                text="",
                language=self.language,
                duration_seconds=None,
                provider="faster_whisper",
                model_name=self.model_name,
                latency_ms=latencia_ms,
                error_code="STT_INDISPONIVEL",
            )

        try:
            try:
                decodificado = _decodificar_audio_16k_mono(conteudo)
            except _AudioLongoDemaisError as exc:
                latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
                return AudioTranscriptionDTO(
                    text="",
                    language=self.language,
                    duration_seconds=exc.duracao_segundos,
                    provider="faster_whisper",
                    model_name=self.model_name,
                    latency_ms=latencia_ms,
                    error_code="AUDIO_LONGO_DEMAIS",
                )
            entrada_modelo: Any
            duracao_decodificada: float | None = None
            if decodificado is not None:
                entrada_modelo, duracao_decodificada = decodificado
                if duracao_decodificada > MAX_DURACAO_AUDIO_SEGUNDOS:
                    latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
                    return AudioTranscriptionDTO(
                        text="",
                        language=self.language,
                        duration_seconds=duracao_decodificada,
                        provider="faster_whisper",
                        model_name=self.model_name,
                        latency_ms=latencia_ms,
                        error_code="AUDIO_LONGO_DEMAIS",
                    )
            else:
                entrada_modelo = io.BytesIO(conteudo)

            segmentos, info = modelo.transcribe(
                entrada_modelo,
                language=self.language,
                beam_size=self.beam_size,
                vad_filter=True,
            )
            duracao_bruta = getattr(info, "duration", duracao_decodificada)
            duracao = (
                round(float(duracao_bruta), 3)
                if duracao_bruta is not None
                else duracao_decodificada
            )
            if duracao is not None and duracao > MAX_DURACAO_AUDIO_SEGUNDOS:
                latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
                return AudioTranscriptionDTO(
                    text="",
                    language=getattr(info, "language", self.language),
                    duration_seconds=duracao,
                    provider="faster_whisper",
                    model_name=self.model_name,
                    latency_ms=latencia_ms,
                    error_code="AUDIO_LONGO_DEMAIS",
                )
            texto = " ".join(
                seg.text.strip() for seg in segmentos if getattr(seg, "text", "").strip()
            ).strip()
            latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
            return AudioTranscriptionDTO(
                text=texto,
                language=getattr(info, "language", self.language),
                duration_seconds=duracao,
                provider="faster_whisper",
                model_name=self.model_name,
                latency_ms=latencia_ms,
            )
        except Exception as exc:
            logger.warning("stt_transcribe_error", extra={"erro_tipo": type(exc).__name__})
            latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
            return AudioTranscriptionDTO(
                text="",
                language=self.language,
                duration_seconds=None,
                provider="faster_whisper",
                model_name=self.model_name,
                latency_ms=latencia_ms,
                error_code="STT_INDISPONIVEL",
            )


def _montar_multipart(
    conteudo: bytes,
    *,
    filename: str,
    campos: dict[str, str],
) -> tuple[bytes, str]:
    boundary = f"----RemediaBoundary{uuid.uuid4().hex}"
    partes: list[bytes] = []
    for nome, valor in campos.items():
        cabecalho = f'--{boundary}\r\nContent-Disposition: form-data; name="{nome}"\r\n\r\n'
        partes.append(f"{cabecalho}{valor}\r\n".encode())
    partes.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
    )
    partes.append(conteudo)
    partes.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={boundary}"


def _validar_base_url(base_url: str) -> str:
    """Permite apenas URLs HTTP/HTTPS com host válido (previne `file://` / CWE-22)."""
    limpa = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(limpa)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Esquema de URL inválido para provedor Whisper HTTP")
    return limpa


def _segmentos_indicam_silencio(parsed: dict[str, Any]) -> bool:
    segments = parsed.get("segments")
    if not isinstance(segments, list) or not segments:
        return False
    metricas: list[tuple[float, float | None]] = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        raw_prob = seg.get("no_speech_prob")
        if (
            isinstance(raw_prob, int | float)
            and not isinstance(raw_prob, bool)
            and math.isfinite(float(raw_prob))
        ):
            raw_lp = seg.get("avg_logprob")
            lp = (
                float(raw_lp)
                if isinstance(raw_lp, int | float)
                and not isinstance(raw_lp, bool)
                and math.isfinite(float(raw_lp))
                else None
            )
            metricas.append((float(raw_prob), lp))
    if not metricas:
        return False
    return all(
        prob >= 0.80 or (prob >= 0.60 and lp is not None and lp <= -1.0) for prob, lp in metricas
    )


def _transcrever_whisper_openai_compat(
    *,
    endpoint_url: str,
    provider_name: str,
    model_name: str,
    language: str,
    timeout_seconds: float,
    conteudo: bytes,
    formato: str,
    prompt: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> AudioTranscriptionDTO:
    inicio = time.perf_counter()
    ext = "".join(ch for ch in formato.lower() if ch.isalnum()) or "wav"
    campos = {
        "model": model_name,
        "language": language,
        "response_format": "verbose_json",
    }
    if prompt and prompt.strip():
        campos["prompt"] = prompt.strip()
    body, content_type = _montar_multipart(
        conteudo,
        filename=f"audio.{ext}",
        campos=campos,
    )
    headers = {"Content-Type": content_type, **(extra_headers or {})}
    req = urllib.request.Request(
        endpoint_url,
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        deadline = time.monotonic() + float(timeout_seconds)
        with abrir_url_com_deadline(req, deadline_monotonic=deadline) as resp:
            raw_bytes = ler_resposta_limitada(
                resp,
                max_bytes=MAX_STT_RESPONSE_BYTES,
                deadline_monotonic=deadline,
            )
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("text"), str):
            raise ValueError("Resposta STT sem campo textual 'text'")
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        http.client.HTTPException,
        RespostaHTTPExcedidaError,
        TimeoutError,
        json.JSONDecodeError,
        ValueError,
        OSError,
    ) as exc:
        extra_log: dict[str, Any] = {"erro_tipo": type(exc).__name__, "provedor": provider_name}
        if isinstance(exc, urllib.error.HTTPError):
            extra_log["http_status"] = exc.code
        logger.warning("stt_http_error", extra=extra_log)
        latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
        return AudioTranscriptionDTO(
            text="",
            language=language,
            duration_seconds=None,
            provider=provider_name,
            model_name=model_name,
            latency_ms=latencia_ms,
            error_code="STT_INDISPONIVEL",
        )

    dur_raw = parsed.get("duration")
    duracao: float | None
    if dur_raw is None:
        duracao = None
    elif (
        isinstance(dur_raw, int | float)
        and not isinstance(dur_raw, bool)
        and math.isfinite(float(dur_raw))
        and float(dur_raw) >= 0.0
    ):
        duracao = round(float(dur_raw), 3)
    else:
        logger.warning(
            "stt_http_error",
            extra={"erro_tipo": "InvalidDuration", "provedor": provider_name},
        )
        latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
        return AudioTranscriptionDTO(
            text="",
            language=language,
            duration_seconds=None,
            provider=provider_name,
            model_name=model_name,
            latency_ms=latencia_ms,
            error_code="STT_INDISPONIVEL",
        )

    latencia_ms = round((time.perf_counter() - inicio) * 1000, 2)
    if duracao is not None and duracao > MAX_DURACAO_AUDIO_SEGUNDOS:
        return AudioTranscriptionDTO(
            text="",
            language=str(parsed.get("language") or language),
            duration_seconds=duracao,
            provider=provider_name,
            model_name=model_name,
            latency_ms=latencia_ms,
            error_code="AUDIO_LONGO_DEMAIS",
        )
    texto_final = "" if _segmentos_indicam_silencio(parsed) else parsed["text"].strip()
    return AudioTranscriptionDTO(
        text=texto_final,
        language=str(parsed.get("language") or language),
        duration_seconds=duracao,
        provider=provider_name,
        model_name=model_name,
        latency_ms=latencia_ms,
    )


class WhisperHTTPTranscriberAdapter(AudioTranscriberPort):
    """Cliente HTTP compatível com OpenAI Whisper (/v1/audio/transcriptions)."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8001",
        model_name: str = "whisper-1",
        timeout_seconds: float = 30.0,
        language: str = "pt",
        provedor_externo: bool = True,
    ) -> None:
        self.base_url = _validar_base_url(base_url)
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.language = language
        self.provedor_externo = provedor_externo

    def transcrever(self, conteudo: bytes, *, formato: str) -> AudioTranscriptionDTO:
        base_url = _validar_base_url(self.base_url)
        return _transcrever_whisper_openai_compat(
            endpoint_url=f"{base_url}/v1/audio/transcriptions",
            provider_name="whisper_http",
            model_name=self.model_name,
            language=self.language,
            timeout_seconds=self.timeout_seconds,
            conteudo=conteudo,
            formato=formato,
        )


class GroqWhisperSTTAdapter(AudioTranscriberPort):
    """Adaptador Groq Whisper (/openai/v1/audio/transcriptions) sempre externo (ADR 0012)."""

    ENDPOINT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
    provedor_externo: bool = True

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str | None = None,
        timeout_seconds: float = 30.0,
        language: str = "pt",
        prompt: str | None = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else settings.groq_api_key.get_secret_value()
        ).strip()
        self.model_name = (
            model_name if model_name is not None else settings.groq_stt_model
        ).strip()
        self.timeout_seconds = timeout_seconds
        self.language = language
        self.prompt = prompt

    def transcrever(self, conteudo: bytes, *, formato: str) -> AudioTranscriptionDTO:
        if not self.api_key:
            return AudioTranscriptionDTO(
                text="",
                language=self.language,
                duration_seconds=None,
                provider="groq_whisper",
                model_name=self.model_name,
                latency_ms=0.0,
                error_code="CHAVE_NAO_CONFIGURADA",
            )
        if not self.model_name:
            return AudioTranscriptionDTO(
                text="",
                language=self.language,
                duration_seconds=None,
                provider="groq_whisper",
                model_name="",
                latency_ms=0.0,
                error_code="MODELO_NAO_CONFIGURADO",
            )
        return _transcrever_whisper_openai_compat(
            endpoint_url=self.ENDPOINT_URL,
            provider_name="groq_whisper",
            model_name=self.model_name,
            language=self.language,
            timeout_seconds=self.timeout_seconds,
            conteudo=conteudo,
            formato=formato,
            prompt=self.prompt,
            extra_headers={
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "sus-cidadao-backend/0.1",
            },
        )


def build_audio_transcriber(
    provider: STTProviderName,
    *,
    model_name: str,
    base_url: str = "",
    timeout_seconds: float = 30.0,
    permitir_download: bool = True,
    provedor_externo: bool | None = None,
    api_key: str | None = None,
) -> AudioTranscriberPort | None:
    """Constrói adaptador STT explícito; padrão `disabled` retorna None sem downloads.

    `permitir_download=False` (API fora do local) exige o modelo do faster-whisper já
    presente na máquina: baixe com `make stt-modelo` no build ou no provisionamento.
    """
    if provider == "disabled":
        return None
    if provider == "faster_whisper":
        return FasterWhisperTranscriberAdapter(
            model_name=model_name, permitir_download=permitir_download
        )
    if provider == "whisper_http":
        return WhisperHTTPTranscriberAdapter(
            base_url=base_url,
            model_name=model_name,
            timeout_seconds=timeout_seconds,
            provedor_externo=True if provedor_externo is None else provedor_externo,
        )
    if provider == "groq_whisper":
        return GroqWhisperSTTAdapter(
            api_key=api_key,
            model_name=model_name,
            timeout_seconds=timeout_seconds,
        )
    raise ValueError(f"Provedor STT inválido: {provider}")
