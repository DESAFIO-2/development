"""Testes offline de contrato, segurança e LGPD para os adaptadores Groq (LLM e STT)."""

from __future__ import annotations

import io
import json
import logging
import struct
import urllib.error
import wave
from email.message import Message
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

import app.container as container_mod
from app.application.agents import AgentRequest, GenerationFailure
from app.application.ports import RetrievalHitDTO, adaptador_usa_terceiro_externo
from app.core.config import Settings
from app.domain.usuario import VERSAO_TERMO_LGPD
from app.infrastructure.llm.generator import (
    PROMPT_VERSION_V3,
    GroqRESTGeneratorAdapter,
    build_generator,
)
from app.infrastructure.multimodal.audio_transcriber import (
    GroqWhisperSTTAdapter,
    build_audio_transcriber,
)
from app.main import app

HIT = RetrievalHitDTO(
    chunk_id="CHK-PFPB-001",
    score=0.95,
    source_id="PORTARIA_GM_MS_3677_2024",
    document_title="Portaria GM/MS nº 3.677/2024",
    section="Elenco 100% Gratuito",
    page_number=11,
    route_category="FARMACIA_POPULAR",
    text="A losartana potássica 50 mg é gratuita na Farmácia Popular.",
    matched_dcb="losartana potássica",
)


