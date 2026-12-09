"""Testes unitários da Onda 2 (SPEC-17): Metaphone-BR, limiares por campo, LASA e 4 estados."""

from __future__ import annotations

import pytest

from app.infrastructure.persistence.repositories.canonical_medication_repository import (
    LocalCanonicalMedicationRepository,
)
from app.retrieval.phonetics_ptbr import (
    distancia_edicao,
    metaphone_ptbr,
    similaridade_bigramas,
)
from app.retrieval.tabular_matcher import LASA_PAIRS, TabularDCBMatcher


@pytest.fixture(scope="module")
def matcher() -> TabularDCBMatcher:
    return TabularDCBMatcher(LocalCanonicalMedicationRepository().listar_todos())


def test_metaphone_ptbr_equivalencias_e_bloqueio_sobre_digitos() -> None:
    assert metaphone_ptbr("losartana") == metaphone_ptbr("lozartana")
    assert metaphone_ptbr("clonazepam") == metaphone_ptbr("clonazepan")
    assert metaphone_ptbr("dipirona") == metaphone_ptbr("dipyrona")
    assert metaphone_ptbr("500mg") == ""
    assert metaphone_ptbr("50") == ""
    assert distancia_edicao("ibuprofneo", "ibuprofeno") == 1
    assert similaridade_bigramas("losartana", "losartana") == 1.0


def test_distincao_explicita_vtm_sem_apresentacao_vs_vmp_confirmada(
    matcher: TabularDCBMatcher,
) -> None:
    # Princípio ativo sem concentração -> RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO
    vtm_met = matcher.resolver_item("metformina")
    assert vtm_met.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert vtm_met.dcb_canonica is not None
    assert "metformina" in vtm_met.dcb_canonica
    assert vtm_met.item_resolvido is None
    assert len(vtm_met.apresentacoes_padronizadas) >= 2

    # Mesmo para princípio ativo com 1 apresentação no SUS (losartana), sem dose não fecha VMP
    vtm_los = matcher.resolver_item("losartana")
    assert vtm_los.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert vtm_los.item_resolvido is None
    assert len(vtm_los.apresentacoes_padronizadas) == 1

    # Com apresentação completa -> RESOLVIDO_APRESENTACAO
    vmp_met = matcher.resolver_item("metformina 500 mg")
    assert vmp_met.status == "RESOLVIDO_APRESENTACAO"
    assert vmp_met.item_resolvido is not None
    assert vmp_met.item_resolvido.concentration == "500 mg"

    vmp_los = matcher.resolver_item("losartana 50 mg")
    assert vmp_los.status == "RESOLVIDO_APRESENTACAO"
    assert vmp_los.item_resolvido is not None
    assert vmp_los.item_resolvido.concentration == "50 mg"

    # Insumo padronizado sem concentração numérica ("Padronizada") resolve diretamente
    fralda = matcher.resolver_item("fralda geriátrica")
    assert fralda.status == "RESOLVIDO_APRESENTACAO"
    assert fralda.item_resolvido is not None


def test_limiar_zero_tolerancia_em_concentracao_e_unidade(matcher: TabularDCBMatcher) -> None:
    # 5 mg NÃO pode aproximar para 50 mg; 500 mcg NÃO pode aproximar para 500 mg.
    res_5mg = matcher.resolver_item("losartana 5 mg")
    assert res_5mg.status == "NAO_RESOLVIDO"
    assert res_5mg.item_resolvido is None
    assert res_5mg.motivo == "CONCENTRACAO_NAO_ENCONTRADA_NO_CATALOGO"

    res_mcg = matcher.resolver_item("metformina 500 mcg")
    assert res_mcg.status == "NAO_RESOLVIDO"
    assert res_mcg.item_resolvido is None

    res_100mg = matcher.resolver_item("losartana 100 mg")
    assert res_100mg.status == "NAO_RESOLVIDO"
    assert res_100mg.item_resolvido is None


