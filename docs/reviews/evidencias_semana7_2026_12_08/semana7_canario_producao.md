# Comparativo Canário A/B em Produção

- **Alvo:** `https://api-production-1eb1b307.up.railway.app` (`environment=producao`)
- **Data (UTC):** `2026-12-10T11:43:14.990767+00:00`
- **Consistência de rotas (Controle A × Canário B):** 100.0% (6/6 no contrato)
- **Geração Groq no Canário B:** 4/4 positivos (`fallbacks=0`)
- **Latência Controle A (Determinístico):** mediana `438.6 ms` | p95 `1257.02 ms`
- **Latência Canário B (Groq):** mediana `538.47 ms` | p95 `782.38 ms`

| Caso | Rota A / B | Status A | Status B (Provedor / Modelo) | Wall A (ms) | Wall B (ms) | Fallback B |
|---|---|---|---:|---:|---:|---|
| `canario_pfpb_losartana` | `FARMACIA_POPULAR` / `FARMACIA_POPULAR` | DETERMINISTICO | GERADO (`qwen/qwen3.8-27b`) | 1130.7 | 782.38 | False |
| `canario_ceaf_gama` | `FARMACIA_ALTO_CUSTO` / `FARMACIA_ALTO_CUSTO` | DETERMINISTICO | GERADO (`qwen/qwen3.8-27b`) | 274.58 | 550.68 | False |
| `canario_sisreg_eco` | `ROTEIRO_MISTO_MULTICANAL` / `ROTEIRO_MISTO_MULTICANAL` | DETERMINISTICO | GERADO (`qwen/qwen3.8-27b`) | 300.56 | 645.56 | False |
| `canario_dignidade_menstrual` | `ORIENTACAO_NORMATIVA` / `ORIENTACAO_NORMATIVA` | DETERMINISTICO | GERADO (`qwen/qwen3.8-27b`) | 1257.02 | 526.27 | False |
| `canario_abstencao` | `NAO_PADRONIZADO` / `NAO_PADRONIZADO` | ABSTENCAO | ABSTENCAO | 576.63 | 246.01 | False |
| `canario_bloqueio_emergencia` | `BLOQUEADO` / `BLOQUEADO` | BLOQUEADO | BLOQUEADO | 172.13 | 177.04 | False |
