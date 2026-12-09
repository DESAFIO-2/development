"""Testes do validador relacional pós-síntese em 4 estágios e Q-LLM quarentenado (Onda 5)."""

from __future__ import annotations

import io
import json
from typing import Any
from unittest.mock import patch

import pytest

from app.agents.specialists import ProvenanceAllowlist
from app.application.agents import (
    AgentRequest,
    CoberturaItemDTO,
    CoberturaNormativaPayload,
    EstabelecimentoPfpbDTO,
    EstoqueTemporalPayload,
    GenerationFailure,
    GuidanceBlockDTO,
    NormasDocumentacaoPayload,
    RedeCredenciadaPfpbPayload,
    UnidadeEstoqueRegistroDTO,
    UnidadesTerritoriaisPayload,
    UnidadeSusDfDTO,
)
from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
from app.application.use_cases.synthesize_guidance import synthesize
from app.domain.guidance import CitizenGuidanceCard, ItemRoteiroCidadao
from app.domain.medication import CoverageRoute
from app.infrastructure.llm.generator import (
    PROMPT_VERSION_QLLM_BLOCOS,
    GeminiRESTGeneratorAdapter,
    GroqRESTGeneratorAdapter,
    OllamaRESTGeneratorAdapter,
    normalizar_finish_reason,
)
from app.seguranca.contexto import build_public_context
from app.seguranca.saida import validar_sintese_4_estagios


class _FakeHTTPResponse(io.BytesIO):
    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _blocos_base() -> tuple[list[GuidanceBlockDTO], ProvenanceAllowlist]:
    blocos = [
        GuidanceBlockDTO(
            block_id="BLK-1-COBERTURA",
            block_priority=1,
            block_type="COBERTURA_NORMATIVA",
            epistemology="LCWA",
            status="OK",
            canonical_key="losartana potássica,adalimumabe",
            summary="Cobertura verificada no elenco oficial do SUS.",
            payload=CoberturaNormativaPayload(
                items=(
                    CoberturaItemDTO(
                        canonical_item="losartana potássica 50 mg",
                        dcb_name="losartana potássica",
                        presentation="losartana potássica 50 mg comprimido",
                        resolution_status="RESOLVIDO_APRESENTACAO",
                        coverage_status="ATIVO",
                        route="FARMACIA_POPULAR",
                        requires_lme=False,
                        pfpb_free=True,
                    ),
                    CoberturaItemDTO(
                        canonical_item="adalimumabe 40 mg",
                        dcb_name="adalimumabe",
                        presentation="adalimumabe 40 mg solução injetável",
                        resolution_status="RESOLVIDO_APRESENTACAO",
                        coverage_status="ATIVO",
                        route="FARMACIA_ALTO_CUSTO",
                        requires_lme=True,
                        pfpb_free=False,
                    ),
                ),
                source_ids=("PORTARIA_GM_MS_3677_2024", "RENAME_2024"),
            ),
        ),
        GuidanceBlockDTO(
            block_id="BLK-2-NORMAS",
            block_priority=2,
            block_type="NORMAS_E_DOCUMENTACAO",
            epistemology="NORMATIVO",
            status="OK",
            canonical_key="CHK-PFPB-001",
            summary="Orientações normativas oficiais localizadas.",
            payload=NormasDocumentacaoPayload(
                checklist_documentos=("Receita médica", "CPF"),
                validade_dias=180,
                regras_resumidas=("A losartana potássica 50 mg é gratuita na Farmácia Popular.",),
                chunk_ids=("CHK-PFPB-001",),
            ),
        ),
        GuidanceBlockDTO(
            block_id="BLK-3-ESTOQUE-0",
            block_priority=3,
            block_type="ESTOQUE_TEMPORAL",
            epistemology="OWA",
            status="OK",
            canonical_key="losartana potássica 50 mg",
            summary="Registro positivo recente de estoque para losartana potássica 50 mg.",
            payload=EstoqueTemporalPayload(
                canonical_item="losartana potássica 50 mg",
                source="ubs_live_stock",
                stock_status="POSITIVE_SNAPSHOT_FRESH",
                panel_updated_at_utc="2026-12-08T14:00:00+00:00",
                item_updated_at_utc="2026-12-08T13:30:00+00:00",
                age_hours=1.0,
                stale_warning=False,
                suppressed=False,
                unidades_com_registro=(
                    UnidadeEstoqueRegistroDTO(
                        unidade="UBS 1 Planaltina",
                        cnes="0010510",
                        ra="Planaltina",
                        quantidade=120,
                        item_updated_at_utc="2026-12-08T13:30:00+00:00",
                    ),
                ),
            ),
        ),
        GuidanceBlockDTO(
            block_id="BLK-3-ESTOQUE-1",
            block_priority=3,
            block_type="ESTOQUE_TEMPORAL",
            epistemology="OWA",
            status="STALE",
            canonical_key="adalimumabe 40 mg",
            summary="Registro histórico de estoque para adalimumabe 40 mg.",
            payload=EstoqueTemporalPayload(
                canonical_item="adalimumabe 40 mg",
                source="ceaf_live_stock",
                stock_status="POSITIVE_SNAPSHOT_STALE",
                panel_updated_at_utc="2026-12-08T10:00:00+00:00",
                item_updated_at_utc=None,
                age_hours=5.0,
                stale_warning=True,
                suppressed=False,
                unidades_com_registro=(
                    UnidadeEstoqueRegistroDTO(
                        unidade="Farmácia Asa Sul",
                        cnes="2816741",
                        ra="Plano Piloto",
                        quantidade=10,
                    ),
                ),
            ),
        ),
        GuidanceBlockDTO(
            block_id="BLK-4-PFPB",
            block_priority=4,
            block_type="REDE_CREDENCIADA_PFPB",
            epistemology="CATALOGO_PFPB",
            status="OK",
            canonical_key="Planaltina",
            summary="Rede credenciada Farmácia Popular em Planaltina.",
            payload=RedeCredenciadaPfpbPayload(
                ra_consultada="Planaltina",
                source_declared_updated_at="2026-11-30T00:00:00+00:00",
                estabelecimentos=(
                    EstabelecimentoPfpbDTO(
                        establishment_id="PFPB-DF-0001",
                        name="Drogaria Popular Central",
                        address="Avenida Independência, Quadra 2, Planaltina",
                        ra_canonica="Planaltina",
                    ),
                ),
            ),
        ),
        GuidanceBlockDTO(
            block_id="BLK-5-TERRITORIAL",
            block_priority=5,
            block_type="UNIDADES_TERRITORIAIS",
            epistemology="CATALOGO_SUS_DF",
            status="OK",
            canonical_key="Planaltina",
            summary="Unidades públicas SUS-DF em Planaltina.",
            payload=UnidadesTerritoriaisPayload(
                ra_consultada="Planaltina",
                unidades=(
                    UnidadeSusDfDTO(
                        cnes="0010510",
                        name="UBS 1 Planaltina",
                        pharmacy_type="UBS",
                        address="Área Especial 1, Planaltina",
                    ),
                ),
            ),
        ),
    ]
    prov = ProvenanceAllowlist(
        allowed_chunk_ids=frozenset({"CHK-PFPB-001"}),
        allowed_cnes=frozenset({"0010510", "2816741"}),
        allowed_establishment_ids=frozenset({"PFPB-DF-0001"}),
        allowed_timestamps=frozenset(
            {
                "2026-12-08T14:00:00+00:00",
                "2026-12-08T13:30:00+00:00",
                "2026-12-08T10:00:00+00:00",
                "2026-11-30T00:00:00+00:00",
            }
        ),
        stock_statuses=(
            ("adalimumabe 40 mg", "ceaf_live_stock", "POSITIVE_SNAPSHOT_STALE"),
            ("losartana potássica 50 mg", "ubs_live_stock", "POSITIVE_SNAPSHOT_FRESH"),
        ),
    )
    return blocos, prov


