# Fluxo de dados e arquitetura: RemedIA (SUS Cidadão)

> **Challenge 2: Qualidade de Vida e Tomada de Decisão com IA**
> *Instituto Eldorado / UnB / Softex / MCTI*
>
> Atualizado em 10/12/2026 para refletir a main (Maestro Fase 2A, prompt `fase2-qllm-v3`, Groq,
> Railway). A versão anterior descrevia a arquitetura da semana 4 (Ollama/Gemini, prompt
> `semana4-v2`) e está no histórico do git.
>
> **Versão visual:** [`arquitetura_mlops_llmops.html`](arquitetura_mlops_llmops.html) traz os
> mesmos esquemas desenhados (ciclo de MLOps, caminho de uma pergunta, pipeline de dados, CI/CD,
> avaliação e observabilidade). Abra o arquivo no navegador.

---

## 1. Visão geral

A RemedIA orienta onde e como retirar medicamentos pelo SUS no DF. A decisão é do **núcleo
determinístico**: regras, tabela canônica DCB, estoque e unidades oficiais. O **LLM fica em
quarentena** (ADR 0014, SPEC-17): ele só redige o texto a partir de blocos já decididos, roda
apenas com o consentimento "Autorizar IA externa" (ADR 0012) e o texto dele só chega ao app se
passar no validador de 4 estágios. Se algo falha, o app recebe só o card determinístico
(*fail-closed*).

O sistema tem quatro zonas:

1. **Zona 1 (dados oficiais e governança):** fontes públicas versionadas no git, com manifestos e
   sincronização agendada do InfoSaúde-DF;
2. **Zona 2 (entrada do cidadão):** app Expo, autenticação, consentimento e leitura de PDF digital;
3. **Zona 3 (Maestro):** grafo LangGraph com triagem, quatro especialistas, barreira de agregação e
   síntese com Q-LLM em quarentena;
4. **Zona 4 (entrega e LLMOps):** card e texto opcional no app, logs sem conteúdo, métricas,
   canário, avaliações e MLflow.

---

## 2. Ciclo de MLOps / LLMOps

```mermaid
flowchart LR
    F["Fontes oficiais<br/>InfoSaúde-DF, RENAME, PFPB, REME-DF, CEAF"] -->|"sync 2x/dia (GitHub Actions)"| D["Dados versionados<br/>data/processed + data/manifests"]
    D -->|"PR + CI"| G["Gates de avaliação<br/>guardrail, RAG, segurança, Fase 2A"]
    G -->|"merge na main"| S["Staging (Railway)<br/>teste real com Groq"]
    S -->|"aprovação do time"| P["Produção (Railway)"]
    P --> M["Monitoramento<br/>logs sem conteúdo, métricas, canário A/B"]
    S --> M
    M -.->|"falha vira caso de teste<br/>e nova versão de prompt"| G
```

A seta pontilhada é o laço de LLMOps. Exemplo real de 10/12/2026: o staging recusou textos do
LLM (schema inválido, código interno no texto, saída truncada). Cada recusa virou teste e uma nova
versão do prompt (`fase2-qllm-v1` → `v2` → `v3`), sem editar gabaritos (ADR 0004).

---

## 3. Caminho de uma pergunta (Zonas 2 a 4)

```mermaid
flowchart TD
    APP(["App Expo<br/>texto, receita estruturada, PDF digital"]) -->|"JWT"| API["FastAPI<br/>POST /api/v1/agents/orchestrate<br/>POST /api/v1/agents/multimodal"]
    API --> TRI["triagem<br/>PII, guardrail clínico, injeção"]
    TRI -->|"bloqueado"| SYN
    TRI -->|"fan-out condicional (Send)"| COV["specialist_coverage<br/>cobertura DCB"]
    TRI --> NRM["specialist_norms<br/>RAG híbrido normativo"]
    TRI --> STK["specialist_stock<br/>estoque CEAF/UBS"]
    TRI --> TER["specialist_territorial<br/>unidades por RA"]
    COV --> BAR["aggregator_barrier<br/>merge, conflitos, avisos"]
    NRM --> BAR
    STK --> BAR
    TER --> BAR
    BAR --> SYN["sintetizador_cidadao<br/>card determinístico + blocos"]
    SYN -->|"sem consentimento ou sem LLM"| OUT["Resposta no app<br/>card + citações"]
    SYN -->|"com consentimento"| QLLM["Projeção Q-LLM<br/>blocos sem IDs internos<br/>prompt fase2-qllm-v3"]
    QLLM --> GROQ["Groq<br/>qwen/qwen3.8-27b"]
    GROQ --> VAL{"Validador 4 estágios"}
    VAL -->|"aprovado"| OUT
    VAL -.->|"reprovado, timeout ou 429:<br/>descarta o texto"| OUT
```

### 3.1 Entrada (Zona 2)

