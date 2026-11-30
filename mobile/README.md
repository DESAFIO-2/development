# RemedIA — Base Mobile (`mobile/`)

Base React Native (**Expo SDK 58 + NativeWind + TypeScript**) portado do repositório `DESAFIO-2/Front-End-` para integração oficial com o backend FastAPI de `development/backend/` (ADR 0002).

## Estado Atual (Pronto para Handoff ao Especialista de Front-End)

- **Interface, navegação e design system prontos:** telas `(auth)/login`, `(auth)/cadastro`, `(tabs)/inicio`, `(tabs)/farmacias`, `(tabs)/remedios`, `(tabs)/receitas`, `(tabs)/zelo`, `notificacoes`, `perfil`, `alerta-pulseira` e notificações locais (`expo-notifications`).
- **Cliente HTTP tipado pronto em [`src/services/api.ts`](src/services/api.ts):** contratos 100% alinhados ao OpenAPI real de `backend/app/api/`:
  - `checkHealth` (`GET /health`)
  - `autocompleteMedications` (`GET /api/v1/medications/autocomplete` — incluindo `via_retirada` e `exige_lme`)
  - `auditPrescription` (`POST /api/v1/prescriptions/audit`)
  - `orchestrateAgents` (`POST /api/v1/agents/orchestrate` — recomendado para o chat RemedIA)
  - `orchestrateMultimodal` (`POST /api/v1/agents/multimodal` — upload em memória de PDF digital + áudio + `confirmado_pelo_usuario`)
  - `fetchNearbyPharmacies` (`GET /api/v1/pharmacies/nearby`)
  - `fetchCeafStock` (`GET /api/v1/ceaf-stock` — Alto Custo CEAF com `stale_warning` > 48 h e `cobertura_ubs_disponivel: false`)
- **Sem dados de exemplo:** `src/data/mock.ts` foi removido. Todo usuário começa vazio e cadastra os próprios remédios, receitas e consultas (`novo-remedio`, `nova-receita`, `nova-consulta`). Esses dados ficam só no aparelho, cifrados no SecureStore, num cofre por CPF (`services/sessao.ts`, `cofre`). A bateria interativa E2E de UI continua com a frente de **Front-End**.

## Mapa de Integração para o Especialista de Front-End

### Candidata de revisão de 30/11

`npm run test:security` executa regressões do cofre e dos alarmes com fronteiras
nativas simuladas; não substitui teste no Android. O CI mobile roda essa bateria.
O cofre agora serializa leitura/escrita/exclusão e registra contagem de ambas as
gerações antes de gravar pedaços, permitindo limpar uma escrita interrompida.

As garantias de persistência cifrada acima são do app **nativo**. No Expo Web,
sessão e cofre ficam somente em RAM e desaparecem ao recarregar a página.

Alarmes da candidata usam canal Android v2 privado e texto genérico (inclusive
no payload), sem nome/dose. Inicialização limpa notificações antigas e a conta
carregada reagenda seus diários; encerramento local cancela também testes e
adiamentos. Atualização sobre APK anterior precisa de validação no aparelho.
Não declarar A04 encerrado só porque a suíte simulada passou. Recuperação de senha
agora informa indisponibilidade em vez de afirmar envio de SMS inexistente.

Roteiro: [teste Android de Samuel](../docs/runbooks/teste_android_samuel.md).

1. **`(tabs)/receitas.tsx`:**
   - Usar `autocompleteMedications` ao digitar itens da receita.
   - Para receita digital em PDF (`expo-document-picker` no nativo / `<input type="file">` na web), enviar via `orchestrateMultimodal`.
   - **Regra obrigatória (`requer_confirmacao_usuario`):** se a resposta retornar `requer_confirmacao_usuario === true`, exibir `candidatos_extraidos` + `opcoes_autocomplete` para o cidadão confirmar/selecionar antes de reenviar `confirmado_pelo_usuario: true` e `itens`.
   - Manter foto/câmera apenas na Carteira Digital local (ADR 0002 — nunca enviar foto de receita manuscrita para OCR).