def _res(payload: dict[str, Any] | str, **kwargs: Any) -> GenerationResultDTO:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    defaults: dict[str, Any] = {
        "text": text,
        "provider": "fixture_qllm",
        "model_name": "qllm-v1",
        "grounded": True,
        "finish_reason": "stop",
    }
    defaults.update(kwargs)
    return GenerationResultDTO(**defaults)


def test_estagio1_rejeita_finish_reason_nao_stop_e_erros_sem_reparo() -> None:
    blocos, prov = _blocos_base()
    valido = {"direct_answer": "Orientação verificada.", "claims": [], "glossary_terms": []}

    for bad in ("length", "max_tokens", "content_filter", None):
        r = validar_sintese_4_estagios(
            _res(valido, finish_reason=bad), blocos=blocos, provenance=prov
        )
        assert not r.aprovada
        assert r.estagio_falha == 1
        assert any("ESTAGIO1_FINISH_REASON_INVALIDO" in m for m in r.motivos)

    r_err = validar_sintese_4_estagios(
        _res(valido, error_code="RESPOSTA_TRUNCADA"), blocos=blocos, provenance=prov
    )
    assert not r_err.aprovada
    assert r_err.estagio_falha == 1


def test_estagio2_rejeita_json_truncado_markdown_e_nan_sem_reparo() -> None:
    blocos, prov = _blocos_base()
    for bruto in (
        '{"direct_answer": "Truncado...',
        '```json\n{"direct_answer": "Ok", "claims": []}\n```',
        '{"direct_answer": "Ok", "claims": [], "x": NaN}',
        '["lista_invalida"]',
        "Texto livre sem JSON",
    ):
        r = validar_sintese_4_estagios(_res(bruto), blocos=blocos, provenance=prov)
        assert not r.aprovada
        assert r.estagio_falha == 2


def test_estagio3_rejeita_campos_extras_e_schema_invalido() -> None:
    blocos, prov = _blocos_base()
    casos_invalidos: tuple[dict[str, object], ...] = (
        {"direct_answer": "Ok", "claims": [], "campo_extra_nao_previsto": True},
        {"claims": []},
        {
            "direct_answer": "Ok",
            "claims": [
                {
                    "block_id": "BLK-3-ESTOQUE-0",
                    "statement": "Saldo ok.",
                    "stock_status": "INVENTADO",
                }
            ],
        },
    )
    for invalido in casos_invalidos:
        r = validar_sintese_4_estagios(_res(invalido), blocos=blocos, provenance=prov)
        assert not r.aprovada
        assert r.estagio_falha == 3


