"""A DAG precisa carregar no Airflow de verdade, não só "ser Python válido".

Roda num ambiente com o apache-airflow instalado (job `airflow` do CI ou
`make airflow-test`). A execução real das tarefas é feita à parte, com
`airflow dags test` (ver .github/workflows/orquestracao.yml).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from airflow.dag_processing.dagbag import DagBag

RAIZ = Path(__file__).resolve().parents[2]
PASTA_DAGS = RAIZ / "orquestracao" / "dags"
DAG_ID = "remedia_dados_avaliacao"


@pytest.fixture(scope="module")
def dagbag() -> DagBag:
    # Só a pasta da RemedIA: os exemplos do Airflow ficam de fora.
    return DagBag(dag_folder=str(PASTA_DAGS))


def test_dag_carrega_sem_erro_de_importacao(dagbag: DagBag) -> None:
    assert dagbag.import_errors == {}
    assert DAG_ID in dagbag.dags


def test_tarefas_e_dependencias(dagbag: DagBag) -> None:
    dag = dagbag.dags[DAG_ID]
    assert set(dag.task_dict) == {
        "consultar_infosaude",
        "validar_infosaude",
        "validar_datasets",
        "avaliar_guardrail",
        "benchmark_golden_v2",
        "smoke_seguranca",
        "registrar_mlflow",
    }
    assert dag.task_dict["consultar_infosaude"].downstream_task_ids == {"validar_infosaude"}
    assert dag.task_dict["validar_datasets"].downstream_task_ids == {
        "avaliar_guardrail",
        "benchmark_golden_v2",
        "smoke_seguranca",
    }
    assert dag.task_dict["avaliar_guardrail"].downstream_task_ids == {"registrar_mlflow"}


def test_agenda_sem_backfill_e_uma_execucao_por_vez(dagbag: DagBag) -> None:
    dag = dagbag.dags[DAG_ID]
    assert dag.catchup is False
    assert dag.max_active_runs == 1


def test_so_a_consulta_de_rede_tem_nova_tentativa(dagbag: DagBag) -> None:
    # Regra 4 das diretrizes: avaliação não pode ser repetida até "passar".
    dag = dagbag.dags[DAG_ID]
    for task_id, tarefa in dag.task_dict.items():
        esperado = 2 if task_id == "consultar_infosaude" else 0
        assert tarefa.retries == esperado, task_id


def test_nenhuma_tarefa_chama_llm(dagbag: DagBag) -> None:
    for tarefa in dagbag.dags[DAG_ID].tasks:
        comando = tarefa.bash_command  # type: ignore[attr-defined]
        assert not re.search(r"--provider|ollama|gemini|--model", comando), tarefa.task_id


def test_infosaude_nao_grava_nos_dados_versionados(dagbag: DagBag) -> None:
    comando = dagbag.dags[DAG_ID].task_dict["consultar_infosaude"].bash_command  # type: ignore[attr-defined]
    assert "--output-dir output/airflow/" in comando
    assert "--output-dir data/processed" not in comando
    assert "--curated-maps data/processed/df_pharmacies_geolocated.json" in comando


def test_smoke_sintetico_nao_vai_para_o_mlflow(dagbag: DagBag) -> None:
    # Regra 1: número de fixture sintética não é métrica.
    dag = dagbag.dags[DAG_ID]
    registrar = dag.task_dict["registrar_mlflow"].bash_command  # type: ignore[attr-defined]
    assert "--seguranca" not in registrar
    assert "smoke_seguranca" not in dag.task_dict["registrar_mlflow"].upstream_task_ids


def test_scripts_chamados_existem(dagbag: DagBag) -> None:
    for tarefa in dagbag.dags[DAG_ID].tasks:
        comando = tarefa.bash_command  # type: ignore[attr-defined]
        for script in re.findall(r"\s((?:evals|observability|orquestracao)/\S+\.py)", comando):
            assert (RAIZ / script).is_file(), f"{tarefa.task_id}: {script}"


def test_templates_nao_dependem_da_logical_date(dagbag: DagBag) -> None:
    # Disparo manual no Airflow 3 não tem logical date: {{ ds }}, {{ ts_nodash }}
    # e afins quebram o template. Achado ao disparar a DAG pelo scheduler.
    proibidos = re.compile(r"\{\{\s*(ds|ds_nodash|ts|ts_nodash|logical_date|execution_date)\b")
    for tarefa in dagbag.dags[DAG_ID].tasks:
        comando = tarefa.bash_command  # type: ignore[attr-defined]
        assert not proibidos.search(comando), tarefa.task_id
