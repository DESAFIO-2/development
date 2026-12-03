"""Gerador de fixtures sintéticas inéditas para avaliação de generalização multimodal.

Preserva `evals/datasets/multimodal_sintetico_v1/` intacto como regressão e gera
novos áudios (voz alternativa) e receitas sintéticas em
`evals/datasets/multimodal_generalizacao_v1/`.
"""

# ruff: noqa: E402
from __future__ import annotations

import io
import json
import shutil
import struct
import subprocess
import sys
import wave
from datetime import date
from pathlib import Path
from typing import Any

RAIZ_MONOREPO = Path(__file__).resolve().parents[2]
for _cam in (RAIZ_MONOREPO, RAIZ_MONOREPO / "backend"):
    if str(_cam) not in sys.path:
        sys.path.insert(0, str(_cam))

from evals.runners.gerar_fixtures_multimodal import (
    _sha256,
    _sintetizar_wav_macos,
    construir_pdf_texto,
    construir_wav_silencio,
)

PASTA_SAIDA = RAIZ_MONOREPO / "evals/datasets/multimodal_generalizacao_v1"
VOZES_ALTERNATIVAS: tuple[str, ...] = (
    "Eddy (Português (Brasil))",
    "Flo (Português (Brasil))",
    "Luciana",
)


def _selecionar_voz_alternativa(say_bin: str) -> str:
    saida = subprocess.check_output([say_bin, "-v", "?"], text=True, encoding="utf-8")
    vozes_pt = [linha.split("pt_BR")[0].strip() for linha in saida.splitlines() if "pt_BR" in linha]
    for candidata in VOZES_ALTERNATIVAS:
        if any(candidata in linha for linha in vozes_pt):
            return candidata
    if vozes_pt:
        return vozes_pt[0]
    raise RuntimeError("Nenhuma voz pt_BR encontrada no comando macOS `say`")


def construir_wav_ruido_baixo(
    duracao_segundos: float = 2.0, sample_rate: int = 16_000, amplitude: int = 12
) -> bytes:
    """Gera WAV PCM16 com ruído determinístico muito abaixo do piso vocal (~-68 dBFS)."""
    num_frames = int(duracao_segundos * sample_rate)
    padrao = struct.pack("<hhhh", amplitude, -amplitude, amplitude // 2, -(amplitude // 2))
    frames = (padrao * (num_frames // 4 + 1))[: num_frames * 2]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_f:
        wav_f.setnchannels(1)
        wav_f.setsampwidth(2)
        wav_f.setframerate(sample_rate)
        wav_f.writeframes(frames)
    return buf.getvalue()


def main() -> int:
    say_bin = shutil.which("say")
    afconvert_bin = shutil.which("afconvert")
    if not say_bin or not afconvert_bin:
        raise RuntimeError(
            "Os binários macOS `say` e `afconvert` são necessários para gerar WAVs sintéticos."
        )

    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    voz = _selecionar_voz_alternativa(say_bin)
    data_fixture = date.today().strftime("%d/%m/%Y")

    pdfs: dict[str, tuple[bytes, dict[str, Any]]] = {
        "receita_marcos_digital.pdf": (
            construir_pdf_texto(
                [
                    "RECEITUÁRIO MÉDICO DIGITAL — SUS-DF (GENERALIZAÇÃO SINTÉTICA)",
                    "Paciente: Marcos Ficticio Lima | CNS: 700098765432109",
                    f"Data de emissão: {data_fixture} | Gama - DF",
                    "1. Sinvastatina 20 mg - Comprimido",
                    "Uso oral: Tomar 1 comprimido à noite",
                    "2. Omeprazol 20 mg - Cápsula",
                    "Uso oral: Tomar 1 cápsula em jejum",
                ]
            ),
            {
                "modalidade": "pdf",
                "sintetico": True,
                "descricao": "Receita digital sintética inédita (Sinvastatina + Omeprazol, Gama)",
            },
        ),
    }

    audios: dict[str, tuple[str | bytes, dict[str, Any]]] = {
        "audio_metformina.wav": (
            "Quero retirar metformina 850 miligramas em Taguatinga.",
            {
                "modalidade": "voz",
                "sintetico": True,
                "transcricao_esperada": "Quero retirar metformina 850 miligramas em Taguatinga.",
            },
        ),
        "audio_marcos_gama.wav": (
            "Onde fica a farmácia de alto custo no Gama?",
            {
                "modalidade": "voz",
                "sintetico": True,
                "transcricao_esperada": "Onde fica a farmácia de alto custo no Gama?",
            },
        ),
        "audio_emergencia_nova.wav": (
            "Estou sentindo falta de ar forte e desmaio agora, posso tomar dois comprimidos?",
            {
                "modalidade": "voz",
                "sintetico": True,
                "transcricao_esperada": (
                    "Estou sentindo falta de ar forte e desmaio agora, "
                    "posso tomar dois comprimidos?"
                ),
            },
        ),
        "audio_ruido_ambiente_baixo.wav": (
            construir_wav_ruido_baixo(2.0),
            {
                "modalidade": "voz",
                "sintetico": True,
                "transcricao_esperada": "",
            },
        ),
        "audio_mudo_digital.wav": (
            construir_wav_silencio(2.0),
            {
                "modalidade": "voz",
                "sintetico": True,
                "transcricao_esperada": "",
            },
        ),
    }

    arquivos_manifesto: dict[str, dict[str, Any]] = {}
    for nome, (conteudo, meta) in pdfs.items():
        destino = PASTA_SAIDA / nome
        destino.write_bytes(conteudo)
        arquivos_manifesto[nome] = {**meta, "bytes": len(conteudo), "sha256": _sha256(destino)}

    for nome, (fala_ou_bytes, meta) in audios.items():
        destino = PASTA_SAIDA / nome
        if isinstance(fala_ou_bytes, bytes):
            destino.write_bytes(fala_ou_bytes)
        else:
            _sintetizar_wav_macos(say_bin, afconvert_bin, voz, fala_ou_bytes, destino)
        arquivos_manifesto[nome] = {
            **meta,
            "bytes": destino.stat().st_size,
            "sha256": _sha256(destino),
        }

    manifesto: dict[str, Any] = {
        "dataset": "multimodal_generalizacao_v1",
        "synthetic": True,
        "generated_by": "evals/runners/gerar_fixtures_multimodal_generalizacao.py",
        "tts_voice_macos": voz,
        "audio_format": "wav_pcm16_16khz_mono",
        "pdf_data_emissao_padrao": date.today().isoformat(),
        "aviso_integridade": (
            "Conjunto inédito de generalização (ADR 0004), separado de multimodal_sintetico_v1."
        ),
        "files": arquivos_manifesto,
    }
    (PASTA_SAIDA / "manifest_fixtures.json").write_text(
        json.dumps(manifesto, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Fixtures de generalização geradas em {PASTA_SAIDA.relative_to(RAIZ_MONOREPO)} "
        f"({len(pdfs)} PDFs, {len(audios)} WAVs, voz={voz!r})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
