"""Testes de conteúdo e consistência factual do Compositor Determinístico em 5 Blocos (Onda 5)."""

from __future__ import annotations

from app.agents.specialists import (
    SpecialistOutcome,
    consolidar_barreira_agregadora,
)
from app.application.agents import (
    CoberturaNormativaPayload,
    EstoqueTemporalPayload,
    NormasDocumentacaoPayload,
    RedeCredenciadaPfpbPayload,
    UnidadesTerritoriaisPayload,
)
from app.application.input_merge import MergedMedicationItem
from app.application.ports import CanonicalMedicationItem, RetrievalHitDTO
from app.application.use_cases.blocks_composer import (
    montar_blocos_deterministas,
    renderizar_resposta_cidada_dos_blocos,
)
from app.domain.guidance import CitizenGuidanceCard, ItemRoteiroCidadao
from app.domain.medication import CoverageRoute
from app.retrieval.tabular_matcher import MedicationResolution
from app.seguranca.saida import detectar_violacao_owa_texto


def _card_vazio(ra: str = "Planaltina") -> CitizenGuidanceCard:
    return CitizenGuidanceCard(
        sucesso=True,
        regiao_administrativa=ra,
        itens_auditados=[],
        resumo_acolhedor="Orientação administrativa do SUS-DF.",
    )


def _med(dcb: str, conc: str, forma: str = "comprimido") -> CanonicalMedicationItem:
    return CanonicalMedicationItem(
        medication_id=f"MED-{dcb[:4].upper()}-{conc.replace(' ', '')}",
        dcb_name=dcb,
        concentration=conc,
        pharmaceutical_form=forma,
        rename_component="Básico",
        available_pfpb=True,
        pfpb_free=True,
        available_reme_df=True,
        dispensation_route="FARMACIA_POPULAR",
        requires_lme=False,
    )


