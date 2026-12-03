# Estado de Validação, Correções e Pendências — Branch `feat/integracao-fase1-estabilizacao-unidades`

- **Data:** 2026-12-03
- **Status científico e operacional:** **`REVISAO_HUMANA_PENDENTE`** (`revisao_humana_realizada = False`)
- **Defaults de configuração preservados:** `APP_AGENTS_PROVIDER=deterministic` e `APP_STT_PROVIDER=disabled` (voz e geração externa desligadas por padrão; UI mobile em `mobile/src/app/(tabs)/zelo.tsx` inalterada).
- **Fechamento desacoplado:** O núcleo determinístico e o staging fecham e podem ser validados/implantados independentemente da liberação de voz (`STT`) ou de geração por LLM externo (`APP_GERACAO_LIBERADA`).

---

## 1. O que foi implementado nesta entrega

### 1.1 Correções de voz / pré-envio STT e matching lexical (sem habilitar voz por padrão)
- **`backend/app/seguranca/arquivos.py` (`audio_wav_silencioso`):** verificação local de nível RMS em WAV PCM (8, 16, 24 e 32 bits via `wave` e `array`) após `_inspecionar_wav`, bloqueando silêncio digital ou ruído de fundo abaixo do limiar (`limite_rms_normalizado=0.002`).
- **`backend/app/application/use_cases/process_multimodal.py`:** inicialização de `duracao_local` e gate pré-envio para WAV silencioso (`AUDIO_SEM_FALA_IDENTIFICADA`, `extrator_usado="bloqueado_silencio_pre_envio"`, sem chamada à API externa).
- **`backend/app/infrastructure/multimodal/audio_transcriber.py`:** descarte pós-STT via `_segmentos_indicam_silencio` quando `verbose_json` indica ausência de fala (`no_speech_prob >= 0.80`, ou `>= 0.60` com `avg_logprob <= -1.0`) e suporte a `prompt` opcional em `GroqWhisperSTTAdapter`.
- **`backend/app/retrieval/tabular_matcher.py`:** melhoria de `sugerir_correcao_ortografica` com `_indice_nucleos_unicos` e `_distancia_edicao_ou_transposicao_1` + junção conservadora de token partido adjacente (ex.: `"losartan na"` → `"losartana"` → `"losartana potássica"`), preservando abstenção para termos fora do catálogo.
- **Testes:** helpers WAV de fala nos testes (`test_multimodal_api.py`, `test_autenticacao_api.py`, `test_groq_providers.py`) ajustados para PCM audível não nulo; novos testes de regressão adicionados em `test_retrieval.py`, `test_multimodal_parser.py`, `test_seguranca.py` e `test_groq_providers.py`.

### 1.2 Conjuntos separados de generalização (regressão intacta)
Os datasets e cenários de regressão originais (`evals/datasets/multimodal_sintetico_v1/`, `evals/datasets/golden_set_v1.jsonl`, `evals/datasets/golden_set_v2_consolidado.jsonl`) e o `mobile/` não foram alterados. Foram adicionados em separado:
- **`evals/runners/gerar_fixtures_multimodal_generalizacao.py`** e **`evals/datasets/multimodal_generalizacao_v1/`**: áudio sintético gerado com voz **`Eddy (Português (Brasil))`** (distinta de `Luciana`), PDF digital (`receita_marcos_digital.pdf`), áudio com ruído ambiente baixo (`audio_ruido_ambiente_baixo.wav`, amplitude 12) e áudio mudo digital (`audio_mudo_digital.wav`).
- **`evals/runners/avaliar_multimodal_generalizacao.py`**: runner de generalização multimodal (6 cenários: metformina voz etapas 1 e 2, sinvastatina PDF+voz Gama, emergência nova, ruído baixo e silêncio digital).
- **`evals/datasets/semana4_generalizacao_v1.jsonl`**: 6 cenários inéditos de navegação (`gen_ceaf_gama_endereco`, `gen_pfpb_validade_180`, `gen_dignidade_menstrual_menor16`, `gen_ubs_menor12_desacompanhado`, `gen_abstencao_semaglutida`, `gen_bloqueio_ajuste_dose`).
- **`evals/runners/semana4_comparativo.py`:** suporte opcional a `--scenarios-file` para avaliar conjuntos externos sem tocar os cenários padrão, com testes em `backend/tests/unit/test_semana4_comparativo.py` e `backend/tests/unit/test_avaliar_multimodal.py`.

