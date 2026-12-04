# Registro de Portação e Atualização CEAF e Correção Gemini (`04/12/2026`)

> Documento produzido conforme [portacoes.md](../runbooks/portacoes.md), [diretrizes_integridade_ia.md](../runbooks/diretrizes_integridade_ia.md) e [ADR 0004](../adr/0004_integridade_comparativo_semana3.md).

## 1. Linha de Base e SHAs Fixados

| Repositório / Branch | SHA Imutável | Papel |
| --- | --- | --- |
| `DESAFIO-2/development` (`origin/main`) | `fef1801dc82878c0f46f58374b2cb939e967f29c` | Base de destino (`feat/fechamento-nucleo-dados-20261204`) após PR `#70`. |
| `DESAFIO-2/development` (`origin/chore/infosaude-stock-sync`) | `b5117759b24544d0f537c1288f4d6ef7fe2d4d4c` | Origem da coleta InfoSaúde-DF de `04/12/2026 09:35:04 UTC`. |
| `DESAFIO-2/data-engineering` | `5305fae3e9edee443c40be8fa769b2c264009e6a` | Estado auditado após `PR #9` (delta desde portação anterior `94be88d90f80a95a045d5eca631a91281a524519`). |
| `DESAFIO-2/Data-Science` | `4a8903d147f03bf21cb48101251c3afd0a098be6` | Estado auditado após portação anterior (`aa3b40a2d9304d0743e2c0359667143599420af1`). |

---

## 2. Classificação de Origens e Itens

| Origem / Artefato | Decisão | Justificativa e Tratamento |
| --- | --- | --- |
| `b511775`: `data/processed/ceaf_live_stock.json` e `data/manifests/ceaf_snapshot_current.json` | **Importar** | Extraídos por SHA imutável (`b5117759b24544d0f537c1288f4d6ef7fe2d4d4c`), com hash SHA-256 `a8a90fcdf7af5c287597aaa043c049083932a5e14fccf14e6b609aa764fc66f2` verificado no manifesto (`857` registros, `294` medicamentos). |
| `b511775`: `data/processed/df_pharmacies_geolocated.json` | **Adaptar / Não sobrescrever curadoria** | A coleta bruta em `b511775` degradou `215` endereços (`numero`/`complemento` duplicados), `2` polos CEAF (`6926967` e `9317368`), `45` campos `coord_verified=False`, `47` campos `google_maps_embed` e `2` `subarea`. Mantida a base curada de `fef1801` e corrigido `backend/app/ingestion/infosaude_sync.py`. |
| `backend/app/ingestion/infosaude_sync.py` (`_CEAF_POLOS`, `_formatar_endereco`, `mesclar_curadoria_estabelecimentos`) | **Adaptar** | Alinhados os polos CEAF `2816741`, `6926967` e `9317368` às coordenadas/embeds verificados, evitada repetição de `numero`/`complemento` no endereço e preservados `address` curado + `_COORD_META_FIELDS` quando `latitude`/`longitude` são `None`, sem herdar verificação quando há coordenadas novas divergentes. |
| `data-engineering PR #9` (`5305fae`) | **Referenciar** | Limpeza de HTMLs brutos/painéis e ajuste de `.gitignore`/links de documentação; sem impacto nos datasets processados do consumidor. |
| `data-engineering PR #6` (`d2f87d4` — `CEP -> UBS`, `SPEC-16`), `PR #5` (`14f600a` — `pfpb-v1`, `SPEC-15`), `PR #7` (`7c088ff`), `PR #4` (`85068e6`) | **Adiar / Referenciar** | Incrementos independentes de pós-fechamento (`cobertura_ubs_disponivel=False` e DAG única permanecem no consumidor). |
| `Data-Science` (`4a8903d`): delta `data/gold/ceaf_live_stock.json` | **Referenciar** | Consumidor utiliza `data/processed/ceaf_live_stock.json` sincronizado via `b511775`. |
| `Data-Science`: `GeminiRESTGeneratorAdapter` + `Settings` (`config.py`, `generator.py`, `container.py`) | **Adaptar (commit isolado)** | Correção do repasse de `api_key` em `build_generator`, `SecretStr` para `google_api_key` e resolução de modelo sem herdar `qwen3.5:4b` nem `llm_model_name`, mantendo `APP_AGENTS_PROVIDER=deterministic`. |
| `Data-Science`: STT/TTS (`ElevenLabs`, `Gemini Audio`, `OpenAI Whisper`, `Edge TTS`), `FallbackChainGenerator`, `api/app.py`, `session_memory.py`, `prototype/`, `chroma_indexer.py`, `dags/` | **Adiar / Não importar** | `APP_STT_PROVIDER=disabled` mantido até avaliação em áudio real e política de uso; componentes arquiteturais incompatíveis com `ADR 0004`, `ADR 0012` e autenticação/segurança ficam fora do consumidor. |

