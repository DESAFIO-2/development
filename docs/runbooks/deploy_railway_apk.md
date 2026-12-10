# Deploy da API na Railway (trial) e APK do app

Responsável: MLOps. Pré-requisitos: conta na Railway e conta no Expo (expo.dev).

## Custo e limites do trial

- US$ 5 de crédito, uma vez só, válido por 30 dias. Acabou o crédito ou o prazo, os serviços param.
- Até 1 GB de RAM por serviço e 5 serviços por projeto. Os serviços **não dormem**: consomem o tempo todo.
- Medido em 30/11/2026: a API usa cerca de 120 MB de RAM depois de aquecida. API + Postgres cabem com folga; acompanhe o painel de uso.
- Volumes de conta trial são apagados 30 dias depois de o crédito acabar. Para dado de teste, tudo bem.

## 1. Projeto e Postgres

1. Na Railway: **New project → Database → PostgreSQL**. O serviço se chama `Postgres` por padrão.
2. No mesmo projeto: **+ New → GitHub Repository → `DESAFIO-2/development`**.
   - Se a organização não aparecer, o app da Railway precisa ser autorizado na organização do GitHub, o que só um admin da org consegue fazer. A alternativa é publicar da máquina com a CLI: `npm i -g @railway/cli`, `railway login`, `railway link` e, da raiz do repositório, `railway up`.
3. No serviço da API, em **Settings**:
   - **Source → Branch**: a branch a publicar (`main` depois do merge).
   - **Root Directory**: vazio (raiz do repositório). O Dockerfile copia arquivos de `backend/` e `data/`.
   - **Healthcheck Path**: `/health` (liveness do processo e do corpus em memória, evitando reinícios automáticos caso o banco oscile). Para verificar também a conectividade com o PostgreSQL, consulte `GET /ready`.
   - **Networking → Generate Domain**: gera o endereço `https://<nome>.up.railway.app`.

## 2. Variáveis da API

Em **Variables** do serviço da API:

| Variável | Valor | Por quê |
| --- | --- | --- |
| `RAILWAY_DOCKERFILE_PATH` | `backend/Dockerfile` | O Dockerfile não fica na raiz |
| `APP_ENVIRONMENT` | `producao` | Liga login obrigatório, rate limit, HSTS e esconde o `/docs` |
| `APP_DATABASE_URL` | `${{Postgres.DATABASE_URL}}` | Referência ao Postgres pela rede privada |
| `APP_AUTH_JWT_SECRET` | gerado (abaixo) | Assina os tokens |
| `APP_AUTH_CPF_PEPPER` | gerado (abaixo) | HMAC do CPF. **Trocar invalida todos os cadastros**: guarde uma cópia |
| `APP_CABECALHO_IP_CLIENTE` | `X-Real-IP` | A borda da Railway informa o IP do cliente nesse cabeçalho; sem ele, o limite de 5 logins/min vira global |
| `APP_AGENTS_PROVIDER` | `deterministic` | Sem LLM em produção até a geração ser liberada (`docs/security/owasp_llm.md`) |
| `APP_CORS_ORIGINS` | vazio | O app nativo não usa CORS; só o Expo Web usaria |
| `FASTAPI_OTEL_AUTO_CONFIGURE` | `false` | Não há coletor de traces no deploy |

Gere os dois segredos na sua máquina, um de cada vez, e cole direto no painel (não salve em arquivo nem mande em chat):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

`APP_CABECALHO_IP_CLIENTE=X-Real-IP` só é seguro porque, na Railway, a API só é alcançável pela borda deles. Não copie essa variável para outro provedor sem verificar isso.

## 3. Conferir a API no ar

Troque `API` pelo domínio gerado:

```bash
API=https://<nome>.up.railway.app
curl -s $API/health                                          # {"status":"ok",...,"environment":"producao"}
curl -s $API/ready                                           # {"status":"ok",...,"checks":{"corpus":"ok","autenticacao":"ok"}}
curl -s -o /dev/null -w "%{http_code}\n" $API/docs           # 404: docs fechados
curl -s -o /dev/null -w "%{http_code}\n" -X POST $API/api/v1/prescriptions/audit \
  -H 'Content-Type: application/json' -d '{"itens":[{"nome_digitado":"losartana"}]}'   # 401: login obrigatório
curl -sI $API/health | grep -i strict-transport              # HSTS presente
```

> **Quem consulta `/ready`:** o script `backend/tests/smoke_http.py`, o smoke autenticado em configuração de produção do `.github/workflows/backend-ci.yml` e checagens operacionais manuais após deploy/restauração de banco. Alterações na configuração do serviço na Railway permanecem sob responsabilidade da frente de deploy.

