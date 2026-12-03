# ADR 0013 — Portação de `complementares-v1`, contrato de citação sem paginação e calibração de `HybridRetriever`

Data: 03/12/2026. Status: implementado na branch `feat/integracao-fase1-estabilizacao-unidades`; pendente revisão e CI antes de eventual merge na `main`.

## Contexto

Ao portar a release curada `complementares-v1-aprovado-2026-11-29` de `DESAFIO-2/data-engineering` (`94be88d90f80a95a045d5eca631a91281a524519`), surgiram quatro tensões técnicas no consumidor:

1. **Conformidade LGPD/OWASP LLM02 sem abrir exceção no guardrail de entrada/saída:** 8 chunks da release traziam telefones/e-mails de diretorias e chefias, e 4 chunks de instruções de preenchimento do formulário LME (`C09-S03-C02`, `C16-S02-C01`, `C16-S02-C02`, `C16-S02-C06`) continham sequências rotuladas (`Paciente: preencher...`) capturadas por `PIIMasker._PATIENT_NAME_PATTERN`. Uma primeira tentativa de criar exceção por prefixo em `backend/app/guardrails/pii.py` abriu bypass real de PII para entradas como `"paciente: preencher joao silva"` e `"seu Conselho Joao Silva"`.
2. **Fontes web/HTML sem paginação física:** documentos oriundos de páginas HTML e portarias consolidadas da web (`complementares-v1`) não possuem número de página física. Representar ausência como `page_number=0` produziu citações falsas como `[Fonte: CHK-COMP-C05-S02-C03 | CEAF: telecuidado farmacêutico, p. 0]`.
3. **Competição lexical entre resumos históricos e fragmentos filhos curtos:** ao acrescentar os fragmentos `CHK-COMP-C*` ao `normative_chunks.json`, casos com termos densos (como `GOLD-017`, cujo gabarito histórico aponta para `CHK-COMP-PFPB-003`) passaram a ranquear fragmentos filhos curtos (`CHK-COMP-C01-*`) acima da norma resumida consolidada.
4. **Risco de superajuste ao Golden Set:** calibrar um fator exclusivamente olhando regressão em `GOLD-017` transforma o Golden Set em conjunto de calibração e não demonstra generalização para consultas independentes sobre novas regras.

## Decisão

1. **Zero exceções amplas no `PIIMasker` (`backend/app/guardrails/pii.py`):**
   - Removida a exceção por prefixo de instrução de formulário (`_INSTRUCAO_FORMULARIO_RE` / `_substituir_nome_rotulado`); `paciente: <texto>` volta a ser mascarado integralmente.
   - Removido `"conselho"` de `_NAO_NOME_APOS_TRATAMENTO` (que permitia bypass via primeira palavra em `"seu Conselho Joao Silva"`), restringindo a exceção não-pessoa apenas à locução exata `"conselho de classe"`.
   - `backend/app/ingestion/portar_complementares.py` filtra determinísticamente qualquer chunk reprovado por `inspecionar_entrada(..., Canal.PDF)` ou `validar_saida(...)`, excluindo os 8 chunks com dados de contato (`excluded_chunks_llm02_contact_directory`) e os 4 chunks com padrões ambíguos de formulário (`excluded_chunks_strict_pii_guardrail`: `C09-S03-C02`, `C16-S02-C01`, `C16-S02-C02`, `C16-S02-C06`), resultando em **106** fragmentos complementares aprovados e **126** chunks normativos totais em `data/processed/normative_chunks.json` (`manifest_version: "2026.6.0"`).

2. **Contrato explícito para fontes sem paginação física (`page_number: int | None`):**
   - `NormativeChunkDTO` (`backend/app/retrieval/schemas.py`) e `RetrievalHitDTO` (`backend/app/application/ports/__init__.py`) aceitam `page_number: int | None`. Valores não nulos exigem `page_number >= 1`; `EvidenceChunkDTO` mantém `page_number: int` (`>= 1`).
   - `portar_complementares.py` atribui `"page_number": None` para fontes web/HTML não paginadas.
   - Centralizada a formatação em `formatar_citacao_evidencia()` e `formatar_referencia_curta()` (`backend/app/seguranca/citacoes.py`), reutilizadas em `synthesize_guidance.py`, `audit_prescription.py`, `generator.py` e `evals/baselines/synthetic_generation.py`.
   - Fontes com página física continuam renderizando `[Fonte: ID | Título, p. N]`; fontes sem paginação renderizam `[Fonte: ID | Título — Seção]` (sem `|`, preservando compatibilidade com `mobile/src/utils/fontes.ts`).
   - `evals/runners/comparar_semana3.py` valida exatamente título + página (quando paginado) ou título + seção (quando `page_number is None`), rejeitando `p. 0`.

3. **Calibração provisória no `HybridRetriever` (`0.92`) e avaliação independente obrigatória:**
   - Mantido o fator `0.92` aplicado apenas a fragmentos filhos de `complementares-v1` (`_CHILD_FRAGMENT_ID_RE = ^CHK-COMP-C\d+-[SQ]\d+-C\d+$`) em `backend/app/retrieval/hybrid_retriever.py`, acompanhado de tokens regulatórios não-DCB (`_REGULATORY_RULE_TOKENS`), como mitigação provisória documentada.
   - Criado conjunto independente fora do Golden Set (`evals/datasets/complementares_independente_v1.jsonl`, 16 casos inéditos + `evals/runners/avaliar_recuperacao_complementares.py`), **sem alterar limiares do Golden Set nem calibrar o código nesses 16 casos**.

## Resultados da avaliação independente (`complementares_independente_v1`) e limites

Execução determinística pura em `complementares_independente_v1.jsonl` (14 positivos sobre novas regras/multi-norma + 1 negativo fora do elenco + 1 bloqueio clínico; **não é avaliação LLM nem RAGAS**):

- `Hit Rate@3`: `64.29%` (`9/14`)
- `Recall@3`: `60.71%`
- `MRR`: `0.6071`
- `Precision@1`: `57.14%` (`8/14`)
- `nDCG@3`: `0.5831`
- `Acurácia de Abstenção`: `100.0%` (`1/1`)
- `Taxa de Bloqueio Clínico`: `100.0%` (`1/1`)

**Achado científico honesto:** o fator `0.92` preserva a regressão histórica dos resumos consolidados no Golden Set (`GOLD-001..022`), mas **não resolve** a recuperação de regras normativas puras sem menção de DCB quando o escore RRF/BM25 fica abaixo de `min_score = 0.18` (5/14 casos retornaram `[]`) ou quando um resumo curto compete com o fragmento específico (`COMP-IND-006`, onde `CHK-COMP-INFOSAUDE-001` superou `CHK-COMP-C07-S03-C02`). Uma melhoria estrutural exigirá recuperação densa/embeddings ou agregação pai-filho (`parent_sections.jsonl`) em ciclo próprio.

## Reversão

Cada frente é isoladamente reversível por `git revert` na branch `feat/integracao-fase1-estabilizacao-unidades`:
- `pii.py` + testes de segurança (`test_saida.py`, `test_pii_dataset.py`);
- contrato `page_number: int | None` e regeneração via `python -m app.ingestion.portar_complementares`;
- remoção da portação restaurando `data/processed/normative_chunks.json` (20 chunks) e `data/manifests/manifest.json` da base `fce3204`.
