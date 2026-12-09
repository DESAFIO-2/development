"""Testes unitários da Onda 2 (SPEC-17): extração de texto livre e álgebra de fusão/conflito."""

from __future__ import annotations

import pytest

from app.application.input_merge import merge_structured_and_free_text
from app.domain.prescription import MedicationItemInput
from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.retrieval.free_text_extractor import FreeTextExtractor, extrair_intencoes
from app.retrieval.tabular_matcher import TabularDCBMatcher


@pytest.fixture(scope="module")
def matcher() -> TabularDCBMatcher:
    return TabularDCBMatcher(LocalCanonicalMedicationRepository().listar_todos())


@pytest.fixture(scope="module")
def extractor(matcher: TabularDCBMatcher) -> FreeTextExtractor:
    return FreeTextExtractor(matcher)


def test_extracao_multi_intencao_territorio_e_medicamento(extractor: FreeTextExtractor) -> None:
    res = extractor.extrair("Dipirona 500 mg precisa de receita e tem estoque em Planaltina?")
    assert res.territorio.status == "RA_RESOLVIDA"
    assert res.territorio.ra_canonica == "Planaltina"
    assert set(res.intencoes) == {"NORMAS_E_DOCUMENTOS", "ESTOQUE_DISPONIBILIDADE"}
    assert len(res.itens_extraidos) == 1
    assert res.itens_extraidos[0].status == "RESOLVIDO_APRESENTACAO"
    assert res.itens_extraidos[0].item_resolvido is not None
    assert res.itens_extraidos[0].item_resolvido.concentration == "500 mg"


def test_intencoes_puras_permitem_k0_normativo() -> None:
    assert extrair_intencoes("Tem estoque de metformina em Planaltina?") == (
        "ESTOQUE_DISPONIBILIDADE",
    )
    assert extrair_intencoes("Onde fica a UBS 1 de Taguatinga?") == ("UNIDADES_TERRITORIAIS",)
    assert extrair_intencoes("Quais farmácias populares credenciadas em Ceilândia?") == (
        "REDE_PFPB",
    )


def test_extracao_territorial_controlada_e_nao_resolvida(extractor: FreeTextExtractor) -> None:
    ra_tag = extractor.extrair("Tem farmácia popular em Taguatinga Sul?")
    assert ra_tag.territorio.status == "RA_RESOLVIDA"
    assert ra_tag.territorio.ra_canonica == "Taguatinga"
    assert ra_tag.territorio.subarea == "Sul"

    polo = extractor.extrair("Qual o endereço do CEAF Asa Sul?")
    assert polo.territorio.status == "RA_RESOLVIDA"
    assert polo.territorio.polo_ceaf == "CEAF Asa Sul"

    # Ausência ou cidade fora do vocabulário -> RA_NAO_RESOLVIDA (nunca chutar)
    fora = extractor.extrair("Dipirona precisa de receita em Goiânia?")
    assert fora.territorio.status == "RA_NAO_RESOLVIDA"
    assert fora.territorio.ra_canonica is None

    # Duas RAs diferentes na mesma pergunta -> ambíguo -> RA_NAO_RESOLVIDA
    ambigua = extractor.extrair("Tem estoque em Planaltina ou Ceilândia?")
    assert ambigua.territorio.status == "RA_NAO_RESOLVIDA"

    # Dois polos CEAF diferentes -> ambíguo -> RA_NAO_RESOLVIDA
    dois_polos = extractor.extrair("Tem estoque no CEAF Asa Sul ou CEAF Gama?")
    assert dois_polos.territorio.status == "RA_NAO_RESOLVIDA"

    # Polo CEAF + UBS em outra RA -> ambíguo -> RA_NAO_RESOLVIDA
    polo_e_outra_ra = extractor.extrair("Qual o endereço do CEAF Asa Sul e da UBS de Planaltina?")
    assert polo_e_outra_ra.territorio.status == "RA_NAO_RESOLVIDA"

    # Duas subáreas dentro da mesma RA -> preserva RA sem escolher subárea arbitrariamente
    asa_sul_norte = extractor.extrair("Tem farmácia popular na Asa Sul ou Asa Norte?")
    assert asa_sul_norte.territorio.status == "RA_RESOLVIDA"
    assert asa_sul_norte.territorio.ra_canonica == "Plano Piloto"
    assert asa_sul_norte.territorio.subarea is None

    tag_sul_norte = extractor.extrair("Tem estoque em Taguatinga Sul ou Taguatinga Norte?")
    assert tag_sul_norte.territorio.status == "RA_RESOLVIDA"
    assert tag_sul_norte.territorio.ra_canonica == "Taguatinga"
    assert tag_sul_norte.territorio.subarea is None


