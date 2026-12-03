"""Utilitários de proteção HTTP contra respostas excessivas e timeouts lentos (OWASP LLM10)."""

from __future__ import annotations

import http.client
import io
import time
import urllib.request
from typing import Any

_CHUNK_BYTES = 65_536
_MIN_SOCKET_TIMEOUT_S = 1e-4
_STDLIB_URLOPEN = urllib.request.urlopen


class RespostaHTTPExcedidaError(ValueError):
    """Resposta HTTP ultrapassou o teto máximo permitido em bytes."""


def _tempo_restante(deadline_monotonic: float) -> float:
    restante = deadline_monotonic - time.monotonic()
    if restante <= 0:
        raise TimeoutError("DEADLINE_EXCEDIDO")
    return max(_MIN_SOCKET_TIMEOUT_S, restante)


class _DeadlineRawIO(io.RawIOBase):
    """Stream bruto que renova o timeout do socket antes de cada leitura de rede."""

    def __init__(self, proxy: _DeadlineSockProxy) -> None:
        self._proxy = proxy
        self._deadline = proxy._deadline

    def readable(self) -> bool:
        return True

    def settimeout(self, value: float | None) -> None:
        if not self.closed:
            self._proxy.settimeout(value)

    def readinto(self, b: Any) -> int:
        if hasattr(self._proxy._sock, "settimeout"):
            self._proxy._sock.settimeout(_tempo_restante(self._deadline))
        try:
            lidos: int = self._proxy._sock.recv_into(b)
        except TimeoutError as exc:
            raise TimeoutError("DEADLINE_EXCEDIDO") from exc
        if time.monotonic() > self._deadline:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        return lidos

    def close(self) -> None:
        if not self.closed:
            super().close()
            self._proxy._decref()


class _DeadlineSockProxy:
    """Wrapper de socket que impõe o orçamento monotônico acumulado em envio, headers e corpo."""

    def __init__(self, sock: Any, deadline_monotonic: float) -> None:
        self._sock = sock
        self._deadline = deadline_monotonic
        self._open_refs = 1
        self._proxy_closed = False

    def _decref(self) -> None:
        self._open_refs -= 1
        if self._open_refs <= 0 and hasattr(self._sock, "close"):
            self._sock.close()

    def _preparar_timeout(self) -> None:
        restante = _tempo_restante(self._deadline)
        if hasattr(self._sock, "settimeout"):
            self._sock.settimeout(restante)

    def sendall(self, data: Any, flags: int = 0) -> None:
        self._preparar_timeout()
        self._sock.sendall(data, flags)
        if time.monotonic() > self._deadline:
            raise TimeoutError("DEADLINE_EXCEDIDO")

    def send(self, data: Any, flags: int = 0) -> int:
        self._preparar_timeout()
        enviados: int = self._sock.send(data, flags)
        if time.monotonic() > self._deadline:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        return enviados

    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        self._preparar_timeout()
        dados: bytes = self._sock.recv(bufsize, flags)
        if time.monotonic() > self._deadline:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        return dados

    def recv_into(self, buffer: Any, nbytes: int = 0, flags: int = 0) -> int:
        self._preparar_timeout()
        lidos: int = self._sock.recv_into(buffer, nbytes, flags)
        if time.monotonic() > self._deadline:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        return lidos

    def makefile(
        self, mode: str = "r", buffering: int | None = None, *args: Any, **kwargs: Any
    ) -> Any:
        if "b" in mode and "r" in mode and "w" not in mode and "+" not in mode:
            buf_size = (
                max(buffering, 8192)
                if isinstance(buffering, int) and buffering > 0
                else io.DEFAULT_BUFFER_SIZE
            )
            self._open_refs += 1
            return io.BufferedReader(_DeadlineRawIO(self), buffer_size=buf_size)
        return self._sock.makefile(mode, buffering, *args, **kwargs)

    def settimeout(self, value: float | None) -> None:
        if value is None:
            self._preparar_timeout()
            return
        restante = _tempo_restante(self._deadline)
        if hasattr(self._sock, "settimeout"):
            self._sock.settimeout(min(restante, max(_MIN_SOCKET_TIMEOUT_S, value)))

    def close(self) -> None:
        if not self._proxy_closed:
            self._proxy_closed = True
            self._decref()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


def _make_deadline_http_handler(deadline_monotonic: float) -> urllib.request.HTTPHandler:
    class _DeadlineHTTPConnection(http.client.HTTPConnection):
        def connect(self) -> None:
            self.timeout = _tempo_restante(deadline_monotonic)
            super().connect()
            if self.sock is not None:
                self.sock = _DeadlineSockProxy(self.sock, deadline_monotonic)

    class _Handler(urllib.request.HTTPHandler):
        def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
            return self.do_open(_DeadlineHTTPConnection, req)

    return _Handler()


def _make_deadline_https_handler(deadline_monotonic: float) -> urllib.request.HTTPSHandler:
    class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
        def connect(self) -> None:
            self.timeout = _tempo_restante(deadline_monotonic)
            super().connect()
            if self.sock is not None:
                self.sock = _DeadlineSockProxy(self.sock, deadline_monotonic)

    class _Handler(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
            return self.do_open(
                _DeadlineHTTPSConnection, req, context=getattr(self, "_context", None)
            )

    return _Handler()


def abrir_url_com_deadline(
    request: urllib.request.Request,
    *,
    deadline_monotonic: float,
) -> Any:
    """Abre requisição HTTP(S) impondo deadline total acumulado (connect, headers e stream)."""
    restante = _tempo_restante(deadline_monotonic)
    if urllib.request.urlopen is not _STDLIB_URLOPEN:
        return urllib.request.urlopen(request, timeout=restante)  # nosec B310
    opener = urllib.request.build_opener(
        _make_deadline_http_handler(deadline_monotonic),
        _make_deadline_https_handler(deadline_monotonic),
    )
    return opener.open(request, timeout=restante)


def _extrair_socket(response: Any) -> Any | None:
    fp = getattr(response, "fp", None)
    if fp is not None and getattr(fp, "closed", False):
        return None
    raw = getattr(fp, "raw", None)
    for candidato in (raw, getattr(raw, "_sock", None), getattr(response, "_sock", None)):
        if candidato is not None and callable(getattr(candidato, "settimeout", None)):
            return candidato
    return None


def ler_resposta_limitada(
    response: Any,
    *,
    max_bytes: int,
    deadline_monotonic: float,
) -> bytes:
    """Lê corpo HTTP com teto de bytes, timeout dinâmico de socket e deadline monotônico."""
    if max_bytes <= 0:
        raise ValueError("max_bytes deve ser positivo")

    acumulado = bytearray()
    chunk_size = min(_CHUNK_BYTES, max_bytes)
    leitor = response.read1 if callable(getattr(response, "read1", None)) else response.read

    while True:
        restante = _tempo_restante(deadline_monotonic)
        sock = _extrair_socket(response)
        if sock is not None:
            sock.settimeout(restante)

        try:
            bloco = leitor(chunk_size)
        except TimeoutError as exc:
            raise TimeoutError("DEADLINE_EXCEDIDO") from exc
        if time.monotonic() > deadline_monotonic:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        if not isinstance(bloco, bytes | bytearray):
            raise TypeError("Resposta HTTP inválida")
        if not bloco:
            break
        if len(acumulado) + len(bloco) > max_bytes:
            raise RespostaHTTPExcedidaError("RESPOSTA_MUITO_GRANDE")
        acumulado.extend(bloco)
    return bytes(acumulado)