2. **`(tabs)/zelo.tsx`:**
   - Chat por texto via `orchestrateAgents` (modelo **100% stateless**: reenviar `itens`, `regiao_administrativa` e `pergunta_adicional`; histórico de conversa fica no `app-state.tsx`), renderizando `card`, `resposta_adicional` (quando houver gerador LLM ativo) e `citacoes`.
   - Áudio de voz via `orchestrateMultimodal` (`audioFile` / `audioBlob`), tratando bloqueios clínicos (`BLOQUEADO` -> SAMU 192 / UPA 24h) e abstinência (`NAO_PADRONIZADO`).
3. **`(tabs)/farmacias.tsx`:**
   - Consumir `fetchNearbyPharmacies` (por `ra` ou `lat`/`lng` quando GPS permitido) e `fetchCeafStock`.
   - Exibir `items[].updated_at` e `items[].stale_warning` em cada resultado; data nula significa desconhecida. O alerta cobre data antiga (> 48 h), ausente, inválida ou futura. O resumo agrega todos os resultados filtrados, inclusive além da página; não representa a data mais recente do painel. `synced_at_utc` é a coleta, não a atualização da posição. Exibir `aviso_cobertura`: o snapshot cobre **somente Farmácias de Alto Custo (CEAF-DF)**, não estoque UBS.

## Como Rodar Localmente

Requisitos: **Node 22.13+**, `npm` e o backend FastAPI rodando na raiz (`make run-api`, com `APP_CORS_ORIGINS` já liberando `localhost:8081` e `127.0.0.1:8081` para Expo Web).

```bash
cd mobile
cp .env.example .env
npm install
npx expo start
```

Checagens estáticas:

```bash
cd mobile
npx tsc --noEmit
npx eslint src
```

## Inventário: real × simulado (verificado no código em 30/11/2026)

Levantado por leitura e busca no código de `mobile/src`; não foi executado em aparelho
nem contra uma API implantada. Serve para a Tayrine distinguir o que já fala com o
backend do que ainda é demonstração. Atualize esta tabela a cada tela integrada.

| Tela / fluxo | Estado | Evidência e pendência |
| --- | --- | --- |
| Cadastro, login, renovação de sessão e sair | **Real** (API `/api/v1/auth/*`) | `state/auth.ts` chama `cadastrarConta`, `entrarConta`, `renovarSessao`, `sairConta`. |
| Biometria e bloqueio por inatividade | Local do aparelho | `state/auth.ts`; não depende da API. |
| Perfil | Local do aparelho | Guardado no cadastro num cofre por CPF. Em aparelho novo, entra só com o CPF e os campos vazios (sem pessoa fictícia). |
| "Esqueci minha senha" | **Simulado** | `login.tsx` exibe "Enviamos um código..." sem enviar nada; deve ficar indisponível. |
| Entrar com gov.br | Indisponível | `login.tsx` mostra aviso "em breve". |
| Remédios, doses e alarmes | Local do aparelho | Cadastro em `novo-remedio.tsx` (sugestões por `autocompleteMedications`). Alarme diário por remédio (`sincronizarAlarmesDiarios`), doses do dia zeradas na virada, estoque descontado a cada dose. |
| Início (remédios de hoje, renovação, agenda) | Local do aparelho | Tudo calculado dos dados do usuário (`state/dados.ts`). "Remédio em Casa" ainda é só um aviso de "em breve". |
| Receitas | Local do aparelho | Cadastro em `nova-receita.tsx`; status (válida, vencendo em até 7 dias, vencida) calculado pela validade. `orchestrateMultimodal` (PDF) ainda não é chamado. |
| Consultas e exames | Local do aparelho | Cadastro em `nova-consulta.tsx`; aviso no dia e na véspera. |
| Farmácias | **Real** (API) | `fetchNearbyPharmacies` pela região da UBS do usuário ou todo o DF, com busca. `fetchCeafStock` ainda não é chamado. |
| RemedIA (chat) | **Real** (API) | `orchestrateAgents` só com `pergunta_adicional` e a região. Sem histórico enviado. Voz ainda não. |
| Notificações | Local do aparelho | Calculadas na hora: dose atrasada, estoque baixo, receita vencendo, consulta hoje ou amanhã. |

Funções de `services/api.ts` sem nenhuma tela consumidora: `checkHealth`,
`auditPrescription`, `orchestrateMultimodal`, `fetchCeafStock`.