class _FakeHTTPResponse(io.BytesIO):
    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _wav_pcm(duracao_segundos: float = 1.0, sample_rate: int = 16_000) -> bytes:
    num_frames = int(duracao_segundos * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_f:
        wav_f.setnchannels(1)
        wav_f.setsampwidth(2)
        wav_f.setframerate(sample_rate)
        wav_f.writeframes(
            (struct.pack("<hh", 2500, -2500) * (num_frames // 2 + 1))[: num_frames * 2]
        )
    return buf.getvalue()


def _pdf_digital(linhas: list[str]) -> bytes:
    ops = ["BT", "/F1 11 Tf", "50 760 Td"]
    for idx, linha in enumerate(linhas):
        escapada = linha.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            ops.append("0 -16 Td")
        ops.append(f"({escapada}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("cp1252", errors="replace")
    objetos: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        (
            b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >> endobj\n"
        ),
        (
            f"5 0 obj << /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objetos:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return buf.getvalue()


def test_resolucao_modelo_groq_nao_herda_defaults_locais(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr("gsk_sentinela_container"),
    )
    assert cfg.resolver_agents_model() == "qwen/qwen3.8-27b"
    assert cfg.resolver_stt_model() == "whisper-large-v3-turbo"

    cfg_custom = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        agents_model="llama-3.1-8b-instant",
        stt_provider="groq_whisper",
        stt_model="whisper-large-v3",
        groq_api_key=SecretStr("gsk_sentinela_container"),
    )
    assert cfg_custom.resolver_agents_model() == "llama-3.1-8b-instant"
    assert cfg_custom.resolver_stt_model() == "whisper-large-v3"

    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()
    assert services.audio_transcriber is not None
    assert isinstance(services.audio_transcriber, GroqWhisperSTTAdapter)
    assert services.audio_transcriber.model_name == "whisper-large-v3-turbo"
    assert services.audio_transcriber.api_key == "gsk_sentinela_container"
    assert adaptador_usa_terceiro_externo(services.audio_transcriber) is True

    gerador = services.agents.generator  # type: ignore[attr-defined]
    assert isinstance(gerador, GroqRESTGeneratorAdapter)
    assert gerador.model_name == "qwen/qwen3.8-27b"
    assert gerador.api_key == "gsk_sentinela_container"
    assert adaptador_usa_terceiro_externo(gerador) is True


def test_container_stt_groq_local_sem_chave_nao_derruba_boot_e_producao_bloqueia(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.core.politica_llm import PoliticaLLMViolada

    caplog.set_level(logging.WARNING, logger="app.container")
    cfg_local = Settings(
        _env_file=None,
        environment="local",
        agents_provider="deterministic",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr(""),
    )
    monkeypatch.setattr(container_mod, "settings", cfg_local)
    services = container_mod.build_services()
    assert isinstance(services.audio_transcriber, GroqWhisperSTTAdapter)
    assert any(r.message == "stt_groq_sem_chave" for r in caplog.records)
    with patch("urllib.request.urlopen", side_effect=AssertionError("sem rede sem chave")):
        res = services.audio_transcriber.transcrever(_wav_pcm(1.0), formato="wav")
    assert res.error_code == "CHAVE_NAO_CONFIGURADA"

    cfg_prod_bloqueado = Settings(
        _env_file=None,
        environment="producao",
        agents_provider="deterministic",
        stt_provider="groq_whisper",
        groq_termo_confirmado=False,
        groq_api_key=SecretStr(""),
    )
    monkeypatch.setattr(container_mod, "settings", cfg_prod_bloqueado)
    with pytest.raises(PoliticaLLMViolada, match="APP_STT_EXTERNO_LIBERADO"):
        container_mod.build_services()


def test_groq_llm_sucesso_pii_mascarado_e_citacao_v3() -> None:
    sentinel = "gsk_sentinela_llm_2026"
    adapter = build_generator(
        "groq",
        api_key=sentinel,
        model_name="llama-3.3-70b-versatile",
        prompt_version=PROMPT_VERSION_V3,
    )
    assert isinstance(adapter, GroqRESTGeneratorAdapter)
    body = {
        "model": "llama-3.3-70b-versatile",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "Retire na Farmácia Popular [CHK-PFPB-001].",
                },
            }
        ],
        "usage": {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32},
    }
    captured: list[Any] = []

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeHTTPResponse:
        captured.append(req)
        return _FakeHTTPResponse(json.dumps(body).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = adapter.generate("Meu CPF é 123.456.789-00, onde retiro losartana?", (HIT,))

    assert res.error_code is None
    assert res.provider == "groq_openai_compat"
    assert res.model_name == "llama-3.3-70b-versatile"
    assert "Portaria GM/MS nº 3.677/2024, p. 11" in res.text
    assert res.provider_metadata is not None
    assert res.provider_metadata["finish_reason"] == "stop"
    assert res.provider_metadata["total_tokens"] == 32

    req = captured[0]
    assert req.full_url == GroqRESTGeneratorAdapter.ENDPOINT_URL
    assert req.get_header("Authorization") == f"Bearer {sentinel}"
    payload = json.loads(req.data.decode("utf-8"))
    assert payload["temperature"] == 0.0
    assert payload["max_tokens"] == 450
    assert "123.456.789-00" not in json.dumps(payload)


def test_groq_llm_truncamento_erros_e_zero_vazamento(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    sentinel = "gsk_sentinela_segredo_nao_vazar"

    sem_chave = GroqRESTGeneratorAdapter(api_key="", model_name="llama-3.3-70b-versatile")
    with patch("urllib.request.urlopen", side_effect=AssertionError("sem rede")):
        r_sem = sem_chave.generate("Onde pego losartana?", (HIT,))
    assert r_sem.error_code == "CHAVE_NAO_CONFIGURADA"
    assert r_sem.text == ""

    adapter = GroqRESTGeneratorAdapter(api_key=sentinel, model_name="llama-3.3-70b-versatile")
    trunc_body = {
        "model": "llama-3.3-70b-versatile",
        "choices": [
            {
                "index": 0,
                "finish_reason": "length",
                "message": {"role": "assistant", "content": "Texto cortado"},
            }
        ],
    }
    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(json.dumps(trunc_body).encode("utf-8")),
    ):
        r_trunc = adapter.generate("Onde pego losartana?", (HIT,))
    assert r_trunc.error_code == "RESPOSTA_TRUNCADA"
    assert r_trunc.text == "Texto cortado"

    for exc, esperado in (
        (
            urllib.error.HTTPError(
                f"https://api.groq.com/fail?key={sentinel}",
                429,
                f"rate limit {sentinel}",
                Message(),
                None,
            ),
            "HTTP_429",
        ),
        (TimeoutError(sentinel), "TRANSPORTE_INDISPONIVEL"),
        (urllib.error.URLError(sentinel), "TRANSPORTE_INDISPONIVEL"),
    ):
        with patch("urllib.request.urlopen", side_effect=exc):
            err = adapter.generate("Onde pego losartana?", (HIT,))
        assert err.error_code == esperado
        assert err.text == ""
        assert sentinel not in repr(err)
        assert sentinel not in caplog.text


def test_groq_stt_sucesso_erros_duracao_e_zero_vazamento(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="app.multimodal.stt")
    sentinel = "gsk_sentinela_stt_secret"

    sem_chave = build_audio_transcriber(
        "groq_whisper", model_name="whisper-large-v3-turbo", api_key=""
    )
    assert isinstance(sem_chave, GroqWhisperSTTAdapter)
    with patch("urllib.request.urlopen", side_effect=AssertionError("sem rede")):
        r_sem = sem_chave.transcrever(_wav_pcm(1.0), formato="wav")
    assert r_sem.error_code == "CHAVE_NAO_CONFIGURADA"

    adapter = GroqWhisperSTTAdapter(
        api_key=sentinel, model_name="whisper-large-v3-turbo", timeout_seconds=15.0
    )
    captured: list[Any] = []

    def ok_urlopen(req: Any, timeout: float = 0.0) -> _FakeHTTPResponse:
        captured.append(req)
        return _FakeHTTPResponse(
            json.dumps(
                {"text": "Onde retiro losartana?", "language": "pt", "duration": 2.4}
            ).encode("utf-8")
        )

    with patch("urllib.request.urlopen", side_effect=ok_urlopen):
        ok = adapter.transcrever(_wav_pcm(1.0), formato="wav")
    assert ok.error_code is None
    assert ok.text == "Onde retiro losartana?"
    assert ok.duration_seconds == 2.4
    assert ok.provider == "groq_whisper"
    assert captured[0].full_url == GroqWhisperSTTAdapter.ENDPOINT_URL
    assert captured[0].get_header("Authorization") == f"Bearer {sentinel}"
    assert b'name="model"\r\n\r\nwhisper-large-v3-turbo' in captured[0].data
    assert b'name="response_format"\r\n\r\nverbose_json' in captured[0].data

    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(
            json.dumps({"text": "longo", "duration": 61.5}).encode("utf-8")
        ),
    ):
        longo = adapter.transcrever(_wav_pcm(1.0), formato="wav")
    assert longo.error_code == "AUDIO_LONGO_DEMAIS"

    for payload in (
        b"nao-json",
        json.dumps({"text": "x", "duration": -1.0}).encode("utf-8"),
        json.dumps({"text": "x", "duration": True}).encode("utf-8"),
        b'{"text": "x", "duration": NaN}',
        b'{"sem_text": 1}',
    ):
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
            invalido = adapter.transcrever(_wav_pcm(1.0), formato="wav")
        assert invalido.error_code == "STT_INDISPONIVEL"

    for exc in (
        urllib.error.HTTPError(
            f"https://api.groq.com/fail?token={sentinel}",
            401,
            f"unauthorized {sentinel}",
            Message(),
            None,
        ),
        TimeoutError(sentinel),
        urllib.error.URLError(sentinel),
    ):
        with patch("urllib.request.urlopen", side_effect=exc):
            err = adapter.transcrever(_wav_pcm(1.0), formato="wav")
        assert err.error_code == "STT_INDISPONIVEL"
        assert sentinel not in repr(err)
        assert sentinel not in caplog.text


def test_groq_orquestrador_e_multimodal_bloqueiam_sem_consentimento_lgpd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr("gsk_sentinela_lgpd"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()

    with patch("urllib.request.urlopen", side_effect=AssertionError("não pode chamar rede")):
        # 1) Orquestrador direto sem autorizar_ia_externa
        det = services.agents.executar(
            AgentRequest.model_validate(
                {
                    "itens": [{"nome_digitado": "losartana 50 mg"}],
                    "pergunta_adicional": "Onde retiro esse remédio?",
                }
            ),
            autorizar_ia_externa=False,
        )
        assert det.generation.status == "DETERMINISTICO"
        with pytest.raises(GenerationFailure) as exc:
            services.agents.executar(
                AgentRequest.model_validate(
                    {
                        "itens": [{"nome_digitado": "losartana 50 mg"}],
                        "pergunta_adicional": "Onde retiro esse remédio?",
                    }
                ),
                strict=True,
                autorizar_ia_externa=False,
            )
        assert exc.value.metadata.error_code == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"

        # 2) Fluxo HTTP autenticado: conta sem opt-in bloqueia STT (inclusive PDF+áudio) e LLM
        with TestClient(app) as client:
            container_mod.set_services(services)
            try:
                sem_optin = client.post(
                    "/api/v1/auth/cadastro",
                    json={
                        "cpf": "52998224725",
                        "senha": "SenhaTeste#2026Seguro",
                        "consentimento": {
                            "versao_termo": VERSAO_TERMO_LGPD,
                            "aceito": True,
                            "escopo_ia_externa": False,
                        },
                    },
                ).json()["access_token"]
                resp_mm = client.post(
                    "/api/v1/agents/multimodal",
                    headers={"Authorization": f"Bearer {sem_optin}"},
                    files={
                        "pdf_file": (
                            "receita.pdf",
                            _pdf_digital(["1. Losartana 50 mg"]),
                            "application/pdf",
                        ),
                        "audio_file": ("voz.wav", _wav_pcm(1.0), "audio/wav"),
                    },
                )
                assert resp_mm.status_code == 200
                assert (
                    resp_mm.json()["motivo_falha_ou_bloqueio"]
                    == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
                )

                resp_ag = client.post(
                    "/api/v1/agents/orchestrate",
                    headers={"Authorization": f"Bearer {sem_optin}"},
                    json={
                        "itens": [{"nome_digitado": "losartana 50 mg"}],
                        "pergunta_adicional": "Onde retiro esse remédio?",
                    },
                )
                assert resp_ag.status_code == 200
                assert resp_ag.json()["generation"]["status"] == "DETERMINISTICO"
            finally:
                container_mod.set_services(None)


def test_groq_multimodal_e_agentes_com_optin_ativo_chamam_provedor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr("gsk_sentinela_optin"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()
    chamadas_urls: list[str] = []

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeHTTPResponse:
        chamadas_urls.append(req.full_url)
        if req.full_url == GroqWhisperSTTAdapter.ENDPOINT_URL:
            return _FakeHTTPResponse(
                json.dumps(
                    {
                        "text": "Onde fica a farmácia de alto custo em Ceilândia?",
                        "language": "pt",
                        "duration": 2.0,
                    }
                ).encode("utf-8")
            )
        req_payload = json.loads(req.data.decode("utf-8"))
        assert "tools" not in req_payload
        user_msg = req_payload["messages"][1]["content"]
        blocos_json = json.loads(user_msg.split("\n", 1)[1])["blocos"]
        claims = [
            {
                "block_id": b["block_id"],
                "statement": f"Resumo validado para {b['block_type']}.",
            }
            for b in blocos_json
        ]
        qllm_json = {
            "direct_answer": "A Farmácia de Alto Custo de Ceilândia atende na Praça do Cidadão.",
            "claims": claims,
            "glossary_terms": ["CEAF"],
        }
        return _FakeHTTPResponse(
            json.dumps(
                {
                    "model": "llama-3.3-70b-versatile",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(qllm_json, ensure_ascii=False),
                            },
                        }
                    ],
                }
            ).encode("utf-8")
        )

    with (
        patch("urllib.request.urlopen", side_effect=fake_urlopen),
        TestClient(app) as client,
    ):
        container_mod.set_services(services)
        try:
            com_optin = client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": "11144477735",
                    "senha": "SenhaTeste#2026Seguro",
                    "consentimento": {
                        "versao_termo": VERSAO_TERMO_LGPD,
                        "aceito": True,
                        "escopo_ia_externa": True,
                    },
                },
            ).json()["access_token"]
            resp = client.post(
                "/api/v1/agents/multimodal",
                headers={"Authorization": f"Bearer {com_optin}"},
                files={
                    "pdf_file": (
                        "receita.pdf",
                        _pdf_digital(["1. Adalimumabe 40 mg - Solução injetável"]),
                        "application/pdf",
                    ),
                    "audio_file": ("voz.wav", _wav_pcm(1.0), "audio/wav"),
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["sucesso"] is True
            assert body["resultado_agentes"]["generation"]["status"] == "GERADO"
            assert body["resultado_agentes"]["generation"]["provider"] == "groq_openai_compat"
            assert Path(GroqWhisperSTTAdapter.ENDPOINT_URL).name in chamadas_urls[0]
            assert GroqWhisperSTTAdapter.ENDPOINT_URL in chamadas_urls
            assert GroqRESTGeneratorAdapter.ENDPOINT_URL in chamadas_urls
        finally:
            container_mod.set_services(None)


def test_a1_identidade_reportada_preservada_no_dto_e_no_grafo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="groq",
        agents_model="alias-fixture",
        groq_api_key=SecretStr("gsk_sentinela_identidade"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()
    body = {
        "model": "modelo-efetivo-fixture",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "Retire na UBS [CHK-RENAME-001].",
                },
            }
        ],
    }
    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(json.dumps(body).encode("utf-8")),
    ):
        res = services.agents.executar(
            AgentRequest(pergunta_adicional="Onde pegar omeprazol na UBS?", itens=[]),
            autorizar_ia_externa=True,
        )
    assert res.generation.requested_model == "alias-fixture"
    assert res.generation.reported_model == "modelo-efetivo-fixture"
    assert res.generation.model == "modelo-efetivo-fixture"


