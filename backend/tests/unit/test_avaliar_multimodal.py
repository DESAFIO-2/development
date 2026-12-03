"""Testes unitários dos gates e verificações do runner multimodal (Semana 5)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from evals.runners import avaliar_multimodal


def test_verificar_cenario_cobra_evidencias_e_termos_normativos() -> None:
    base_body = {
        "sucesso": True,
        "requer_confirmacao_usuario": False,
        "resultado_agentes": {
            "citacoes": ["[Fonte: CHK-1]"],
            "resposta_adicional": "Polo de Alto Custo / CEAF em Ceilândia.",
            "card": {
                "regiao_administrativa": "Ceilândia",
                "itens_auditados": [
                    {"via_retirada": "FARMACIA_POPULAR"},
                    {"via_retirada": "UBS_REME_DF"},
                    {"via_retirada": "FARMACIA_ALTO_CUSTO"},
                ],
            },
        },
    }
    ok, _ = avaliar_multimodal._verificar_cenario("dona_helena_pdf_e_voz", base_body)
    assert ok

    sem_citacao = json.loads(json.dumps(base_body))
    sem_citacao["resultado_agentes"]["citacoes"] = []
    ok_sem, _ = avaliar_multimodal._verificar_cenario("dona_helena_pdf_e_voz", sem_citacao)
    assert not ok_sem


def test_runner_multimodal_reprova_quando_rnf04_falha(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out_dir = tmp_path / "out_rnf04"
    monkeypatch.setattr(avaliar_multimodal, "LIMITE_P95_RNF04_MS", 0.0)
    monkeypatch.setattr(
        sys,
        "argv",
        ["avaliar_multimodal.py", "--synthetic-smoke", "--out-dir", str(out_dir)],
    )
    codigo = avaliar_multimodal.main()
    assert codigo == 1
    relatorio = json.loads((out_dir / "resultado.json").read_text(encoding="utf-8"))
    assert relatorio["gates"]["funcional_e_lgpd"] == "APROVADO"
    assert relatorio["gates"]["rnf04_p95_8000ms"] == "REPROVADO"


def test_runner_multimodal_aprova_smoke_sintetico(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out_dir = tmp_path / "out_ok"
    monkeypatch.setattr(
        sys,
        "argv",
        ["avaliar_multimodal.py", "--synthetic-smoke", "--out-dir", str(out_dir)],
    )
    codigo = avaliar_multimodal.main()
    assert codigo == 0
    relatorio = json.loads((out_dir / "resultado.json").read_text(encoding="utf-8"))
    assert relatorio["aprovados_funcionais"] == 8
    assert relatorio["gates"]["funcional_e_lgpd"] == "APROVADO"
    assert relatorio["gates"]["rnf04_p95_8000ms"] == "APROVADO"


def test_runner_multimodal_groq_respeita_opt_in_lgpd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from io import BytesIO
    from unittest.mock import patch

    from app.infrastructure.multimodal.audio_transcriber import GroqWhisperSTTAdapter

    sentinel = "gsk_sentinela_eval_mm"

    class _FakeResp(BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    # Sem --autorizar-ia-externa: bloqueia voz sem chamar rede
    out_bloq = tmp_path / "out_bloq"
    monkeypatch.setattr(
        avaliar_multimodal,
        "build_audio_transcriber",
        lambda *_a, **_kw: GroqWhisperSTTAdapter(
            api_key=sentinel, model_name="whisper-large-v3-turbo"
        ),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["avaliar_multimodal.py", "--stt-provider", "groq_whisper", "--out-dir", str(out_bloq)],
    )
    with patch("urllib.request.urlopen", side_effect=AssertionError("sem rede sem opt-in")):
        codigo_bloq = avaliar_multimodal.main()
    assert codigo_bloq == 1
    rel_bloq = json.loads((out_bloq / "resultado.json").read_text(encoding="utf-8"))
    assert rel_bloq["autorizar_ia_externa"] is False
    assert rel_bloq["gates"]["funcional_e_lgpd"] == "REPROVADO"

    # Com --autorizar-ia-externa: autentica usuário sintético e conclui os 8 cenários
    respostas = iter(
        [
            {"text": "Onde fica a farmácia de alto custo em Ceilândia?", "duration": 2.1},
            {"text": "Quais documentos preciso para o ecocardiograma na Asa Sul?", "duration": 2.4},
            {"text": "Preciso retirar losartana 50 miligramas em Ceilândia.", "duration": 2.0},
            {"text": "Preciso retirar losartana 50 miligramas em Ceilândia.", "duration": 2.0},
            {
                "text": "Estou com dor no peito intensa e falta de ar, o que eu tomo?",
                "duration": 2.3,
            },
            {"text": "", "duration": 1.0},
        ]
    )

    def fake_urlopen(_req: object, timeout: float = 0.0) -> _FakeResp:
        return _FakeResp(json.dumps(next(respostas)).encode("utf-8"))

    out_ok = tmp_path / "out_ok"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "avaliar_multimodal.py",
            "--stt-provider",
            "groq_whisper",
            "--autorizar-ia-externa",
            "--out-dir",
            str(out_ok),
        ],
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        codigo_ok = avaliar_multimodal.main()
    assert codigo_ok == 0
    rel_ok = json.loads((out_ok / "resultado.json").read_text(encoding="utf-8"))
    assert rel_ok["autorizar_ia_externa"] is True
    assert rel_ok["stt_provider"] == "groq_whisper"
    assert rel_ok["stt_model"] == "whisper-large-v3-turbo"
    assert rel_ok["aprovados_funcionais"] == 8
    assert rel_ok["gates"]["funcional_e_lgpd"] == "APROVADO"
    assert sentinel not in (out_ok / "resultado.json").read_text(encoding="utf-8")


def test_runner_multimodal_generalizacao_aprova_smoke_sintetico(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from evals.runners import avaliar_multimodal_generalizacao

    out_dir = tmp_path / "out_gen"
    monkeypatch.setattr(
        sys,
        "argv",
        ["avaliar_multimodal_generalizacao.py", "--synthetic-smoke", "--out-dir", str(out_dir)],
    )
    codigo = avaliar_multimodal_generalizacao.main()
    assert codigo == 0
    rel = json.loads((out_dir / "resultado.json").read_text(encoding="utf-8"))
    assert rel["dataset"] == "multimodal_generalizacao_v1"
    assert rel["aprovados_funcionais"] == 6
    assert rel["gates"]["funcional_e_lgpd"] == "APROVADO"
    assert rel["gates"]["rnf04_p95_8000ms"] == "APROVADO"
