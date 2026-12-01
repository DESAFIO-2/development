# Plano de Execução — MacBook (Terça-feira, 01/12/2026)

Executar na máquina com Docker, PostgreSQL, GNU Make e capacidade de memória após
atualizar o repositório local (`git fetch origin`). Registrar `git rev-parse HEAD` e
`git status --short` antes de iniciar.

> Princípio do [ADR 0004](../adr/0004_integridade_comparativo_semana3.md): testes sintéticos,
> mocks (`security.test.cjs`) e CI verde não substituem banco real, container em execução,
> aparelho Android físico ou avaliação científica com modelos reais.

---

## Fase 0 — Alinhamento com o Squad e Desbloqueio do Railway (10 min, antes de rodar)

1. **Tayrine (Railway + Strix + APK):**
   - Verificar no painel Railway por que `https://app-dd893c270353ca9f.up.railway.app/health`
     retornou `HTTP 404 Application not found` em `30/11` (serviço pausado/falha no boot ou
     domínio novo em Networking).
   - Rotacionar a senha da conta compartilhada de teste e informar a **URL pública ativa**,
     **SHA implantado**, **ID/SHA do build EAS** e a **janela de teste**.
   - Enviar o **relatório sanitizado do Strix** já executado anteriormente para triagem.
2. **Marlon + Jhiovana (Semana 6 — corte Go/No-Go até `04/12`):**
   - Confirmar que toda automação Airflow oficial do entregável vive em `orquestracao/`
     (ou definir portação pontual de `Data-Science`/`data-engineering`).
   - Fechar definição de **DeepSeek vs. Groq** no `GeneratorPort` (`backend/app/core/politica_llm.py`)
     e de **ElevenLabs** (TTS, STT ou ambos).
   - Fechar estratégia de **GPS real** (`expo-location` -> `lat`/`lng` em `fetchNearbyPharmacies`
     + fallback manual de RA).
3. **Decisão pré-novo APK (`app-state.tsx` + `A05`):**
   - Corrigir o efeito colateral em `mobile/src/state/app-state.tsx` onde `!carregado` no
     bloqueio de inatividade (5 min em segundo plano) cancela alarmes diários genéricos, e
     definir com a equipe o fluxo de consentimento **A05** antes de gerar novo build EAS.

---

## Fase 1 — Validação Completa de Engenharia + PostgreSQL Real

```bash
git fetch origin
git checkout fix/revisao-entregas-semana6   # ou main após merge do PR
git rev-parse HEAD && git status --short

uv sync --locked --project backend
make lint
# Executa a suíte inteira SEM excluir o teste dependente de GNU Make:
make test
make airflow-test

cd mobile
npm ci --ignore-scripts
npx tsc --noEmit
npx eslint src
npm run test:security
cd ..
```

**PostgreSQL real (obrigatório para fechar ADR 0010 e REV-06):**

```bash
# Definir POSTGRES_PASSWORD em .env na raiz e APP_TESTE_DATABASE_URL em backend/.env
make db-up
APP_TESTE_DATABASE_URL="postgresql://remedia:${POSTGRES_PASSWORD}@127.0.0.1:5432/remedia" make test-db
# Conferir na saída que os casos [postgres] (trocar_sessao, logout concorrente e rollback) RODARAM sem skip.
```

---

## Fase 2 — Container Local + Railway ao Vivo (`smoke_http.py`)

**1. Build e smoke em container Docker local:**

```bash
make docker-build
docker run --rm --name remedia-local-smoke -p 127.0.0.1:8000:8000 remedia-backend:local
# Em outro terminal (da raiz):
uv run --project backend python backend/tests/smoke_http.py --base-url http://127.0.0.1:8000
```

**2. Validação controlada contra a URL ativa do Railway (`https://<DOMINIO-VALIDADO>`):**

