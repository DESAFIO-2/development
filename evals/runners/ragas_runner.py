"""Atalho de compatibilidade: o benchmark agora é `benchmark_recuperacao.py`.

O nome antigo sugeria RAGAS, mas o benchmark calcula métricas de recuperação e
roteamento determinísticas (Regra 2 das diretrizes de integridade). O caminho
continua existindo porque manifestos de evidência antigos (docs/reviews/) o citam.
Use `make benchmark` ou `evals/runners/benchmark_recuperacao.py`.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.runners.benchmark_recuperacao import *  # noqa: E402,F401,F403
from evals.runners.benchmark_recuperacao import main  # noqa: E402

if __name__ == "__main__":
    warnings.warn(
        "ragas_runner.py foi renomeado para benchmark_recuperacao.py (não é RAGAS).",
        DeprecationWarning,
        stacklevel=1,
    )
    sys.exit(main())