def test_ordenacao_canonica_5_blocos_e_separacao_pfpb_vs_sus_df() -> None:
    card = CitizenGuidanceCard(
        sucesso=True,
        regiao_administrativa="Planaltina",
        itens_auditados=[
            ItemRoteiroCidadao(
                medicamento_ou_exame="losartana potássica 50 mg",
                principio_ativo_dcb="losartana potássica",
                via_retirada=CoverageRoute.FARMACIA_POPULAR,
                local_sugerido="Farmácia Popular",
                o_que_levar=["Receita médica", "CPF"],
                dias_validade_receita=180,
                data_limite_validade=None,
                dias_restantes=None,
                citacao_normativa="Portaria GM/MS 3.677/2024",
            )
        ],
        resumo_acolhedor="Item gratuito na Farmácia Popular.",
    )
    norm_hit = RetrievalHitDTO(
        chunk_id="CHK-PFPB-001",
        score=0.95,
        source_id="PORTARIA_GM_MS_3677_2024",
        document_title="Portaria GM/MS 3.677/2024",
        section="Receita",
        page_number=4,
        route_category="FARMACIA_POPULAR",
        text=(
            "Apresente receita médica com validade de 180 dias, documento de identificação "
            "com foto e CPF. No CEAF exige LME e PCDT."
        ),
        valid_from="2024-04-01",
    )
    # Outcomes entregues propositalmente fora de ordem (5/4 -> 3 -> 2 -> 1).
    outcomes = [
        SpecialistOutcome(
            specialist="specialist_territorial",
            status="OK",
            intents_covered=("REDE_PFPB", "UNIDADES_TERRITORIAIS"),
            payload={
                "ra_consultada": "Planaltina",
                "sus_df": {
                    "status": "OK",
                    "unidades": [
                        {
                            "cnes": "0010510",
                            "name": "UBS 1 Planaltina",
                            "pharmacy_type": "UBS",
                            "address": "Área Especial 1, Planaltina",
                            "coord_verified": True,
                        }
                    ],
                },
                "pfpb": {
                    "status": "OK",
                    "stock_realtime": False,
                    "coord_verified": False,
                    "source_declared_updated_at": "2026-11-30T00:00:00+00:00",
                    "estabelecimentos": [
                        {
                            "establishment_id": "PFPB-DF-0001",
                            "name": "Drogaria Popular Central",
                            "address": "Avenida Independência, Planaltina",
                            "ra_canonica": "Planaltina",
                        }
                    ],
                },
            },
        ),
        SpecialistOutcome(
            specialist="specialist_stock",
            status="OK",
            intents_covered=("ESTOQUE_DISPONIBILIDADE",),
            payload={
                "entries": [
                    {
                        "canonical_item": "losartana potássica 50 mg",
                        "source": "ubs_live_stock",
                        "stock_status": "POSITIVE_SNAPSHOT_FRESH",
                        "panel_updated_at_utc": "2026-12-08T14:00:00+00:00",
                        "item_updated_at_utc": "2026-12-08T13:30:00+00:00",
                        "age_hours": 1.0,
                        "stale_warning": False,
                        "suppressed": False,
                        "unidades_com_registro": [
                            {
                                "unidade": "UBS 1 Planaltina",
                                "cnes": "0010510",
                                "ra": "Planaltina",
                                "quantidade": 80,
                                "item_updated_at_utc": "2026-12-08T13:30:00+00:00",
                            }
                        ],
                    }
                ]
            },
        ),
    ]
    barrier = consolidar_barreira_agregadora(
        outcomes=outcomes,
        requested_intents=(
            "COBERTURA_E_ROTA",
            "NORMAS_E_DOCUMENTOS",
            "ESTOQUE_DISPONIBILIDADE",
            "REDE_PFPB",
            "UNIDADES_TERRITORIAIS",
        ),
        audit_hits=[],
        normative_hits=[norm_hit],
        resolved_ra="Planaltina",
        input_conflict=False,
        conflict_warnings=(),
    )

    blocos = montar_blocos_deterministas(
        card=card,
        audit_hits=[],
        normative_hits=[norm_hit],
        barrier=barrier,
        resolved_ra="Planaltina",
    )
    assert [b.block_priority for b in blocos] == [1, 2, 3, 4, 5]
    assert [b.block_type for b in blocos] == [
        "COBERTURA_NORMATIVA",
        "NORMAS_E_DOCUMENTACAO",
        "ESTOQUE_TEMPORAL",
        "REDE_CREDENCIADA_PFPB",
        "UNIDADES_TERRITORIAIS",
    ]

    # Bloco 2 extrai checklist, validade e metadados bitemporais.
    b2 = blocos[1].payload
    assert isinstance(b2, NormasDocumentacaoPayload)
    assert "Receita médica" in b2.checklist_documentos
    assert "CPF" in b2.checklist_documentos
    assert b2.validade_dias == 180
    assert b2.bitemporal_meta and b2.bitemporal_meta[0].valid_from == "2024-04-01"

    # Bloco 4 (PFPB) e Bloco 5 (SUS-DF) estritamente separados.
    b4 = blocos[3].payload
    b5 = blocos[4].payload
    assert isinstance(b4, RedeCredenciadaPfpbPayload)
    assert isinstance(b5, UnidadesTerritoriaisPayload)
    assert b4.stock_realtime is False
    assert b4.coord_verified is False
    assert b4.estabelecimentos[0].establishment_id == "PFPB-DF-0001"
    assert b5.unidades[0].cnes == "0010510"

    texto = renderizar_resposta_cidada_dos_blocos(
        blocos=blocos, has_question=True, has_structured_items=True
    )
    assert texto is not None
    # Timestamp individual e timestamp global explícitos.
    assert "2026-12-08T13:30:00+00:00" in texto
    assert "2026-12-08T14:00:00+00:00" in texto
    # Aviso explícito PFPB sem estoque em tempo real.
    assert "sem consulta de estoque em tempo real" in texto.lower()
    # Glossário inline traduz somente siglas que apareceram no texto (CEAF, LME, PCDT).
    assert "Siglas usadas:" in texto
    assert "LME (Laudo de Solicitação" in texto
    assert "PCDT (Protocolo Clínico" in texto
    assert "CEAF (Componente Especializado" in texto
    assert "SISREG (" not in texto