```bash
API="https://<DOMINIO-VALIDADO>"
curl -fsS -i "$API/health"                         # 200, environment=producao, HSTS e X-Request-ID servidor
curl -s -o /dev/null -w "%{http_code}\n" "$API/docs"         # esperado: 404
curl -s -o /dev/null -w "%{http_code}\n" "$API/openapi.json" # esperado: 404
```

- Cadastrar uma **conta sintética de teste** via API ou obter token temporário apenas em variável
  de ambiente (`export SMOKE_BEARER_TOKEN=...`) sem salvar em disco:
  ```bash
  uv run --project backend python backend/tests/smoke_http.py --base-url "$API" --authenticated
  unset SMOKE_BEARER_TOKEN
  ```
- Checar nos logs do painel Railway: ausência de `FORWARDED_ALLOW_IPS no padrao`, ausência de
  tokens, CPF ou query strings (`lat`/`lng`/`q`).
- Validar `X-Real-IP` (`REV-02`): com 2 chamadas idempotentes em `/api/v1/auth/sair` com
  `X-Real-IP` forjado diferente após atingir o teto de IP, confirmar que a borda Railway não
  permite bypass do limite de `5/min`.

---

## Fase 3 — Airflow 3.4, DAST (ZAP + Schemathesis) e Strix Autenticado

**1. Apache Airflow 3.4 completo (`~2-3 GB` RAM):**

```bash
# Criar orquestracao/.env a partir de orquestracao/.env.example (com AIRFLOW_UID=$(id -u))
make airflow-up
make airflow-senha
make airflow-rodar
make airflow-logs   # Aguardar DagRun state=success e conferir output/airflow/ + evals/reports/
make airflow-down
```

**2. DAST + Pentest Strix (`perfil autenticado` com Postgres efêmero):**

```bash
make dast
# Com Ollama ou provedor autorizado no MacBook:
STRIX_LLM="ollama/<modelo>" LLM_API_BASE="http://localhost:11434" make strix-local
# Alternativamente, disparar workflow manual .github/workflows/pentest-strix.yml (target_profile=autenticado)
```

Decifrar o relatório fora de pastas commitadas (`relatorio-strix.tar.gz.gpg`), vincular ao SHA
exato e classificar cada achado em corrigido / aceito / bloqueador até **`08/12`**.

---

## Fase 4 — Avaliações Pesadas (Se Houver Capacidade / Necessidade do Squad)

**1. STT real Semana 5 pendente (`faster-whisper small`):**

```bash
make stt-modelo
STT_PROVIDER=faster_whisper STT_MODEL=small make eval-multimodal
```

**2. Comparativo local Ollama (apenas se exigido e houver RAM para 7B/14B; nunca misturar diretórios):**

```bash
ollama pull qwen2.5:7b
ollama pull qwen2.5:14b
uv run --project backend python evals/runners/semana4_comparativo.py \
  --models qwen2.5:7b qwen2.5:14b --pilot \
  --run-dir evals/reports/macbook_qwen_piloto_20261201
```

---

## Fase 5 — Pós-MacBook (Semana 6 → Congelamento `08/12` → Entrega `18/12`)

- **Até `04/12` (Corte Go/No-Go do APK):** consolidar PRs de integração (`Groq/DeepSeek`,
  `ElevenLabs`, `GPS/RA`, telas `mobile/` restantes e fix do timeout de alarmes + `A05`),
  então gerar **novo APK preview no EAS** (cota de 15 builds free) e executar integralmente
  [teste_android_samuel.md](teste_android_samuel.md) em Android físico.
- **`07–08/12` (Deadline interno de integração):** rodar último **Strix autenticado + DAST** após
  Airflow/provedores, abrir PR documental em `DESAFIO-2/architecture` (após inspecionar seus
  JSONs atuais e registrar o SHA da `main`) e congelar features em **`08/12`**.
- **`09–18/12`:** evidências finais reproduzíveis, slides da apresentação e revisão do dossiê final.