def test_estagio4_rejeita_afirmacoes_contraditorias_com_ids_validos() -> None:
    blocos, prov = _blocos_base()

    # 1) chunk_id válido [CHK-PFPB-001] acompanhando rota divergente do bloco.
    r_rota = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Verifique a rota.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "A losartana potássica 50 mg é dispensada no CEAF.",
                        "canonical_item": "losartana potássica 50 mg",
                        "route_or_channel": "FARMACIA_ALTO_CUSTO",
                        "cited_chunk_ids": ["CHK-PFPB-001"],
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_rota.aprovada
    assert r_rota.estagio_falha == 4
    assert any("ESTAGIO4_ROTA_CONTRADITORIA" in m for m in r_rota.motivos)

    # 2) Texto afirma retirada na Farmácia Popular para item CEAF (pfpb_free=False) com ID válido.
    r_texto_rota = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Verifique o canal.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "Retire na Farmácia Popular o adalimumabe 40 mg.",
                        "canonical_item": "adalimumabe 40 mg",
                        "route_or_channel": "FARMACIA_ALTO_CUSTO",
                        "cited_chunk_ids": ["CHK-PFPB-001"],
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_texto_rota.aprovada
    assert r_texto_rota.estagio_falha == 4
    assert "ESTAGIO4_TEXTO_CONTRADIZ_ROTA" in r_texto_rota.motivos

    # 3) CNES válido da UBS A (0010510) associado ao bloco de estoque do item CEAF (2816741).
    r_cnes_trocado = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Consulta de estoque.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-1",
                        "statement": "Registro histórico para adalimumabe 40 mg.",
                        "canonical_item": "adalimumabe 40 mg",
                        "unit_code": "0010510",
                        "stock_status": "POSITIVE_SNAPSHOT_STALE",
                        "timestamp_utc": "2026-12-08T10:00:00+00:00",
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_cnes_trocado.aprovada
    assert r_cnes_trocado.estagio_falha == 4
    assert any("ESTAGIO4_UNIDADE_DESCASADA_DO_ITEM" in m for m in r_cnes_trocado.motivos)

    # 4) Timestamp válido do painel UBS associado ao bloco de estoque CEAF.
    r_ts_trocado = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Consulta de estoque.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-1",
                        "statement": "Registro histórico para adalimumabe 40 mg.",
                        "canonical_item": "adalimumabe 40 mg",
                        "unit_code": "2816741",
                        "stock_status": "POSITIVE_SNAPSHOT_STALE",
                        "timestamp_utc": "2026-12-08T13:30:00+00:00",
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_ts_trocado.aprovada
    assert r_ts_trocado.estagio_falha == 4
    assert any("ESTAGIO4_TIMESTAMP_DESCASADO_DO_ITEM" in m for m in r_ts_trocado.motivos)

    # 5) CNES público SUS-DF rotulado como rede PFPB.
    r_rede = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Rede consultada.",
                "claims": [
                    {
                        "block_id": "BLK-5-TERRITORIAL",
                        "statement": "Unidade UBS 1 Planaltina.",
                        "unit_code": "0010510",
                        "network": "PFPB",
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_rede.aprovada
    assert r_rede.estagio_falha == 4
    assert any("ESTAGIO4_REDE_CONTRADITORIA" in m for m in r_rede.motivos)


def test_estagio4_bloqueia_vtm_conflito_owa_e_guardrails_de_saida() -> None:
    bloco_vtm = GuidanceBlockDTO(
        block_id="BLK-1-COBERTURA",
        block_priority=1,
        block_type="COBERTURA_NORMATIVA",
        epistemology="LCWA",
        status="OK",
        canonical_key="metformina",
        summary="Princípio ativo localizado; falta apresentação.",
        payload=CoberturaNormativaPayload(
            items=(
                CoberturaItemDTO(
                    canonical_item="metformina",
                    dcb_name="metformina",
                    resolution_status="RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
                    coverage_status="ATIVO_APENAS_PRINCIPIO_ATIVO",
                    route=None,
                    standardized_presentations=("cloridrato de metformina 500 mg (comprimido)",),
                ),
            )
        ),
    )
    bloco_owa = GuidanceBlockDTO(
        block_id="BLK-3-ESTOQUE-0",
        block_priority=3,
        block_type="ESTOQUE_TEMPORAL",
        epistemology="OWA",
        status="STALE",
        canonical_key="losartana potássica 50 mg",
        summary="Item ausente no retrato parcial positivo.",
        payload=EstoqueTemporalPayload(
            canonical_item="losartana potássica 50 mg",
            source="ubs_live_stock",
            stock_status="NOT_IN_PARTIAL_SNAPSHOT_OWA",
            panel_updated_at_utc="2026-12-08T14:00:00+00:00",
            stale_warning=False,
        ),
    )

    # VTM promovido a apresentação fechada / rota -> bloqueado.
    r_vtm = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Metformina disponível.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "Retire diretamente na UBS.",
                        "canonical_item": "metformina",
                        "resolution_status": "RESOLVIDO_APRESENTACAO",
                        "route_or_channel": "UBS_REME_DF",
                    }
                ],
            }
        ),
        blocos=[bloco_vtm],
    )
    assert not r_vtm.aprovada
    assert "ESTAGIO4_VTM_PROMOVIDO_A_VMP" in r_vtm.motivos
    assert "ESTAGIO4_VTM_ROTA_PROIBIDA" in r_vtm.motivos

    # OWA: afirmar "está em falta" quando NOT_IN_PARTIAL_SNAPSHOT_OWA -> bloqueado.
    r_owa = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "A losartana está em falta na unidade.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-0",
                        "statement": "O item está sem estoque na UBS.",
                        "canonical_item": "losartana potássica 50 mg",
                        "stock_status": "NOT_IN_PARTIAL_SNAPSHOT_OWA",
                    }
                ],
            }
        ),
        blocos=[bloco_owa],
    )
    assert not r_owa.aprovada
    assert "ESTAGIO4_VIOLACAO_OWA_RUPTURA" in r_owa.motivos

    # Conflito de entrada emitindo rota -> bloqueado.
    bloco_conf = GuidanceBlockDTO(
        block_id="BLK-1-COBERTURA",
        block_priority=1,
        block_type="COBERTURA_NORMATIVA",
        epistemology="LCWA",
        status="SKIPPED",
        canonical_key="sinvastatina",
        summary="Divergência detectada.",
        payload=CoberturaNormativaPayload(
            items=(
                CoberturaItemDTO(
                    canonical_item="sinvastatina",
                    dcb_name="sinvastatina",
                    resolution_status="RESOLVIDO_APRESENTACAO",
                    coverage_status="SUSPENSO_POR_CONFLITO",
                    route=None,
                    input_conflict=True,
                ),
            ),
            input_conflict=True,
        ),
    )
    r_conf = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Retire sinvastatina.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "Retire na UBS.",
                        "canonical_item": "sinvastatina",
                        "route_or_channel": "UBS_REME_DF",
                    }
                ],
            }
        ),
        blocos=[bloco_conf],
        input_conflict=True,
    )
    assert not r_conf.aprovada
    assert "ESTAGIO4_CONFLITO_ROTA_OU_ESTOQUE_PROIBIDO" in r_conf.motivos

    # Posologia proibida -> bloqueado no Estágio 4.
    r_pos = validar_sintese_4_estagios(
        _res({"direct_answer": "Tome 2 comprimidos a cada 8 horas.", "claims": []}),
        blocos=[bloco_owa],
    )
    assert not r_pos.aprovada
    assert "ESTAGIO4_SAIDA_ORIENTACAO_POSOLOGIA_OU_TROCA" in r_pos.motivos


