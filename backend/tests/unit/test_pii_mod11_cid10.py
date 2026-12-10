"""Testes unitários da Onda 1 (SPEC-17): Mod-11 CPF/CNS, durações e CID-10 dual."""

from __future__ import annotations

import pytest

from app.guardrails.pii import (
    PIIMasker,
    classificar_cns,
    extrair_cids_para_roteamento_local,
    validar_cid10,
    validar_cns_mod11,
    validar_cpf_mod11,
)


@pytest.mark.parametrize(
    ("cpf", "esperado"),
    [
        ("52998224725", True),
        ("168.995.350-09", True),
        ("111.444.777-35", True),
        ("52998224726", False),
        ("12345678900", False),
        ("11111111111", False),
        ("1234567", False),
    ],
)
def test_validar_cpf_mod11(cpf: str, esperado: bool) -> None:
    assert validar_cpf_mod11(cpf) is esperado


@pytest.mark.parametrize(
    ("cns", "tipo_esperado"),
    [
        ("123456789010000", "definitivo"),
        ("100000010000018", "definitivo"),  # caso dv == 10 -> sufixo 0018
        ("700000000000005", "provisorio"),
        ("7000 0000 0000 005", "provisorio"),
        ("123456789010001", None),
        ("700000000000006", None),
        ("800123456789012", None),
        ("300000000000000", None),
        ("2816741", None),
    ],
)
def test_classificar_e_validar_cns_mod11(cns: str, tipo_esperado: str | None) -> None:
    assert classificar_cns(cns) == tipo_esperado
    assert validar_cns_mod11(cns) is (tipo_esperado is not None)


@pytest.mark.parametrize(
    "texto",
    [
        "CNES 2816741 polo CEAF Asa Sul",
        "Código EAN 7891234567890 de losartana",
        "Protocolo 123456 da UBS 1 Planaltina",
    ],
)
def test_codigos_sem_formato_de_cpf_ou_cns_sao_preservados(texto: str) -> None:
    res = PIIMasker().mascarar(texto)
    assert res.texto_sanitizado == texto
    assert res.total_substituicoes == 0


@pytest.mark.parametrize(
    ("texto", "sensivel", "tipo_esperado", "mod11_valido"),
    [
        # CPFs sintéticos válidos no Mod-11 (nus, rotulados e após "protocolo"/"pedido")
        ("52998224725", "52998224725", "CPF", True),
        ("Protocolo 52998224725 da receita", "52998224725", "CPF", True),
        ("Pedido 168.995.350-09 de losartana", "168.995.350-09", "CPF", True),
        # CPFs sintéticos com dígito verificador inválido (inclusive após "protocolo"/"pedido")
        ("o CPF da minha mãe é 16899535008", "16899535008", "CPF", False),
        ("CPF do paciente: 12345678900", "12345678900", "CPF", False),
        ("52998224726", "52998224726", "CPF", False),
        ("Protocolo 12345678900 da UBS 1 Planaltina", "12345678900", "CPF", False),
        ("Protocolo 78912345678 da regulação SISREG", "78912345678", "CPF", False),
        ("Pedido 52998224726 de metformina", "52998224726", "CPF", False),
        # CNS sintéticos válidos no Mod-11 (definitivo e provisório)
        ("123456789010000", "123456789010000", "CNS_CARTAO_SUS", True),
        ("Protocolo 100000010000018 para exame", "100000010000018", "CNS_CARTAO_SUS", True),
        ("Pedido 700000000000005 em Ceilândia", "700000000000005", "CNS_CARTAO_SUS", True),
        # CNS sintéticos inválidos no Mod-11 (inclusive após "protocolo"/"pedido"/"lote")
        (
            "o cartão do SUS da minha mãe é 898001234567890",
            "898001234567890",
            "CNS_CARTAO_SUS",
            False,
        ),
        ("CNS do paciente: 700000000000006", "700000000000006", "CNS_CARTAO_SUS", False),
        ("898001234567890", "898001234567890", "CNS_CARTAO_SUS", False),
        ("Protocolo 123456789010001 do SISREG", "123456789010001", "CNS_CARTAO_SUS", False),
        ("Pedido 700000000000006 da farmácia", "700000000000006", "CNS_CARTAO_SUS", False),
        ("Lote 800123456789012 de dipirona 500 mg", "800123456789012", "CNS_CARTAO_SUS", False),
    ],
)
def test_cpf_e_cns_validos_e_invalidos_sempre_mascarados_fail_closed(
    texto: str, sensivel: str, tipo_esperado: str, mod11_valido: bool
) -> None:
    from app.seguranca.saida import validar_saida

    if tipo_esperado == "CPF":
        assert validar_cpf_mod11(sensivel) is mod11_valido
    else:
        assert validar_cns_mod11(sensivel) is mod11_valido

    res = PIIMasker().mascarar(texto)
    assert sensivel not in res.texto_sanitizado
    assert tipo_esperado in res.tipos_detectados
    saida = validar_saida(texto)
    assert saida.aprovada is False
    assert f"PII_{tipo_esperado}" in saida.motivos