def test_extracao_texto_livre_farmaco_ficticio_lasa_forma_em_gotas_e_decimal(
    extractor: FreeTextExtractor,
) -> None:
    fict = extractor.extrair("Tem Zolpramida 50 mg no SUS?")
    assert len(fict.itens_extraidos) == 1
    assert fict.itens_extraidos[0].status == "NAO_RESOLVIDO"
    assert fict.itens_extraidos[0].item_resolvido is None

    # Dose decimal em fármaco fictício deve preservar "2.5mg" na evidência de extração.
    fict_dec = extractor.extrair("Tem Zolpramida 2,5 mg no SUS?")
    assert len(fict_dec.itens_extraidos) == 1
    assert fict_dec.itens_extraidos[0].status == "NAO_RESOLVIDO"
    assert fict_dec.itens_extraidos[0].concentracao_detectada == "2.5mg"

    # Concentração percentual ("5%") em fármaco fora do elenco também deve ser extraída.
    fict_pct = extractor.extrair("Tem minoxidil 5% no SUS?")
    assert len(fict_pct.itens_extraidos) == 1
    assert fict_pct.itens_extraidos[0].status == "NAO_RESOLVIDO"
    assert fict_pct.itens_extraidos[0].concentracao_detectada == "5%"

    # "em gotas" não pode ser cortado pelo delimitador territorial "em ".
    dip_em_gotas = extractor.extrair("Dipirona 500 mg/mL em gotas precisa de receita?")
    assert len(dip_em_gotas.itens_extraidos) == 1
    assert dip_em_gotas.itens_extraidos[0].status == "RESOLVIDO_APRESENTACAO"
    assert dip_em_gotas.itens_extraidos[0].item_resolvido is not None
    assert "oral" in dip_em_gotas.itens_extraidos[0].item_resolvido.pharmaceutical_form.lower()

    lasa = extractor.extrair("Preciso pegar lozartana 50 mg na UBS")
    assert len(lasa.itens_extraidos) == 1
    assert lasa.itens_extraidos[0].status == "AMBIGUO_DESAMBIGUACAO"
    assert lasa.itens_extraidos[0].lasa_alerta is True

    lasa_hidro = extractor.extrair("Preciso de hidroxizina 25 mg na UBS")
    assert len(lasa_hidro.itens_extraidos) == 1
    assert lasa_hidro.itens_extraidos[0].status == "AMBIGUO_DESAMBIGUACAO"
    assert lasa_hidro.itens_extraidos[0].lasa_alerta is True
    assert lasa_hidro.itens_extraidos[0].lasa_par == ("hidralazina", "hidroxizina")

    lasa_clona = extractor.extrair("Tem clonazepina 2 mg no posto?")
    assert len(lasa_clona.itens_extraidos) == 1
    assert lasa_clona.itens_extraidos[0].status == "AMBIGUO_DESAMBIGUACAO"
    assert lasa_clona.itens_extraidos[0].lasa_alerta is True
    assert lasa_clona.itens_extraidos[0].lasa_par == ("clonazepam", "clozapina")


