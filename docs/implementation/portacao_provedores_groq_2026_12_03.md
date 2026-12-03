# Registro de portação — adaptadores Groq (LLM e STT) (`03/12/2026`, fotografia inicial `132080f`)

> **Nota histórica:** o bloco de verificações abaixo reflete a execução registrada no commit `132080f`. As correções dos achados `A1`–`A5` da auditoria integrada foram aplicadas nos commits subsequentes na mesma branch.

## 1. Referências fixadas (origem e destino)

- **Branch de destino (`DESAFIO-2/development`):** `feat/integracao-fase1-estabilizacao-unidades` (base `origin/main` @ `fce320413ca6f2b8a2513eced38544ef0736e90a`, commit anterior `4148027f64e45e2293441680f9a13d1115b70426`).
- **Origem (`DESAFIO-2/Data-Science`):** `aa3b40a2d9304d0743e2c0359667143599420af1` (`src/sus_cidadao_ds/agents/ports.py:343–403` e `src/sus_cidadao_ds/voice/audio_engine.py:62–76,383–443`).
  - Estado observado do CI na origem (run `47106454742`): instalação, Ruff e Mypy aprovados; suíte de testes com falha (`12 passed, 2 failed`, por coleção Chroma ausente e asserção `0.9091 >= 0.95`).

## 2. Decisão por artefato

| Artefato de origem (`aa3b40a`) | Decisão | Tratamento no consumidor (`development`) |
| --- | --- | --- |
| `GroqGeneratorAdapter` (`ports.py:343–403`) | **Adaptado** | Portado como `GroqRESTGeneratorAdapter(RESTGenerator)` em `backend/app/infrastructure/llm/generator.py` (`provedor_externo=True`, `SecretStr`, `CHAVE_NAO_CONFIGURADA`, detecção de truncamento `finish_reason == "length"` -> `RESPOSTA_TRUNCADA`, sem fallback automático). |
| `_transcribe_with_groq` (`audio_engine.py:383–443`) | **Adaptado** | Portado como `GroqWhisperSTTAdapter(AudioTranscriberPort)` em `backend/app/infrastructure/multimodal/audio_transcriber.py` (`provedor_externo=True`, reuso de `_montar_multipart()`, log sanitizado apenas com `erro_tipo` e `http_status` fechando `A01`, validação de duração finita/não-negativa `<= 60s`). |
| Configuração e política de ambiente | **Adaptado** | `APP_GROQ_API_KEY` (`SecretStr`), `APP_GROQ_MODEL`, `APP_GROQ_STT_MODEL`, `APP_GROQ_TERMO_CONFIRMADO` e helpers `resolver_agents_model()` / `resolver_stt_model()` em `backend/app/core/config.py`; `validar_politica_llm()` em `backend/app/core/politica_llm.py` exigindo `APP_GERACAO_LIBERADA=true`, `APP_GROQ_TERMO_CONFIRMADO=true` e chave fora de `local`. |
| `FallbackChainGenerator`, `ElevenLabs` STT/TTS, `Edge TTS` | **Adiado** | Mantido modelo de **um provedor explícito por vez** e defaults seguros offline (`deterministic` / `disabled`). |
| `api/app.py`, `session_memory.py`, corpus v9 / evidências v2 | **Não importado** | Preservados FastAPI, autenticação Argon2/JWT, consentimento por requisição (`ADR 0012`), catálogo canônico v10 e evidências v3 do consumidor. |

## 3. Verificações executadas e limites reais de evidência

- **Offline / Contrato (executado após a última edição de código):**
  - `ruff format --check . ../evals ../observability ../orquestracao`: `193` arquivos formatados.
  - `ruff check . ../evals ../observability ../orquestracao`: aprovado.
  - `mypy app tests ../evals/runners ../evals/baselines ../observability`: aprovado (`180` arquivos).
  - `backend`: `853 passed, 14 skipped` na fotografia `132080f` (`13` skips por `APP_TESTE_DATABASE_URL` ausente + `1` skip por rollback transacional específico do PostgreSQL).
  - `evals/tests`: `4 passed`; `orquestracao/tests`: `14 passed`; `validar_infosaude.py data/processed`: `857` registros CEAF, `228` farmácias.
  - Runners determinísticos e `--synthetic-smoke`: `validar_datasets.py` (`8/8 OK`), `guardrail_runner.py` (`Recall 100.00%`, `Falso bloqueio 0.00%`), `pii_runner.py` (`Recall 100.00%`, `Preservação 100.00%`), `benchmark_recuperacao.py` (`golden_set_v1` e `golden_set_v2_consolidado` aprovados), `comparar_semana3.py --synthetic-smoke`, `suite_seguranca.py --synthetic-smoke`, `avaliar_multimodal.py --synthetic-smoke` (`8/8 aprovados`) e `semana4_comparativo.py --synthetic-smoke --pilot`.
- **Pendências explícitas (NÃO executadas nesta entrega):**
  - **Qualidade real com provedor Groq e RAGAS (`NAO_AVALIADO`):** chamadas reais ao `GroqWhisperSTTAdapter` (`whisper-large-v3-turbo`), coleta real com `GroqRESTGeneratorAdapter` (`llama-3.3-70b-versatile`), avaliação oficial RAGAS e revisão factual humana **não foram executadas**.
  - **CI remoto (PR):** PostgreSQL 17 real, build/smoke Docker em produção, `security.yml` (`pip-audit`, Bandit, Semgrep, Trivy) e DAST (ZAP + Schemathesis) aguardam execução no GitHub Actions após o `push`.
  - **Ativação recomendada enquanto não houver avaliação real:** manter `APP_AGENTS_PROVIDER=deterministic` e `APP_STT_PROVIDER=disabled` fora de `local`; habilitar `APP_AGENTS_PROVIDER=groq` fora de `local` requer aprovação nos gates do RAGAS + revisão humana (`APP_GERACAO_LIBERADA=true` + `APP_GROQ_TERMO_CONFIRMADO=true`).

## 4. Reversão

- Desativação imediata em runtime sem mudança de código: manter `APP_AGENTS_PROVIDER=deterministic` e `APP_STT_PROVIDER=disabled`.
- Reversão de código: `git revert` dos commits da etapa Groq e `A04` sobre `feat/integracao-fase1-estabilizacao-unidades` retorna exatamente ao estado `4148027`.
