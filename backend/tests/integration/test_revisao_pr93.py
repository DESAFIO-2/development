"""Revisão do PR #93 (release parcial do PFPB com coordenadas conferidas).

1. Com GPS e `rede=todas`, o total da paginação não pode depender da página pedida.
2. A Q-LLM não recebe latitude, longitude nem link do mapa das farmácias do PFPB: o texto não
   os usa e eles pesam no limite de tokens por minuto do Groq. O bloco real continua com tudo.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.application.agents import AgentRequest, RedeCredenciadaPfpbPayload
from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
from app.container import ServiceContainer, build_orchestrator, build_services
from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS
from app.main import app

GPS_TAGUATINGA = {"lat": -15.83, "lng": -48.10}
PERGUNTA_PFPB = "Quais farmácias do Farmácia Popular tem em Ceilândia?"


def test_total_com_gps_e_todas_as_redes_nao_muda_entre_paginas() -> None:
    with TestClient(app) as client:
        so_sus = client.get(
            "/api/v1/pharmacies/nearby", params={**GPS_TAGUATINGA, "rede": "sus_df", "limite": 8}
        ).json()
        so_pfpb = client.get(
            "/api/v1/pharmacies/nearby", params={**GPS_TAGUATINGA, "rede": "pfpb", "limite": 8}
        ).json()
        totais = [
            client.get(
                "/api/v1/pharmacies/nearby",
                params={**GPS_TAGUATINGA, "rede": "todas", "limite": 8, "offset": offset},
            ).json()["total"]
            for offset in (0, 8, 40)
        ]
    assert totais == [so_sus["total"] + so_pfpb["total"]] * 3


class _Captura(GeneratorPort):
    prompt_version = PROMPT_VERSION_QLLM_BLOCOS
    provedor_externo = False

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate(
        self,
        question: str,
        evidences: tuple[RetrievalHitDTO, ...] = (),
        *,
        rag_mode: bool | None = None,
    ) -> GenerationResultDTO:
        _ = evidences, rag_mode
        self.prompts.append(question)
        return GenerationResultDTO(
            text="{}",
            provider="captura",
            model_name="captura",
            grounded=True,
            execution_kind="llm",
            finish_reason="stop",
        )


@pytest.fixture(scope="module")
def services() -> ServiceContainer:
    return build_services()


def test_qllm_nao_recebe_coordenadas_nem_mapa_do_pfpb(services: ServiceContainer) -> None:
    modelo = _Captura()
    orch = build_orchestrator(services, modelo)
    resp = orch.executar(AgentRequest(pergunta_adicional=PERGUNTA_PFPB), autorizar_ia_externa=True)

    pfpb_real = [
        b.payload for b in resp.blocos if isinstance(b.payload, RedeCredenciadaPfpbPayload)
    ]
    assert pfpb_real and pfpb_real[0].estabelecimentos
    estabs_reais = pfpb_real[0].estabelecimentos
    # O cenário só prova algo se houver farmácia com coordenada conferida no bloco real.
    assert any(e.coord_verified and e.latitude is not None for e in estabs_reais)

    assert modelo.prompts, "a Q-LLM não foi chamada"
    projecao: dict[str, Any] = json.loads(modelo.prompts[0].split("\n", 1)[1])
    pfpb_proj = [b for b in projecao["blocos"] if b["block_type"] == "REDE_CREDENCIADA_PFPB"]
    assert pfpb_proj
    for est in pfpb_proj[0]["payload"]["estabelecimentos"]:
        assert not {"latitude", "longitude", "google_maps_url"} & est.keys()
        assert est["name"] and est["address"]