- **App:** Expo (Android via APK do EAS; o perfil `preview` aponta para o staging).
- **Autenticação:** `POST /api/v1/auth/cadastro`, `/login`, `/refresh`, `/sair`, `GET /eu`.
  Usuários no Postgres; o CPF é guardado só como HMAC com pimenta (`auth_cpf_pepper`).
- **Consentimento:** `GET`/`PUT /api/v1/auth/consentimento` grava "Autorizar IA externa". Sem ele,
  o sintetizador descarta o gerador externo e nada da pergunta sai para o Groq.
- **Receita:** os itens são escolhidos com `GET /api/v1/medications/autocomplete` (tabela oficial).
  Só **PDF digital** vai para `POST /api/v1/agents/multimodal`, que mascara paciente, médico, CRM e
  CPF antes de sugerir remédios. A **foto** da receita fica só no aparelho, sem OCR (ADR 0002).
- **Consultas diretas:** `/api/v1/pharmacies/nearby`, `/pharmacies/pfpb`, `/ceaf-stock`,
  `/ubs-stock`, `/api/v1/locations/cep` e `POST /api/v1/prescriptions/audit`.

### 3.2 Maestro (Zona 3)

O grafo está em `backend/app/agents/orchestrator.py`:

- **`triagem`:** mascaramento de PII (CPF, CNS, RG, CRM, CID-10, CEP, endereço, telefone, e-mail,
  data de nascimento), guardrail clínico (emergência, ato médico) e detecção de injeção. Pergunta
  bloqueada vai direto para o sintetizador, que devolve a recusa segura (emergência → SAMU 192).
- **Especialistas (fan-out condicional com `Send`):** só os especialistas que a pergunta pede
  rodam.
  - `specialist_coverage`: cobertura na tabela canônica DCB (PFPB, REME-DF, CEAF);
  - `specialist_norms`: `HybridRetriever` (BM25 + TF-IDF fundidos por RRF) nos trechos normativos;
  - `specialist_stock`: estoque CEAF e UBS dos snapshots do InfoSaúde;
  - `specialist_territorial`: unidades por Região Administrativa; sem RA, a barreira pede a RA.
- **`aggregator_barrier`:** junta os ramos, resolve conflitos e suspende conclusões específicas
  quando a entrada é ambígua.
- **`sintetizador_cidadao`:** monta o card determinístico e os blocos de evidência. Com gerador e
  consentimento, envia a **projeção Q-LLM** (blocos sem `source_ids` e sem IDs internos no texto,
  `canonical_key` só nos blocos de cobertura e estoque).

### 3.3 Validador de 4 estágios

`validar_sintese_4_estagios` (`backend/app/seguranca/saida.py`):

| Estágio | O que exige |
|---|---|
| 1. Transporte e término | sem erro do provedor e `finish_reason == "stop"` (sem reparo) |
| 2. JSON estrito | objeto JSON válido, sem NaN/Infinity e sem reparo heurístico |
| 3. Contrato Pydantic | `extra="forbid"`, tipos e limites (até 8 afirmações, até 300 caracteres) |
| 4. Pertinência e guardrails | bloco, chunk e unidade dentro do que os especialistas entregaram; sem contradição de cobertura, disponibilidade ou rede; sem código interno no texto |

Reprovação em qualquer estágio descarta o texto e mantém o card. Os logs registram só o motivo
(no estágio 3, só `campo:tipo`), nunca o conteúdo.

---

## 4. Dados (Zona 1)

| Artefato | Conteúdo |
|---|---|
| `data/processed/medicamentos_sus_canonical.json` | tabela canônica DCB: concentração, forma, componente, cobertura |
| `data/processed/evidence_chunks_v3.json` | evidências literais com fonte e página |
| `data/processed/normative_chunks.json` | trechos normativos (CEAF, PFPB, SISREG) |
| `data/processed/complementares_parent_child/` | corpus complementar parent-child (ADR 0013) |
| `data/processed/pfpb_v1/` | farmácias credenciadas do Farmácia Popular |
| `data/processed/unidades_sus_df_v1/`, `df_pharmacies_geolocated.json` | unidades públicas do DF |
| `data/processed/ceaf_live_stock.json`, `ubs_live_stock.json` | snapshots de estoque do InfoSaúde-DF |
| `data/manifests/` | origem, versão e hash de cada fonte |

```mermaid
flowchart LR
    subgraph GHA["GitHub Actions (dias úteis, 9h e 18h UTC)"]
        I["InfoSaúde-DF"] --> SYNC["app.ingestion.infosaude_sync"] --> PR["PR automático<br/>só se o snapshot mudou"]
    end
    PR -->|"merge"| DP["data/processed + manifests"]
    subgraph AF["Airflow: remedia_dados_avaliacao (segundas, 10h UTC)"]
        C1["consultar_infosaude"] --> C2["validar_infosaude"]
        V["validar_datasets"] --> GU["avaliar_guardrail"] --> ML["registrar_mlflow"]
        V --> BG["benchmark_golden_v2"]
        V --> SM["smoke_seguranca"]
    end
```

