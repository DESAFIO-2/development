"""Q-LLM: identificadores que o modelo vê precisam ser citáveis (rejeições vistas no staging)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.application.agents import AgentRequest
from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
from app.application.use_cases.blocks_composer import serializar_blocos_para_qllm
from app.container import ServiceContainer, build_orchestrator, build_services
from app.infrastructure.llm.generator import PROMPT_VERSION_QLLM_BLOCOS

PERGUNTAS = (
    "Precisa de receita para pegar fralda geriátrica com procuração?",
    "Menor de 16 anos pode retirar absorvente pelo Dignidade Menstrual?",
    # Bloco territorial: a chave era a RA ("Gama"), copiada para canonical_item.
    "Onde fica a farmácia de alto custo do Gama?",
)


def _ids_de_fonte(valor: Any) -> list[str]:
    if isinstance(valor, dict):
        achados = [str(x) for x in valor.get("source_ids", [])]
        return achados + [i for v in valor.values() for i in _ids_de_fonte(v)]
    if isinstance(valor, list):
        return [i for v in valor for i in _ids_de_fonte(v)]
    return []


class _ModeloComoNoStaging(GeneratorPort):
    """Copia `canonical_key` para o item e cita todo ID que parecer fonte, como o Groq fez."""

    prompt_version = PROMPT_VERSION_QLLM_BLOCOS
    provedor_externo = False

    def __init__(self, item_forcado: str | None = None) -> None:
        self.item_forcado = item_forcado

    def generate(
        self,
        question: str,
        evidences: tuple[RetrievalHitDTO, ...] = (),
        *,
        rag_mode: bool | None = None,
    ) -> GenerationResultDTO:
        _ = evidences, rag_mode
        dados = json.loads(question.split("\n", 1)[1])
        claims = []
        for b in dados["blocos"]:
            if b["status"] != "OK":
                continue
            payload = b.get("payload") or {}
            chave = b.get("canonical_key")
            claims.append(
                {
                    "block_id": b["block_id"],
                    "statement": "Confira os documentos exigidos.",
                    "canonical_item": self.item_forcado or (chave.split(",")[0] if chave else None),
                    "cited_chunk_ids": list(payload.get("chunk_ids", [])) + _ids_de_fonte(b),
                }
            )
        return GenerationResultDTO(
            text=json.dumps(
                {"direct_answer": "Confira abaixo.", "claims": claims, "glossary_terms": []},
                ensure_ascii=False,
            ),
            provider="qllm_stub",
            model_name="qllm-v1",
            grounded=True,
            execution_kind="llm",
            finish_reason="stop",
        )


@pytest.fixture(scope="module")
def services() -> ServiceContainer:
    return build_services()


@pytest.mark.parametrize("pergunta", PERGUNTAS)
def test_resposta_com_ids_que_o_modelo_ve_e_aceita(
    services: ServiceContainer, pergunta: str
) -> None:
    orch = build_orchestrator(services, _ModeloComoNoStaging())
    resp = orch.executar(AgentRequest(pergunta_adicional=pergunta), autorizar_ia_externa=True)
    assert resp.generation.status == "GERADO", resp.generation.error_code
    assert not resp.generation.fallback_used


def test_item_inventado_continua_rejeitado(services: ServiceContainer) -> None:
    orch = build_orchestrator(services, _ModeloComoNoStaging(item_forcado="REMEDIO-INVENTADO"))
    resp = orch.executar(AgentRequest(pergunta_adicional=PERGUNTAS[0]), autorizar_ia_externa=True)
    assert resp.generation.status == "SAIDA_REJEITADA"
    assert "ITEM_FORA_DO_CONJUNTO" in (resp.generation.error_code or "")


def test_projecao_esconde_so_o_que_nao_e_citavel(services: ServiceContainer) -> None:
    capturado: list[str] = []

    class _Captura(_ModeloComoNoStaging):
        def generate(self, question: str, *args: Any, **kwargs: Any) -> GenerationResultDTO:
            capturado.append(question)
            return super().generate(question, *args, **kwargs)

    orch = build_orchestrator(services, _Captura())
    resp, estado = orch.executar_com_estado(
        AgentRequest(pergunta_adicional=PERGUNTAS[0]), autorizar_ia_externa=True
    )
    projecao = json.loads(capturado[0].split("\n", 1)[1])
    assert "source_ids" not in capturado[0]
    normas = [b for b in projecao["blocos"] if b["block_type"] == "NORMAS_E_DOCUMENTACAO"]
    assert normas and all(b["canonical_key"] is None for b in normas)
    # Os blocos reais continuam com tudo para o validador e o compositor.
    blocos = estado["response"].blocos if "response" in estado else resp.blocos
    assert serializar_blocos_para_qllm(blocos=blocos, input_conflict=False, resolved_ra=None)
