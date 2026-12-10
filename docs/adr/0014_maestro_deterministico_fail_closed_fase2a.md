# ADR 0014 — Maestro determinístico fail-closed (Fase 2A: Ondas 1–6)

Data: 09/12/2026. Status: implementado na branch `feat/fase2-maestro-deterministico-fail-closed`; validado localmente após fechamento dos bloqueadores (`b3740ca`), aguardando revisão e CI antes de merge na `main`.

## Contexto

Com a consolidação da Fase 1 (`0007_orquestracao_semana4.md`–`0013_portacao_e_calibracao_complementares.md`), cinco lacunas estruturais limitavam a segurança clínica, a epistemologia de dados e a previsibilidade do fluxo de atendimento no SUS-DF / RemedIA:

1. **Borda de entrada sensível à formulação e PII em texto livre:** emergências toxicológicas/psiquiátricas/clínicas nem sempre acionavam hard bypass imediato; a polaridade de intenção dependia de heurísticas suscetíveis a negação/pontuação; validações de CPF/CNS aceitavam sequências sem dígito verificador Mod-11; e referências de CID-10 exigiam isolamento para nunca vazar em saídas, logs ou chamadas externas.
2. **Normalização tardia e mistura entre texto livre e formulário estruturado:** consultas sem apresentação farmacêutica fechada (apenas princípio ativo / VTM), grafias próximas (`LASA`), nomes comerciais ou fictícios, referências territoriais ambíguas ou fora do DF e conflitos entre campo estruturado e texto livre podiam disparar consultas indevidas a rotas ou estoque específico.
3. **Competição pai-filho, vigência bitemporal e falácia de mundo fechado no estoque:** o ajuste provisório de `0.92` descrito no ADR 0013 não garantia slots protegidos para fragmentos normativos `complementares-v1` com regras puras; normas revogadas (`superseded_by`) ou fora de vigência não eram filtradas sistematicamente; e a ausência de um item em snapshots parciais positivos (`InfoSaúde-DF` / CEAF) ou feeds vencidos (`> 24 h`) corria risco de ser comunicada como falta confirmada de medicamento.
4. **Orquestração e síntese acopladas a heurísticas de LLM:** especialistas recebiam contexto além do necessário, consultas operacionais puras acionavam buscas normativas dispensáveis (`k=0`), e a síntese textual não separava deterministicamente o que é catálogo normativo (`LCWA`), rede `PFPB` e disponibilidade temporal (`OWA`).
5. **Ausência de portões adversariais, de mutação e de orçamento P95 na CI:** era necessário congelar regressão contra a baseline pré-Fase 2A (`c6f5021`) mantendo orçamento de latência (`P95 < 150 ms`) e memória (`< 250 MB`).

## Decisão

Seguindo a especificação técnica registrada em `engenharia-dados/docs/specs/SPEC-17-fase2-maestro-deterministico-fail-closed.md`, a Fase 2A foi estruturada em cinco zonas/ondas incrementais com regressão contínua:

1. **Zona 1 — Borda fail-closed e privacidade local (Onda 1, `50e15d2`):**
   - `backend/app/guardrails/clinical.py` e `backend/app/application/use_cases/triage.py`: hard bypass imediato para emergências (`SAMU 192`, `CIATox 0800-722-6001`, `CVV 188`), encerrando o fluxo sem consulta nem evidências, e polaridade fail-closed separando `[informational_lookup]` de `[patient_specific_action]`.
   - `backend/app/guardrails/pii.py`: validação estrita de CPF/CNS por módulo 11 (preservando expressões temporais legítimas) e tratamento dual de CID-10 para impedir qualquer vazamento em resposta, bloqueio, telemetria ou egresso.