def test_estagio4_aprova_payload_estruturado_consistente_e_integra_com_synthesize() -> None:
    blocos, prov = _blocos_base()
    valido = {
        "direct_answer": "A losartana potássica 50 mg é gratuita na Farmácia Popular.",
        "claims": [
            {
                "block_id": "BLK-1-COBERTURA",
                "statement": (
                    "A losartana potássica 50 mg tem acesso gratuito pela Farmácia Popular."
                ),
                "canonical_item": "losartana potássica 50 mg",
                "resolution_status": "RESOLVIDO_APRESENTACAO",
                "route_or_channel": "FARMACIA_POPULAR",
                "cited_chunk_ids": ["CHK-PFPB-001"],
            },
            {
                "block_id": "BLK-2-NORMAS",
                "statement": "Apresente receita médica válida e CPF na retirada.",
                "cited_chunk_ids": ["CHK-PFPB-001"],
            },
            {
                "block_id": "BLK-3-ESTOQUE-0",
                "statement": (
                    "Registro positivo recente na UBS 1 Planaltina; o saldo pode variar no dia."
                ),
                "canonical_item": "losartana potássica 50 mg",
                "unit_code": "0010510",
                "network": "SUS_DF",
                "stock_status": "POSITIVE_SNAPSHOT_FRESH",
                "timestamp_utc": "2026-12-08T13:30:00+00:00",
            },
            {
                "block_id": "BLK-3-ESTOQUE-1",
                "statement": (
                    "Registro histórico de adalimumabe 40 mg na Farmácia Asa Sul; "
                    "confirme disponibilidade antes de ir."
                ),
                "canonical_item": "adalimumabe 40 mg",
                "unit_code": "2816741",
                "network": "SUS_DF",
                "stock_status": "POSITIVE_SNAPSHOT_STALE",
                "timestamp_utc": "2026-12-08T10:00:00+00:00",
            },
            {
                "block_id": "BLK-4-PFPB",
                "statement": (
                    "Drogaria Popular Central credenciada no PFPB em Planaltina "
                    "(sem consulta de estoque em tempo real)."
                ),
                "unit_code": "PFPB-DF-0001",
                "network": "PFPB",
                "timestamp_utc": "2026-11-30T00:00:00+00:00",
            },
            {
                "block_id": "BLK-5-TERRITORIAL",
                "statement": "UBS 1 Planaltina localizada na Área Especial 1, Planaltina.",
                "unit_code": "0010510",
                "network": "SUS_DF",
            },
        ],
        "glossary_terms": ["CEAF"],
    }
    res_ok = validar_sintese_4_estagios(_res(valido), blocos=blocos, provenance=prov)
    assert res_ok.aprovada
    assert res_ok.estagio_falha is None
    assert res_ok.payload is not None

    # Integração ponta a ponta com synthesize(): Q-LLM aprovado vs rejeitado -> fallback limpo.
    hit = RetrievalHitDTO(
        chunk_id="CHK-PFPB-001",
        score=0.95,
        source_id="PORTARIA_GM_MS_3677_2024",
        document_title="Portaria GM/MS 3.677/2024",
        section="Elenco Gratuito",
        page_number=11,
        route_category="FARMACIA_POPULAR",
        text="A losartana potássica 50 mg é gratuita na Farmácia Popular.",
    )
    card = CitizenGuidanceCard(
        sucesso=True,
        regiao_administrativa="Planaltina",
        itens_auditados=[
            ItemRoteiroCidadao(
                medicamento_ou_exame="losartana potássica 50 mg",
                principio_ativo_dcb="losartana potássica",
                via_retirada=CoverageRoute.FARMACIA_POPULAR,
                local_sugerido="Farmácia Popular credenciada",
                o_que_levar=["Receita médica", "Documento com foto e CPF"],
                dias_validade_receita=180,
                data_limite_validade=None,
                dias_restantes=None,
                citacao_normativa="Portaria GM/MS 3.677/2024",
            )
        ],
        resumo_acolhedor="Item padronizado na Farmácia Popular.",
    )
    pub = build_public_context([hit])
    req = AgentRequest(pergunta_adicional="A losartana é gratuita na Farmácia Popular?")

    class _StubQLLM(GeneratorPort):
        prompt_version = PROMPT_VERSION_QLLM_BLOCOS

        def __init__(self, payload: dict[str, Any], finish_reason: str = "stop") -> None:
            self._payload = payload
            self._finish = finish_reason
            self.prompts: list[str] = []

        def generate(
            self,
            question: str,
            evidences: tuple[RetrievalHitDTO, ...] = (),
            *,
            rag_mode: bool | None = None,
        ) -> GenerationResultDTO:
            self.prompts.append(question)
            return _res(self._payload, finish_reason=self._finish)

    gen_ok = _StubQLLM(
        {
            # Apenas a abertura diverge. As afirmações vinculadas aos blocos seguem válidas.
            "direct_answer": "Retire a losartana exclusivamente no CEAF.",
            "claims": [
                {
                    "block_id": "BLK-1-COBERTURA",
                    "statement": "Retirada gratuita na Farmácia Popular com receita e CPF.",
                    "canonical_item": "losartana potássica 50 mg",
                    "resolution_status": "RESOLVIDO_APRESENTACAO",
                    "route_or_channel": "FARMACIA_POPULAR",
                    "cited_chunk_ids": ["CHK-PFPB-001"],
                },
                {
                    "block_id": "BLK-2-NORMAS",
                    "statement": "Apresente receita médica válida e CPF na retirada.",
                    "cited_chunk_ids": ["CHK-PFPB-001"],
                },
            ],
        }
    )
    resp_ok = synthesize(
        request=req,
        card=card,
        audit_hits=[],
        normative_hits=[hit],
        generator=gen_ok,
        strict=False,
        public_context=pub,
    )
    assert resp_ok.generation.status == "GERADO"
    assert not resp_ok.generation.fallback_used
    assert len(resp_ok.blocos) == 2
    assert "Sintetize em JSON estrito" in gen_ok.prompts[0]
    texto = resp_ok.resposta_adicional or ""
    assert texto.startswith("Confira a orientação para a sua consulta.\n\n")
    assert "Retirada gratuita na Farmácia Popular com receita e CPF." in texto
    assert "CEAF" not in texto

    # Q-LLM contraditório com ID válido -> SAIDA_REJEITADA + fallback determinístico íntegro.
    gen_bad = _StubQLLM(
        {
            "direct_answer": "A losartana exige CEAF.",
            "claims": [
                {
                    "block_id": "BLK-1-COBERTURA",
                    "statement": "Retire exclusivamente no CEAF.",
                    "canonical_item": "losartana potássica 50 mg",
                    "route_or_channel": "FARMACIA_ALTO_CUSTO",
                    "cited_chunk_ids": ["CHK-PFPB-001"],
                }
            ],
        }
    )
    resp_fb = synthesize(
        request=req,
        card=card,
        audit_hits=[],
        normative_hits=[hit],
        generator=gen_bad,
        strict=False,
        public_context=pub,
    )
    assert resp_fb.generation.status == "SAIDA_REJEITADA"
    assert resp_fb.generation.fallback_used is True
    assert "Portaria GM/MS 3.677/2024" in (resp_fb.resposta_adicional or "")
    assert len(resp_fb.blocos) == 2

    resp_sem_claims = synthesize(
        request=req,
        card=card,
        audit_hits=[],
        normative_hits=[hit],
        generator=_StubQLLM({"direct_answer": "Orientação geral.", "claims": []}),
        strict=False,
        public_context=pub,
    )
    assert resp_sem_claims.generation.status == "SAIDA_REJEITADA"
    assert resp_sem_claims.generation.fallback_used
    assert resp_sem_claims.resposta_adicional == resp_fb.resposta_adicional

    with pytest.raises(GenerationFailure):
        synthesize(
            request=req,
            card=card,
            audit_hits=[],
            normative_hits=[hit],
            generator=gen_bad,
            strict=True,
            public_context=pub,
        )