def test_a3_audio_sem_duracao_verificavel_ou_longo_bloqueado_antes_da_rede(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="deterministic",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr("gsk_sentinela_a3"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()

    with (
        patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("não deve chamar rede para duração desconhecida"),
        ),
        TestClient(app) as client,
    ):
        container_mod.set_services(services)
        try:
            token = client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": "52998224725",
                    "senha": "SenhaTeste#2026Seguro",
                    "consentimento": {
                        "versao_termo": VERSAO_TERMO_LGPD,
                        "aceito": True,
                        "escopo_ia_externa": True,
                    },
                },
            ).json()["access_token"]
            resp = client.post(
                "/api/v1/agents/multimodal",
                headers={"Authorization": f"Bearer {token}"},
                files={
                    "audio_file": ("duvida.mp3", b"ID3\x04\x00" + b"\x00" * 100, "audio/mpeg"),
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["sucesso"] is False
            assert body["motivo_falha_ou_bloqueio"] == "AUDIO_DURACAO_NAO_VERIFICAVEL"

            resp_long = client.post(
                "/api/v1/agents/multimodal",
                headers={"Authorization": f"Bearer {token}"},
                files={
                    "audio_file": ("longo.wav", _wav_pcm(61.0), "audio/wav"),
                },
            )
            assert resp_long.status_code == 200
            assert resp_long.json()["motivo_falha_ou_bloqueio"] == "AUDIO_LONGO_DEMAIS"

            # R1: WAV de 61 s com byte_rate forjado para 32 MB/s não pode chamar rede.
            forged = bytearray(_wav_pcm(61.0))
            struct.pack_into("<I", forged, 28, 32_000 * 1000)
            resp_forged = client.post(
                "/api/v1/agents/multimodal",
                headers={"Authorization": f"Bearer {token}"},
                files={
                    "audio_file": ("forjado.wav", bytes(forged), "audio/wav"),
                },
            )
            assert resp_forged.status_code == 200
            assert resp_forged.json()["sucesso"] is False
        finally:
            container_mod.set_services(None)


def test_a4_resposta_gigante_ou_lenta_acima_do_deadline_falha_segura() -> None:
    from app.infrastructure.llm.generator import MAX_LLM_RESPONSE_BYTES
    from app.infrastructure.multimodal.audio_transcriber import MAX_STT_RESPONSE_BYTES

    llm = GroqRESTGeneratorAdapter(
        api_key="gsk_sentinela_a4", model_name="llama-3.3-70b-versatile", timeout_seconds=0.1
    )

    class _HugeResp:
        def read(self, n: int = -1) -> bytes:
            return b"x" * (MAX_LLM_RESPONSE_BYTES + 1024)

        def __enter__(self) -> _HugeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    with patch("urllib.request.urlopen", return_value=_HugeResp()):
        r_huge = llm.generate("Onde pego losartana?", (HIT,))
    assert r_huge.error_code == "RESPOSTA_MUITO_GRANDE"

    class _SlowChunkResp:
        def read(self, n: int = -1) -> bytes:
            import time as _time

            _time.sleep(0.06)
            return b'{"text": "a"}'

        def __enter__(self) -> _SlowChunkResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    stt = GroqWhisperSTTAdapter(
        api_key="gsk_sentinela_a4", model_name="whisper-large-v3-turbo", timeout_seconds=0.05
    )
    with patch("urllib.request.urlopen", return_value=_SlowChunkResp()):
        r_slow = stt.transcrever(_wav_pcm(1.0), formato="wav")
    assert r_slow.error_code == "STT_INDISPONIVEL"

    class _HugeSTTResp:
        def read(self, n: int = -1) -> bytes:
            return b"y" * (MAX_STT_RESPONSE_BYTES + 1024)

        def __enter__(self) -> _HugeSTTResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    stt_ok = GroqWhisperSTTAdapter(
        api_key="gsk_sentinela_a4", model_name="whisper-large-v3-turbo", timeout_seconds=5.0
    )
    with patch("urllib.request.urlopen", return_value=_HugeSTTResp()):
        r_huge_stt = stt_ok.transcrever(_wav_pcm(1.0), formato="wav")
    assert r_huge_stt.error_code == "STT_INDISPONIVEL"


def test_r2_deadline_http_socket_lento_eof_tardio_e_headers_lentos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import http.client
    import socket
    import threading
    import time

    from app.seguranca.http_limits import ler_resposta_limitada

    # 1) R2: leitura em parcelas lentas (1 byte a cada 10 ms) respeita o orçamento de 40 ms.
    a, z = socket.socketpair()
    a.settimeout(0.04)

    def _servir_corpo_lento() -> None:
        try:
            z.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n")
            for _ in range(20):
                time.sleep(0.01)
                z.sendall(b"x")
        except OSError:
            pass
        finally:
            z.close()

    t1 = threading.Thread(target=_servir_corpo_lento)
    t1.start()
    resp = http.client.HTTPResponse(a)
    resp.begin()
    inicio = time.monotonic()
    with pytest.raises(TimeoutError, match="DEADLINE_EXCEDIDO"):
        ler_resposta_limitada(resp, max_bytes=100, deadline_monotonic=inicio + 0.04)
    decorrido = time.monotonic() - inicio
    resp.close()
    a.close()
    t1.join(timeout=1.0)
    assert decorrido < 0.12

    # 2) R2: EOF tardio após o prazo não é aceito como leitura completa.
    class _SlowEOF:
        def read(self, n: int = -1) -> bytes:
            time.sleep(0.05)
            return b""

    with pytest.raises(TimeoutError, match="DEADLINE_EXCEDIDO"):
        ler_resposta_limitada(_SlowEOF(), max_bytes=100, deadline_monotonic=time.monotonic() + 0.01)

    # 3) R2: TypeError não cai em fallback read() ilimitado.
    class _BadRead:
        def read(self) -> bytes:
            return b"nao_deve_rodar"

    with pytest.raises(TypeError):
        ler_resposta_limitada(_BadRead(), max_bytes=100, deadline_monotonic=time.monotonic() + 1.0)

    class _PairSock:
        """Adapta AF_UNIX socketpair ao contrato TCP esperado por HTTPConnection.connect."""

        def __init__(self, inner: socket.socket) -> None:
            self._inner = inner

        def setsockopt(self, level: int, optname: int, value: int | bytes) -> None:
            if level == socket.IPPROTO_TCP:
                return
            self._inner.setsockopt(level, optname, value)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    def _drenar_ate(srv: socket.socket, marcador: bytes) -> None:
        srv.settimeout(0.5)
        acum = bytearray()
        while marcador not in acum:
            chunk = srv.recv(65536)
            if not chunk:
                break
            acum.extend(chunk)

    # 4) R2: headers lentos via abrir_url_com_deadline + GroqRESTGeneratorAdapter (socketpair).
    s_cli, s_srv = socket.socketpair()

    def _servir_headers_lentos() -> None:
        try:
            _drenar_ate(s_srv, b'"max_tokens"')
            s_srv.sendall(b"HTTP/1.1 200 OK\r\n")
            for idx in range(10):
                time.sleep(0.015)
                s_srv.sendall(f"X-Slow-{idx}: 1\r\n".encode("ascii"))
            s_srv.sendall(b"\r\n{}")
        except OSError:
            pass
        finally:
            s_srv.close()

    t2 = threading.Thread(target=_servir_headers_lentos)
    t2.start()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: _PairSock(s_cli))
    monkeypatch.setattr(
        GroqRESTGeneratorAdapter, "ENDPOINT_URL", "http://groq.local/chat/completions"
    )
    llm_hdr = GroqRESTGeneratorAdapter(
        api_key="gsk_sentinela_r2", model_name="qwen/qwen3.8-27b", timeout_seconds=0.05
    )
    t0 = time.monotonic()
    r_hdr = llm_hdr.generate("Onde pego losartana?", (HIT,))
    hdr_elapsed = time.monotonic() - t0
    t2.join(timeout=1.0)
    assert r_hdr.error_code == "TRANSPORTE_INDISPONIVEL"
    assert 0.04 <= hdr_elapsed < 0.14

    # 5) R2: corpo grande via socketpair real resulta em RESPOSTA_MUITO_GRANDE no adaptador LLM.
    from app.infrastructure.llm.generator import MAX_LLM_RESPONSE_BYTES

    b_cli, b_srv = socket.socketpair()

    def _servir_corpo_gigante() -> None:
        try:
            _drenar_ate(b_srv, b'"max_tokens"')
            tamanho = MAX_LLM_RESPONSE_BYTES + 2048
            b_srv.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {tamanho}\r\n\r\n".encode("ascii"))
            b_srv.sendall(b"z" * tamanho)
        except OSError:
            pass
        finally:
            b_srv.close()

    t3 = threading.Thread(target=_servir_corpo_gigante)
    t3.start()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: _PairSock(b_cli))
    llm_big = GroqRESTGeneratorAdapter(
        api_key="gsk_sentinela_r2", model_name="qwen/qwen3.8-27b", timeout_seconds=1.0
    )
    r_big = llm_big.generate("Onde pego losartana?", (HIT,))
    t3.join(timeout=1.0)
    assert r_big.error_code == "RESPOSTA_MUITO_GRANDE"

    # 6) R2: resposta saudável completa via socketpair real retorna GERADO normalmente.
    ok_cli, ok_srv = socket.socketpair()

    def _servir_ok_rapido() -> None:
        try:
            _drenar_ate(ok_srv, b'"max_tokens"')
            body_ok = json.dumps(
                {
                    "model": "qwen/qwen3.8-27b",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "CEAF Ceilândia."},
                        }
                    ],
                }
            ).encode("utf-8")
            ok_srv.sendall(
                f"HTTP/1.1 200 OK\r\nContent-Length: {len(body_ok)}\r\n\r\n".encode("ascii")
                + body_ok
            )
        except OSError:
            pass
        finally:
            ok_srv.close()

    t_ok = threading.Thread(target=_servir_ok_rapido)
    t_ok.start()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: _PairSock(ok_cli))
    llm_ok = GroqRESTGeneratorAdapter(
        api_key="gsk_sentinela_r2", model_name="qwen/qwen3.8-27b", timeout_seconds=1.0
    )
    r_ok = llm_ok.generate("Onde pego losartana?", (HIT,))
    t_ok.join(timeout=1.0)
    assert r_ok.error_code is None
    assert r_ok.reported_model == "qwen/qwen3.8-27b"
    assert "CEAF" in r_ok.text

    # 7) R2: corpo em fatias lentas no adaptador STT via socketpair real respeita timeout.
    u_cli, u_srv = socket.socketpair()

    def _servir_stt_lento() -> None:
        try:
            _drenar_ate(u_srv, b"--\r\n")
            u_srv.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\n")
            for _ in range(20):
                time.sleep(0.015)
                u_srv.sendall(b"ab")
        except OSError:
            pass
        finally:
            u_srv.close()

    t4 = threading.Thread(target=_servir_stt_lento)
    t4.start()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: _PairSock(u_cli))
    monkeypatch.setattr(
        GroqWhisperSTTAdapter, "ENDPOINT_URL", "http://groq.local/audio/transcriptions"
    )
    stt_lento = GroqWhisperSTTAdapter(
        api_key="gsk_sentinela_r2", model_name="whisper-large-v3-turbo", timeout_seconds=0.05
    )
    t1_stt = time.monotonic()
    r_stt_lento = stt_lento.transcrever(_wav_pcm(0.2), formato="wav")
    stt_elapsed = time.monotonic() - t1_stt
    t4.join(timeout=1.0)
    assert r_stt_lento.error_code == "STT_INDISPONIVEL"
    assert 0.04 <= stt_elapsed < 0.14