def test_compositor_owa_sem_inferencia_de_falta_e_distincao_timestamp_ceaf_stale() -> None:
    outcomes = [
        SpecialistOutcome(
            specialist="specialist_stock",
            status="STALE",
            intents_covered=("ESTOQUE_DISPONIBILIDADE",),
            payload={
                "entries": [
                    {
                        "canonical_item": "losartana potássica 50 mg",
                        "source": "ubs_live_stock",
                        "stock_status": "NOT_IN_PARTIAL_SNAPSHOT_OWA",
                        "panel_updated_at_utc": "2026-12-08T14:00:00+00:00",
                        "item_updated_at_utc": None,
                        "stale_warning": False,
                        "suppressed": False,
                        "unidades_com_registro": [],
                    },
                    {
                        "canonical_item": "adalimumabe 40 mg",
                        "source": "ceaf_live_stock",
                        "stock_status": "POSITIVE_SNAPSHOT_STALE",
                        "panel_updated_at_utc": "2026-12-08T10:00:00+00:00",
                        "item_updated_at_utc": None,
                        "age_hours": 4.0,
                        "stale_warning": True,
                        "suppressed": False,
                        "unidades_com_registro": [
                            {"unidade": "Farmácia Asa Sul", "cnes": "2816741", "quantidade": 12}
                        ],
                    },
                    {
                        "canonical_item": "metformina 500 mg",
                        "source": "ubs_live_stock",
                        "stock_status": "STOCK_FEED_UNAVAILABLE",
                        "panel_updated_at_utc": "2026-12-05T10:00:00+00:00",
                        "item_updated_at_utc": None,
                        "stale_warning": True,
                        "suppressed": True,
                        "unidades_com_registro": [
                            {"unidade": "UBS 1 Planaltina", "cnes": "0010510", "quantidade": 999}
                        ],
                    },
                ]
            },
        )
    ]
    barrier = consolidar_barreira_agregadora(
        outcomes=outcomes,
        requested_intents=("ESTOQUE_DISPONIBILIDADE",),
        audit_hits=[],
        normative_hits=[],
        resolved_ra="Planaltina",
        input_conflict=False,
        conflict_warnings=(),
    )
    blocos = montar_blocos_deterministas(
        card=_card_vazio(), audit_hits=[], normative_hits=[], barrier=barrier
    )
    assert len(blocos) == 3

    por_item = {
        b.payload.canonical_item: b.payload
        for b in blocos
        if isinstance(b.payload, EstoqueTemporalPayload)
    }
    # Feed indisponível suprime números vencidos (unidades_com_registro vazia!).
    assert por_item["metformina 500 mg"].suppressed is True
    assert por_item["metformina 500 mg"].unidades_com_registro == ()
    assert por_item["losartana potássica 50 mg"].inferred_out_of_stock_prohibited is True
    # NOT_IN_PARTIAL_SNAPSHOT_OWA com stale_warning=False mantém status OK (não STALE).
    bloco_owa_fresco = next(
        b
        for b in blocos
        if isinstance(b.payload, EstoqueTemporalPayload)
        and b.payload.canonical_item == "losartana potássica 50 mg"
    )
    assert bloco_owa_fresco.status == "OK"

    texto = renderizar_resposta_cidada_dos_blocos(
        blocos=blocos, has_question=True, has_structured_items=False
    )
    assert texto is not None
    # Zero violação OWA textual (nunca afirma ruptura em NOT_IN_PARTIAL_SNAPSHOT_OWA / UNAVAILABLE).
    assert (
        detectar_violacao_owa_texto(
            texto,
            ["NOT_IN_PARTIAL_SNAPSHOT_OWA", "POSITIVE_SNAPSHOT_STALE", "STOCK_FEED_UNAVAILABLE"],
        )
        == []
    )
    # Exposição explícita da diferença entre coleta global do painel e confirmação individual.
    assert "sem confirmação individual recente" in texto.lower()
    assert "não permite afirmar ruptura" in texto.lower()
    assert "999" not in texto