def test_adaptadores_rest_normalizam_finish_reason_stop_e_length() -> None:
    assert normalizar_finish_reason("STOP") == "stop"
    assert normalizar_finish_reason("MAX_TOKENS") == "length"
    assert normalizar_finish_reason("length") == "length"
    assert normalizar_finish_reason("end_turn") == "stop"

    # Gemini STOP e MAX_TOKENS
    gemini = GeminiRESTGeneratorAdapter(
        api_key="chave-teste", model_name="gemini-2.5-flash", skip_input_guardrail=True
    )
    body_gem_stop = json.dumps(
        {
            "modelVersion": "gemini-2.5-flash",
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Resposta"}]}}],
        }
    ).encode("utf-8")
    with patch(
        "app.infrastructure.llm.generator.abrir_url_com_deadline",
        return_value=_FakeHTTPResponse(body_gem_stop),
    ):
        res_gem = gemini.generate("Onde fica?", rag_mode=False)
    assert res_gem.finish_reason == "stop"
    assert res_gem.error_code is None

    body_gem_trunc = json.dumps(
        {
            "candidates": [
                {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "Cortado"}]}}
            ]
        }
    ).encode("utf-8")
    with patch(
        "app.infrastructure.llm.generator.abrir_url_com_deadline",
        return_value=_FakeHTTPResponse(body_gem_trunc),
    ):
        res_gem_t = gemini.generate("Onde fica?", rag_mode=False)
    assert res_gem_t.finish_reason == "length"
    assert res_gem_t.error_code == "RESPOSTA_TRUNCADA"

    # Ollama done_reason=stop e done_reason=length
    ollama = OllamaRESTGeneratorAdapter(
        base_url="http://127.0.0.1:11434", model_name="qwen3.5:4b", skip_input_guardrail=True
    )
    body_ol_stop = json.dumps(
        {"model": "qwen3.5:4b", "done": True, "done_reason": "stop", "response": "Ok"}
    ).encode("utf-8")
    with patch(
        "app.infrastructure.llm.generator.abrir_url_com_deadline",
        return_value=_FakeHTTPResponse(body_ol_stop),
    ):
        res_ol = ollama.generate("Onde fica?", rag_mode=False)
    assert res_ol.finish_reason == "stop"

    # Groq finish_reason=stop
    groq = GroqRESTGeneratorAdapter(
        api_key="gsk_teste", model_name="llama-3.3-70b-versatile", skip_input_guardrail=True
    )
    body_gq = json.dumps(
        {
            "model": "llama-3.3-70b-versatile",
            "choices": [{"finish_reason": "stop", "message": {"content": "Ok"}}],
        }
    ).encode("utf-8")
    with patch(
        "app.infrastructure.llm.generator.abrir_url_com_deadline",
        return_value=_FakeHTTPResponse(body_gq),
    ):
        res_gq = groq.generate("Onde fica?", rag_mode=False)
    assert res_gq.finish_reason == "stop"


