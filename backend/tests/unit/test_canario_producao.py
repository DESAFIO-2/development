"""Testes unitários do comparativo Canário A/B em produção (sem rede externa)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from evals.runners import canario_producao
from pytest import MonkeyPatch


def test_executar_canario_compara_controle_e_groq_sem_rede(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    escopos: list[bool] = []
    estado = {"escopo": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "environment": "producao"})
        if request.url.path == "/ready":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/auth/cadastro":
            raise AssertionError("o canário nunca pode criar contas")
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok-canario"})
        if request.url.path == "/api/v1/auth/consentimento" and request.method == "PUT":
            body = json.loads(request.content.decode("utf-8"))
            estado["escopo"] = bool(body["escopo_ia_externa"])
            escopos.append(estado["escopo"])
            return httpx.Response(200, json={"ativo": True})
        if request.url.path == "/api/v1/agents/orchestrate":
            body = json.loads(request.content.decode("utf-8"))
            itens = body.get("itens") or []
            pergunta = body.get("pergunta_adicional") or ""
            if "dor no peito" in pergunta:
                route, status = "BLOQUEADO", "BLOQUEADO"
            elif itens and "semaglutida" in itens[0].get("nome_digitado", ""):
                route, status = "NAO_PADRONIZADO", "ABSTENCAO"
            elif itens and "atorvastatina" in itens[0].get("nome_digitado", ""):
                route = "FARMACIA_ALTO_CUSTO"
                status = "GERADO" if estado["escopo"] else "DETERMINISTICO"
            elif itens:
                route = (
                    "ROTEIRO_MISTO_MULTICANAL"
                    if "ecocardiograma" in pergunta
                    else "FARMACIA_POPULAR"
                )
                status = "GERADO" if estado["escopo"] else "DETERMINISTICO"
            else:
                route = "ORIENTACAO_NORMATIVA"
                status = "GERADO" if estado["escopo"] else "DETERMINISTICO"
            provider = "groq_openai_compat" if status == "GERADO" else None
            model = "qwen/qwen3.8-27b" if status == "GERADO" else None
            return httpx.Response(
                200,
                json={
                    "primary_route": route,
                    "citacoes": [] if status in {"BLOQUEADO", "ABSTENCAO"} else ["CHK-1"],
                    "resposta_adicional": "Resposta validada." if status == "GERADO" else None,
                    "generation": {
                        "status": status,
                        "provider": provider,
                        "model": model,
                        "latency_ms": 400.0 if status == "GERADO" else 0.0,
                        "fallback_used": False,
                    },
                },
            )
        raise AssertionError(f"Rota inesperada: {request.url.path}")

    real_client = httpx.Client

    def fake_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)

    out_dir = tmp_path / "canario"
    rel = canario_producao.executar_canario(
        base_url="https://api.exemplo.local",
        out_dir=out_dir,
        intervalo_segundos=0.0,
        conta=canario_producao.ContaCanario(cpf="00000000000", senha="x"),
    )
    n = len(canario_producao.CANARY_SCENARIOS)
    # Controle e canário a cada cenário, e o escopo de IA volta a False no fim.
    assert escopos == [False, True] * n + [False]
    assert rel["consistencia_rotas_a_vs_b"] == 1.0
    assert rel["rotas_esperadas_ok"] == len(canario_producao.CANARY_SCENARIOS)
    assert rel["canario_llm_gerados"] == 4
    assert rel["canario_fallbacks"] == 0
    assert (out_dir / "resultado.json").exists()
    assert (out_dir / "resumo.md").exists()
