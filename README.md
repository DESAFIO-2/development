SUS Cidadão (NavegaSUS)
> **Apoio Inteligente à Tomada de Decisão para Acesso Gratuito a Medicamentos e Exames no SUS**  
> *Challenge 2: Qualidade de Vida e Tomada de Decisão com IA* — **Instituto Eldorado | Residência em Inteligência Artificial (UnB / Softex)**
---
## Sobre o Projeto
Milhões de famílias brasileiras comprometem parte expressiva de sua renda adquirindo medicamentos de uso contínuo no varejo privado por puro desconhecimento das regras públicas de gratuidade. 

O **SUS Cidadão** é uma solução de Inteligência Artificial desenhada para empoderar o paciente da rede pública e seus cuidadores familiares. A partir do **preenchimento assistido com autocomplete dos medicamentos**, **digitalização da receita médica na Carteira Digital (RF08)** e **mensagem de voz com a localidade (RA)**, o sistema audita as regras oficiais do Ministério da Saúde e do Distrito Federal, entregando um roteiro prático e auditável:
1. **Onde retirar gratuitamente:** Diferenciação automática entre *Farmácia Popular* (drogaria privada com CPF), *Unidade Básica de Saúde - UBS* (Atenção Primária) e *Farmácia de Alto Custo* (Componente Especializado via processo LME).
2. **Checklist Documental e SISREG:** Documentos obrigatórios e critérios de regulação para consultas e exames especializados.
3. **Gestão da Receita e Validade:** Carteira digital no app com contagem regressiva e alertas preventivos a 15 e 7 dias antes do vencimento.
4. **Guardrail Ético Inegociável:** Atuação estritamente restrita à **navegação administrativa e cidadã**, sem realizar prescrição clínica, diagnóstico ou troca de remédios.
---
## Arquitetura Técnica & Roadmap (7 Semanas)