Dados só entram por PR revisado; nada é editado à mão nos ambientes.

---

## 5. CI/CD e ambientes

| Workflow | Quando roda | O que barra |
|---|---|---|
| `backend-ci` | todo PR e push na main | ruff, formatação, mypy, pytest, validação de dados e datasets, gate Fase 2A, build Docker |
| `mobile-ci` | todo PR e push na main | `tsc`, eslint e testes de segurança do app |
| `guardrail-eval` | PR que altera guardrail | regressão da regra clínica |
| `rag-evaluation` | PR que altera recuperação | contrato RAGAS e benchmark determinístico |
| `security` | PR, main e segundas | gitleaks e pip-audit (backend e evals) |
| `orquestracao` | PR, main e manual | testes da DAG do Airflow |
| `infosaude-stock-sync` | dias úteis 9h e 18h UTC | abre PR de snapshot; no PR valida o contrato da fonte |
| `pentest-strix` | só manual | pentest com agente em alvo efêmero, com teto de gasto |

| Ambiente | Banco | LLM | Observação |
|---|---|---|---|
| Local | em memória | desligado por padrão | scans pesados e rodadas com LLM vão para a máquina da Eldorado |
| Staging (Railway) | Postgres próprio | Groq | recebe a main primeiro; APK `preview` aponta para cá |
| Produção (Railway) | Postgres próprio | Groq | só recebe código depois que o time aprova o staging |

O deploy no Railway é manual (CLI), primeiro no staging.

---

## 6. Avaliação

Regras de integridade (ADR 0004 e
[diretrizes de integridade](../runbooks/diretrizes_integridade_ia.md)): mudar o texto do prompt
exige versão nova, e o gabarito dos datasets nunca é editado para um teste passar.

| Avaliação | Dataset (`evals/datasets/`) | Onde roda |
|---|---|---|
| Gate Fase 2A (Maestro) | `fase2_adversarial_v1.jsonl` (103 casos) | `backend-ci` em todo PR |
| Recuperação | `golden_set_v2_consolidado.jsonl` | CI e Airflow |
| Guardrail clínico | `guardrail_clinico_v1.jsonl` | CI e Airflow → MLflow |
| PII e injeção | `pii_v1.jsonl`, `injecao_v1.jsonl`, `seguranca_variantes_v1/v2.jsonl` | suíte de segurança |
| Multimodal | `multimodal_sintetico_v1`, `multimodal_generalizacao_v1` | manual |
| RAGAS e comparativo de braços | golden set, semanas 3 e 4 | máquina da Eldorado (com LLM) |

Versões do prompt Q-LLM no staging (5 perguntas reais, Groq, 40 s entre perguntas, 10/12/2026;
amostra pequena, serve para pegar regressão, não para medir qualidade):

| Versão | Aprovadas pelo validador | Mudança |
|---|---|---|
| `fase2-qllm-v1` | 0 de 5 | versão inicial |
| `fase2-qllm-v2` | 1 de 5 | enums e limites do contrato no prompt |
| `fase2-qllm-v3` | 5 de 5 | até 8 afirmações curtas, sem código interno no texto, teto de saída 1.536 tokens |

---

## 7. Observabilidade

- **Logs estruturados:** status da síntese, versão do prompt, provedor, latência e motivos de
  recusa, sem o texto do cidadão nem do modelo.
- **Métricas:** fora do ambiente local, só respondem com o cabeçalho `X-Observabilidade-Token`
  igual a `APP_OBSERVABILIDADE_TOKEN`; sem ele, 404.
- **Canário A/B** (`evals/runners/canario_producao.py`): uma conta reservada (`CANARIO_CPF` /
  `CANARIO_SENHA`) faz as mesmas perguntas com e sem consentimento e sempre desliga o
  consentimento no fim.
- **Traces:** spans do OpenTelemetry (`app/core/telemetry.py`) sem a entrada bruta.
- **Experimentos:** `observability/registrar_avaliacoes.py` grava parâmetros e métricas em
  `evals/reports/mlflow.db` (ou em `MLFLOW_TRACKING_URI`).

---

## 8. Pendências conhecidas (10/12/2026)

- **Limite do Groq:** o plano gratuito suporta cerca de 2 perguntas por minuto com o Maestro; com
  concorrência volta o 429 (o app cai para o card). Decisão do time sobre o plano pago pendente.
- **Produção:** promover a main (Maestro v3) depois da aprovação do staging.
- **Observabilidade:** configurar `APP_OBSERVABILIDADE_TOKEN` e a conta reservada do canário.
- **Qualidade do texto:** losartana sem RA ("nenhuma farmácia encontrada" confunde) e documentos
  do representante sem a declaração autorizadora.
- **Segurança:** exceção temporária do `orjson` no pip-audit
  ([matriz de CVEs](../security/matriz_cves_evals.md)); scans ZAP, Schemathesis e Strix.
