# Registro de execução — candidata pós-Strix

Data: 28/11/2026. Ambiente: Windows do computador de casa, sem Docker/PostgreSQL/GNU Make disponíveis no PATH. Sem modelo de IA carregado, sem inferência paga e sem pentest disparado.

## Identidade, preservação e portação

- Origem: `https://github.com/DESAFIO-2/development`, `feat/semana6-base-integracao`, SHA `85cf06f0823c38f9bbf14ef80c85637a480d11ef`, reconferido com fetch.
- Destino: branch local `fix/seguranca-pos-strix`, criada dessa origem após autorização para executar o plano.
- Checkout anterior: `feat/semana4-multiagentes`, `ea599d7`; não recebeu as correções da Semana 6.
- Alteração local preexistente: plano não rastreado `docs/implementation/plano_semana6_remediacao_integracao.md`, preservado.
- PR #41 consultado via GitHub: aberto, não mergeado, head `85cf06f`, base `44f4911`. Revisão humana continua necessária.
- Nenhuma importação de outro repositório, merge em main, publicação de branch, PR ou deploy nesta execução. Alterações permanecem locais para revisão.

| Artefato/decisão | Tratamento |
| --- | --- |
| Base Semana 6 | Referenciar e desenvolver sobre o SHA existente; nenhum merge de históricos. |
| Erros HTTP, correlação e sessões | Adaptar os contratos existentes, com regressões. |
| Strix | Adaptar workflow manual com perfil autenticado efêmero; execução adiada. |
| Modelos, Airflow, frontend, ElevenLabs, localização e site de arquitetura | Não importar/implementar tarefas dos proprietários; fornecer contratos e runbook. |
| Corpus e lockfiles | Preservados; nenhuma alteração de dados ou dependências de produção. |

## Achados e estado

| ID | Evidência/resultado | Estado e limite |
| --- | --- | --- |
| SEG-01 | Relatório Strix anterior não disponível. | Pendente; não há declaração de encerramento do pentest. |
| SEG-02 | CLI instalada já habilita proxy headers por padrão. Docker agora explicita configuração e desliga access log com query strings. Teste de proxy confiável/não confiável passou. | Parcial: rede Railway, topologia, rate limit em NAT/réplicas e carga legítima não validados. |
| SEG-03 | Regressões expuseram senha/token e nome de campo extra na resposta 422. | Correção local: lista segura preserva localização conhecida sem entrada/contexto/mensagem arbitrária. Multimodal reutiliza a mesma projeção. |
| SEG-04 | ID arbitrário reaparecia na resposta, logs e traces. | Correção local: ID interno aleatório; correlação com resposta e trace testada. Logs da borda externa ainda precisam de revisão. |
| SEG-05 | Dois testes coordenados em memória reproduziram sucessor ativo após reuso/logout. | Correção implementada: troca atômica; memória validada; PostgreSQL/rollback aguardam execução real. Ver ADR 0010. |
| SEG-06 | Workflow antigo testava somente modo local. | Perfil autenticado com banco e credenciais efêmeras preparado; YAML/Bash validados; Docker/Strix não executados. |
| SEC05 do plano original | `q` não é ecoado no DTO nearby inspecionado. | Alegação de vazamento por resposta descartada; não exclui logs externos. |
| Contador/limpeza/SSRF/JWT | Contador atômico e limpeza já existiam; SSRF não demonstrada; JWT após logout era limitação documentada. | Sem refatorações especulativas. Janela de access JWT e cadastro 409 preservados. |

## Validação e limitações

- Linha de base direcionada: 119 testes existentes de autenticação/proteções aprovados antes das correções funcionais.
- Reprodução de privacidade: 6 falhas e 1 sucesso na base, com dados sintéticos. Reprodução inicial de corrida: 2 falhas esperadas, sem sleeps probabilísticos.
- Após correção HTTP inicial: 17 testes aprovados. Após rotação: 51 aprovados, 11 PostgreSQL pulados por DSN ausente.
- Primeira suíte ampla: 705 aprovados, 11 pulados, 14 falhas. Treze falhas revelaram incompatibilidade de contrato 422 e motivaram preservar `loc` seguro, em vez de rebaixar as asserções existentes. A outra falha foi GNU Make ausente.
- Reteste de prescrições, contrato DAST, privacidade e multimodal após ajuste: 147 aprovados.
- Teste isolado de cadeia de proxy: 1 aprovado.
- Datasets: todos os seis arquivos validados. Smoke sintético Semana 3 concluído com zero pares inválidos, RAGAS/factualidade **NÃO AVALIADOS**; artefatos locais ignorados pelo Git.
- YAML carregado e 8 blocos de shell do workflow passaram por `bash -n`; isso não demonstra funcionamento de Docker/Strix.
- Suíte final: `uv run --project backend pytest backend/tests -q --tb=short -k 'not test_make_holdout_aplica_limite_e_avaliacao_segue_coleta'`: **719 aprovados, 13 pulados, 1 desmarcado**, em 150,04 s. Dos 13 skips, 12 são os casos PostgreSQL sem DSN e 1 é o caso de rollback exclusivo de PostgreSQL parametrizado em memória. O desmarcado exige GNU Make, ausente neste host.
- Ruff lint aprovado; Ruff format: 169 arquivos conformes; Mypy: 161 arquivos sem erro.
- Smoke HTTP com servidor Uvicorn real em loopback: health, autocomplete, 7 auditorias, 2 grafos e 1 multimodal aprovados; processo encerrado ao terminar.
- Links internos dos documentos novos e `git diff --check` aprovados. Corpus, lockfiles e dependências de produção permanecem sem diff.

