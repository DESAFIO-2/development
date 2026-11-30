# Orquestração com Airflow (RemedIA)

Airflow 3.4 rodando local em Docker Compose, com uma DAG semanal que checa a fonte InfoSaúde e roda as avaliações determinísticas do projeto. **Nenhuma tarefa chama LLM.**

## A DAG `remedia_dados_avaliacao`

Roda toda segunda às 10h UTC (7h em Brasília). Entra **pausada**: só dispara depois que você liga na interface ou roda `make airflow-rodar`.

```text
consultar_infosaude ──> validar_infosaude
validar_datasets ──┬──> avaliar_guardrail ──> registrar_mlflow
                   ├──> benchmark_golden_v2
                   └──> smoke_seguranca
```

| Tarefa | O que faz | Comando reaproveitado |
| --- | --- | --- |
| `consultar_infosaude` | Baixa o estoque CEAF e as farmácias da API pública do InfoSaúde-DF para `output/airflow/<execução>/` | `app.ingestion.infosaude_sync` |
| `validar_infosaude` | Confere o contrato do consumidor (registros, data de sincronização, cobertura) | mesmo teste do job `validar-fonte-real` |
| `validar_datasets` | Integridade dos datasets rotulados | `evals/runners/validar_datasets.py` |
| `avaliar_guardrail` | Guardrail clínico no dataset rotulado (recall 100%, falso bloqueio ≤ 5%) | `make eval-guardrail` |
| `benchmark_golden_v2` | Recuperação e roteamento no Golden Set v2 (métricas de IR, não RAGAS) | `make benchmark` |
| `smoke_seguranca` | Smoke **sintético** da esteira de segurança | `make seguranca-smoke` |
| `registrar_mlflow` | Registra a avaliação do guardrail em `evals/reports/mlflow.db` | `observability/registrar_avaliacoes.py` |

### Regras que a DAG segue

Estas regras vêm das [diretrizes de integridade](../docs/runbooks/diretrizes_integridade_ia.md):

- **Um dono para o dado versionado.** A DAG nunca grava em `data/processed/`. Quem publica snapshot novo continua sendo o workflow `infosaude-stock-sync` do GitHub Actions; a DAG só confere se a fonte está saudável.
- **Zero fallback silencioso (Regra 4).** Só `consultar_infosaude` tenta de novo (2 vezes, a cada 5 min), porque depende da rede. As avaliações falham na hora: nada de repetir até passar.
- **Sintético não vira métrica (Regra 1).** O smoke de segurança só verifica que a esteira roda; o número dele não vai para o MLflow.
- **Cada execução tem pasta e nomes próprios.** Duas rodadas não se sobrescrevem.

## Subir local

1. Crie `orquestracao/.env` a partir de `orquestracao/.env.example`. O arquivo explica como gerar cada valor; `AIRFLOW_UID` é o resultado de `id -u`.
2. Rode `make airflow-up`. A primeira vez constrói a imagem, o que leva alguns minutos.
3. Abra http://127.0.0.1:8080 e entre com o usuário `admin`. Para ver a senha, rode `make airflow-senha`.
4. Ligue a DAG na interface, ou rode `make airflow-rodar` para disparar agora.
5. Para parar, rode `make airflow-down`.

O que fica no ar: o api-server (a interface, só em 127.0.0.1), o scheduler, o dag-processor e um Postgres próprio do Airflow, sem porta exposta. Usa cerca de 2 a 3 GB de RAM.

As tarefas leem e gravam no próprio repositório, montado em `/opt/remedia`, só nas pastas ignoradas pelo git (`evals/reports/` e `output/airflow/`). Elas rodam em duas venvs isoladas da imagem: uma com as dependências do backend, exatamente as do `uv.lock`, e outra só com o MLflow.

O Airflow só agenda enquanto os contêineres estiverem no ar. Para rodar sem depender do seu computador, ele precisa de um servidor.

## Testes

- **`make airflow-test`:** carrega a DAG no Airflow de verdade, com o `DagBag`, e confere tarefas, dependências, novas tentativas, ausência de LLM e se os scripts chamados existem. Não precisa de Docker.
- **CI (`.github/workflows/orquestracao.yml`):** roda os mesmos testes e depois `airflow dags test`, que executa **todas as tarefas de verdade**, inclusive a consulta à API pública. O job só passa se o DagRun terminar com `state=success`. O log e os relatórios ficam como artefato da execução.
