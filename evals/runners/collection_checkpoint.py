"""Checkpoint por braço: respostas recebidas nunca são regeneradas na retomada."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from app.application.ports import (
    GenerationResultDTO,
    GeneratorPort,
    RetrievalHitDTO,
    adaptador_usa_terceiro_externo,
)
from evals.runners.artifacts import atomic_json, digest, read_json


class CheckpointGenerator(GeneratorPort):
    def __init__(
        self,
        generator: GeneratorPort,
        directory: Path,
        *,
        min_interval_seconds: float = 0.0,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds deve ser >= 0")
        self.generator = generator
        self.directory = directory
        self.case_id = "single"
        self._min_interval_seconds = float(min_interval_seconds)
        self._sleeper = sleeper
        self._clock = clock
        self._last_uncached_at: float | None = None

    @property
    def provedor_externo(self) -> bool:  # type: ignore[override]
        return adaptador_usa_terceiro_externo(self.generator)

    def generate(
        self,
        question: str,
        evidences: tuple[RetrievalHitDTO, ...] = (),
        *,
        rag_mode: bool | None = None,
    ) -> GenerationResultDTO:
        request = {
            "case_id": self.case_id,
            "question": question,
            "evidences": [asdict(e) for e in evidences],
            "rag_mode": rag_mode,
        }
        path = self.directory / f"{digest(request)}.json"
        if path.exists():
            saved = read_json(path)
            if saved["request"] != request or digest(saved["result"]) != saved["result_sha256"]:
                raise ValueError("Checkpoint de geração corrompido")
            return GenerationResultDTO(**saved["result"])
        if self._min_interval_seconds > 0 and self._last_uncached_at is not None:
            decorrido = self._clock() - self._last_uncached_at
            restante = self._min_interval_seconds - decorrido
            if restante > 0:
                self._sleeper(restante)
        try:
            result = self.generator.generate(question, evidences, rag_mode=rag_mode)
        finally:
            self._last_uncached_at = self._clock()
        atomic_json(
            path,
            {"request": request, "result": asdict(result), "result_sha256": digest(asdict(result))},
        )
        return result