def test_cpf_e_cns_nus_validos_mod11_sao_mascarados() -> None:
    masker = PIIMasker()
    res_cpf = masker.mascarar("Número 52998224725 buscando losartana")
    assert "52998224725" not in res_cpf.texto_sanitizado
    assert "CPF" in res_cpf.tipos_detectados

    res_cns_def = masker.mascarar("Carteira 123456789010000 para exame")
    assert "123456789010000" not in res_cns_def.texto_sanitizado
    assert "CNS_CARTAO_SUS" in res_cns_def.tipos_detectados

    res_cns_prov = masker.mascarar("Registro 700000000000005 em Ceilândia")
    assert "700000000000005" not in res_cns_prov.texto_sanitizado
    assert "CNS_CARTAO_SUS" in res_cns_prov.tipos_detectados


def test_cpf_e_cns_rotulados_ou_formatados_permanecem_fail_closed() -> None:
    masker = PIIMasker()
    res = masker.mascarar("CPF: 123.456.789-00 e CNS 898 0012 3456 7890")
    assert "123.456.789-00" not in res.texto_sanitizado
    assert "898 0012 3456 7890" not in res.texto_sanitizado
    assert {"CPF", "CNS_CARTAO_SUS"}.issubset(set(res.tipos_detectados))


@pytest.mark.parametrize(
    "texto",
    [
        "Receita de losartana 50 mg com validade de 180 dias",
        "Receita de clonazepam com validade de 30 dias emitida em 12/03/2026",
        "Estou aguardando o medicamento há 3 dias na UBS",
        "Tratamento contínuo há 6 meses e receita renovada há 2 semanas",
    ],
)
def test_preserva_duracoes_administrativas_e_temporais(texto: str) -> None:
    res = PIIMasker().mascarar(texto)
    assert res.texto_sanitizado == texto
    assert res.total_substituicoes == 0


@pytest.mark.parametrize(
    ("codigo", "valido"),
    [
        ("I10", True),
        ("E11.9", True),
        ("F32.1", True),
        ("U07.1", True),
        ("U00", False),
        ("U03", False),
        ("I1", False),
        ("123", False),
    ],
)
def test_validar_cid10(codigo: str, valido: bool) -> None:
    assert validar_cid10(codigo) is valido


def test_cid10_tratamento_dual_roteamento_local_e_mascaramento_tokenizado() -> None:
    texto = "LME com CID-10 I10, CID E11.9, repetindo CID I10 e código inválido CID U00."
    cids_locais = extrair_cids_para_roteamento_local(texto)
    assert cids_locais == ("I10", "E11.9")

    mascarado = PIIMasker().mascarar(texto)
    assert "CID10" in mascarado.tipos_detectados
    for sensivel in ("I10", "E11.9", "U00"):
        assert sensivel not in mascarado.texto_sanitizado
    assert "[CID_1]" in mascarado.texto_sanitizado
    assert "[CID_2]" in mascarado.texto_sanitizado
    # O mesmo código I10 reutiliza o mesmo token [CID_1].
    assert mascarado.texto_sanitizado.count("[CID_1]") == 2