Nos logs do deploy, o aviso `FORWARDED_ALLOW_IPS no padrao` **não** deve aparecer (com `APP_CABECALHO_IP_CLIENTE` configurado ele some).

## 4. APK (EAS Build)

O plano gratuito do Expo tem até 15 builds Android, em fila de baixa prioridade (pode demorar). O resultado é um APK instalável direto no celular.

```bash
cd mobile
npx eas-cli@latest login
npx eas-cli@latest init                      # cria ou liga o projeto no Expo; depois rode `git diff app.json` e commite se mudou
npx eas-cli@latest env:set --name EXPO_PUBLIC_API_URL \
  --value https://<nome>.up.railway.app --environment preview --visibility plaintext
npx eas-cli@latest build -p android --profile preview
```

- O perfil `preview` do `eas.json` gera APK (`android.buildType: apk`) e usa o ambiente `preview` das variáveis do EAS.
- O endereço da API não fica no repositório. Se a variável faltar, o app em release recusa HTTP e mostra "Conexão insegura bloqueada".
- O identificador do app é `com.desafio2.remedia` (`android.package` no `app.json`). Ele é permanente: se mudar, o Android trata como outro app.
- Ao terminar, o EAS mostra um link. Abra no celular, baixe o APK e permita "instalar apps desconhecidos" para o navegador.

## 5. Ambiente de teste (`staging`)

O projeto na Railway tem dois ambientes, cada um com **API e Postgres próprios**:

| Ambiente Railway | API | APK (perfil EAS) | Uso |
| --- | --- | --- | --- |
| `staging` | `https://api-staging-eb7c0e30.up.railway.app` | `preview` | testes do squad, amigos e PRs recém-mesclados |
| `production` | `https://api-production-1eb1b307.up.railway.app` | `production` | entrega e uso real |

- O `staging` foi criado com `railway environment new staging --duplicate production`.
  `APP_DATABASE_URL` é a referência `${{Postgres.DATABASE_URL}}`, que em cada
  ambiente resolve para o Postgres **daquele** ambiente (a rede privada
  `postgres.railway.internal` é separada por ambiente).
- `APP_ENVIRONMENT=staging`: só `local` muda o comportamento; `staging` mantém as
  mesmas proteções da produção e aparece no `/health`.
- **Segredos próprios:** `APP_AUTH_JWT_SECRET` e `APP_AUTH_CPF_PEPPER` do staging
  **não** podem ser os da produção (sessão de teste valeria em produção e o mesmo
  CPF teria o mesmo HMAC nos dois bancos). Gere localmente e cole no painel:
  `python3 -c "import secrets; print(secrets.token_hex(32))"`.
- Fluxo: PR mesclado → `railway up --service api --environment staging --detach`
  → testar no APK `preview` → `railway up --service api --environment production --detach`.
- Custo: o staging praticamente dobra o consumo do trial. Sem testes em andamento,
  desligue com `railway down --service api --environment staging --yes` (o Postgres
  e os dados do staging ficam).
- APKs: `npx eas-cli build -p android --profile preview` (staging) ou
  `--profile production` (produção). Cada perfil lê o `EXPO_PUBLIC_API_URL` do
  ambiente EAS de mesmo nome.

## 6. Métricas operacionais e canário

- `GET /api/v1/observability/metrics` (latência, uso do LLM, quedas para o
  determinístico, frescor dos dados) exige login **e**, fora do local, o cabeçalho
  `X-Observabilidade-Token` igual a `APP_OBSERVABILIDADE_TOKEN`. Sem a variável a rota
  responde 404: o login sozinho não basta porque o cadastro é aberto.
- O canário (`evals/runners/canario_producao.py`) usa **uma conta reservada**, criada uma
  vez pela equipe, e lê `CANARIO_CPF` e `CANARIO_SENHA` do ambiente. Ele nunca cria
  conta: criar contas com CPF aleatório em produção pode ocupar o CPF de uma pessoa real.
  Ao final, o escopo de IA externa da conta volta a desligado.

## Antes de mostrar para usuários (Semana 7)

Os controles de privacidade nas notificações (A04) e o registro/termo LGPD (A05/F05) com preferências reais e fontes no chat foram implementados no código (`main`), restando validação nativa no APK final em aparelho Android físico (incluindo testes de segundo plano, reinício, adiamentos e bloqueio), além da confirmação final de segurança e integrações conforme o corte da release. Até lá, use apenas dados sintéticos.