def test_compositor_conflito_suspende_rota_e_distingue_vtm_de_vmp() -> None:
    med_20 = _med("sinvastatina", "20 mg")
    med_40 = _med("sinvastatina", "40 mg")
    med_met_500 = _med("cloridrato de metformina", "500 mg")
    med_met_850 = _med("cloridrato de metformina", "850 mg")

    merged = (
        MergedMedicationItem(
            resolution=MedicationResolution(
                status="RESOLVIDO_APRESENTACAO",
                query_original="sinvastatina 20 mg",
                dcb_canonica="sinvastatina",
                item_resolvido=med_20,
            ),
            sources=("form_ocr",),
            coverage_status="SUSPENSO_POR_CONFLITO",
            suspend_specific_conclusions=True,
            suspend_stock_lookup=True,
        ),
        MergedMedicationItem(
            resolution=MedicationResolution(
                status="RESOLVIDO_APRESENTACAO",
                query_original="sinvastatina 40 mg",
                dcb_canonica="sinvastatina",
                item_resolvido=med_40,
            ),
            sources=("free_text",),
            coverage_status="SUSPENSO_POR_CONFLITO",
            suspend_specific_conclusions=True,
            suspend_stock_lookup=True,
        ),
        MergedMedicationItem(
            resolution=MedicationResolution(
                status="RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
                query_original="metformina",
                dcb_canonica="cloridrato de metformina",
                item_resolvido=None,
                apresentacoes_padronizadas=(med_met_500, med_met_850),
            ),
            sources=("free_text",),
            coverage_status="ATIVO_APENAS_PRINCIPIO_ATIVO",
            suspend_specific_conclusions=True,
            suspend_stock_lookup=True,
        ),
    )

    blocos = montar_blocos_deterministas(
        card=_card_vazio(),
        audit_hits=[],
        normative_hits=[],
        merged_items=merged,
        conflict_warnings=("Divergência de dose para sinvastatina (20 mg vs 40 mg).",),
        input_conflict=True,
    )
    assert len(blocos) == 1
    pl = blocos[0].payload
    assert isinstance(pl, CoberturaNormativaPayload)
    assert pl.input_conflict is True

    por_dcb = {i.dcb_name: i for i in pl.items}
    # Conflito suspende rota e preserva candidatos de conflito.
    assert por_dcb["sinvastatina"].coverage_status == "SUSPENSO_POR_CONFLITO"
    assert por_dcb["sinvastatina"].route is None
    assert len(por_dcb["sinvastatina"].conflict_candidates) == 2

    # VTM não afirma rota fechada e expõe apresentações padronizadas.
    assert (
        por_dcb["cloridrato de metformina"].resolution_status
        == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    )
    assert por_dcb["cloridrato de metformina"].route is None
    assert any(
        "500 mg" in p for p in por_dcb["cloridrato de metformina"].standardized_presentations
    )
    assert any(
        "850 mg" in p for p in por_dcb["cloridrato de metformina"].standardized_presentations
    )

    texto = renderizar_resposta_cidada_dos_blocos(
        blocos=blocos, has_question=True, has_structured_items=False
    )
    assert texto is not None
    assert "divergência" in texto.lower()
    assert "500 mg" in texto and "850 mg" in texto
    assert "informe a concentração" in texto.lower()


def test_bloco4_pfpb_expoe_coord_verified_por_item_e_bloco_conservador() -> None:
    norm_hit = RetrievalHitDTO(
        chunk_id="CHK-NORM-PFPB",
        score=0.9,
        source_id="PORTARIA-PFPB",
        document_title="Regras Farmácia Popular",
        section="Documentos",
        page_number=None,
        route_category="FARMACIA_POPULAR",
        text="Apresente documento com foto, CPF e receita médica.",
    )
    card = _card_vazio("Ceilândia")
    estab_verificado = {
        "establishment_id": "pfpb-1",
        "name": "Drogaria Verificada",
        "address": "QNM 12",
        "ra_canonica": "Ceilândia",
        "cep": "72210-120",
        "latitude": -15.8136693,
        "longitude": -48.1065005,
        "coord_verified": True,
        "google_maps_url": "https://maps.app.goo.gl/NYG1Q2SqyZccqrpcA",
    }
    estab_pendente = {
        "establishment_id": "pfpb-2",
        "name": "Drogaria Pendente",
        "address": "QNO 10",
        "ra_canonica": "Ceilândia",
        "coord_verified": False,
    }
    for estabs, esperado_bloco in (
        ([estab_verificado, estab_pendente], False),
        ([estab_verificado], True),
    ):
        barrier = consolidar_barreira_agregadora(
            outcomes=[
                SpecialistOutcome(
                    specialist="specialist_territorial",
                    status="OK",
                    intents_covered=("REDE_PFPB",),
                    canonical_keys=("Ceilândia",),
                    payload={
                        "ra_consultada": "Ceilândia",
                        "sus_df": {"status": "SKIPPED", "unidades": []},
                        "pfpb": {
                            "status": "OK",
                            "stock_realtime": False,
                            "coord_verified": esperado_bloco,
                            "source_declared_updated_at": "2026-12-14T00:00:00+00:00",
                            "estabelecimentos": estabs,
                        },
                    },
                )
            ],
            requested_intents=("REDE_PFPB",),
            audit_hits=[],
            normative_hits=[norm_hit],
            resolved_ra="Ceilândia",
            input_conflict=False,
            conflict_warnings=(),
        )
        blocos = montar_blocos_deterministas(
            card=card,
            audit_hits=[],
            normative_hits=[norm_hit],
            barrier=barrier,
            resolved_ra="Ceilândia",
        )
        b4 = next(b.payload for b in blocos if isinstance(b.payload, RedeCredenciadaPfpbPayload))
        assert b4.stock_realtime is False
        assert b4.coord_verified is esperado_bloco
        assert b4.estabelecimentos[0].coord_verified is True
        assert b4.estabelecimentos[0].latitude == -15.8136693
        if not esperado_bloco:
            assert b4.estabelecimentos[1].coord_verified is False
            assert b4.estabelecimentos[1].latitude is None