def test_fusao_caso1_redundancia_exata(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Losartana Potássica", concentracao="50 mg")],
        "Onde retiro losartana 50 mg em Ceilândia?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is False
    assert len(res.itens) == 1
    assert res.itens[0].sources == ("form_ocr", "free_text")
    assert res.itens[0].resolution.status == "RESOLVIDO_APRESENTACAO"
    assert res.itens[0].coverage_status == "ATIVO"


def test_fusao_caso2_subsuncao_hierarquica_vmp_sobre_vtm(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [
            MedicationItemInput(
                nome_digitado="Losartana Potássica",
                concentracao="50 mg",
                forma_farmaceutica="comprimido",
            )
        ],
        "Precisa de receita para losartana?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is False
    assert len(res.itens) == 1
    assert res.itens[0].sources == ("form_ocr", "free_text")
    assert res.itens[0].resolution.status == "RESOLVIDO_APRESENTACAO"
    assert res.itens[0].resolution.item_resolvido is not None
    assert res.itens[0].resolution.item_resolvido.concentration == "50 mg"


def test_fusao_caso3_complementacao_de_atributos(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    # Estruturado tem dipirona 500 mg/mL (sem forma -> 2 formas: oral vs injetável);
    # texto livre complementa com "gotas" sem repetir o nome do medicamento.
    res = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Dipirona", concentracao="500 mg/mL")],
        "É em gotas, precisa de receita na UBS?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is False
    assert len(res.itens) == 1
    assert res.itens[0].sources == ("form_ocr", "free_text")
    assert res.itens[0].resolution.status == "RESOLVIDO_APRESENTACAO"
    assert res.itens[0].resolution.item_resolvido is not None
    assert "oral" in res.itens[0].resolution.item_resolvido.pharmaceutical_form.lower()


def test_fusao_caso4_conflito_de_dose_suspende_rota_e_estoque_mantendo_normas_gerais(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
        "Precisa de receita para pegar sinvastatina 40 mg e tem estoque em Planaltina?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is True
    assert res.suspend_specific_conclusions is True
    assert res.suspend_stock_lookup is True
    assert res.allow_general_dose_independent_norms is True
    assert len(res.conflict_details) == 1
    assert res.conflict_details[0].tipo == "DOSE"
    assert len(res.conflict_candidates) == 2
    assert all(item.coverage_status == "SUSPENSO_POR_CONFLITO" for item in res.itens)
    # Intenção normativa geral permanece disponível para regras independentes da dose.
    assert "NORMAS_E_DOCUMENTOS" in res.intencoes


def test_fusao_caso4b_conflito_de_farmaco_em_substituicao(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Losartana", concentracao="50 mg")],
        "Posso retirar enalapril 10 mg em vez de losartana?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is True
    assert res.suspend_specific_conclusions is True
    assert res.suspend_stock_lookup is True
    assert any(c.tipo == "FARMACO" for c in res.conflict_details)
    assert all(item.coverage_status == "SUSPENSO_POR_CONFLITO" for item in res.itens)


def test_fusao_caso5_entidade_adicional_uniao_aditiva(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg")],
        "Também preciso de fralda geriátrica na Farmácia Popular",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is False
    assert res.suspend_specific_conclusions is False
    assert len(res.itens) == 2
    dcbs = {item.resolution.dcb_canonica for item in res.itens}
    assert "atenolol" in dcbs
    assert "fralda geriátrica" in dcbs
    assert all(item.coverage_status == "ATIVO" for item in res.itens)


def test_fusao_conflito_isolado_nao_prejudica_item_adicional_independente(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    # Caso A: 2 estruturados, conflito de dose apenas na Sinvastatina; Atenolol permanece ATIVO.
    res = merge_structured_and_free_text(
        [
            MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg"),
            MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg"),
        ],
        "Posso pegar sinvastatina 40 mg e tem estoque de atenolol em Planaltina?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res.input_conflict is True
    # Há item independente ativo -> flags globais não bloqueiam o item independente.
    assert res.suspend_specific_conclusions is False
    assert res.suspend_stock_lookup is False
    assert len(res.active_items) == 1
    assert res.active_items[0].resolution.dcb_canonica == "atenolol"
    assert res.active_items[0].coverage_status == "ATIVO"
    assert res.active_items[0].suspend_stock_lookup is False
    assert res.active_items[0].suspend_specific_conclusions is False
    assert len(res.suspended_items) == 2
    assert all(i.resolution.dcb_canonica == "sinvastatina" for i in res.suspended_items)
    assert all(i.suspend_stock_lookup is True for i in res.suspended_items)

    # Caso B: 2 estruturados + frase de substituição visando apenas Losartana; Atenolol ATIVO.
    res_sub = merge_structured_and_free_text(
        [
            MedicationItemInput(nome_digitado="Losartana", concentracao="50 mg"),
            MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg"),
        ],
        "Posso pegar enalapril 10 mg em vez de losartana?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res_sub.input_conflict is True
    assert res_sub.suspend_stock_lookup is False
    assert len(res_sub.active_items) == 1
    assert res_sub.active_items[0].resolution.dcb_canonica == "atenolol"
    assert res_sub.active_items[0].suspend_stock_lookup is False
    assert len(res_sub.suspended_items) == 2
    assert {i.resolution.dcb_canonica for i in res_sub.suspended_items} == {
        "losartana potássica",
        "maleato de enalapril",
    }

    # Caso C: 1 estruturado substituído + 1 item adicional independente no texto livre.
    res_sub_add = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Losartana", concentracao="50 mg")],
        "Posso retirar enalapril 10 mg em vez de losartana e também tem estoque de atenolol 25 mg?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res_sub_add.input_conflict is True
    assert res_sub_add.suspend_stock_lookup is False
    assert len(res_sub_add.active_items) == 1
    assert res_sub_add.active_items[0].resolution.dcb_canonica == "atenolol"
    assert len(res_sub_add.suspended_items) == 2


def test_fusao_conflito_implicito_de_forma_e_dose_sem_repetir_nome(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res_forma = merge_structured_and_free_text(
        [
            MedicationItemInput(
                nome_digitado="Dipirona", concentracao="500 mg", forma_farmaceutica="comprimido"
            )
        ],
        "Posso pegar em gotas na UBS?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res_forma.input_conflict is True
    assert res_forma.suspend_specific_conclusions is True
    assert res_forma.suspend_stock_lookup is True
    assert res_forma.conflict_details[0].tipo == "SAL_OU_FORMA"
    assert len(res_forma.suspended_items) == 2

    res_dose = merge_structured_and_free_text(
        [MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
        "Posso pegar a de 40 mg na UBS?",
        matcher=matcher,
        extractor=extractor,
    )
    assert res_dose.input_conflict is True
    assert res_dose.suspend_specific_conclusions is True
    assert res_dose.suspend_stock_lookup is True
    assert res_dose.conflict_details[0].tipo == "DOSE"
    assert len(res_dose.suspended_items) == 2


def test_gate_quantitativo_onda2_suspensao_conflitos_e_zero_dano_colateral(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    """Mede 100% de suspensão nos itens conflitantes e 0% de suspensão em itens independentes."""
    cenarios = [
        (
            [MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
            "Posso retirar sinvastatina 40 mg em Planaltina?",
            0,
            2,
        ),
        (
            [
                MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg"),
                MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg"),
            ],
            "Posso pegar sinvastatina 40 mg e tem estoque de atenolol em Planaltina?",
            1,
            2,
        ),
        (
            [MedicationItemInput(nome_digitado="Sinvastatina", concentracao="20 mg")],
            "Posso pegar sinvastatina 40 mg e tem estoque de atenolol 25 mg em Planaltina?",
            1,
            2,
        ),
        (
            [
                MedicationItemInput(nome_digitado="Losartana", concentracao="50 mg"),
                MedicationItemInput(nome_digitado="Atenolol", concentracao="25 mg"),
            ],
            "Posso pegar enalapril 10 mg em vez de losartana?",
            1,
            2,
        ),
        (
            [
                MedicationItemInput(
                    nome_digitado="Dipirona", concentracao="500 mg", forma_farmaceutica="comprimido"
                )
            ],
            "Posso pegar em gotas na UBS?",
            0,
            2,
        ),
    ]
    conflitos_suspensos = 0
    danos_colaterais = 0
    for itens, pergunta, ativos_esperados, suspensos_esperados in cenarios:
        res = merge_structured_and_free_text(itens, pergunta, matcher=matcher, extractor=extractor)
        if (
            res.input_conflict
            and len(res.suspended_items) == suspensos_esperados
            and all(
                i.suspend_stock_lookup and i.suspend_specific_conclusions
                for i in res.suspended_items
            )
        ):
            conflitos_suspensos += 1
        if len(res.active_items) != ativos_esperados or any(
            i.suspend_stock_lookup or i.suspend_specific_conclusions for i in res.active_items
        ):
            danos_colaterais += 1
    assert conflitos_suspensos == len(cenarios)
    assert danos_colaterais == 0


def test_ra_ambigua_ou_fora_do_df_nao_cai_na_ra_do_cadastro(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    # Menção explicitamente ambígua na pergunta NÃO pode herdar RA do cadastro ("Taguatinga").
    res_amb = merge_structured_and_free_text(
        [],
        "Tem estoque de dipirona 500 mg em Planaltina ou Ceilândia?",
        matcher=matcher,
        extractor=extractor,
        regiao_administrativa="Taguatinga",
    )
    assert res_amb.territorio.status == "RA_NAO_RESOLVIDA"
    assert res_amb.territorio.motivo == "AMBIGUA"
    assert res_amb.territorio.ra_canonica is None
    assert {"Planaltina", "Ceilândia"} <= set(res_amb.territorio.candidatos_ambiguos)

    res_polos = merge_structured_and_free_text(
        [],
        "Tem estoque no CEAF Asa Sul ou CEAF Gama?",
        matcher=matcher,
        extractor=extractor,
        regiao_administrativa="Taguatinga",
    )
    assert res_polos.territorio.status == "RA_NAO_RESOLVIDA"
    assert res_polos.territorio.motivo == "AMBIGUA"

    # Cidade fora do DF também NÃO pode cair na RA do cadastro.
    res_fora = merge_structured_and_free_text(
        [],
        "Dipirona 500 mg precisa de receita em Goiânia?",
        matcher=matcher,
        extractor=extractor,
        regiao_administrativa="Taguatinga",
    )
    assert res_fora.territorio.status == "RA_NAO_RESOLVIDA"
    assert res_fora.territorio.motivo == "FORA_DO_DF"
    assert res_fora.territorio.ra_canonica is None

    # Sem nenhuma localidade na pergunta (motivo == "AUSENTE") -> herda RA do cadastro.
    res_herda = merge_structured_and_free_text(
        [],
        "Tem estoque de dipirona 500 mg na UBS?",
        matcher=matcher,
        extractor=extractor,
        regiao_administrativa="Taguatinga",
    )
    assert res_herda.territorio.status == "RA_RESOLVIDA"
    assert res_herda.territorio.ra_canonica == "Taguatinga"


def test_principio_ativo_sem_apresentacao_nao_vai_para_consulta_especifica_de_rota_ou_estoque(
    matcher: TabularDCBMatcher, extractor: FreeTextExtractor
) -> None:
    res = merge_structured_and_free_text(
        [],
        "Tem estoque de metformina em Planaltina?",
        matcher=matcher,
        extractor=extractor,
    )
    assert len(res.itens) == 1
    item = res.itens[0]
    assert item.resolution.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
    assert item.suspend_specific_conclusions is True
    assert item.suspend_stock_lookup is True
    assert len(res.active_items) == 0
    assert len(res.principle_only_items) == 1
    assert res.principle_only_items[0] == item


def test_extrator_nao_captura_cobertura_como_ficticio_e_preserva_zolpramida(
    extractor: FreeTextExtractor,
) -> None:
    for consulta_sem_farmaco in (
        "Tem cobertura no SUS?",
        "Tem cobertura de medicamento gratuito?",
        "Tem cobertura e estoque?",
    ):
        res = extractor.extrair(consulta_sem_farmaco)
        assert res.itens_extraidos == (), consulta_sem_farmaco

    for consulta_ficticio in (
        "Tem cobertura de Zolpramida no SUS?",
        "Tem cobertura para Zolpramida?",
        "Zolpramida 50 mg tem cobertura gratuita no SUS do DF?",
    ):
        res_fic = extractor.extrair(consulta_ficticio)
        assert len(res_fic.itens_extraidos) == 1, consulta_ficticio
        assert res_fic.itens_extraidos[0].status == "NAO_RESOLVIDO"
        assert "zolpramida" in res_fic.itens_extraidos[0].query_original.lower()

    res_real = extractor.extrair("Tem cobertura de dipirona 500 mg comprimido no SUS?")
    assert len(res_real.itens_extraidos) == 1
    assert res_real.itens_extraidos[0].status == "RESOLVIDO_APRESENTACAO"