---

## 3. Reconciliação por CNES / Campo e Limite de Frescor CEAF

### Estabelecimentos (`data/processed/df_pharmacies_geolocated.json`)
- **Total de CNES:** `228` preservados (`fef1801` = `b511775` = base atual).
- **Coordenadas verificadas:** `183` com `coord_verified=True` e `45` com `coord_verified=False`.
- **Embeds do mapa:** todas as `228` entradas mantêm a chave `google_maps_embed`, sendo os `3` polos CEAF (`2816741`, `6926967`, `9317368`) não vazios.
- **Regressões evitadas com a correção do `infosaude_sync.py`:**
  - `215` endereços curados protegidos contra concatenação redundante de `numero`/`complemento` (ex.: `CNES 7686455` mantido como `"RUA 4C LOTE 12 VICENTE PIRES"`, não `"..., 12, 12"`).
  - `2` polos CEAF (`6926967` Ceilândia e `9317368` Gama) protegidos contra reversão de coordenadas, `google_maps_url`, `google_maps_embed` e `subarea`.
  - `45` registros sem lat/lng protegidos contra remoção de `coord_verified=False` e `47` protegidos contra perda de `google_maps_embed`.
- **Idempotência verificada:** teste unitário executando duas mesclagens consecutivas sobre `df_pharmacies_geolocated.json` confirma saída idêntica sem degradação de curadoria.

### Estoque CEAF (`data/processed/ceaf_live_stock.json` + `data/manifests/ceaf_snapshot_current.json`)
- `panel_updated_at_utc`: `2026-12-04T09:01:40+00:00`
- `synced_at_utc`: `2026-12-04T09:35:04.281858+00:00`
- `total_records`: `857` | `distinct_medications`: `294`
- `sha256`: `a8a90fcdf7af5c287597aaa043c049083932a5e14fccf14e6b609aa764fc66f2`
- **Limitação explícita de frescor:** `854/857` registros do painel possuem `ultima_atualizacao` vazia; a consulta `GET /api/v1/ceaf-stock` preserva conservadoramente `stale_warning=True` (`validar_infosaude.py`: `Fonte real validada: 857 registros CEAF, 228 farmácias; stale_warning=True`).

---

### Saneamento da sincronização antes da integração

- A reconciliação compara os CNES curados com os candidatos após resolver os aliases CEAF. Se faltar alguma unidade curada, a execução falha antes de escrever o estoque, o mapa ou o manifesto e informa os CNES ausentes. Uma remoção legítima requer revisão e atualização explícita da base curada.
- Os jobs de coleta e de PR usam a base curada versionada e validam o candidato em diretório temporário. O job de coleta só copia os arquivos para publicação após a validação estrutural e o teste de leitura do consumidor.
- O manifesto de unidades distingue os bytes CRLF da origem da cópia LF do consumidor. O hash LF de `units.jsonl` foi calculado a partir da origem, pois o arquivo ainda não é consumido.
- A data global do painel informa a coleta. Para 854 de 857 registros, ela não substitui a data ausente de atualização individual: o aviso conservador continua ativo conforme ADR 0009.

## 4. Handoff Mobile (sem alterações em `mobile/`)

- Nenhuma alteração foi realizada em `mobile/` (`git diff` vazio).
- Itens delegados para o fechamento da **Tayrine** antes de gerar o APK:
  1. Substituir a lista fixa de 4 UBSs em `mobile/src/app/(auth)/cadastro.tsx` usando objetos estruturados (`cnes`, `name`, `ra_canonica`, `subarea`) das `184` UBSs / `30` RAs de `data/processed/df_pharmacies_geolocated.json` (considerando que `GET /api/v1/pharmacies/nearby` exige sessão autenticada).
  2. Definir exibição ou remoção dos fluxos com toast informativo (`inicio.tsx`, `login.tsx`, `zelo.tsx`).
  3. Validar APK em aparelho Android físico contra a API implantada.

---

## 5. Reversão Atômica do Pacote de Dados (Fase A)

Para reverter integralmente a portação de dados e ajustes do sincronizador retornando ao estado exato de `fef1801dc82878c0f46f58374b2cb939e967f29c`:

```bash
git checkout fef1801dc82878c0f46f58374b2cb939e967f29c -- \
  data/processed/ceaf_live_stock.json \
  data/manifests/ceaf_snapshot_current.json \
  backend/app/ingestion/infosaude_sync.py \
  backend/tests/unit/test_infosaude_sync.py
git rm -f docs/implementation/portacao_fechamento_2026_12_04.md
```

Validar em seguida com `PYTHONPATH=backend backend/.venv/bin/python orquestracao/tarefas/validar_infosaude.py data/processed`.
