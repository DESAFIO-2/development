# Integração da Semana 6 — ponto de entrada para o squad

Este guia descreve a candidata pós-Strix. Não certifica deploy ou entregas futuras.
O [registro de execução](../implementation/execucao_pos_strix_2026_11_28.md) distingue
validação local, pendência de infraestrutura e tarefas dos responsáveis.

## Como localizar a implementação

| Necessidade | Ponto de entrada |
| --- | --- |
| Composição de dependências | `backend/app/container.py` |
| Contratos de geração | `backend/app/application/agents.py` e `backend/app/infrastructure/llm/` |
| Grafo, agentes e transições | [Guia dos agentes](../architecture/agentes_semana4.md), `backend/app/agents/orchestrator.py` |
| Multimodalidade | [ADR 0008](../adr/0008_pipeline_multimodal_semana5.md), `backend/app/application/multimodal.py` |
| Auth HTTP e caso de uso | `backend/app/api/autenticacao.py`, `backend/app/application/autenticacao.py` |
| Contrato/persistência de estoque | `backend/app/application/pharmacy_stock.py`, adaptador `pharmacy_stock_repository.py` |
| Ingestão e publicação existentes | `backend/app/ingestion/`, `.github/workflows/infosaude-stock-sync.yml` |
| Cliente e sessão do app | `mobile/src/services/api.ts`, `mobile/src/state/auth.ts`, `mobile/src/services/sessao.ts` |
| Segurança e configuração | [Autenticação](../security/autenticacao.md), [Strix](../security/pentest_strix.md) |

API → aplicação → portas; adaptadores implementam as portas. Não importar SDK de
provedor no domínio nem pôr DAGs no atendimento HTTP. Não criar outro contrato
de geração sem comparar o existente.

## Agentes realmente existentes

São quatro nós coordenados pelo LangGraph, não quatro processos autônomos:

1. `triagem`: inspeciona entrada e desidentifica; bloqueio segue direto à síntese.
2. `auditor_farmaceutico`: produz decisão administrativa estruturada, ligada ao catálogo/evidências.
3. `consultor_normativo`: recupera contexto lexical para a pergunta administrativa.
4. `sintetizador_cidadao`: aguarda os ramos permitidos, consolida e valida a saída;
   geração é opcional via porta, com origem e falhas explícitas.

O guia existente detalha entradas, saídas, ferramentas, citações e execução.
Não há memória conversacional persistente no grafo. Auth/sessão do aplicativo
não equivale a memória de agente. O site de arquitetura não participa do runtime.

## Trabalho por responsável

| Responsável | Contrato a preservar e aceite |
| --- | --- |
| Marlon | Provedores: `GeneratorPort`, timeout/erro/origem por resposta; confirmar TTS/STT antes de ElevenLabs. Airflow: consumir contrato de ingestão e publicação, sem reescrever regras de negócio. |
| Jhiovana | Localização: lat/lng juntos, permissão negada com fallback manual; distância até unidade não define cobertura territorial. Apoiar idempotência do pipeline. |
| Tayrine | Perfil inexistente não deve virar pessoa fictícia; funcionalidades simuladas devem ficar identificadas/indisponíveis. Validar web/nativo, deploy e pentest nos cenários descritos abaixo. |
| Mickeias | Revisar mudanças estruturais e atualizar site mediante PR com SHA e distinção entre implementado/experimento/planejado. |
| Samuel | Correções demonstradas, contratos, evidências e revisão. Não antecipar implementações dos demais. |

Para Airflow, acordar local de execução antes de criar diretórios. Publicar dados
somente após validação de schema, IDs, proveniência e frescor por item; reexecução
não pode duplicar/promover lote parcial. Manter versão anterior recuperável.
Snapshots empacotados na imagem exigem rebuild/redeploy enquanto esse mecanismo
continuar ativo. Banco compartilhado não implica permissões compartilhadas.

## Subida leve e configuração

Na raiz: `uv sync --locked --project backend`. No diretório `backend`:
`uv run fastapi dev app/main.py`. O padrão local usa geração determinística e
auth em memória; dados e sessões locais não representam produção. Não é necessário
baixar Ollama, Whisper ou modelos para os testes de engenharia.

Para PostgreSQL, seguir o guia de autenticação. Para mobile, seguir `mobile/README.md`.
Configurar `EXPO_PUBLIC_API_URL` para a API correta; produção exige HTTPS.

Antes de deploy, Tayrine deve verificar:

