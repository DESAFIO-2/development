# Registro de portação e fechamento técnico — `data-engineering` (`03/12/2026`, fotografia do commit `4148027`)

> **Nota histórica:** este documento registra o estado da branch no commit `4148027` (antes de `952d769`, `132080f` e das correções pós-auditoria `A1`–`A5`). Para os adaptadores Groq (LLM e STT) portados em commits posteriores, consulte [portacao_provedores_groq_2026_12_03.md](portacao_provedores_groq_2026_12_03.md).

## 1. Referências fixadas (origem e destino)

- **Branch de destino (`DESAFIO-2/development`):** `feat/integracao-fase1-estabilizacao-unidades` (base `origin/main` @ `fce320413ca6f2b8a2513eced38544ef0736e90a`).
- **Origem `DESAFIO-2/data-engineering` (`origin/main`):** `94be88d90f80a95a045d5eca631a91281a524519`.
  - Release 1: `data/releases/unidades-sus-df-v1-aprovado-2026-12-01` (`release_fingerprint`: `1ad7c423815173e2c02f34539b8e3ff57972c7c8652e918b3cb51773ebc7757e`, `df_pharmacies_geolocated_sha256`: `d8f124d1f7b3bc5597cd652fc5c4b17160eef86b455ac39b88354e816b83781a`).
  - Release 2: `data/releases/complementares-v1-aprovado-2026-11-29` (hashes LF versionados em `data/manifests/complementares_source.json`).
- **Origem consultada (somente leitura) `DESAFIO-2/Data-Science`:** `aa3b40a2d9` (permanece **não portada**, ver Seção 4).

## 2. Matriz da portação (`data-engineering` e estabilização)

| Item / Artefato | Decisão | Justificativa e tratamento no consumidor (`development`) |
|---|---|---|
| `unidades-sus-df-v1` (`228` unidades deduplicadas, 30 RAs, enriquecimento CNES/CEP/telefone/UTF-8) | **Importado e adaptado** | Materializado em `data/processed/df_pharmacies_geolocated.json` e `data/manifests/unidades_sus_df_source.json`; repositório de estoque/farmácias adaptado para busca por `ra_canonica`, `subarea`, `cnes` e normalização sintática segura de CEAF (`aerossol` sem confundir `spray`). |
| Preservação de curadoria em `backend/app/ingestion/infosaude_sync.py` | **Adaptado** | `mesclar_curadoria_estabelecimentos()` preserva metadados territoriais/CNES e sanitiza strings corrompidas (`\ufffd`). Coordenadas (`latitude`, `longitude`, `google_maps_url`, `coord_precision`, `coord_source`, `coord_verified`, `google_maps_embed`) são tratadas como conjunto atômico: coordenadas novas do Power BI não herdam `coord_verified`/`coord_source` de coordenadas antigas. |
| `complementares-v1` (`C01..C17`: `36` seções-pai, `118` filhos, `1` exclusão `C10-S01`) | **Adaptado** | Artefatos staged em `data/staging/complementares_v1/` com validação de hash LF via `backend/app/ingestion/portar_complementares.py`. `8` chunks com telefones/e-mails de chefias e `4` chunks de template LME bloqueados pelo guardrail estrito foram filtrados automaticamente, resultando em `106` chunks portados (`126` chunks totais em `normative_chunks.json`, `manifest_version: "2026.6.0"`). |
| Citações sem paginação física (`page_number=None`) | **Adaptado** | `NormativeChunkDTO` e `RetrievalHitDTO` aceitam `page_number: int | None` (ADR 0013). `formatar_citacao_evidencia()` e `formatar_referencia_curta()` eliminam `, p. 0` e exibem `Título — Seção`. |
| Estabilização CI sync (`A04`), Dependabot Python e código morto `extract_rename_full.py` | **Importado / limpo** | `.github/workflows/infosaude-stock-sync.yml` ganhou diagnóstico acionável quando o `GITHUB_TOKEN` não puder abrir PR; `.github/dependabot.yml` fixou Python `3.12` no Docker; `backend/app/ingestion/extract_rename_full.py` removido. |
| Validação estrita do snapshot InfoSaúde na orquestração (`orquestracao/tarefas/validar_infosaude.py`) | **Adaptado** | Valida diretamente `ceaf_live_stock.json` e `df_pharmacies_geolocated.json` (unicidade de CNES, ausência de IDs legados `CEAF-*`, 100% de `ra_canonica`, consistência de `total_records`/`total_establishments` e tipagem de coordenadas) antes de aceitar no consumidor, coberto por `orquestracao/tests/test_validar_infosaude.py`. |
| Código de scraping/notebooks brutos de `data-engineering` | **Não portado (adiado/descartado)** | Scripts exploratórios e raspagens ad-hoc ficam no repositório de origem (`data-engineering`); `development` consome apenas releases com hash LF verificado e contrato Pydantic/DTO. |

## 3. Escopo explicitamente preservado (sem alteração)

- **Mobile / Front-End (`mobile/`) e Slides:** fora do escopo autorizado; `mobile/src/utils/fontes.ts` já compatível com citações `[Fonte: ID | Título — Seção]` sem paginação.

## 4. Itens abertos e limites de evidência (sem superdeclaração)

1. **`A04` no GitHub Actions (estado na fotografia `4148027`):** a melhoria inicial em `.github/workflows/infosaude-stock-sync.yml` apenas melhorava a visibilidade e a falha explícita do workflow (posteriormente ajustada em `952d769` para distinguir bloqueio organizacional via `stderr` e registrar pendência manual sem PAT).
2. **Provedores de `DESAFIO-2/Data-Science` (`aa3b40a2d9` — estado na fotografia `4148027`):** naquele marco (`4148027`), a atualização na orquestração Airflow não incluía provedores externos. Em etapa posterior (`132080f` e correções `A1`–`A4`), os adaptadores `Groq` LLM e `Groq Whisper` STT foram adaptados no consumidor, mantendo `ElevenLabs`, `DeepSeek` e `FallbackChainGenerator` fora da entrega e preservando bloqueio explícito até avaliação real.
3. **Infraestrutura pesada e segurança dinâmica (Fase 5 pendente neste host):** `Docker` daemon indisponível localmente, `APP_TESTE_DATABASE_URL` (PostgreSQL real), DAST (ZAP) e pentest externo (Strix) não foram executados neste ambiente local.
4. **Natureza das avaliações locais:** `benchmark_recuperacao.py` (`golden_set_v1`, `golden_set_v2_consolidado`), `complementares_independente_v1`, `compare-smoke`, `seguranca-smoke` e `avaliar_multimodal --synthetic-smoke` são validações determinísticas/sintéticas de contrato e recuperação; **não** medem qualidade generativa real com LLM externo nem substituem avaliação RAGAS oficial com provedores reais.

## 5. Reversão

Ver seção de reversão em [ADR 0013](../adr/0013_portacao_e_calibracao_complementares.md). A remoção completa desta entrega retorna `development` ao baseline `fce3204` fechando ou revertendo a branch `feat/integracao-fase1-estabilizacao-unidades` antes do merge.
