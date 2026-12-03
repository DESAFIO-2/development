"""Utilitários de proteção HTTP contra respostas excessivas e timeouts lentos (OWASP LLM10)."""

from __future__ import annotations

import time
from typing import Any

_CHUNK_BYTES = 65_536


class RespostaHTTPExcedidaError(ValueError):
    """Resposta HTTP ultrapassou o teto máximo permitido em bytes."""


def ler_resposta_limitada(
    response: Any,
    *,
    max_bytes: int,
    deadline_monotonic: float,
) -> bytes:
    """Lê corpo HTTP em blocos com teto de bytes e deadline monotônico acumulado."""
    if max_bytes <= 0:
        raise ValueError("max_bytes deve ser positivo")

    acumulado = bytearray()
    chunk_size = min(_CHUNK_BYTES, max_bytes)
    while True:
        if time.monotonic() > deadline_monotonic:
            raise TimeoutError("DEADLINE_EXCEDIDO")
        try:
            bloco = response.read(chunk_size)
        except TypeError:
            bloco = response.read()
            if not isinstance(bloco, bytes | bytearray):
                raise TypeError("Resposta HTTP inválida") from None
            if time.monotonic() > deadline_monotonic:
                raise TimeoutError("DEADLINE_EXCEDIDO") from None
            if len(bloco) > max_bytes:
                raise RespostaHTTPExcedidaError("RESPOSTA_MUITO_GRANDE") from None
            return bytes(bloco)

        if not bloco:
            break
        acumulado.extend(bloco)
        if len(acumulado) > max_bytes:
            raise RespostaHTTPExcedidaError("RESPOSTA_MUITO_GRANDE")
    return bytes(acumulado)