- `APP_ENVIRONMENT` diferente de `local`, banco e segredos configurados no cofre.
- `APP_AUTH_OBRIGATORIA` não desabilitado; docs e rate limit segundo política.
- `APP_CORS_ORIGINS` com as origens reais aprovadas.
- `FORWARDED_ALLOW_IPS` somente para a cadeia confiável; padrão da imagem é loopback.
  Não usar `*` sem demonstrar isolamento da entrada e saneamento pelo proxy.
- Não imprimir query strings nos access logs da borda. O container desliga o
  access log do Uvicorn; o logger da aplicação mantém rota-modelo/status/duração.
- Rate limit atual continua por processo e agrupa todo `/auth` em 5/min por padrão.
  Validar fluxo legítimo, NAT e número de réplicas antes de escolher novos limites.
- Testar backup/restauração, preservar pepper e implantar o ADR 0010 sem versões mistas.

O ID de requisição agora é gerado pelo servidor, mesmo se o cliente enviar um.
Usar `X-Request-ID` da **resposta** para suporte; CORS expõe esse cabeçalho e
`Retry-After`. Erros automáticos 422 preservam `detail` em lista com localização
de campos conhecidos e mensagem de catálogo controlado (genérica fora dele), sem entrada, contexto ou chave extra
arbitrária. Erros de negócio podem continuar com `detail` textual.

## Limitações que não podem ser escondidas

- Perfil de demonstração, recuperação de senha e gov.br continuam pendências do frontend/produto.
- A janela do access JWT após logout permanece; a correção cobre sucessores de refresh.
- O relatório Strix anterior não foi fornecido. Não declarar todos os seus achados resolvidos.
- Rede Railway, provedor real, Airflow, localização e avaliações de modelo exigem validação dos responsáveis.
- Não foram identificados arquivos cuja exclusão esteja suficientemente comprovada nesta intervenção.

## Atualização de fechamento M0–M2 (01/12/2026)

Esta seção consolida os ajustes pós-revisão sobre a branch `fix/revisao-entregas-semana6` (ver [execucao_m0_m1_2026_12_01.md](../implementation/execucao_m0_m1_2026_12_01.md) e [ADR 0012](../adr/0012_autorizacao_ia_externa_f01.md)):

- **Airflow já consolidado no repositório (`F05`):** o pipeline em `orquestracao/` já existe nesta árvore como fonte única de DAGs (`make airflow-test`, `make airflow-up`), reutilizando comandos do backend; não se trata mais de acordo futuro de estrutura. A execução programada e o ambiente operacional seguem com Marlon/Jhiovana e a verificação OpenTest pós-Airflow com Tayrine.
- **Autorização de IA externa por requisição (`F01`):** `POST /api/v1/agents/orchestrate` e `POST /api/v1/agents/multimodal` passam a consultar `consentimento_ia_externa_ativo(usuario_id)` antes de acionar LLM ou STT externos. Adaptadores externos ou não marcados seguem conservadores (`provedor_externo = True`); para implantações locais comprovadamente controladas pela equipe, usar explicitamente `APP_AGENTS_LOCAL_VERIFICADO=true` (Ollama) e `APP_STT_LOCAL_VERIFICADO=true` (`whisper_http`), pois endereço loopback por si só não autoriza envio a terceiros.
- **Critérios de aceite para fechamento mobile e infra (`M2` / `M5`, responsável: Tayrine):**
  - **Consentimento LGPD e IA externa (`A05` / `F01` / `F05`):** vincular o aceite à constante vigente `VERSAO_TERMO_LGPD` e ao campo `termo_vigente` retornado por `GET /api/v1/auth/consentimento`, exibir orientação clara quando IA externa estiver desabilitada ou com termo desatualizado (fallback determinístico / bloqueio de áudio externo com código `CONSENTIMENTO_IA_EXTERNA_NECESSARIO` ou HTTP `422` em atualização), e manter revisão/revogação em `Perfil` sem perder acesso local.
  - **Preferências e alarmes (`F02`) + ciclo de vida nativo (`F04`):** conectar preferências reais do app ao agendamento de notificações (`alarmes-remedios-v2`) ou remover controle sem efeito, e validar em testes separados os cenários de reinício do app, bloqueio de 5 min em segundo plano (`deveCancelarAlarmesQuandoDescarregado`) e atualização sobre APK anterior.
  - **Chat por texto e exibição de fontes (`F03`):** preservar e renderizar `evidencias`/`citacoes` reais retornadas por `/api/v1/agents/orchestrate` na interface, sem omitir fontes nem fabricar referências.
  - **Transparência de UI e validação ao vivo (`F05`):** manter telas sem dados fictícios (mocks removidos no M0), revisar textos de privacidade e perfil sem prometer recursos ausentes, restabelecer a URL pública `/health` no Railway e fornecer o relatório sanitizado Strix + SHA/evidências do novo APK para fechamento da release.
