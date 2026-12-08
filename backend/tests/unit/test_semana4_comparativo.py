"""Testes unitários do runner reproduzível da Semana 4 (sem rede externa)."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest
from evals.runners.semana4_comparativo import run_comparison
from pydantic import SecretStr

from app.container import ServiceContainer, build_services


@pytest.fixture(scope="module")
def services() -> ServiceContainer:
    return build_services()


def test_semana4_comparativo_status_only_is_nao_avaliado(
    tmp_path: Path, services: ServiceContainer
) -> None:
    report = run_comparison(
        run_dir=tmp_path,
        models=["qwen2.5:7b", "qwen2.5:14b"],
        base_url="http://localhost:11434",
        timeout_seconds=10.0,
        status_only=True,
        services=services,
    )
    assert report["status_cientifico"] == "NAO_AVALIADO"
    assert report["execucao_real"] is False
    assert (tmp_path / "resultado.json").exists()
    assert (tmp_path / "resultado.md").exists()


def test_semana4_comparativo_synthetic_smoke_and_checkpoint_resume(
    tmp_path: Path, services: ServiceContainer
) -> None:
    first = run_comparison(
        run_dir=tmp_path,
        models=["qwen2.5:7b"],
        base_url="http://localhost:11434",
        timeout_seconds=10.0,
        limit=2,
        synthetic_smoke=True,
        services=services,
    )
    assert first["status_cientifico"] == "SMOKE_SINTETICO_NAO_E_EVIDENCIA"
    assert first["execucao_real"] is False
    summary = first["resumos"]["qwen2.5:7b"]
    assert summary["casos_executados"] == 2
    assert summary["gerados"] == 2

    with patch(
        "evals.runners.semana4_comparativo._run_case",
        side_effect=AssertionError("checkpoint deveria evitar nova execução"),
    ):
        resumed = run_comparison(
            run_dir=tmp_path,
            models=["qwen2.5:7b"],
            base_url="http://localhost:11434",
            timeout_seconds=10.0,
            limit=2,
            synthetic_smoke=True,
            services=services,
        )
    assert resumed["resumos"]["qwen2.5:7b"]["casos_executados"] == 2


def test_semana4_comparativo_records_provider_failure_without_fallback(
    tmp_path: Path, services: ServiceContainer
) -> None:
    identity = {
        "version": "0.6.0",
        "models": {"qwen2.5:7b": {"name": "qwen2.5:7b", "digest": "abc123", "size": 1}},
    }
    with (
        patch("evals.runners.semana4_comparativo.ollama_identity", return_value=identity),
        patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError("connection refused"),
        ),
    ):
        report = run_comparison(
            run_dir=tmp_path,
            models=["qwen2.5:7b"],
            base_url="http://localhost:11434",
            timeout_seconds=5.0,
            limit=1,
            autorizar_ia_externa=True,
            services=services,
        )
    assert report["status_cientifico"] == "COLETA_COM_FALHAS_PROVEDOR"
    caso = report["resultados_por_modelo"]["qwen2.5:7b"][0]
    assert caso["generation_status"] == "FALHA_PROVEDOR"
    assert caso["primary_route"] == "FALHA_ESTRICTA"
    saved = json.loads((tmp_path / "resultado.json").read_text(encoding="utf-8"))
    assert saved["resumos"]["qwen2.5:7b"]["falhas_ou_rejeicoes"] == 1
    assert not list((tmp_path / "checkpoints").glob("*.json"))


def test_semana4_comparativo_p95_outlier_and_manifest_isolation(
    tmp_path: Path, services: ServiceContainer
) -> None:
    from evals.runners.semana4_comparativo import _summarize_model

    summary = _summarize_model(
        "qwen2.5:7b",
        [
            {"generation_status": "GERADO", "wall_ms": 100.0, "latency_ms": 50.0},
            {"generation_status": "GERADO", "wall_ms": 9000.0, "latency_ms": 8900.0},
        ],
    )
    assert summary["p95_wall_ms"] == 9000.0
    assert summary["dentro_meta_rnf04_8s"] is False

    run_comparison(
        run_dir=tmp_path,
        models=["qwen2.5:7b"],
        base_url="http://localhost:11434",
        timeout_seconds=10.0,
        limit=1,
        synthetic_smoke=True,
        services=services,
    )
    identity = {
        "version": "0.6.0",
        "models": {"qwen2.5:7b": {"name": "qwen2.5:7b", "digest": "abc123", "size": 1}},
    }
    with (
        patch("evals.runners.semana4_comparativo.ollama_identity", return_value=identity),
        pytest.raises(ValueError, match="Experimento incompatível"),
    ):
        run_comparison(
            run_dir=tmp_path,
            models=["qwen2.5:7b"],
            base_url="http://localhost:11434",
            timeout_seconds=10.0,
            limit=1,
            synthetic_smoke=False,
            services=services,
        )


def test_ollama_adapter_warmup_and_think_false_for_qwen35() -> None:
    from io import BytesIO

    from app.infrastructure.llm.generator import OllamaRESTGeneratorAdapter

    captured_payloads: list[dict[str, object]] = []

    class _FakeResp(BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_urlopen(req: object, timeout: float = 0.0) -> _FakeResp:
        data = json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
        captured_payloads.append(data)
        return _FakeResp(json.dumps({"response": "ok"}).encode("utf-8"))

    adapter_qwen35 = OllamaRESTGeneratorAdapter(
        base_url="http://localhost:11434",
        model_name="qwen3.5:4b",
        keep_alive="15m",
        num_ctx=4096,
        num_predict=280,
    )
    assert adapter_qwen35.think is False
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        warmup_ms = adapter_qwen35.warmup()
        req = adapter_qwen35._request("teste")
        gen_payload = json.loads(req.data.decode("utf-8"))  # type: ignore[union-attr]
    assert warmup_ms >= 0.0
    assert captured_payloads[0]["think"] is False
    assert captured_payloads[0]["keep_alive"] == "15m"
    assert gen_payload["think"] is False
    assert gen_payload["keep_alive"] == "15m"
    assert gen_payload["options"]["num_ctx"] == 4096

    adapter_qwen25 = OllamaRESTGeneratorAdapter(model_name="qwen2.5:7b")
    assert adapter_qwen25.think is None
    req25 = adapter_qwen25._request("teste")
    assert "think" not in json.loads(req25.data.decode("utf-8"))  # type: ignore[union-attr]


def test_semana4_comparativo_bloqueio_consentimento_entra_como_falha_nao_como_llm(
    tmp_path: Path, services: ServiceContainer
) -> None:
    identity = {
        "version": "0.6.0",
        "models": {"qwen2.5:7b": {"name": "qwen2.5:7b", "digest": "abc123", "size": 1}},
    }

    def rede_proibida(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("rede/warmup não pode ser chamada quando bloqueado por consentimento")

    with (
        patch("evals.runners.semana4_comparativo.ollama_identity", return_value=identity),
        patch("urllib.request.urlopen", side_effect=rede_proibida),
    ):
        report = run_comparison(
            run_dir=tmp_path,
            models=["qwen2.5:7b"],
            base_url="http://localhost:11434",
            timeout_seconds=5.0,
            limit=1,
            warmup=True,
            services=services,
        )
    assert report["autorizar_ia_externa"] is False
    assert report["status_cientifico"] == "COLETA_COM_FALHAS_PROVEDOR"
    resumo = report["resumos"]["qwen2.5:7b"]
    assert resumo["gerados"] == 0
    assert resumo["falhas_ou_rejeicoes"] == 1
    assert resumo["warmup_ms"] is None
    caso = report["resultados_por_modelo"]["qwen2.5:7b"][0]
    assert caso["primary_route"] == "FALHA_ESTRICTA"
    assert caso["generation_status"] == "FALHA_PROVEDOR"
    assert caso["error_code"] == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
    assert not list((tmp_path / "checkpoints").glob("*.json"))


def test_semana4_comparativo_groq_sem_ollama_e_com_consentimento(
    tmp_path: Path, services: ServiceContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from io import BytesIO

    from evals.runners import semana4_comparativo

    from app.core import config

    sentinel = "gsk_sentinela_s4_nao_vazar"
    monkeypatch.setenv("APP_GROQ_API_KEY", sentinel)
    monkeypatch.setattr(config.settings, "groq_api_key", SecretStr(sentinel))

    # Sem consentimento: nenhuma chamada externa nem consulta a ollama_identity
    dir_bloqueado = tmp_path / "bloqueado"
    with (
        patch(
            "evals.runners.semana4_comparativo.ollama_identity",
            side_effect=AssertionError("groq não deve consultar ollama_identity"),
        ),
        patch("urllib.request.urlopen", side_effect=AssertionError("não pode chamar rede")),
    ):
        bloqueado = run_comparison(
            run_dir=dir_bloqueado,
            models=["llama-3.3-70b-versatile"],
            base_url="https://api.groq.com/openai/v1/chat/completions",
            timeout_seconds=10.0,
            provider="groq",
            limit=1,
            autorizar_ia_externa=False,
            services=services,
        )
    assert bloqueado["status_cientifico"] == "COLETA_COM_FALHAS_PROVEDOR"
    assert (
        bloqueado["resultados_por_modelo"]["llama-3.3-70b-versatile"][0]["error_code"]
        == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
    )

    class _FakeResp(BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    dir_ok = tmp_path / "ok"
    body = {
        "model": "llama-3.3-70b-versatile",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": ("A Farmácia de Alto Custo de Ceilândia fica na Praça do Cidadão."),
                },
            }
        ],
    }
    with (
        patch(
            "evals.runners.semana4_comparativo.ollama_identity",
            side_effect=AssertionError("groq não deve consultar ollama_identity"),
        ),
        patch("urllib.request.urlopen", return_value=_FakeResp(json.dumps(body).encode("utf-8"))),
    ):
        ok = run_comparison(
            run_dir=dir_ok,
            models=["llama-3.3-70b-versatile"],
            base_url="https://api.groq.com/openai/v1/chat/completions",
            timeout_seconds=10.0,
            provider="groq",
            limit=1,
            autorizar_ia_externa=True,
            services=services,
        )
    assert ok["provider"] == "groq"
    assert ok["status_cientifico"] == "COLETA_CONCLUIDA_REVISAO_PENDENTE"
    caso_ok = ok["resultados_por_modelo"]["llama-3.3-70b-versatile"][0]
    assert caso_ok["generation_status"] == "GERADO"
    assert caso_ok["provider"] == "groq_openai_compat"
    assert sentinel not in (dir_ok / "resultado.json").read_text(encoding="utf-8")

    dir_cli = tmp_path / "cli_status"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "semana4_comparativo.py",
            "--provider",
            "groq",
            "--pilot",
            "--status-only",
            "--run-dir",
            str(dir_cli),
        ],
    )
    assert semana4_comparativo.main() == 0
    cli_report = json.loads((dir_cli / "resultado.json").read_text(encoding="utf-8"))
    assert cli_report["provider"] == "groq"
    assert cli_report["models"] == ["qwen/qwen3.8-27b"]

    dir_gen = tmp_path / "cli_gen"
    gen_path = Path(__file__).resolve().parents[3] / "evals/datasets/semana4_generalizacao_v1.jsonl"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "semana4_comparativo.py",
            "--synthetic-smoke",
            "--scenarios-file",
            str(gen_path),
            "--run-dir",
            str(dir_gen),
        ],
    )
    assert semana4_comparativo.main() == 0
    gen_report = json.loads((dir_gen / "resultado.json").read_text(encoding="utf-8"))
    assert gen_report["casos_planejados"] == 6
    casos_gen = gen_report["resultados_por_modelo"]["qwen3.5:4b"]
    assert [c["case_id"] for c in casos_gen][0] == "gen_ceaf_gama_endereco"

    with pytest.raises(ValueError, match="request_interval_seconds"):
        run_comparison(
            run_dir=tmp_path / "intervalo_invalido",
            models=["qwen3.5:4b"],
            base_url="http://localhost:11434",
            timeout_seconds=10.0,
            synthetic_smoke=True,
            limit=1,
            request_interval_seconds=-0.5,
            services=services,
        )