Não modificar testes para esconder ausência de PostgreSQL/Make. A execução local
ampla exclui explicitamente apenas o teste dependente de GNU Make; ele continua
obrigatório no MacBook/CI. Sem aprovação de banco, container e revisão do squad,
a candidata não está liberada para promoção.

## Consumidores e reversão

- HTTP: `detail` de validação continua lista; mensagens/códigos agora são genéricos.
  Campos conhecidos e índices continuam úteis ao consumidor. Erros de negócio
  textuais permanecem. Cliente deve usar o request ID retornado pelo servidor.
- Persistência: porta ganha operação atômica; schema inalterado. Atualizar serviço
  e adaptadores juntos e não manter réplicas antigas concorrendo na rotação.
- Deploy: configurar `FORWARDED_ALLOW_IPS`; limites existentes não foram ampliados.
- Reverter o conjunto funcional ao SHA de origem restaura os comportamentos
  vulneráveis; não equivale a resolver o risco. Não há migração de dados para desfazer.
- Workflow manual mantém perfil local selecionável; credenciais do cenário
  autenticado são descartáveis e sua instrução temporária é apagada no cleanup.

## Handoff e próximas ações

1. Executar [runbook MacBook](../runbooks/validacao_macbook_pos_strix.md) na terça-feira, 01/12/2026: banco, container e teste GNU Make; modelos somente com capacidade disponível.
2. Receber relatório Strix com Tayrine, rodar cenário autenticado autorizado e retestar achados; não confundir execução anterior com esta candidata.
3. Validar rede/configuração de staging e fluxo real de sessão antes de decidir mudança de rate limit.
4. Usar [guia do squad](../runbooks/integracao_semana6.md) para cada entrega; a documentação detalhada dos agentes foi reutilizada e o exemplo de modelos do Make corrigido.
5. Revisar/commitar/publicar a candidata pelo fluxo do repositório e obter revisão humana. O trabalho local precisa ser transportado antes de estar disponível no MacBook.

O plano geral permanece em execução: não estão concluídos integrações dos colegas,
avaliação científica, slides finais, deploy, reteste Strix ou aceite da rubrica.

## Rodada de ajustes após revisão (28/11/2026)

Origem: revisão crítica da candidata acima. Cada item foi conferido contra o código antes de agir.

| Ponto da revisão | Decisão | Resultado |
| --- | --- | --- |
| `quantidade_prescrita` ausente da lista de campos conhecidos | Confirmado; corrigido. Removidos `via_administracao` e `quantidade`, que não existem nos DTOs. | Erro nesse campo mantém a identificação. Teste compara todos os campos dos DTOs com a lista e falha se surgir deriva. |
| Mensagens 422 genéricas demais | Confirmado; corrigido com catálogo controlado, sem devolver `exc.errors()` nem texto de exceção. | Mensagem por tipo de erro do Pydantic e por regra de negócio conhecida (por exemplo, data de emissão futura). Texto fora do catálogo continua genérico. |
| `pdf_file` e `audio_file` na lista | Não alterado: a rota já devolve mensagem própria para arquivo enviado como texto. | Sem falha demonstrada. |
| `FORWARDED_ALLOW_IPS` pouco visível | Confirmado; exemplo de ambiente completado. | Orientação em `.env.example` e `backend/.env.example`; sem `*`. Cadeia real segue pendente de verificação no ambiente. |
| Telas simuladas sem inventário | Confirmado; inventário criado em [`mobile/README.md`](../../mobile/README.md). | Levantado por leitura de código, não por execução em aparelho. |
| Percentual de conclusão, JWT após logout, SSRF, adaptadores, `railway.toml` | Não adotados. | Sem base verificável ou fora do escopo desta entrega. |

Correção de contagem: são 12 casos PostgreSQL sem DSN mais 1 teste de rollback que pula no parâmetro em memória; não são 13 testes de banco pendentes.

Validação desta rodada, executada no mesmo ambiente Windows:

- Ruff lint aprovado; Ruff format: 170 arquivos conformes; Mypy: 162 arquivos sem erro.
- Suíte: `uv run --project backend pytest backend/tests -q --tb=short -k 'not test_make_holdout_aplica_limite_e_avaliacao_segue_coleta'`: **730 aprovados, 13 pulados, 1 desmarcado**, em 201,74 s. Os 13 pulados e o desmarcado têm as mesmas causas descritas acima.
- Não foram executados: PostgreSQL, build/smoke de container, relatório Strix, validação da cadeia de proxy implantada. Seguem como gate de conclusão.
- Uma parte do ajuste de testes (`test_privacidade_http.py`) já estava no diretório quando a rodada começou, escrita em outra sessão; foi mantida e alinhada ao catálogo.
