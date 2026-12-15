# Registro de portação — PFPB parcial DF (`pfpb-v1-parcial-2026-12-14`)

> Documento produzido conforme [portacoes.md](../runbooks/portacoes.md), [AGENTS.md](../../AGENTS.md) e [CONTRIBUTING.md](../../CONTRIBUTING.md).

## 1. Objetivo e referências fixadas (origem e destino)

- **Objetivo:** atualizar o catálogo `pfpb_v1` diretamente no lugar (`data/processed/pfpb_v1/`, `data/staging/pfpb_v1/` e `data/manifests/pfpb_v1_source.json`, sem criar `pfpb_v2`) com o release parcial enriquecido e auditado de coordenadas do Programa Farmácia Popular (PFPB) no DF (`110` unidades verificadas manualmente em `25` RAs), expondo coordenadas, CEP e distância geodésica apenas onde `coord_verified=True`.
- **Repositório / branch / SHA de destino (`development`):**
  - Remoto: `https://github.com/DESAFIO-2/development.git`
  - Base `main` atualizada: `3d3e22cb9853b004d3ded371699dfdae560994d9` (`Merge pull request #92 from DESAFIO-2/docs/readme-link-arquitetura`)
  - Branch de trabalho: `feat/portacao-pfpb-parcial-2026-12-14`
- **Repositório / branch / SHA de origem (`engenharia-dados`):**
  - Remoto: `https://github.com/DESAFIO-2/data-engineering.git`
  - Última portação PFPB (release-base `pfpb-v1-aprovado-2026-12-01` em `origin/main`): `94be88d90f80a95a045d5eca631a91281a524519`
  - Revisão portada: `441795ee52fce3990db12fd4319969703a7c63c9`, pasta `data/releases/pfpb-v1-parcial-2026-12-14/`
  - **Nota explícita de procedência:** até o momento desta portação, o commit `441795ee52fce3990db12fd4319969703a7c63c9` encontra-se exclusivamente na branch local `local/pfpb-pontos-credenciadas` do checkout de `engenharia-dados`, enquanto `origin/main` permanece em `94be88d90f80a95a045d5eca631a91281a524519`. Essa procedência foi registrada explicitamente em `data/manifests/pfpb_v1_source.json`.

---

## 2. Matriz de decisão por artefato

| Origem / Artefato | Decisão | Destino / Tratamento no `development` |
| --- | --- | --- |
| `data/releases/pfpb-v1-parcial-2026-12-14/release.json` | **Importar** | Materializado em LF em `data/processed/pfpb_v1/release.json` (`pfpb_v1` atualizado no lugar). |
| `data/releases/pfpb-v1-parcial-2026-12-14/establishments.jsonl` | **Importar** | Materializado em LF em `data/processed/pfpb_v1/establishments.jsonl` (`323` ativos). |
| `data/releases/pfpb-v1-parcial-2026-12-14/chunks.jsonl`, `exclusions.jsonl`, `domain_review.json` | **Importar** | Materializados em LF em `data/staging/pfpb_v1/` para auditoria e validação em `test_pfpb_repository.py` (excluídos da imagem Docker via `backend/Dockerfile.dockerignore`). |
| `data/manifests/pfpb_v1_source.json` | **Adaptar** | Atualizado com os hashes LF, `release_fingerprint`, `canonical_dataset_sha256` e metadados de procedência (`origin_main_commit`, `origin_branch`, `origin_remote_main_commit`, `release_path`). |
| `LocalPfpbRepository.search()` (`backend/app/infrastructure/persistence/repositories/pfpb_repository.py`) | **Adaptar** | Popula `latitude`, `longitude`, `cep`, `phone`, `google_maps_url`, `coord_verified`, `coordinates_verified` reais; calcula `distance_km` via `haversine_km` e filtra `raio_km` somente quando `coord_verified=True` (nunca inventa distância/coordenada para as `213` não verificadas); mantém `stock_realtime=False`. |
| `ResolveCepToUbsUseCase` (`backend/app/application/cep_lookup.py`), `GET /api/v1/pharmacies/nearby` (`backend/app/api/routes/pharmacies.py`) e `PARAMETROS_QUERY_PERMITIDOS` (`backend/app/core/telemetry.py`) | **Adaptar** | Adiciona suporte opcional e retrocompatível a `cep` e `raio_km` (`distance_km` com coordenadas do CEP quando disponíveis; fallback para `ra_canonica` sem coordenadas) e redige `raio_km` nos spans OTel. |
| Bloco 4 Maestro (`agents.py`, `specialists.py`, `blocks_composer.py`) e `evals/runners/avaliar_fase2_maestro.py` | **Adaptar** | `EstabelecimentoPfpbDTO` expõe `cep`, `latitude`, `longitude`, `coord_verified`, `google_maps_url`; `RedeCredenciadaPfpbPayload.coord_verified` torna-se `bool` conservador (`bool(estabs) and all(e.coord_verified for e in estabs)`), preservando `stock_realtime: Literal[False] = False`. |
| Scripts de curadoria/geocodificação (`pfpb_coordinates.py`) e caches locais (`pfpb_scraping_local/cache/`, `maps-drafts.json`, painéis HTML) | **Referenciar / Não importar** | Permanecem apenas na origem / curadoria local (`engenharia-dados`). |
| `mobile/` (Fase 2B) e `213` unidades restantes (`212` pendentes + `01276256001918`) | **Adiar** | `mobile/` preservado fora do escopo desta entrega; unidades sem coordenada verificada mantêm `latitude=null`, `longitude=null` e `coord_verified=false` até conclusão da curadoria na origem. |

