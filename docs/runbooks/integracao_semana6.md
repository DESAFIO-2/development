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

O pipeline Airflow 3.4 já está consolidado em `orquestracao/` (`make airflow-test`, `make airflow-up`), reutilizando os comandos existentes sem criar outro DAG concorrente. Publicar dados somente após validação de schema, IDs, proveniência e frescor por item; reexecução não pode duplicar/promover lote parcial. Manter versão anterior recuperável. Snapshots empacotados na imagem exigem rebuild/redeploy enquanto esse mecanismo continuar ativo. Banco compartilhado não implica permissões compartilhadas.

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
- Rate limit atual continua por processo e agrupa `/auth` em 5/min por padrão, exceto
  `/auth/consentimento`, que exige token e segue o limite geral (o app o consulta a
  cada login). Validar fluxo legítimo, NAT e número de réplicas antes de escolher
  novos limites.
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

## Atualização de fechamento M0–M6 (01/12/2026)

Esta seção consolida os critérios práticos do roteiro de fechamento na branch `fix/revisao-entregas-semana6` (ver [execucao_m0_m1_2026_12_01.md](../implementation/execucao_m0_m1_2026_12_01.md) e [ADR 0012](../adr/0012_autorizacao_ia_externa_f01.md)) para que todo o squad compartilhe a mesma referência pelo repositório:

- **Airflow já consolidado no repositório (`F05`):** o pipeline em `orquestracao/` já existe nesta árvore como fonte única de DAGs (`make airflow-test`, `make airflow-up`), reutilizando comandos do backend; não criar outro DAG concorrente. A execução programada segue com Marlon/Jhiovana e a verificação OpenTest pós-Airflow com Tayrine, sempre validando o snapshot efetivamente servido pela imagem em deploy.
- **Autorização de IA externa por requisição (`F01`):** `POST /api/v1/agents/orchestrate` e `POST /api/v1/agents/multimodal` consultam `consentimento_ia_externa_ativo(usuario_id)` antes de acionar LLM ou STT externos (`provedor_externo = True` conservador por padrão; loopback não libera terceiros sem `APP_AGENTS_LOCAL_VERIFICADO=true` / `APP_STT_LOCAL_VERIFICADO=true`; `demo.py` e `evals/runners/semana4_comparativo.py` exigem `--autorizar-ia-externa`, padrão `False`). Quando Marlon integrar TTS/ElevenLabs ou novo provedor de geração, o adaptador deve respeitar o mesmo contrato antes do envio externo.
- **Critérios de aceite mobile e infra (`M2` / `M4` / `M5`, responsável: Tayrine, com revisão de contrato por Mickeias):**
  - **Preferências e alarmes (`F02`):** persistir preferências normalizadas por conta no cofre sem quebrar registros antigos e preservando isolamento na troca A/B e no reinício; desativar lembretes deve cancelar inclusive adiamentos já pendentes (e não só novos alarmes diários), sem duplicar ao reativar e serializando agendamento/cancelamento. Remover/desabilitar controles sem efeito, alinhar o rótulo (`Lembretes de medicamentos` se desligar tudo, ou som separado com teste próprio) e explicar pulseira como dependência da configuração do aparelho, sem prometer controle independente.
  - **Chat e fontes (`F03`):** preservar e renderizar `evidencias`/`citacoes` reais retornadas por `AgentResponse` (`/api/v1/agents/orchestrate`, inclusive fallback determinístico), tratando referência ausente, repetida ou incompleta sem fabricar título, página ou URL e sem alterações tipográficas amplas.
  - **Termo completo, consentimento e privacidade (`A05` / `F05`):** vincular o aceite à constante `VERSAO_TERMO_LGPD` e ao campo `termo_vigente` (`GET /api/v1/auth/consentimento`, espelhado como opcional em `ConsentimentoEstadoDTO` no `mobile/src/services/api.ts`), abrir o conteúdo completo do termo antes do aceite no cadastro e pelo `Perfil` (sem marcar checkbox só ao abrir), tratar `CONSENTIMENTO_IA_EXTERNA_NECESSARIO` / HTTP `422` (`TermoDesatualizado`) e atualizar textos de privacidade para distinguir armazenamento cifrado local de processamento transitório na API/STT/LLM/terceiros (sem garantias jurídicas absolutas nem dados fictícios em tela).
  - **Ciclo de vida nativo no APK candidato (`F04` / `M5`):** após integrar as correções acima, gerar APK candidato (registrando SHA, EAS ID, checksum e URL embarcada) e testar **separadamente** em aparelho real: bloqueio de 5 min em segundo plano (`deveCancelarAlarmesQuandoDescarregado`), encerramento normal, recriação de processo, parada forçada, reboot e upgrade sobre APK anterior (além de ausência de dados sensíveis nas notificações, rede indisponível e troca A/B). Se o aparelho perder lembretes após reboot sem desbloquear, corrigir ou limitar explicitamente a promessa no produto sem usar ressalva em ADR como aprovação.
  - **Deploy, banco e segurança integrada (`M4`):** restabelecer URL pública e `/health` no Railway, executar `smoke_http.py --authenticated`, validar backup/restauração em PostgreSQL isolado preservando `APP_AUTH_CPF_PEPPER`/chaves (sem remover colunas nem trocar pepper em rollback) e executar DAST/OpenTest/Strix após estabilizar a superfície integrada, com triagem e reteste junto a Samuel.
- **Critérios de dados, modelos, localização e pacote final (`M3` / `M6` — Marlon, Jhiovana, Samuel):**
  - **Provedores reais e corte (`M3`, Marlon):** registrar coleta real com modelo/parâmetros/corpus/manifesto/latência/falhas antes de promover `DeepSeek`/`Groq` ou voz (`ElevenLabs` ou outro STT); o `faster-whisper small` teve `6/8` cenários aprovados e gate funcional reprovado (`cobertura_media_palavras_stt = 0.6603`) e permanece fora do corte enquanto não passar no gate vigente. GPS real (`expo-location`, Jhiovana), CEAF na tela e PDF digital só entram após jornada API→tela com tratamento de permissão negada/erro/frescor real testado.
  - **Entrega final (`M6`, Samuel):** manter dossiê único com SHA/PR/imagem, EAS ID/checksum, URL, hashes de dados/modelo/termo, CI do HEAD, resultados locais e ao vivo sem misturar smoke sintético ou resultado determinístico como métrica de LLM, lista de achados resolvidos/pendentes e slides fiéis ao escopo aprovado. **Merge técnico no PR #59** exige revisão de um membro do squad ([CONTRIBUTING.md](../../CONTRIBUTING.md)); **liberação de produto** continua condicionada à execução integrada de M2–M6.
