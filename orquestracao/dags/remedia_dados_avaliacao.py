"""DAG semanal da RemedIA: checagem da fonte InfoSaúde e avaliações determinísticas.

Nenhuma tarefa chama LLM. Tudo reaproveita os comandos que o repositório já tem
(`app.ingestion`, `evals/runners`, `observability`), rodando na venv do backend.

Fluxo:
    consultar_infosaude >> validar_infosaude
    validar_datasets >> [avaliar_guardrail, benchmark_golden_v2, smoke_seguranca]
    avaliar_guardrail >> registrar_mlflow

Regras (docs/runbooks/diretrizes_integridade_ia.md):
- A consulta ao InfoSaúde grava numa pasta da execução (output/airflow/...), nunca
  em data/processed: publicar snapshot continua sendo do workflow
  infosaude-stock-sync (um dono só para o dado versionado).
- Só a consulta à rede tem nova tentativa. As avaliações falham na hora: nada de
  repetir até passar nem de cair para outro caminho em silêncio (Regra 4).
- O smoke de segurança usa fixture sintética (--synthetic-smoke): verifica que a
  esteira roda, mas o número NÃO vai para o MLflow como métrica (Regra 1).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Raiz do repositório e Python da venv do backend. No Compose: /opt/remedia e
# /opt/remedia-venv. No CI (airflow dags test): o checkout e a venv do uv.
RAIZ = os.environ.get("REMEDIA_ROOT", "/opt/remedia")
PYTHON = os.environ.get("REMEDIA_PYTHON", "/opt/remedia-venv/bin/python")
# Venv só com o mlflow: não mexe nas versões travadas do backend.
PYTHON_MLFLOW = os.environ.get("REMEDIA_PYTHON_MLFLOW", "/opt/mlflow-venv/bin/python")

# Cada execução tem pastas e nomes próprios: duas rodadas não se sobrescrevem.
# `run_after` existe em toda execução. ds/ts dependem da logical date, que no
# Airflow 3 fica vazia quando a DAG é disparada à mão (o template quebraria).
EXECUCAO = "{{ dag_run.run_after.strftime('%Y%m%dT%H%M%S') }}"
PASTA_INFOSAUDE = f"output/airflow/{EXECUCAO}/infosaude"
RELATORIO_GUARDRAIL = f"guardrail_airflow_{EXECUCAO}.json"
PASTA_SMOKE = f"evals/reports/airflow_seguranca_smoke_{EXECUCAO}"


def comando(*partes: str) -> str:
    """Roda a partir da raiz, com o backend no PYTHONPATH, e falha no primeiro erro."""
    return f"set -euo pipefail; cd {RAIZ}; " + " ".join(partes)


with DAG(
    dag_id="remedia_dados_avaliacao",
    description="Checa a fonte InfoSaúde e roda as avaliações determinísticas (sem LLM)",
    # Segunda, 10h UTC (7h em Brasília), depois da primeira sincronização da semana.
    schedule="0 10 * * 1",
    start_date=datetime(2026, 11, 23),
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "remedia-mlops",
        "retries": 0,
        "execution_timeout": timedelta(minutes=20),
        "env": {"PYTHONPATH": f"{RAIZ}/backend", "PYTHONUNBUFFERED": "1"},
        "append_env": True,
    },
    tags=["remedia", "dados", "avaliacao", "sem-llm"],
) as dag:
    consultar_infosaude = BashOperator(
        task_id="consultar_infosaude",
        doc_md=(
            "Baixa o estoque CEAF e as farmácias do InfoSaúde-DF numa pasta da execução, "
            "mesclando somente em leitura o enriquecimento territorial de df_pharmacies_geolocated."
        ),
        bash_command=comando(
            f"mkdir -p {PASTA_INFOSAUDE} &&",
            f"{PYTHON} -m app.ingestion.infosaude_sync --output-dir {PASTA_INFOSAUDE}",
            "--curated-maps data/processed/df_pharmacies_geolocated.json",
        ),
        # Única tarefa com nova tentativa: depende da rede e da API pública.
        retries=2,
        retry_delay=timedelta(minutes=5),
    )

    validar_infosaude = BashOperator(
        task_id="validar_infosaude",
        doc_md="Confere o contrato do consumidor (mesmo do workflow infosaude-stock-sync).",
        bash_command=comando(
            f"{PYTHON} orquestracao/tarefas/validar_infosaude.py {PASTA_INFOSAUDE}"
        ),
    )

    validar_datasets = BashOperator(
        task_id="validar_datasets",
        doc_md="Integridade dos datasets rotulados antes de qualquer avaliação.",
        bash_command=comando(f"{PYTHON} evals/runners/validar_datasets.py"),
    )

    avaliar_guardrail = BashOperator(
        task_id="avaliar_guardrail",
        doc_md="Guardrail clínico no dataset rotulado, com os mesmos limiares do `make eval`.",
        bash_command=comando(
            f"{PYTHON} evals/runners/guardrail_runner.py",
            "--alvo app.guardrails.clinical:deve_bloquear",
            "--min-recall 1.0 --max-falso-bloqueio 0.05",
            f"--relatorio {RELATORIO_GUARDRAIL}",
        ),
    )

    benchmark_golden_v2 = BashOperator(
        task_id="benchmark_golden_v2",
        doc_md=(
            "Benchmark determinístico de recuperação e roteamento no Golden Set v2. "
            "Métricas de IR, não RAGAS: o RAGAS com LLM roda fora daqui."
        ),
        bash_command=comando(
            f"{PYTHON} evals/runners/benchmark_recuperacao.py",
            "--dataset evals/datasets/golden_set_v2_consolidado.jsonl",
        ),
    )

    smoke_seguranca = BashOperator(
        task_id="smoke_seguranca",
        doc_md="Smoke SINTÉTICO da esteira de segurança. Só verifica que roda; não é métrica.",
        bash_command=comando(
            f"{PYTHON} evals/runners/suite_seguranca.py",
            f"--synthetic-smoke --fail-on-api-elim --saida-dir {PASTA_SMOKE}",
        ),
    )

    registrar_mlflow = BashOperator(
        task_id="registrar_mlflow",
        doc_md="Registra no MLflow (evals/reports/mlflow.db) só a avaliação real do guardrail.",
        bash_command=comando(
            f"{PYTHON_MLFLOW} observability/registrar_avaliacoes.py",
            f"--rotulo airflow-{EXECUCAO}",
            f"--guardrail evals/reports/{RELATORIO_GUARDRAIL}",
        ),
    )

    consultar_infosaude >> validar_infosaude
    validar_datasets >> [avaliar_guardrail, benchmark_golden_v2, smoke_seguranca]
    avaliar_guardrail >> registrar_mlflow