---

## 3. Hashes, contagens e limitações do release

### Comparativo de hashes (LF) antes vs. depois

| Campo / Artefato | Antes (`pfpb-v1-aprovado-2026-12-01`) | Depois (`pfpb-v1-parcial-2026-12-14`) |
| --- | --- | --- |
| `release_fingerprint` | `11a6446e3e6cefc4aa35c9ed84f854ae39db218dce8247a4c4803d1815b36e6b` | `f9514c39aaa74981fd47369b52480eb9e3ff510861baa9f541eb3b7b74c1eb0a` |
| `canonical_dataset_sha256` | `fe41787508bd729baac7d2dc37888b15810bbae76752cdc8eb68d900ac737502` | `e854881f4344ab8809ae2679d073a1165cba3307b46cf4cb0d07a73b86c983f8` |
| `data/processed/pfpb_v1/release.json` | `73ffee37504108af69f8a0cbfd49068d50ee3950dbc4117289f2799e39257b0e` | `943e7df9f949a2d8c0b5e55cfc6434f662640c9605f89e3cc4f9dccb00bfae4f` |
| `data/processed/pfpb_v1/establishments.jsonl` | `8cbfbb6e188432292c8aed35ea452622d598f31c0d27bd37fbe875e613068256` | `ba403e1b5838d1c368538f62c9c04968015d09139125b468e6e1dabd8bafd134` |
| `data/staging/pfpb_v1/chunks.jsonl` | — *(versão anterior)* | `bebd196bb910ca789bf1e429a0a75327593d0e4673abe90851bf3705e0a64f3f` |
| `data/staging/pfpb_v1/exclusions.jsonl` | — *(versão anterior)* | `bd912d70413a051a4a362d3d142a968a54734f6a380ccd65ba5cc5d106442275` |
| `data/staging/pfpb_v1/domain_review.json` | — *(versão anterior)* | `eff1c6e1eb258448030331886cc1e892a65d2a1b1fb60ac7ac3437f44158a408` |

### Contagens e limitações explícitas
- **Ativos:** `323` estabelecimentos em `30` RAs (`328 -> 323` após `5` novas rejeições).
- **Verificados com coordenadas (`coord_verified: true`):** `110` unidades em `25` RAs (`36` `approve` com fonte `mapas_df:CEPS_2024` + `74` `correct` com fonte `human_review`).
- **Sem coordenadas (`coord_verified: false`):** `213` unidades (`212` pendentes + CNPJ `01276256001918` mantido sem coordenada em Águas Claras devido a divergência entre endereço PFPB e endereço cadastral na Asa Norte).
- **Exclusões (`data/staging/pfpb_v1/exclusions.jsonl`):** `89` linhas (`84` herdadas + `5` rejeições: `00547992000171`, `07767624000188`, `03283251000119`, `07250291000115`, `23195696000154`).
- **Limitações declaradas:** `stock_realtime` permanece sempre `False`; a ausência de coordenadas em `213` estabelecimentos significa que buscas filtradas por `raio_km` retornam apenas unidades com `coord_verified=True`, enquanto buscas sem `raio_km` continuam retornando as demais unidades por `ra_canonica` com `distance_km=None`. Além disso, a origem `441795ee` aguarda promoção para `origin/main` em `engenharia-dados`.

---

## 4. Contratos, consumidores e avaliação de ADR / CODEOWNERS

- **Consumidores afetados:**
  - `GET /api/v1/pharmacies/nearby`: ganha query params opcionais e retrocompatíveis `cep` e `raio_km`, calculando `distance_km` apenas com coordenada verificada e fazendo fallback por `ra_canonica` quando o CEP não possuir coordenadas.
  - `GET /api/v1/pharmacies/pfpb`: passa a devolver `latitude`, `longitude`, `cep`, `phone`, `google_maps_url` e `coord_verified` reais por item mantendo o contrato `NearbyPharmaciesResponseDTO`.
  - Bloco 4 do Maestro (`REDE_CREDENCIADA_PFPB`): `EstabelecimentoPfpbDTO` recebe campos opcionais (`cep`, `latitude`, `longitude`, `coord_verified`, `google_maps_url`) mantendo retrocompatibilidade (`extra="forbid"` preservado), e `RedeCredenciadaPfpbPayload.coord_verified` passa de `Literal[False]` para `bool` conservador (`all` dos itens exibidos), mantendo `stock_realtime: Literal[False] = False`.