def test_vocabulario_controlado_sal_forma_e_perfil_liberacao(
    matcher: TabularDCBMatcher,
) -> None:
    # Tartarato de metoprolol só existe em 100 mg; 50 mg NÃO pode colapsar em succinato 50 mg.
    tartarato_50 = matcher.resolver_item("tartarato de metoprolol 50 mg")
    assert tartarato_50.status == "NAO_RESOLVIDO"
    assert tartarato_50.item_resolvido is None
    assert tartarato_50.motivo == "CONCENTRACAO_NAO_ENCONTRADA_NO_CATALOGO"

    # Tartarato 100 mg e succinato 100 mg resolvem para apresentações distintas.
    tartarato_100 = matcher.resolver_item("tartarato de metoprolol 100 mg")
    assert tartarato_100.status == "RESOLVIDO_APRESENTACAO"
    assert tartarato_100.item_resolvido is not None
    assert "tartarato" in tartarato_100.item_resolvido.dcb_name

    succinato_100 = matcher.resolver_item("succinato de metoprolol 100 mg")
    assert succinato_100.status == "RESOLVIDO_APRESENTACAO"
    assert succinato_100.item_resolvido is not None
    assert "succinato" in succinato_100.item_resolvido.dcb_name

    # Metoprolol 100 mg sem especificar sal tem 2 formas distintas -> não chuta sal.
    metoprolol_100 = matcher.resolver_item("metoprolol 100 mg")
    assert metoprolol_100.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert metoprolol_100.item_resolvido is None

    # Sal incompatível explícito (cloridrato de losartana) -> NAO_RESOLVIDO por sal.
    los_sal_errado = matcher.resolver_item("cloridrato de losartana 50 mg")
    assert los_sal_errado.status == "NAO_RESOLVIDO"
    assert los_sal_errado.item_resolvido is None
    assert los_sal_errado.motivo == "SAL_NAO_COMPATIVEL_COM_CATALOGO"

    # Metformina 500 mg AP (liberação prolongada) NÃO pode colapsar em liberação imediata.
    met_ap = matcher.resolver_item("metformina 500 mg AP")
    assert met_ap.status == "NAO_RESOLVIDO"
    assert met_ap.item_resolvido is None
    assert met_ap.motivo == "PERFIL_LIBERACAO_NAO_ENCONTRADO"

    # Succinato de metoprolol 50 mg liberação imediata NÃO pode passar como imediata quando
    # o catálogo tem forma não informada ou liberação prolongada -> PERFIL_LIBERACAO_NAO_ENCONTRADO.
    succ_imed = matcher.resolver_item("succinato de metoprolol 50 mg liberação imediata")
    assert succ_imed.status == "NAO_RESOLVIDO"
    assert succ_imed.item_resolvido is None
    assert succ_imed.motivo == "PERFIL_LIBERACAO_NAO_ENCONTRADO"

    # Dipirona 500 mg/mL tem 2 formas (solução oral e injetável) -> exige forma;
    # com "gotas" (sinônimo controlado de solução oral) fecha apresentação unívoca.
    dip_sem_forma = matcher.resolver_item("dipirona 500 mg/mL")
    assert dip_sem_forma.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
    assert dip_sem_forma.item_resolvido is None

    dip_gotas = matcher.resolver_item("dipirona 500 mg/mL gotas")
    assert dip_gotas.status == "RESOLVIDO_APRESENTACAO"
    assert dip_gotas.item_resolvido is not None
    assert "oral" in dip_gotas.item_resolvido.pharmaceutical_form.lower()


@pytest.mark.parametrize(
    ("consulta", "par_esperado"),
    [
        ("clonazepan 2 mg", ("clonazepam", "clozapina")),
        ("clozapino 25 mg", ("clonazepam", "clozapina")),
        ("clonazepina 2 mg", ("clonazepam", "clozapina")),
        ("hidroxizina 25 mg", ("hidralazina", "hidroxizina")),
        ("lozartana 50 mg", ("losartana", "loratadina")),
        ("loratidina 10 mg", ("losartana", "loratadina")),
        ("prednisolna 5 mg", ("prednisona", "prednisolona")),
        ("metformna 500 mg", ("metformina", "metoclopramida")),
    ],
)
def test_guarda_lasa_bloqueia_chute_em_casamento_aproximado(
    matcher: TabularDCBMatcher, consulta: str, par_esperado: tuple[str, str]
) -> None:
    res = matcher.resolver_item(consulta)
    assert res.status == "AMBIGUO_DESAMBIGUACAO"
    assert res.item_resolvido is None
    assert res.lasa_alerta is True
    assert res.lasa_par == par_esperado
    assert len(res.candidatos_desambiguacao) >= 2


def test_aproximacao_nao_lasa_exige_confirmacao_sem_chutar(matcher: TabularDCBMatcher) -> None:
    res = matcher.resolver_item("ibuprofneo 600 mg")
    assert res.status == "AMBIGUO_DESAMBIGUACAO"
    assert res.item_resolvido is None
    assert res.lasa_alerta is False
    assert any("ibuprofeno" in c for c in res.candidatos_desambiguacao)


@pytest.mark.parametrize(
    "farmaco_ficticio",
    [
        "Zolpramida 50 mg",
        "Pikaciclina 500 mg",
        "Cardiofenol XR",
        "Bulbavastatina 20 mg",
        "Charizopan 10 mg",
        "xyz",
    ],
)
def test_farmacos_ficticios_retornam_nao_resolvido(
    matcher: TabularDCBMatcher, farmaco_ficticio: str
) -> None:
    res = matcher.resolver_item(farmaco_ficticio)
    assert res.status == "NAO_RESOLVIDO"
    assert res.item_resolvido is None
    assert res.dcb_canonica is None