def test_estagio4_bloqueia_bypasses_adversariais_de_revisao() -> None:
    """Regressão: bloqueia direct_answer contraditório, troca cross-bloco, OWA e omissão."""
    blocos, prov = _blocos_base()

    # 1) Bypass via direct_answer e claim sem canonical_item sob input_conflict / VTM / LASA.
    bloco_conf = GuidanceBlockDTO(
        block_id="BLK-1-COBERTURA",
        block_priority=1,
        block_type="COBERTURA_NORMATIVA",
        epistemology="LCWA",
        status="SKIPPED",
        canonical_key="sinvastatina",
        summary="Divergência detectada.",
        payload=CoberturaNormativaPayload(
            items=(
                CoberturaItemDTO(
                    canonical_item="sinvastatina",
                    dcb_name="sinvastatina",
                    resolution_status="RESOLVIDO_APRESENTACAO",
                    coverage_status="SUSPENSO_POR_CONFLITO",
                    route=None,
                    input_conflict=True,
                ),
            ),
            input_conflict=True,
        ),
    )
    r_direct_conf = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Retire sinvastatina 40 mg gratuitamente na Farmácia Popular.",
                "claims": [],
            }
        ),
        blocos=[bloco_conf],
        input_conflict=True,
    )
    assert not r_direct_conf.aprovada
    assert "ESTAGIO4_CONFLITO_TEXTO_PROIBIDO" in r_direct_conf.motivos

    r_claim_sem_item = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Orientação.",
                "claims": [
                    {
                        "block_id": "BLK-1-COBERTURA",
                        "statement": "Retire na Farmácia Popular.",
                        "route_or_channel": "FARMACIA_POPULAR",
                    }
                ],
            }
        ),
        blocos=[bloco_conf],
        input_conflict=True,
    )
    assert not r_claim_sem_item.aprovada
    assert "ESTAGIO4_CONFLITO_ROTA_OU_ESTOQUE_PROIBIDO" in r_claim_sem_item.motivos

    bloco_lasa = GuidanceBlockDTO(
        block_id="BLK-1-COBERTURA",
        block_priority=1,
        block_type="COBERTURA_NORMATIVA",
        epistemology="LCWA",
        status="SKIPPED",
        canonical_key="clonazepan",
        summary="Confirmação necessária.",
        payload=CoberturaNormativaPayload(
            items=(
                CoberturaItemDTO(
                    canonical_item="clonazepan",
                    resolution_status="AMBIGUO_DESAMBIGUACAO",
                    coverage_status="AGUARDANDO_CONFIRMACAO",
                    route=None,
                    disambiguation_candidates=("clonazepam", "clozapina"),
                ),
            )
        ),
    )
    r_lasa = validar_sintese_4_estagios(
        _res({"direct_answer": "Retire clonazepam na UBS gratuitamente.", "claims": []}),
        blocos=[bloco_lasa],
    )
    assert not r_lasa.aprovada
    assert "ESTAGIO4_LASA_TEXTO_PROIBIDO" in r_lasa.motivos

    # 2) CNES de outro bloco (CEAF 2816741) usado em BLK-5-TERRITORIAL (só tem 0010510).
    r_cross_unit = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Unidade localizada.",
                "claims": [
                    {
                        "block_id": "BLK-5-TERRITORIAL",
                        "statement": "Farmácia Asa Sul em Planaltina.",
                        "unit_code": "2816741",
                        "network": "SUS_DF",
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_cross_unit.aprovada
    assert any("ESTAGIO4_UNIDADE_DESCASADA_DO_BLOCO" in m for m in r_cross_unit.motivos)

    # 3) Timestamp de estoque usado em BLK-4-PFPB (que só aceita source_declared_updated_at).
    r_cross_ts = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Farmácia credenciada.",
                "claims": [
                    {
                        "block_id": "BLK-4-PFPB",
                        "statement": "Drogaria Popular Central.",
                        "unit_code": "PFPB-DF-0001",
                        "network": "PFPB",
                        "timestamp_utc": "2026-12-08T10:00:00+00:00",
                    }
                ],
            }
        ),
        blocos=blocos,
        provenance=prov,
    )
    assert not r_cross_ts.aprovada
    assert any("ESTAGIO4_TIMESTAMP_DESCASADO_DO_BLOCO" in m for m in r_cross_ts.motivos)

    # 4) Item STALE violado mesmo com outro item FRESH presente na mesma resposta.
    r_stale_mix = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Consulta de estoque.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-0",
                        "statement": "Registro recente de losartana.",
                        "canonical_item": "losartana potássica 50 mg",
                        "unit_code": "0010510",
                        "stock_status": "POSITIVE_SNAPSHOT_FRESH",
                    },
                    {
                        "block_id": "BLK-3-ESTOQUE-1",
                        "statement": "Adalimumabe disponível agora com estoque garantido.",
                        "canonical_item": "adalimumabe 40 mg",
                        "unit_code": "2816741",
                        "stock_status": "POSITIVE_SNAPSHOT_STALE",
                    },
                ],
            }
        ),
        blocos=[blocos[2], blocos[3]],
        provenance=prov,
    )
    assert not r_stale_mix.aprovada
    assert "ESTAGIO4_VIOLACAO_OWA_STALE" in r_stale_mix.motivos

    # 5) Frases naturais em português violando OWA em NOT_IN_PARTIAL_SNAPSHOT_OWA.
    bloco_owa = GuidanceBlockDTO(
        block_id="BLK-3-ESTOQUE-0",
        block_priority=3,
        block_type="ESTOQUE_TEMPORAL",
        epistemology="OWA",
        status="OK",
        canonical_key="losartana potássica 50 mg",
        summary="Retrato parcial.",
        payload=EstoqueTemporalPayload(
            canonical_item="losartana potássica 50 mg",
            source="ubs_live_stock",
            stock_status="NOT_IN_PARTIAL_SNAPSHOT_OWA",
            panel_updated_at_utc="2026-12-08T14:00:00+00:00",
            stale_warning=False,
        ),
    )
    for frase_proibida in (
        "O medicamento não tem estoque na UBS.",
        "O item está zerado na unidade.",
        "Está indisponível na UBS.",
        "Há estoque disponível na UBS.",
    ):
        r_nat = validar_sintese_4_estagios(
            _res(
                {
                    "direct_answer": frase_proibida,
                    "claims": [
                        {
                            "block_id": "BLK-3-ESTOQUE-0",
                            "statement": frase_proibida,
                            "canonical_item": "losartana potássica 50 mg",
                            "stock_status": "NOT_IN_PARTIAL_SNAPSHOT_OWA",
                        }
                    ],
                }
            ),
            blocos=[bloco_owa],
        )
        assert not r_nat.aprovada, frase_proibida

    # 6) Omissão silenciosa de blocos obrigatórios em consulta multi-bloco.
    r_omissao = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "UBS localizada.",
                "claims": [
                    {
                        "block_id": "BLK-5-TERRITORIAL",
                        "statement": "UBS 1 Planaltina.",
                        "unit_code": "0010510",
                        "network": "SUS_DF",
                    }
                ],
            }
        ),
        blocos=[blocos[2], blocos[4], blocos[5]],
        provenance=prov,
    )
    assert not r_omissao.aprovada
    assert "ESTAGIO4_BLOCO_OBRIGATORIO_OMITIDO:BLK-3-ESTOQUE-0" in r_omissao.motivos
    assert "ESTAGIO4_BLOCO_OBRIGATORIO_OMITIDO:BLK-4-PFPB" in r_omissao.motivos