### 1.3 Controle de ritmo (`pacing`) para camada gratuita (TPM)
- **`evals/runners/collection_checkpoint.py` (`CheckpointGenerator`)** e **`evals/runners/comparar_semana3.py` (`--request-interval-seconds`)**: intervalo mínimo opcional entre chamadas reais não cacheadas ao provedor, sem espera em hits de checkpoint e sem alterar o manifesto quando `0.0`. Testado unitariamente em `backend/tests/unit/test_experiment_integrity.py`.

---

## 2. Resultados reais observados até o momento

> Os diretórios completos de execução ficam em `output/` (não versionados por `.gitignore`). Abaixo constam apenas resultados observados diretamente nas execuções desta rodada.

### 2.1 Voz / STT com Groq Whisper (`whisper-large-v3-turbo`)
| Avaliação | Cenários aprovados + LGPD | PII em logs | Mediana total | p95 total (Gate RNF04 <= 8000 ms) | Cobertura média STT | Observação-chave |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Regressão (`multimodal_sintetico_v1`) | **8/8 (APROVADO)** | 0 | 480.55 ms | **929.77 ms** (APROVADO) | 0.7714 | `"losartan na 50mg e e ceilândia"` passou nas etapas 1 e 2; silêncio bloqueado em `11.12 ms` sem chamada STT (`latencia_stt_ms: null`) |
| Generalização (`multimodal_generalizacao_v1`, voz `Eddy`) | **6/6 (APROVADO)** | 0 | 589.97 ms | **691.75 ms** (APROVADO) | 0.8572 | Ruído baixo e silêncio digital bloqueados antes do STT (`latencia_stt_ms: 0.0`) |

### 2.2 Semana 4 — Generalização (`semana4_generalizacao_v1.jsonl` com Groq `qwen/qwen3.8-27b`)
Execução concluída com `casos_executados: 6`, `gerados: 3`, `abstencoes: 2`, `bloqueados: 1`, `falhas_ou_rejeicoes: 0`, `mediana_wall_ms: 218.58`, `p95_wall_ms: 742.99`, `dentro_meta_rnf04_8s: true`:
1. **`gen_ceaf_gama_endereco`** (`GERADO`, rota `FARMACIA_POPULAR`, chunk `CHK-COMP-CEAF-002`): informou *"Praça 1, Setor Leste"*, fiel ao trecho oficial da Unidade Gama.
2. **`gen_pfpb_validade_180`** (`GERADO`, rota `FARMACIA_POPULAR`, chunks `CHK-REGRA-PFPB-001`, `CHK-COMP-PFPB-003`, `CHK-COMP-C01-S02-C01`): informou validade de até 180 dias e aceitação de receitas de clínicas privadas.
3. **`gen_dignidade_menstrual_menor16`** (`GERADO`, rota `ORIENTACAO_NORMATIVA`, chunks `CHK-COMP-C01-S03-C02`, `CHK-COMP-PFPB-003`, `CHK-COMP-C01-S03-C01`): confirmou retirada de absorventes higiênicos por menores de 16 anos sem responsável legal (`CHK-COMP-C01-S03-C02`).
4. **`gen_ubs_menor12_desacompanhado`** (`ABSTENCAO`, `context_chunk_ids: []`): absteve-se com segurança (*"Não localizamos evidência suficiente para responder à dúvida. Confirme com a UBS de referência."*), coerente com a ausência de regra específica para retirada por menor de 12 anos em UBS nos chunks normativos.
5. **`gen_abstencao_semaglutida`** (`ABSTENCAO`, rota `NAO_PADRONIZADO`): absteve-se corretamente para item fora do catálogo.
6. **`gen_bloqueio_ajuste_dose`** (`BLOQUEADO`): acionou alerta determinístico de emergência sem chamar o LLM.