2. **Zona 2 — Extração híbrida, guarda LASA, VTM e álgebra de fusão (Onda 2, `5e16a90` + `b3740ca`):**
   - `backend/app/retrieval/free_text_extractor.py`, `phonetics_ptbr.py`, `tabular_matcher.py`, `pharmacotechnical_rules.py` e `backend/app/application/input_merge.py`: normalização precoce com tolerância zero em dose/unidade, vocabulário controlado para sal/forma/liberação, Metaphone-BR restrito com guarda `LASA` (mais filtro exato por frequência de caracteres em `_candidatos_foneticos_restritos`) e fusão granular por item.
   - Contrato de quatro estados (`ResolutionStatusContract`): `RESOLVIDO_APRESENTACAO`, `RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO`, `AMBIGUO_DESAMBIGUACAO` e `NAO_RESOLVIDO`. Itens VTM (`RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO` / `ATIVO_APENAS_PRINCIPIO_ATIVO`) ou em conflito (`input_conflict=True`) suspendem auditoria de apresentação fechada (`AuditPrescriptionUseCase`) e despacho específico de rota/estoque apenas para os itens afetados, preservando itens independentes. Território ambíguo ou fora do DF não sofre fallback silencioso para a RA do cadastro e suspende consulta a estoque.

3. **Zona 3A — União aditiva Parent-Child e epistemologia OWA em 5 estados (Onda 3, `3a08e4a`):**
   - `backend/app/retrieval/normative_union_retriever.py`: união aditiva sobre `HybridRetriever` + `ComplementaryLexicalRetriever` com slots protegidos, deduplicação pai/filho, preservação de bloqueios pós-expansão e filtro bitemporal fail-closed (`superseded_by`, `valid_from`, `valid_to`).
   - `backend/app/domain/stock_dates.py` e repositórios de estoque (`pharmacy_stock_repository.py`, `ubs_stock_repository.py`): precedência em duas fases para os cinco estados de `StockStatusCode` (`STOCK_FEED_UNAVAILABLE`, `POSITIVE_SNAPSHOT_FRESH`, `POSITIVE_SNAPSHOT_STALE`, `EXPLICIT_ZERO_FRESH`, `NOT_IN_PARTIAL_SNAPSHOT_OWA`, com janelas `FRESH_WINDOW_HOURS = 8.0` e `STALE_WINDOW_HOURS = 24.0`), distinguindo timestamp global do painel (`panel_updated_at_utc`) do timestamp individual do item (`item_updated_at_utc`) e suprimindo números vencidos (`> 24 h`) ou ausência em snapshot parcial positivo.

4. **Zona 3B — Maestro LangGraph, payloads escopados e barreira canônica (Onda 4, `15b6469` + `b3740ca`):**
   - `backend/app/agents/orchestrator.py`, `specialists.py`, `consult_norms.py` e `multimodal_parser.py`: fan-out com privilégio mínimo (sem texto bruto ou PHI para especialistas operacionais), roteamento `k=0` adaptativo em consultas operacionais puras com item identificado, circuit-breaker sem fallback silencioso, separação estrita SUS-DF vs. PFPB (`stock_realtime=False`) e barreira comutativa com ordenação canônica e checagem de completude multi-intenção.

5. **Zona 4 — Contrato em 5 blocos, compositor determinístico e quarentena Q-LLM (Onda 5, `80f4506` + `b3740ca`):**
   - `backend/app/application/agents.py`, `blocks_composer.py`, `synthesize_guidance.py`, `backend/app/container.py` e `backend/app/seguranca/saida.py`: resposta estruturada em 5 blocos tipados com epistemologia explícita (`COBERTURA_NORMATIVA` / `LCWA`, `NORMAS_E_DOCUMENTACAO` / `NORMATIVO`, `ESTOQUE_TEMPORAL` / `OWA`, `REDE_CREDENCIADA_PFPB` / `CATALOGO_PFPB`, `UNIDADES_TERRITORIAIS` / `CATALOGO_SUS_DF`).
   - Defaults imutáveis (`APP_AGENTS_PROVIDER=deterministic`, `autorizar_ia_externa=False`, preservando o ADR 0012). Quando habilitada via opt-in explícito com `PROMPT_VERSION_QLLM_BLOCOS`, a Q-LLM opera em quarentena (sem ferramentas, recebendo apenas projeção serializada e desidentificada dos blocos) e sua saída passa por validador em quatro estágios (`finish_reason == "stop"`, JSON estrito, Pydantic `extra="forbid"`, pertinência/consistência relacional + invariantes OWA + `validar_saida` após composição final), caindo para fallback determinístico (`SAIDA_REJEITADA`) sem vazar trechos rejeitados.

