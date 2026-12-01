"""Mensagens 422 úteis ao cidadão sem devolver entrada: catálogo controlado."""

import pytest
from fastapi.testclient import TestClient

from app.api.autenticacao import (
    CadastroDTO,
    ConsentimentoAtualizacaoDTO,
    ConsentimentoEntradaDTO,
    CredenciaisDTO,
    RefreshDTO,
)
from app.api.routes.agents import AgentRequestDTO
from app.api.routes.multimodal import _MultimodalFormFields
from app.api.schemas.erro import (
    _CAMPOS_PUBLICOS,
    MENSAGEM_VALIDACAO_GENERICA,
    erros_validacao_seguros,
)
from app.api.schemas.prescription_request import MedicationItemDTO, PrescriptionAuditRequestDTO
from app.main import app

AUDIT = "/api/v1/prescriptions/audit"
ITEM = {"nome_digitado": "losartana potássica 50 mg"}


def _detalhe(response_json: dict[str, object]) -> list[dict[str, object]]:
    detalhe = response_json["detail"]
    assert isinstance(detalhe, list)
    return detalhe


def test_data_futura_explica_o_motivo_ao_cidadao() -> None:
    with TestClient(app) as client:
        r = client.post(AUDIT, json={"itens": [ITEM], "data_emissao": "2999-01-01"})
    assert r.status_code == 422
    assert [e["msg"] for e in _detalhe(r.json())] == [
        "A data de emissão deve ser hoje ou anterior."
    ]
    assert "2999" not in r.text


def test_campo_obrigatorio_e_limite_tem_mensagem_propria() -> None:
    with TestClient(app) as client:
        sem_itens = client.post(AUDIT, json={})
        longo = client.post(AUDIT, json={"itens": [{**ITEM, "quantidade_prescrita": "x" * 201}]})
    assert [e["msg"] for e in _detalhe(sem_itens.json())] == ["Campo obrigatório."]
    erro = _detalhe(longo.json())[0]
    assert erro["msg"] == "Texto acima do tamanho permitido."
    # `quantidade_prescrita` é campo conhecido: não pode virar "campo".
    assert erro["loc"] == ["body", "itens", 0, "quantidade_prescrita"]


def test_chave_extra_e_valor_nao_voltam_na_resposta() -> None:
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/agents/orchestrate",
            json={"itens": [ITEM], "CHAVE_SENTINELA": "VALOR_SENTINELA"},
        )
    assert r.status_code == 422
    assert "SENTINELA" not in r.text
    erro = _detalhe(r.json())[0]
    assert erro["msg"] == "Campo não permitido."
    loc = erro["loc"]
    assert isinstance(loc, list)
    assert loc[-1] == "campo"


@pytest.mark.parametrize(
    "erro",
    [
        {"type": "value_error", "loc": ("cpf",), "msg": "Value error, SENTINELA"},
        {"type": "tipo_desconhecido", "loc": ("cpf",), "msg": "SENTINELA"},
        {"type": "assertion_error", "loc": ("cpf",), "msg": "Assertion failed, SENTINELA"},
    ],
)
def test_mensagem_fora_do_catalogo_vira_generica(erro: dict[str, object]) -> None:
    [seguro] = erros_validacao_seguros([erro])
    assert seguro["msg"] == MENSAGEM_VALIDACAO_GENERICA
    assert seguro["type"] == "value_error"
    assert "SENTINELA" not in str(seguro)


def test_todo_campo_dos_contratos_esta_na_lista_de_campos_conhecidos() -> None:
    """Evita nova deriva: campo novo em um DTO sem entrar na lista perde a identificação."""
    modelos = (
        MedicationItemDTO,
        PrescriptionAuditRequestDTO,
        AgentRequestDTO,
        CredenciaisDTO,
        CadastroDTO,
        ConsentimentoEntradaDTO,
        ConsentimentoAtualizacaoDTO,
        RefreshDTO,
        _MultimodalFormFields,
    )
    faltando = {campo for modelo in modelos for campo in modelo.model_fields} - _CAMPOS_PUBLICOS
    assert not faltando, f"campos fora da lista segura: {sorted(faltando)}"