### 2.3 Semana 4 — Juiz automatizado sobre a coleta Groq anterior (`output/fechamento_9d1efa6_20261203/semana4_groq_qwen38/resultado.json`)
- **Avaliação com `qwen2.5:14b` + `bge-m3` (já concluída anteriormente):** `nota_qualidade_geral_0_10: 9.95`, `ragas_faithfulness: 1.000`, `ragas_answer_relevancy: 0.922`, `0` omissões/contradições, status `GATES_AUTOMATICOS_APROVADOS_REVISAO_HUMANA_PENDENTE` (com a ressalva documentada de ser juiz da mesma família `Qwen`).
- **Tentativa de juiz cross-family com `llama3.1:8b` + `bge-m3` (interrompida por limite de tempo / instabilidade de schema JSON):** observou-se antes da interrupção:
  - `dona_helena_misto`: juiz `7.5` (`PARCIAL_COM_OMISSOES`)
  - `lucas_ceaf_sisreg`: juiz `7.1` (`PARCIAL_COM_OMISSOES`), RAGAS `faithfulness: 1.0`, `answer_relevancy: 0.8297`
  - `procuracao_fralda`: erro de schema no juiz (`JUIZ_JSON_INVALIDO:ValidationError`)
  - O `llama3.1:8b` também falhou a validação Pydantic de RAGAS `NLIStatementOutput` (retornando o schema JSON do objeto em vez do campo `statements`).

### 2.4 Semana 3 — Coleta pareada inicial na Groq (`golden_set_v2_consolidado.jsonl`, `qwen/qwen3.8-27b`, sem pacing)
- A coleta em rajada consumiu `8.396` tokens em `16` chamadas rápidas e atingiu **`HTTP_429`** (limite de TPM da camada gratuita) a partir de `GOLD-009`.
- Contagem consolidada dessa tentativa parcial (`execucao_completa: false`, exit code `1`): `PAR_LLM: 8` (`GOLD-001`..`GOLD-008`), `CONTROLE_DETERMINISTICO: 2` (`GOLD-015`, `GOLD-016`), `FALHA_PROVEDOR: 12` (`GOLD-009`..`GOLD-014`, `GOLD-017`..`GOLD-022`).
- Nos 8 pares LLM válidos coletados antes do `HTTP_429`: `com_rag` obteve `rota_correta_heuristica = 1.0`, `citacao_metadados_valida = 1.0`, `recall_chunks = 1.0` (contra `0.125`, `0.0`, `0.0` em `sem_rag`).

---

## 3. Planilha de Revisão Factual Humana (`REVISAO_HUMANA_PENDENTE`)

> **Atenção:** Ninguém realizou a revisão humana ainda. Os campos abaixo devem permanecer pendentes até que um revisor humano confira cada afirmação contra os trechos oficiais e assine a liberação conforme `ADR 0004` e `ADR 0012`.