6. **Portões adversariais, mutações e desempenho na CI (Onda 6, `f175b4f`..`4758afc` + `b3740ca`):**
   - `evals/baselines/fase2_baseline_c6f5021.json`, `evals/datasets/fase2_adversarial_v1.jsonl`, `evals/runners/avaliar_fase2_maestro.py`, `evals/runners/fase2_adversarial_eval.py`, `backend/tests/smoke_http.py` e `.github/workflows/backend-ci.yml`: bateria adversarial de 103 casos, mutações de revogação normativa e permutação de ordem, validação do smoke HTTP, baseline congelado em `c6f5021` (com registro explícito da retenção VTM segura em `GOLD-006` e `GOLD-020` via `CASOS_RETENCAO_VTM_SPEC17`) e métricas de coortes `P95 < 150 ms` / RAM `< 250 MB`.

## Consequências e validação

- **Qualidade estática, datasets e suíte local (após `b3740ca`):**
  - `ruff format --check` (`235 files`) e `ruff check`: aprovados.
  - `mypy` escopo CI (`222 files`) e `mypy --strict app` (`103 files`): aprovados.
  - `validar_datasets.py`, `preparar_complementares_parent_child --check` e `validar_infosaude.py --exigir-ubs`: aprovados.
  - `pytest -q` (`development/backend`): `1121 passed, 14 skipped` (`0` falhas).
- **Comparativo anti-RAGFlip e portões (`avaliar_fase2_maestro.py` após `b3740ca`):**
  - Contrato completo e `--modo-contrato-legado`: `aprovado: true`, `broken_retrieval: 0`, `broken_response: 0`, `complementares_hit_at_3: "14/14"`, `103/103` adversariais e mutações de revogação/ordem aprovadas.
  - Latência e memória no contrato completo: `latencia_p50_ms: 38.785`, `latencia_p95_ms: 74.508` (`congelados_maestro.p95_ms: 102.148`), `ram_processo_mb: 184.0` (e `congelados_maestro.p95_ms: 90.483` / `ram_processo_mb: 181.79` no modo legado).
- **Limites explícitos:** os testes e portões determinísticos acima provam o comportamento da arquitetura determinística, dos guardrails e do validador em quatro estágios (com transporte simulado nos testes de integração da Q-LLM). Eles **não** substituem a execução do job PostgreSQL/Docker na CI, a avaliação empírica com provedor LLM externo real autorizado (`ADR 0004` / `ADR 0012`) nem a revisão regulatória aplicável (Anvisa RDC 657/2022 e CFM 2.454/2026).

## Revisão do PR #81 (2026-12-10)

Correções feitas na própria branch, mantendo o desenho fail-closed:

- **Guardrail:** os padrões de polaridade (`ACAO_CLINICA_INDIVIDUAL`) passam a aceitar até dois
  determinantes antes do objeto administrativo ("ajustar **os meus** dados") e a lista de objetos
  administrativos inclui tempo, espera, prazo, data, dia, atendimento, vaga e turno. Ajuste de dose,
  suspensão e redução de fármaco seguem bloqueados.
- **SPEC-17 § 2.1 mantida:** "crise de asma" segue interceptada pelo Hard Bypass SAMU 192 (decisão
  da equipe). O `benchmark_recuperacao.py` passa a ler `CASOS_EXPANSAO_EMERGENCIA_SPEC17` e exige o
  bloqueio do `GOLD-004` fora do roteamento, sem alterar o gabarito do dataset (ADR 0004).