- **Avaliação de ADR (`CONTRIBUTING.md`):** evolução **aditiva e retrocompatível** sobre DTOs e rota existentes, sem alterar arquitetura do domínio, recuperação RAG, guardrails clínicos ou invariante `stock_realtime=False` estabelecido no [ADR 0014](../adr/0014_maestro_deterministico_fail_closed_fase2a.md) — **dispensa novo ADR**.
- **Revisores exigidos pelo [CODEOWNERS](../../.github/CODEOWNERS):** `@samucabsb`, `@mickeiascharles` (`/backend/app/core/`, `/backend/app/application/`, `/backend/app/api/`), `@jhsribeiro`, `@oficialmarlonmd` (`/data/`) e `@Amistice` (`/evals/`).

---

## 5. Validação antes e depois (comandos do CI)

Executados a partir de `development/backend/` (`uv run --offline ...`):

| Comando | Linha de base (`3d3e22c`) | Pós-portação (`feat/portacao-pfpb-parcial-2026-12-14`) |
| --- | --- | --- |
| `uv run ruff format --check . ../evals ../observability ../orquestracao` | OK (`246 files already formatted`) | OK (`246 files already formatted`) |
| `uv run ruff check . ../evals ../observability ../orquestracao` | OK (`All checks passed!`) | OK (`All checks passed!`) |
| `uv run mypy app tests ../evals/runners ../evals/baselines ../observability` | OK (`233 source files`) | OK (`233 source files`) |
| `uv run pytest -q` | OK (`1220 passed, 14 skipped` em `217.42s`) | OK (`1222 passed, 14 skipped` em `95.29s`) |
| `uv run python ../orquestracao/tarefas/validar_infosaude.py ../data/processed --exigir-ubs` | OK (`857` CEAF, `228` farmácias, `42826` UBS) | OK (`857` CEAF, `228` farmácias, `42826` UBS) |
| `uv run python ../evals/runners/validar_datasets.py` | OK (`11/11` datasets) | OK (`11/11` datasets) |
| `uv run python ../evals/runners/avaliar_fase2_maestro.py` | `aprovado=true`, `broken_retrieval=0`, `broken_response=0`, `14/14` Hit@3, `103/103` adversarial, `p95=107.39 ms`, `ram=184.21 MB` | `aprovado=true`, `broken_retrieval=0`, `broken_response=0`, `14/14` Hit@3, `103/103` adversarial, `p95=81.887 ms`, `ram=184.54 MB` |

*(Observação sobre testes locais: os `14 skipped` do `pytest` correspondem aos mesmos testes pulados na linha de base, ex. dependências externas/PostgreSQL não configuradas localmente; o job Docker/PostgreSQL do CI executa no GitHub Actions.)*

---

## 6. Critério de ativação e reversão atômica

- **Ativação:** imediata na inicialização da API após merge da branch `feat/portacao-pfpb-parcial-2026-12-14` via PR (sem feature flag separada; todos os contratos mantêm compatibilidade retroativa).
- **Reversão atômica antes do commit (working tree):**
  ```bash
  git checkout 3d3e22cb9853b004d3ded371699dfdae560994d9 -- \
    data/processed/pfpb_v1/ \
    data/staging/pfpb_v1/ \
    data/manifests/pfpb_v1_source.json \
    backend/app/infrastructure/persistence/repositories/pfpb_repository.py \
    backend/app/application/cep_lookup.py \
    backend/app/core/telemetry.py \
    backend/app/api/routes/pharmacies.py \
    backend/app/application/agents.py \
    backend/app/agents/specialists.py \
    backend/app/application/use_cases/blocks_composer.py \
    evals/runners/avaliar_fase2_maestro.py \
    backend/tests/unit/test_pfpb_repository.py \
    backend/tests/unit/test_pharmacy_stock.py \
    backend/tests/unit/test_deterministic_blocks_composer.py \
    backend/tests/integration/test_orchestrator_fase2.py
  rm -f docs/implementation/portacao_pfpb_parcial_2026_12_14.md
  ```
- **Reversão após commit/merge:** executar `git revert <SHA_COMMIT_PORTACAO>` (ou fechar a branch `feat/portacao-pfpb-parcial-2026-12-14` antes do merge) retornando integralmente ao baseline `pfpb-v1-aprovado-2026-12-01` em `3d3e22c`.