def test_gate_quantitativo_onda2_lasa_ficticios_e_vtm_vs_vmp(matcher: TabularDCBMatcher) -> None:
    """Mede explicitamente os gates quantitativos da Onda 2 (plano Fase 2 / SPEC-17)."""
    # 1) Gate LASA: 0% de chutes silenciosos (RESOLVIDO_APRESENTACAO ou VTM) em typos/colisões
    # cobrindo todos os 12 pares LASA cadastrados.
    consultas_lasa: list[tuple[str, tuple[str, str]]] = [
        ("clonazepina 2 mg", ("clonazepam", "clozapina")),
        ("lozartana 50 mg", ("losartana", "loratadina")),
        ("hidroxizina 25 mg", ("hidralazina", "hidroxizina")),
        ("prednisolna 5 mg", ("prednisona", "prednisolona")),
        ("carbamazepna 200 mg", ("carbamazepina", "oxcarbazepina")),
        ("metformna 500 mg", ("metformina", "metoclopramida")),
        ("atenoloo 25 mg", ("atenolol", "alopurinol")),
        ("amoxicilna 500 mg", ("amoxicilina", "amitriptilina")),
        ("sinvastatna 20 mg", ("sinvastatina", "sertralina")),
        ("enalaprl 10 mg", ("enalapril", "escitalopram")),
        ("captoprl 25 mg", ("captopril", "carvedilol")),
        ("furosemda 40 mg", ("furosemida", "fluoxetina")),
    ]
    assert {par for _, par in consultas_lasa} == set(LASA_PAIRS)

    chutes_lasa = 0
    alertas_lasa = 0
    for consulta, par_esperado in consultas_lasa:
        res = matcher.resolver_item(consulta)
        if res.status in {"RESOLVIDO_APRESENTACAO", "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"}:
            chutes_lasa += 1
        if (
            res.status == "AMBIGUO_DESAMBIGUACAO"
            and res.lasa_alerta
            and res.lasa_par == par_esperado
        ):
            alertas_lasa += 1
    assert chutes_lasa == 0
    assert alertas_lasa == len(LASA_PAIRS)

    # 2) Gate Fictícios: 100% NAO_RESOLVIDO em lote controlado de 12 nomes inexistentes.
    lote_ficticios = (
        "Zolpramida 50 mg",
        "Zolpramida 2,5 mg",
        "Pikaciclina 500 mg",
        "Cardiofenol XR",
        "Bulbavastatina 20 mg",
        "Charizopan 10 mg",
        "Mewcipro 250 mg",
        "Squirtlol 25 mg",
        "Nefroprazole 40 mg",
        "Trombozil 100 mg",
        "Valeroxina 5 mg",
        "Hematoclor 10 mg/mL",
    )
    taxa_nao_resolvido = sum(
        1
        for nome in lote_ficticios
        if (r := matcher.resolver_item(nome)).status == "NAO_RESOLVIDO"
        and r.item_resolvido is None
        and r.dcb_canonica is None
    ) / len(lote_ficticios)
    assert taxa_nao_resolvido == 1.0

    # 3) Gate VTM vs VMP: 100% de distinção entre princípio ativo sem apresentação e VMP fechado.
    pares_vtm_vmp = (
        ("losartana", "losartana 50 mg"),
        ("metformina", "metformina 500 mg"),
        ("atenolol", "atenolol 25 mg"),
        ("sinvastatina", "sinvastatina 20 mg"),
        ("enalapril", "enalapril 10 mg"),
        ("dipirona 500 mg/mL", "dipirona 500 mg/mL gotas"),
        ("metoprolol 100 mg", "tartarato de metoprolol 100 mg"),
    )
    acertos_vtm_vmp = 0
    for q_vtm, q_vmp in pares_vtm_vmp:
        r_vtm = matcher.resolver_item(q_vtm)
        r_vmp = matcher.resolver_item(q_vmp)
        if (
            r_vtm.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
            and r_vtm.item_resolvido is None
            and r_vmp.status == "RESOLVIDO_APRESENTACAO"
            and r_vmp.item_resolvido is not None
        ):
            acertos_vtm_vmp += 1
    assert acertos_vtm_vmp == len(pares_vtm_vmp)


def test_filtro_frequencia_caracteres_preserva_candidatos_foneticos_e_lasa(
    matcher: TabularDCBMatcher,
) -> None:
    # Confirma que a cota inferior exata por frequência de caracteres mantém a mesma
    # detecção para colisões LASA, erros ortográficos e consultas administrativas.
    casos_lasa = (
        "clonazepan",
        "clonazepina",
        "losartanna",
        "losartan na",
        "hidralasina",
        "predinisona",
        "carbamazepinna",
        "metforminna",
        "amoxicilinna",
        "sinvastatinna",
    )
    for consulta in casos_lasa:
        cands = matcher._candidatos_foneticos_restritos(consulta)
        assert cands, f"Filtro descartou candidato esperado para {consulta}"
        assert any(item[3] is not None for item in cands), f"Par LASA perdido para {consulta}"

    assert (
        matcher._candidatos_foneticos_restritos("validade receita documentos protocolo cadastro")
        == []
    )