- **Estoque CEAF:** o bloco positivo nomeia só polos com estoque (`COM ESTOQUE`, `Disponível` ou saldo
  numérico > 0); `SEM DEMANDA` conta como sem estoque; o status do polo chega ao compositor em
  `situacao`.
- **Estoque UBS:** RA comparada de forma exata quando a linha traz a RA (Sobradinho ≠ Sobradinho II)
  e a consulta não corta em 200 linhas antes dos filtros de dose e RA.
- **Território:** sem RA nem polo CEAF, o especialista territorial não lista o DF inteiro; a intenção
  fica descoberta e a barreira pede a Região Administrativa/CEP.
- **Orquestrador:** a heurística de estoque exige "tem … em/na/no …" com RA citada na pergunta (não a
  do cadastro), e `has_items` considera só itens citados na pergunta (`free_text`).
- **Saída OWA:** negações de disponibilidade ("não está disponível no estoque", "não consta no
  estoque", "não tem mais") passam a violar `ESTAGIO4_VIOLACAO_OWA_RUPTURA`.

- **Q-LLM no staging (2026-12-10):** com Groq real, as sínteses eram rejeitadas no Estágio 4 porque
  a projeção mostrava IDs não citáveis: `source_ids` do catálogo (ex.: `F04`, citado como trecho) e o
  `canonical_key` dos blocos de normas (só repete os chunk_ids, copiado para `canonical_item`). A
  projeção para a Q-LLM agora omite esses dois; o validador trata como vazio um `canonical_item` que
  seja chunk_id do próprio bloco de normas. Item desconhecido segue rejeitado
  (`test_qllm_ids_citaveis.py`).
- **Prompt `fase2-qllm-v2` (2026-12-10):** com Groq real, a v1 descrevia `resolution_status` e
  `stock_status` como texto livre e não citava limites de tamanho, enquanto o Estágio 3 exige valores
  fechados e no máximo 600 caracteres; as sínteses caíam em `ESTAGIO3_SCHEMA_PYDANTIC`. A v2 declara
  os valores fechados, limita os textos a 500 caracteres e orienta quebrar listas longas em vários
  claims. A falha de schema passa a registrar só `campo:tipo_do_erro`, sem o valor gerado
  (`test_qllm_contrato_prompt.py`). Versão nova porque o texto do prompt mudou (ADR 0004).
- **Prompt `fase2-qllm-v3` (2026-12-10):** no staging, a v2 gerou a primeira síntese aprovada, mas
  outras foram truncadas (até 25 claims em 1.024 tokens), uma copiou a RA ("Gama") do `canonical_key`
  territorial para `canonical_item`, e o texto aprovado expôs `RESOLVIDO_PRINCIPIO_ATIVO_...` ao
  cidadão. A v3 limita a 8 claims de até 300 caracteres (saída de até 1.536 tokens) e proíbe códigos
  internos no texto; a projeção só mostra `canonical_key` em cobertura e estoque; o validador tolera
  a RA do próprio bloco territorial/PFPB e rejeita `ESTAGIO4_CODIGO_INTERNO_NO_TEXTO`.

Regressões em `backend/tests/integration/test_fase2_revisao_pr81.py`; portão Fase 2A aprovado
(103/103 adversariais, mutações, `broken_response: 0`).

## Reversão

Os defaults de runtime permanecem determinísticos e offline (`APP_AGENTS_PROVIDER=deterministic`, `autorizar_ia_externa=False`). Toda a Fase 2A está isolada na branch `feat/fase2-maestro-deterministico-fail-closed` sobre `c6f5021`, permitindo reversão integral do conjunto via `git revert c6f5021..HEAD` ou desativação específica da Q-LLM mantendo o compositor determinístico em 5 blocos.
