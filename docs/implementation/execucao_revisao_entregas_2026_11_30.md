# Execução da revisão das entregas — 30/11/2026

## Base e preservação

Origem: `https://github.com/DESAFIO-2/development`, main
`ccaad4fa145d539e32b84703d3d0f5c91d4f5997`, reconferida por fetch.
Destino local: `fix/revisao-entregas-semana6`, criada da main para executar o plano.
Checkout anterior `fix/seguranca-pos-strix` em `10130cd` preservado; os dois planos
não rastreados foram mantidos. Sem commit, push, merge, deploy ou contato com terceiros.

Registro de portação: nenhuma importação entre repositórios. Adaptados módulos
existentes de cofre, alarmes e smoke; referenciados os PRs/CI abaixo. Features de
provedor, áudio, localização e dados dos colegas não foram reimplementadas.

## Revisão das entregas já incorporadas

Consulta GitHub confirmou os quatro PRs mergeados. Os workflows abaixo estavam
concluídos com `success` nos heads informados; não é evidência de APK/Railway nem
da candidata local. O conector consulta a primeira página de runs de PR.

| Entrega | Head revisado | CI observado / limite |
| --- | --- | --- |
| [#47 OWASP LLM](https://github.com/DESAFIO-2/development/pull/47) | `603cbdb77f6d9ea2f2ccefafb9a7b5c7e98126e9` | backend, mobile, security, guardrail, rag-evaluation, infosaude-stock-sync aprovados. Política/PII não substituem consentimento ou holdout cego. |
| [#56 Airflow](https://github.com/DESAFIO-2/development/pull/56) | `f35e6ee6ab85c75dbb216f1c6fd06f07b27fbdc7` | [orquestração](https://github.com/DESAFIO-2/development/actions/runs/46413726233) e security aprovados. Workflow contém DagBag, `dags test` e checagem de state=success; artefatos não foram baixados/reavaliados nesta rodada. |
| [#57 Deploy](https://github.com/DESAFIO-2/development/pull/57) | `ac3498dce849207d2f1b8a031d35decc20d325b0` | backend, mobile, security, orquestração e rag-evaluation aprovados. Rede/IP real, variáveis e URL do Railway ainda não conferidos. |
| [#58 App sem mocks](https://github.com/DESAFIO-2/development/pull/58) | `c568c15d43d5468a86b49523e04cda75e709f414` | mobile e security aprovados. Cofre/notificações receberam regressões adicionais nesta candidata. |

Airflow: DAG mantém publicação com `infosaude-stock-sync`; Compose monta código
somente leitura e diretórios de relatórios com escrita. Encontrada regressão de
fixação de Actions: workflow novo usava tags móveis. Corrigido reutilizando os
mesmos SHAs já empregados em `security.yml`; não houve atualização de versão.

## Problemas reproduzidos e correções

Decisão de persistência/lifecycle registrada no [ADR 0011](../adr/0011_cofre_privacidade_alarmes.md).

### Cofre local

Testes executam o módulo TypeScript real com SecureStore simulado. Na base
`ccaad4f`, uma escrita interrompida deixava um pedaço da geração inativa após
exclusão/reinício. Uma leitura iniciada durante gravação também podia observar
a versão anterior enquanto a operação seguinte já estava em curso.

- Contagem por geração é persistida **antes** dos pedaços; exclusão limpa a e b.
- Limpeza mantém metadado até completar, para permitir retomada após falha.
- Leituras compartilham a fila de gravação/exclusão, impedindo interleaving dentro
  do processo. Contrato e formato de ponteiro existentes preservados.
- Compatibilidade legada: usa contagem do cabeçalho ou sequência de pedaços da
  geração sem metadado. Restos de versões antigas com lacunas arbitrárias não
  podem ser enumerados pelo SecureStore; não prometemos recuperação/exclusão
  universal desses restos. Teste de migração em aparelho continua obrigatório.
- Web continua com Map em memória, sem persistência após recarregar.

### Alarmes e A04

Reproduzido nome/dose em payload de notificação na base. Candidata usa título e
corpo genéricos e mantém somente ID opaco para ação; não usa nome como fallback.
Canal Android v2 privado substitui o antigo. Na inicialização são cancelados
agendamentos e notificações já exibidas desta aplicação; a conta autenticada
reagenda sua lista. Operações de agenda/limpeza são serializadas, e encerramento
local/sessão não carregada solicita cancelamento de diários, testes e adiamentos.

Consequência deliberada: notificações de teste/adiamento antigas são descartadas
ao reiniciar; diários dependem do carregamento da conta para reagendar. Erro nativo
de cancelamento gera aviso e não deve impedir logout. A04 só pode ser encerrado
depois de novo APK e testes de atualização, lockscreen, logout e wearable aplicável.
O APK já enviado ao Samuel **não contém automaticamente estas correções**.

### Smoke HTTP

O runner existente ganhou `--authenticated`, lendo `SMOKE_BEARER_TOKEN` do ambiente.
Não recebe segredo em argv, exige HTTPS fora de loopback, recusa URL com credenciais,
caminho/query e não segue redirecionamentos. JSON e multipart enviam Bearer.
Não cria contas remotas automaticamente, não aumenta limites e não executa pentest.

Exemplo após configurar token de conta sintética no ambiente por meio seguro:

```powershell
uv run --project backend python backend/tests/smoke_http.py --base-url https://DOMINIO-VALIDADO --authenticated
Remove-Item Env:SMOKE_BEARER_TOKEN
```

Nunca salvar o token em `.env` versionado ou relatório. Remover a variável também
em caso de falha. O comando só deve apontar ao alvo da janela de teste acordada.

## Validação local

- Baseline direcionada backend: **277 aprovados** (segurança + autenticação), antes das alterações.
- Regressões mobile sobre módulos extraídos de `ccaad4f`: **3 falharam**;
  sobre a candidata: **3 passaram**. Incluem interrupção/reinício/exclusão,
  leitura coordenada, isolamento entre contas e payload/canal/limpeza de alarmes.
- `npm run test:security` adicionado ao CI mobile. Não é validação nativa de Android/iOS.
- TypeScript `npx tsc --noEmit` e Expo ESLint passaram.
- Smoke unitário: **5 aprovados**, incluindo alvo inseguro, Bearer JSON/multipart e política de redirect.
- Smoke HTTP real em loopback com auth obrigatória: anônimo 401, cadastro sintético,
  autocomplete, farmácias, estoque, sete auditorias, dois grafos, PDF multimodal,
  logout e refresh recusado depois de sair. Processo encerrado ao terminar.
- Mypy: **172 arquivos**, sem erro. Ruff/formatação aprovados após formatação dos arquivos novos.
- Sete datasets íntegros; smoke sintético Semana 3 com zero pares inválidos,
  RAGAS/factualidade **NÃO AVALIADOS**.
- Suite ampla final: **780 aprovados, 13 skips e 1 desmarcado** em 136,82 s.
  Comando: `uv run pytest -q --tb=short -k 'not test_make_holdout_aplica_limite_e_avaliacao_segue_coleta'` no backend.
  Doze casos PostgreSQL dependem de DSN; o outro skip é o rollback PostgreSQL
  parametrizado em memória. O desmarcado depende de GNU Make ausente neste Windows.

Não foram usados modelos, Docker/Airflow local, credenciais Railway compartilhadas
ou dados reais. Dependências mobile foram instaladas pelo lock, sem scripts de instalação.

Também corrigido o toast de recuperação de senha: a tela agora informa que a função
está indisponível, sem afirmar envio de SMS que não ocorreu. Não foi implementado
canal de recuperação nem tomada a tarefa de frontend dos demais integrantes.

## Pendências e responsáveis

| Item | Quem / condição |
| --- | --- |
| URL e janela Railway, deployment/SHA, build EAS/SHA | Tayrine/Samuel; sonda `GET https://app-dd893c270353ca9f.up.railway.app/health` em `30/11` retornou **HTTP 404 (`Application not found`)** da borda Railway, e o link do painel `railway.com` exige login autenticado (`LOGIN_REQUIRED`). Sem API no ar, testes autenticados remotos permanecem bloqueados. Android físico confirmado; cabo não é necessário para teste manual. |
| Timeout 5 min x alarmes (`app-state.tsx`) | **Corrigido na candidata em `01/12/2026`:** `deveCancelarAlarmesQuandoDescarregado(sessaoVerificada, sessaoSalva)` (`alarms.ts` + `auth.ts` + `app-state.tsx`) preserva alarmes diários durante bloqueio de 5 min em segundo plano. Validação em aparelho exige novo APK. |
| A04 no aparelho | Samuel + Tayrine, novo APK e atualização sobre versão anterior; testar lockscreen e logout/conta B. |
| A05 | **Implementado e testado na candidata em `01/12/2026`:** consentimento versionado (`VERSAO_TERMO_LGPD = "2026-12-01-v1"`), timestamps, escopo opcional de IA externa, rotas `GET`/`PUT /api/v1/auth/consentimento` com validação booleana estrita, colunas no Postgres e revisão/revogação em `Perfil` (com retrocompatibilidade de `POST /cadastro` sem campo opcional). Aprovação formal do texto pelo squad permanece. |
| Confiança em X-Real-IP | Teste na borda e rede efetiva quando Railway estiver no ar; código aceitar header não prova spoofing público. |
| Manifestos no startup | Proprietário de dados + Samuel: definir artefatos cobertos/promoção antes de impor gate; continua pendente. |
| PostgreSQL/Docker/Airflow/DAST nesta candidata | **Validado no MacBook em `01/12/2026`:** Postgres real (`25 passed, 1 skipped` — os 13 casos `[postgres]` aprovaram), Docker build + `smoke_http.py` (local e `producao --authenticated` com `/docs`/`/openapi.json` 404, HSTS e consentimento), Airflow 3.4 Compose + DAG `remedia_dados_avaliacao` (`state=success` nas 7 tarefas) e `make dast` (ZAP 119 PASS, Schemathesis 1323 casos em 14/14 operações, saída 0). Falta apenas conferir CI remoto do PR #59 após push. |
| Strix | Receber relatório sanitizado; reteste em ambiente autorizado. Não rodado em `make strix-local` nesta rodada (`qwen3-vl`/provedor pago `STRIX_LLM` não configurados; escopo de ataque/deploy com Tayrine e triagem pós-teste com Samuel). |
| Provedor, ElevenLabs, GPS e telas opcionais | Donos originais; decisão de escopo em 04/12. Sem novas abstrações vazias. |
| Repositórios irmãos / architecture | Conferência e portação dos modelos/documentos ainda pendentes; nenhuma alteração externa. |
| Dependabot | Triagem de advisories ainda pendente; não classificar tudo como P2 sem análise. |

## Reversão e aceite

Plano operacional completo para execução na máquina forte em `01/12/2026`: [plano MacBook 01/12](../runbooks/validacao_macbook_2026_12_01.md).

Sem migração de banco, mudança de corpus ou modelo. Alterações locais podem ser
revertidas seletivamente ao SHA de origem após preservar outros trabalhos. Reverter
cofre/alarmes restaura as falhas conhecidas; metadados novos não devem ser apagados
manualmente se houver dados reais. Atualizar app exige novo build, sem misturar a
evidência do APK antigo com a candidata. Antes de commit/push, revisar o diff e os
arquivos não rastreados; antes de promover, revisão humana do squad e gates nativos/deploy.

## Atualização MacBook — 01/12/2026 (branch `fix/revisao-entregas-semana6`, PR #59)

- **Sincronização Git/PR:** PR [#59](https://github.com/DESAFIO-2/development/pull/59) aberto (`fix/revisao-entregas-semana6 -> main`); PR #41 encerrado como superado.
- **Sonda Railway (`01/12/2026`):** `GET https://app-dd893c270353ca9f.up.railway.app/health` permaneceu em `HTTP 404` (`Application not found`); testes autenticados remotos permanecem bloqueados até a equipe restabelecer o serviço.
- **Correções pré-APK + DAST:**
  - `5 min` em segundo plano (`mobile/src/utils/alarms.ts`, `state/auth.ts`, `state/app-state.tsx`) preserva alarmes diários genéricos enquanto a sessão salva continua ativa.
  - Consentimento LGPD `A05` (`VERSAO_TERMO_LGPD = "2026-12-01-v1"`) completo no domínio, repositório Memória/PostgreSQL, rotas autenticadas `GET`/`PUT /api/v1/auth/consentimento`, `cadastro.tsx` e `perfil.tsx`, sem armazenar PII/texto clínico no servidor.
  - Achados do `make dast` corrigidos antes do push: `http_exception_com_allow_completo` + `"PUT"` em `CORSMiddleware` (`backend/app/main.py`, corrigindo `ST205`) e validação booleana estrita nos DTOs de consentimento (`ST201`).
- **Validações executadas no MacBook após edição final de código:**
  - `make format && make lint`: Ruff/Mypy limpos (`172` arquivos sem erros).
  - `make test` (sem DSN): **785 aprovados, 14 skips** (`24,20 s`); os 14 skips são 13 casos `[postgres]` + 1 rollback exclusivo Postgres no parâmetro `memoria`.
  - `make db-up` + `APP_TESTE_DATABASE_URL=... make test-db` (Postgres 17.6): **25 aprovados, 1 skip** (`0,39 s`), sendo **13/13 `[postgres]` aprovados** e o único skip o teste de rollback específico de PostgreSQL executado no fixture `memoria`.
  - `make airflow-test`: **9 aprovados** (`0,85 s`).
  - `mobile/`: `npm ci --ignore-scripts`, `npx tsc --noEmit`, `npx eslint src`, `npm audit --omit=dev --audit-level=high` e `npm run test:security` (**3 aprovados, 0 falhas**). Atualizado `cross-spawn` (`7.0.6 -> 7.1.2` em `mobile/package-lock.json`) para sanar a CVE crítica `GHSA-ghv9-86vm-4v8m` que bloqueava o job `dependencias-mobile` sem rebaixar o Expo SDK.
  - `make dast`: OWASP ZAP **119 PASS / 0 FAIL / 0 WARN** (código `0`) e Schemathesis **1.323 casos aprovados em 14/14 operações** (código `0`).
  - `bandit` (`17.186` LoC, 0 achados médio/alto) e `semgrep` (`115` regras em `123` arquivos, 0 achados bloqueantes).
  - Container `backend/Dockerfile`: `smoke_http.py` aprovado tanto no modo local (`127.0.0.1:18000`) quanto no modo `APP_ENVIRONMENT=producao` conectado ao Postgres com `--authenticated` (`127.0.0.1:18001`), `/docs` e `/openapi.json` retornando `404`, HSTS ativo, `X-Request-ID` gerado pelo servidor, `GET`/`PUT /api/v1/auth/consentimento` validados e logs sem PII/query string.
  - Airflow 3.4 (`make airflow-up` / `make airflow-rodar` / `make airflow-down`): DAG `remedia_dados_avaliacao` concluída com **`state=success`** nas 7 tarefas e snapshots públicos gravados somente em `output/airflow/20261201T113506/infosaude/`, sem alterar `data/processed/`.
  - Avaliações determinísticas de IA e segurança: `make eval`, `make eval-pii`, injeção (`app.seguranca.injecao:deve_bloquear`), `make benchmark` (`22` casos), `make compare-smoke`, `make seguranca-smoke`, `make eval-test` (**4 aprovados**) e `avaliar_multimodal.py --synthetic-smoke` (em pasta de execução datada; o diretório padrão antigo possuía `manifesto.json` de SHA anterior e foi preservado pelo `bind_manifest`).
  - **STT real (`faster-whisper` modelo `small`, `STT_MODEL=small make stt-modelo`):** latência dentro da meta (`p95_com_voz_ms = 1861,29 ms <= 8000 ms`, `rnf04_p95_8000ms = APROVADO`), porém **`funcional_e_lgpd = REPROVADO`** (`cobertura_media_palavras_stt = 0.6603`): `audio_voz_losartana.wav` foi transcrito como `"Preciso retirar-los artão na 50mg em Isselândia."`, reprovando as etapas 1 e 2 de confirmação de medicamento. Resultado empírico preservado sem substituição por smoke sintético.