> **Esquema de MLOps e LLMOps:** [abrir a página com os diagramas](https://htmlpreview.github.io/?https://github.com/DESAFIO-2/development/blob/main/docs/architecture/arquitetura_mlops_llmops.html)
> (ciclo de vida, caminho de uma pergunta, dados, CI/CD, avaliação e observabilidade).
> Versão em texto: [fluxo de dados e arquitetura](docs/architecture/fluxo_de_dados_arquitetura.md).

```text
[ Usuário ] ──> Receita estruturada (autocomplete DCB) + dúvida administrativa (RA / Região DF)
    │
    ▼
[ Orquestrador LangGraph Multiagentes (/api/v1/agents/orchestrate) ]
    ├── 1. triagem                ──> Desidentificação LGPD (PII) + Guardrail Clínico
    │       ├── BLOQUEADO ──────────> vai direto para sintetizador_cidadao
    │       └── APROVADO  ──(destinos paralelos)──┐
    │                                           ▼
    ├── 2. auditor_farmaceutico   ──> Elegibilidade determinística (RENAME 2024 + PFPB + REME-DF) + RAG lexical
    ├── 3. consultor_normativo    ──> Protocolos CEAF, Farmácia Popular e regulação SISREG / CPPAS (RAG normativo)
    │                                           │
    │                                    (barreira)
    │                                           ▼
    └── 4. sintetizador_cidadao   ──> Cartão determinístico + explicação opcional (LLM) + citações auditáveis
    │
    ▼
[ Roteiro Cidadão & Telemetria (OpenTelemetry + MLflow) ]
```


  
* **Semana 1:** Definição do Problema, Personas, Stakeholders, Riscos e Métricas (PDR ABNT).
* **Semana 2:** Base de Conhecimento e Recuperação (RAG Híbrido: CSV tabular + Chunks vetoriais de portarias).
* **Semana 3:** Avaliação Experimental Científica (LLM pura vs. RAG com framework RAGAS).
* **Semana 4:** Sistema Multiagentes Colaborativo (LangGraph / CrewAI).
* **Semana 5:** Pipeline Multimodal (Texto + PDF digital nativo sem OCR em imagens + Transcrição Whisper opcional, corpus v10).
* **Semana 6:** Integração Sistêmica Ponta a Ponta (API FastAPI + Interface).
* **Semana 7:** Bateria de Testes com Usuários, Métricas DCS e Demonstração Final.

---

## Status de Entregas & Maturidade Técnica

| Componente | Fase / Semana | Status | Artefato de Referência |
| :--- | :--- | :--- | :--- |
| **Arquitetura & Clean Architecture** | Semana 1 | ✅ Concluído | [ADR 0001](docs/adr/0001_enterprise_clean_architecture_and_rag.md) e `backend/app/` |
| **Decisão sobre cliente mobile & carteira digital** | Semana 1 | ✅ Documentada | [ADR 0002](docs/adr/0002_mobile_first_react_native_client.md) |
| **Estratégia de Avaliação & Métricas** | Semanas 1-2 | ✅ Concluído | [ADR 0003](docs/adr/0003_estrategia_avaliacao_metricas_ragas.md) e [Matriz de Métricas](docs/architecture/matriz_metricas_avaliacao.md) |
| **Dataset de Guardrails Clínicos** | Semana 2 | ✅ Concluído | `evals/datasets/guardrail_clinico_v1.jsonl` (Recall: 100%, Falso Bloqueio: 0%) |
| **Ingestão Tabular RENAME / PFPB / REME-DF** | Semanas 2–5 | ✅ Corpus v10 portado | `data/processed/` (`1.708` apresentações, `2.114` chunks `evidence_chunks_v3.json`, `20` normativos) e [Portação v10](docs/implementation/portacao_v10_semana5.md) |
| **Recuperação híbrida na API** | Semanas 2–3 | ✅ Implementada | DCB tabular, BM25 e TF-IDF com RRF (sem ChromaDB em runtime). |
| **Benchmark determinístico / Golden Dataset** | Semanas 2–5 | ✅ v1 e v2 aprovados no corpus v10 | [Registro da portação v5](docs/implementation/plano_semana3_corpus_v5.md) e [Portação v10](docs/implementation/portacao_v10_semana5.md) |
| **Comparação LLM sem recuperação × LLM com RAG** | Semana 3 | ✅ Protocolo desacoplado, validado e pronto para execução local (M4) | [Entregável Semana 3](docs/entregaveis_semana3_comparativo.md), [ADR 0004](docs/adr/0004_integridade_comparativo_semana3.md) e [Roteiro MacBook M4](docs/implementation/plano_execucao_semana3_local_macbook.md) |
| **Multiagentes Especializados** | Semana 4 | ⚠️ Implementados (`qwen3.5:4b` local validado em `RNF04 p95 = 5,33 s <= 8 s` e `Answer Relevancy = 0,948`; `Faithfulness = 0,883 < 0,92` sob juiz Q4 e revisão humana pendente; adaptador REST de API pronto) | [Entregável Semana 4](docs/entregaveis_semana4_multiagentes.md), [Revisão Semana 4](docs/reviews/revisao_completa_semana4_2026_11_19.md) e [ADR 0007](docs/adr/0007_orquestracao_semana4.md) |
| **Pipeline Multimodal (Texto + PDF Digital + Áudio)** | Semana 5 | ✅ Integrado na `main` (`/api/v1/agents/multimodal`, corpus v10, `faster-whisper base` validado em `p95 = 388,47 ms`) | [Entregável Semana 5](docs/entregaveis_semana5_multimodalidade.md) e [ADR 0008](docs/adr/0008_pipeline_multimodal_semana5.md) |
| **Interface Mobile & Acessibilidade** | Semana 6 | ⚠️ Base `mobile/` portada (`Front-End-` + SDK tipado `src/services/api.ts`) + endpoints de farmácias/estoque CEAF prontos; ligação das telas e testes UI reservados para Front-End | [Base Mobile](mobile/README.md), [Portação Semana 6](docs/implementation/portacao_semana6_base_estoque_mobile.md) e [ADR 0002](docs/adr/0002_mobile_first_react_native_client.md) |
| **Validação com Usuários & DCS** | Semana 7 | ⏳ Planejado | Redução de Conflito Decisório ($\ge 35\%$) com voluntários |
---
## Bases de Dados Oficiais (100% Públicas)
* **RENAME 2024:** Relação Nacional de Medicamentos Essenciais (Portaria GM/MS nº 6.324/2024).
* **Programa Farmácia Popular do Brasil:** Elenco oficial de gratuidade expandida do Ministério da Saúde.
* **REME-DF:** Relação de Medicamentos do Distrito Federal (SES-DF).
* **SISREG III / CPPAS:** Protocolos de Encaminhamento e Regulação Ambulatorial da SES-DF e Ministério da Saúde.
---
## Squad
| Papel | Responsável |
| :--- | :--- |
| **Engenheiro de IA** | Samuel de Souza Rodrigues |
| **Arquiteto de Software** | Mickeias Charles de Oliveira Paiva |
| **Cientista de Dados** | Marlon Dias Marques |
| **Engenheira de Dados** | Jhiovana Silva Ribeiro |
| **MLOps / LLMOps** | Tayrine Hevellin Zitkoski |

---

## Estrutura do Repositório (Clean Architecture & LLMOps Monorepo)

```text
development/
├── .github/
│   ├── workflows/               # CI automatizado (backend-ci, guardrail-eval, rag-evaluation, security)
│   └── CODEOWNERS               # Matriz de responsabilidade de revisão por componente
├── backend/                     # Aplicação e Serviços de IA (FastAPI + Clean Architecture)
│   ├── app/
│   │   ├── main.py              # Entrypoint da API FastAPI + lifespan
│   │   ├── container.py         # Composição de serviços da API
│   │   ├── core/                # Configurações, logs JSON e telemetria OpenTelemetry
│   │   ├── api/                 # Rotas HTTP (/health, /api/v1/prescriptions/audit, /api/v1/agents/orchestrate, /autocomplete)
│   │   ├── agents/              # Orquestração LangGraph stateless e CLI demo-agents (Semana 4)
│   │   ├── domain/              # Modelos e regras de negócio puras (Prescription, Guidance, Medication)
│   │   ├── application/         # Casos de uso (triagem, auditoria, consulta normativa, síntese) e portas abstratas
│   │   ├── infrastructure/      # Adaptadores concretos (repositórios JSON e clientes REST LLM)
│   │   ├── ingestion/           # Pipelines de consolidação de corpus e normalização DCB
│   │   ├── retrieval/           # Hybrid Retriever: Busca Tabular (DCB) + Lexical (BM25 + TF-IDF RRF)
│   │   ├── guardrails/          # Mascaramento PII (LGPD) e bloqueio clínico (Preservação do Ato Médico)
│   │   └── seguranca/           # Esteira anti-injection, validação de contexto público, PDF/áudio e saída
│   ├── tests/                   # Testes automatizados (unitários, integração e segurança)
│   ├── Dockerfile               # Containerização com usuário não-root e healthcheck
│   ├── pyproject.toml           # Dependências gerenciadas via uv
│   └── uv.lock
├── data/                        # Dados e Governança de Linhagem
│   ├── manifests/               # Linhagem, datas de publicação e hashes SHA-256
│   ├── raw/                     # Arquivos públicos originais baixados
│   ├── staging/                 # Ocorrências curadas intermediárias
│   └── processed/               # Catálogo canônico, chunks normativos e evidências literais
├── docs/                        # Documentação Técnica e Decisões
│   ├── adr/                     # Architecture Decision Records (ADRs 0001 a 0007)
│   ├── architecture/            # Diagramas C4, Matriz de Métricas e Especificação RAG
│   ├── pdr_semana1/             # Documento de Definição de Produto e Requisitos aprovado
│   ├── data_sources/            # Dicionários de dados das fontes oficiais
│   ├── runbooks/                # Procedimentos de execução, portações e diretrizes de integridade para IA
│   ├── implementation/          # Roteiro de execução M4, curadoria e relatórios de validação
│   └── security/                # Modelo de ameaças e conformidade LGPD
├── evals/                       # Suíte Contínua de LLMOps e Métricas RAGAS
│   ├── datasets/                # Datasets rotulados (Guardrail Clínico v1, Golden Set v1 e v2)
│   ├── metrics/                 # Definições formais das métricas ADR 0003
│   ├── runners/                 # Runners desacoplados (coleta, checkpoints, RAGAS oficial, auditoria factual)
│   ├── ollama/                  # Modelfile congelado com contexto 8192, temp 0 e seed 42
│   ├── baselines/               # Fixtures offline para smoke tests sintéticos
│   ├── tests/                   # Testes de contrato de transporte e integração RAGAS
│   ├── pyproject.toml           # Ambiente isolado de avaliação (ragas==0.4.3, sem poluir a API)
│   ├── uv.lock                  # Lockfile independente de evals
│   └── reports/                 # Relatórios consolidados, checkpoints e auditorias (ignorado no Git)
├── observability/               # Instrumentação de telemetria, tracing e latência
├── CONTRIBUTING.md              # Guia de contribuição e GitFlow do squad
├── SECURITY.md                  # Política de segurança e proteção de dados de saúde
├── Makefile                     # Atalhos operacionais (make test, make run-api, make lint, make eval)
└── README.md
```

---

## Comandos Rápidos

```bash
# 1. Instalar dependências da API (uv no backend) e ambiente isolado de avaliação
make dev-install
make eval-setup

# 2. Executar suíte completa de testes do backend e contrato RAGAS
make test
make eval-test

# 3. Executar linter e checagem de tipos estrita
make lint
make format

# 4. Iniciar API FastAPI local
make run-api

# 5. Executar validação de datasets e guardrails éticos
make eval

# 6. Demonstrador Oficial RAG (Dona Helena e Lucas Mendes)
make demo

# 7. Benchmark determinístico (Golden Set v1 e v2)
make benchmark
make benchmark DATASET=evals/datasets/golden_set_v2_consolidado.jsonl

# 8. Smoke offline do protocolo comparativo (teste de encanamento sem custo de LLM)
make compare-smoke DATASET=evals/datasets/golden_set_v2_consolidado.jsonl

# 9. Execução Experimental Semana 3 no MacBook M4 (Ollama local: semana3-qwen14 + bge-m3)
make semana3-pilot     # Piloto rápido de 2 casos para verificar hardware e contexto
make semana3-run       # Coleta pareada (22 casos) + RAGAS oficial desacoplado com checkpoints
make semana3-finalize  # Consolidação offline após auditoria factual humana

# 10. Multiagentes (Semana 4) e Observabilidade MLflow
make demo-agents       # Execução da demo multiagentes (modo determinístico ou com APP_AGENTS_PROVIDER=ollama)
make semana4-pilot     # Piloto rápido 7B x 14B (2 casos) no Ollama local
make semana4-compare   # Coleta comparativa completa (5 casos, timeout padrão 120s)
make semana4-eval      # Avaliação automatizada Semana 4 (controles + juiz estruturado + RAGAS 0.4.3)
make registrar-avaliacoes  # Indexa execuções locais no SQLite MLflow (evals/reports/mlflow.db)
make mlflow-ui         # Sobe interface MLflow local para comparar execuções e versões de prompt

# 11. Pipeline Multimodal (Semana 5: Texto + PDF digital + Áudio)
make demo-multimodal   # Demo PDF + texto (ou STT_PROVIDER=faster_whisper STT_MODEL=base)
make eval-multimodal   # Smoke sintético ou coleta real (STT_PROVIDER=faster_whisper)
```

### Endpoints Principais da API (FastAPI)

- `GET /health` — Verificação de prontidão do sistema e telemetria básica.
- `GET /api/v1/medications/autocomplete?q=losartana` — Autocomplete assistido de fármacos da RENAME com princípios ativos DCB.
- `POST /api/v1/prescriptions/audit` — Auditoria normativa de receitas médicas, mascaramento LGPD, roteiro de gratuidade e preservação do Ato Médico.
- `POST /api/v1/agents/orchestrate` — Orquestração multiagente LangGraph stateless (`triagem`, `auditor_farmaceutico`, `consultor_normativo`, `sintetizador_cidadao`) com evidências por ocorrência e citações determinísticas.
- `POST /api/v1/agents/multimodal` — Ingestão `multipart/form-data` stateless em memória para Texto, PDF digital nativo (`pypdf`) e Áudio (`faster_whisper` / `whisper_http` opcionais), com gates estruturais (`arquivos.py`) e confirmação humana para áudio/ortografia.

---

## Protocolo de Avaliação da Semana 3 (LLM pura vs. RAG)

Seguindo o [ADR 0004](docs/adr/0004_integridade_comparativo_semana3.md) e as [Diretrizes de Integridade de IA](docs/runbooks/diretrizes_integridade_ia.md), o comparativo opera em dois estágios rigorosamente desacoplados:

1. **Estágio 1 — Coleta Pareada (`evals/runners/comparar_semana3.py`):**
   - Executa os 22 casos do `golden_set_v2_consolidado.jsonl` em dois braços: sem recuperação vs. com RAG híbrido (`top_k=3`).
   - Cada chamada é persistida com checkpoints atômicos (`evals/runners/collection_checkpoint.py`), vinculados ao hash SHA-256 do código, dataset e modelo.
   - Respostas truncadas (`done_reason: length`) são invalidadas (`RESPOSTA_TRUNCADA`) e controles determinísticos de segurança (bloqueio clínico e abstenção) são segregados (`CONTROLE_DETERMINISTICO`) das inferências puras de modelo (`PAR_LLM`).

2. **Estágio 2 — Avaliação RAGAS Oficial & Auditoria Factual (`evals/runners/avaliar_ragas_oficial.py`):**
   - Utiliza a biblioteca oficial `ragas==0.4.3` isolada em `evals/pyproject.toml` (sem contaminação do ambiente de produção da API).
   - Calcula formalmente as metas do [ADR 0003](docs/adr/0003_estrategia_avaliacao_metricas_ragas.md): `Faithfulness` ($\ge 0{,}92$, medido exclusivamente sobre o contexto recuperado do RAG), `Answer Relevancy` ($\ge 0{,}88$), `Context Recall` ($\ge 0{,}90$) e `Context Precision` ($\ge 0{,}88$).
   - Acompanha ficha de auditoria factual independente (`auditoria_factual_humana.json`) com vinculação criptográfica e separação estrita de denominadores para aferição de alucinações normativas reais, sem métricas sintéticas.
   - Permite consolidação offline instantânea via `make semana3-finalize`.