def test_silencio_pre_envio_e_no_speech_prob_whisper_sem_alucinacao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    buf_mudo = io.BytesIO()
    with wave.open(buf_mudo, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16_000)
        wf.writeframes(b"\x00\x00" * 16_000)
    wav_mudo = buf_mudo.getvalue()

    cfg = Settings(
        _env_file=None,
        environment="local",
        agents_provider="deterministic",
        stt_provider="groq_whisper",
        groq_api_key=SecretStr("gsk_sentinela_silencio"),
    )
    monkeypatch.setattr(container_mod, "settings", cfg)
    services = container_mod.build_services()

    with (
        patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("silêncio digital não deve chamar STT externo"),
        ),
        TestClient(app) as client,
    ):
        container_mod.set_services(services)
        try:
            token = client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": "52998224725",
                    "senha": "SenhaTeste#2026Seguro",
                    "consentimento": {
                        "versao_termo": VERSAO_TERMO_LGPD,
                        "aceito": True,
                        "escopo_ia_externa": True,
                    },
                },
            ).json()["access_token"]
            resp = client.post(
                "/api/v1/agents/multimodal",
                headers={"Authorization": f"Bearer {token}"},
                files={"audio_file": ("mudo.wav", wav_mudo, "audio/wav")},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["sucesso"] is False
            assert body["motivo_falha_ou_bloqueio"] == "AUDIO_SEM_FALA_IDENTIFICADA"
        finally:
            container_mod.set_services(None)

    # Se ruído baixo passar no RMS mas o Whisper devolver no_speech_prob alto, descarta alucinação.
    adapter = GroqWhisperSTTAdapter(
        api_key="gsk_sentinela_silencio", model_name="whisper-large-v3-turbo"
    )
    payload_alucinacao = {
        "text": "E aí",
        "duration": 2.0,
        "language": "pt",
        "segments": [{"id": 0, "text": "E aí", "no_speech_prob": 0.92, "avg_logprob": -1.4}],
    }
    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(json.dumps(payload_alucinacao).encode("utf-8")),
    ):
        dto = adapter.transcrever(_wav_pcm(1.0), formato="wav")
    assert dto.error_code is None
    assert dto.text == ""