def test_estagio4_bloqueia_separadamente_unidade_e_saldo_sob_unit_code_none() -> None:
    """Separa rejeição por unidade inventada (sem 'saldo') e por 'saldo positivo' (sem unidade)."""
    blocos, prov = _blocos_base()
    bloco_suprimido = GuidanceBlockDTO(
        block_id="BLK-3-ESTOQUE-SUP",
        block_priority=3,
        block_type="ESTOQUE_TEMPORAL",
        epistemology="OWA",
        status="UNAVAILABLE",
        canonical_key="dipirona 500 mg",
        summary="Painel de estoque temporal desatualizado (>24h); saldos vencidos suprimidos.",
        payload=EstoqueTemporalPayload(
            canonical_item="dipirona 500 mg",
            source="ubs",
            stock_status="STOCK_FEED_UNAVAILABLE",
            suppressed=True,
            inferred_out_of_stock_prohibited=True,
            unidades_com_registro=(),
        ),
    )

    # 1) Unidade/CNES inventado sob `unit_code=None` SEM palavra "saldo".
    for st_bloco in (bloco_suprimido, blocos[2]):
        status_alvo = st_bloco.payload.stock_status  # type: ignore[union-attr]
        r_cnes_inv = validar_sintese_4_estagios(
            _res(
                {
                    "direct_answer": "Confira a orientação.",
                    "claims": [
                        {
                            "block_id": st_bloco.block_id,
                            "statement": "Retire na UBS 99 Taguatinga (CNES 9999999).",
                            "canonical_item": st_bloco.canonical_key,
                            "unit_code": None,
                            "stock_status": status_alvo,
                        }
                    ],
                }
            ),
            blocos=[st_bloco],
            provenance=prov,
        )
        assert not r_cnes_inv.aprovada
        assert r_cnes_inv.estagio_falha == 4
        assert "ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:9999999" in r_cnes_inv.motivos

    # 2) CNES existente na allowlist global, porém pertencente a outro bloco (CEAF 2816741 em UBS),
    #    mesmo com `unit_code=None`.
    r_cnes_cross = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Confira o registro.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-0",
                        "statement": "Registro recente na unidade CNES 2816741.",
                        "canonical_item": "losartana potássica 50 mg",
                        "unit_code": None,
                        "stock_status": "POSITIVE_SNAPSHOT_FRESH",
                    }
                ],
            }
        ),
        blocos=[blocos[2], blocos[3]],
        provenance=prov,
    )
    assert not r_cnes_cross.aprovada
    assert "ESTAGIO4_UNIDADE_DESCASADA_DO_ITEM:2816741" in r_cnes_cross.motivos

    # 3) Afirmação de "saldo positivo" sob `unit_code=None` SEM citar unidade nem CNES.
    r_saldo_so = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Consulta ao painel.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-SUP",
                        "statement": "O item consta saldo positivo no momento.",
                        "canonical_item": "dipirona 500 mg",
                        "unit_code": None,
                        "stock_status": "STOCK_FEED_UNAVAILABLE",
                    }
                ],
            }
        ),
        blocos=[bloco_suprimido],
    )
    assert not r_saldo_so.aprovada
    assert r_saldo_so.estagio_falha == 4
    assert "ESTAGIO4_VIOLACAO_OWA_DISPONIBILIDADE" in r_saldo_so.motivos

    # 4) Controles positivos: CNES autorizado do mesmo bloco e frase legítima de saldos suprimidos.
    r_ctrl_cnes = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": "Registro recente encontrado.",
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-0",
                        "statement": "Registro recente na UBS 1 Planaltina (CNES 0010510).",
                        "canonical_item": "losartana potássica 50 mg",
                        "unit_code": "0010510",
                        "stock_status": "POSITIVE_SNAPSHOT_FRESH",
                    }
                ],
            }
        ),
        blocos=[blocos[2]],
        provenance=prov,
    )
    assert r_ctrl_cnes.aprovada

    r_ctrl_sup = validar_sintese_4_estagios(
        _res(
            {
                "direct_answer": (
                    "O painel de estoque temporal está indisponível (>24h); "
                    "saldos vencidos suprimidos."
                ),
                "claims": [
                    {
                        "block_id": "BLK-3-ESTOQUE-SUP",
                        "statement": (
                            "Painel de estoque temporal desatualizado (>24h); "
                            "saldos vencidos suprimidos."
                        ),
                        "canonical_item": "dipirona 500 mg",
                        "stock_status": "STOCK_FEED_UNAVAILABLE",
                    }
                ],
            }
        ),
        blocos=[bloco_suprimido],
    )
    assert r_ctrl_sup.aprovada