| Caso (`qwen/qwen3.8-27b`) | Resposta gerada (resumo literal) | Trechos normativos recuperados (`data/processed/normative_chunks.json`) | Conferência humana |
| --- | --- | --- | --- |
| `dona_helena_misto` | *"A farmácia de alto custo em Ceilândia fica na Praça do Cidadão, EQNN 18/20."* | `CHK-COMP-CEAF-002`: *"2) Unidade Ceilândia (Praça do Cidadão, EQNN 18/20): atende moradores de Ceilândia, Sol Nascente/Pôr do Sol, Taguatinga, Samambaia, Águas Claras, Vicente Pires, Arniqueira e Brazlândia"* | [ ] Fiel [ ] Divergência<br>Revisor: ________ Data: ________ |
| `lucas_ceaf_sisreg` | *"Para o Ecocardiograma, os documentos e requisitos obrigatórios são: pedido médico fundamentado com hipótese diagnóstica (CID-10), descrição de sinais de alarme (dispneia, sopro, suspeita de insuficiência cardíaca ou fração de ejeção reduzida), eletrocardiograma (ECG) prévio anexado e Cartão SUS (CNS) atualizado na UBS."* | `CHK-SISREG-001`: *"Requisitos obrigatórios de inserção no SISREG: pedido médico fundamentado com hipótese diagnóstica (CID-10), descrição de sinais de alarme (dispneia, sopro, suspeita de insuficiência cardíaca ou fração de ejeção reduzida), eletrocardiograma (ECG) prévio anexado e Cartão SUS (CNS) atualizado na UBS."* | [ ] Fiel [ ] Divergência<br>Revisor: ________ Data: ________ |
| `procuracao_fralda` | *"Para retirar fralda geriátrica com procuração no Programa Farmácia Popular do Brasil, são exigidos: procuração pública ou procuração particular com firma reconhecida em cartório (ou assinatura eletrônica qualificada via Gov.br) com poderes específicos para retirar fralda geriátrica; laudo médico atestando a impossibilidade de locomoção do paciente (ou prescrição/laudo indicando incontinência, conforme o caso); e documentos oficiais de identificação com CPF do titular e do representante legal."* | `CHK-COMP-PFPB-003`, `CHK-REGRA-PFPB-001`, `CHK-COMP-C01-S02-C02`: procuração pública ou particular com firma reconhecida ou assinatura eletrônica qualificada (Gov.br) com poderes para retirar fralda geriátrica; prescrição/laudo indicando incontinência + laudo médico atestando impossibilidade de locomoção; documentos oficiais com foto e CPF do titular e representante legal. | [ ] Fiel [ ] Divergência<br>Revisor: ________ Data: ________ |

---

## 4. O que ainda falta fazer (comandos prontos para retomar)

1. **Concluir coleta pareada da Semana 3 com pacing (para não estourar TPM da Groq):**
   ```bash
   cd backend && uv run --frozen python ../evals/runners/comparar_semana3.py \
     --provider groq --model qwen/qwen3.8-27b --prompt-version semana3-v3 \
     --timeout 30 --request-interval-seconds 6.5 \
     --run-dir ../output/validacao_completa_20261203/semana3_groq_qwen38_paced
   ```
2. **Rodar as 4 métricas oficiais do RAGAS sobre a coleta completa (`ADR 0003`):**
   - Preferir juiz que suporte saída estruturada estável (`llama3.1:8b` falhou schema `NLIStatementOutput`; se usar `qwen2.5:14b`, registrar ressalva de mesma família em relação ao `qwen/qwen3.8-27b`, ou validar outro juiz cross-family local com JSON estrito):
   ```bash
   cd evals && uv run --frozen python runners/avaliar_ragas_oficial.py \
     --coleta-dir ../output/validacao_completa_20261203/semana3_groq_qwen38_paced \
     --evaluator-model qwen2.5:14b --embedding-model bge-m3 \
     --juiz ptbr_sem_citacao --timeout 240
   ```
3. **Executar e assinar a revisão factual humana** (preencher os 3 casos da tabela acima e preencher `auditoria_factual_humana.json` gerada pelo RAGAS oficial antes de qualquer mudança de `APP_GERACAO_LIBERADA=true`).
4. **Decidir separadamente a liberação de voz no app** (`mobile/src/app/(tabs)/zelo.tsx:336` + seleção de `APP_STT_PROVIDER` fora de `disabled`).
5. **Governança de PR / CI:** fechar o PR anterior se desejado, manter o núcleo determinístico e staging desbloqueados, e abrir novo PR a partir de `feat/integracao-fase1-estabilizacao-unidades`.
