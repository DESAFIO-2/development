# Airflow da RemedIA: imagem oficial + duas venvs isoladas para as tarefas.
# - /opt/remedia-venv: dependências do backend, exatamente as do uv.lock.
# - /opt/mlflow-venv: só o mlflow (mesma versão do `make mlflow-ui`).
# O Airflow em si fica na venv da imagem e não se mistura com o projeto.
FROM apache/airflow:3.4.0-python3.12

USER root
# Correções de segurança do Debian publicadas depois da imagem base.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /bin/uv

COPY backend/pyproject.toml backend/uv.lock /tmp/backend/
ARG MLFLOW_VERSAO=3.18.0
RUN uv venv /opt/remedia-venv --python /usr/python/bin/python3.12 \
    && cd /tmp/backend \
    && UV_PROJECT_ENVIRONMENT=/opt/remedia-venv uv sync --locked --no-dev --no-install-project \
    && uv venv /opt/mlflow-venv --python /usr/python/bin/python3.12 \
    && uv pip install --python /opt/mlflow-venv/bin/python "mlflow==${MLFLOW_VERSAO}" \
    && chmod -R a+rX /opt/remedia-venv /opt/mlflow-venv \
    && rm -rf /tmp/backend /root/.cache/uv

# Pasta do arquivo de senhas do login. Grupo 0 com escrita: os contêineres
# rodam com o UID de quem sobe (AIRFLOW_UID) e grupo 0, padrão da imagem oficial.
RUN mkdir -p /opt/airflow/estado \
    && chown airflow:0 /opt/airflow/estado \
    && chmod 2775 /opt/airflow/estado

USER airflow
