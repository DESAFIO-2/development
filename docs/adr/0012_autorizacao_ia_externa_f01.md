# ADR 0012 — autorização de IA externa por requisição (F01)

Data: 01/12/2026. Status: implementado na branch `fix/revisao-entregas-semana6`; validação contínua via suíte local, PostgreSQL e DAST.

## Contexto

Embora a API já registrasse o consentimento LGPD (`A05`: `termo_versao`, `consentido_em`, `consentimento_ia`, `consentimento_revogado_em`), a autorização não era verificada em cada requisição às rotas que acionam síntese por LLM (`POST /api/v1/agents/orchestrate`) ou transcrição de áudio externa (`POST /api/v1/agents/multimodal`). Além disso:

1. Rotas protegidas declaravam `dependencies=ROTA_COM_LOGIN` com descarte implícito do `usuario_id`, impedindo consultar o consentimento do titular autenticado.
2. Adaptadores locais ou em rede (`OllamaRESTGeneratorAdapter`, `WhisperHTTPTranscriberAdapter`, mocks ou wrappers sem marcação) podiam ser confundidos com execução estritamente interna por mero endereço loopback.
3. A regra de vigência do termo (`VERSAO_TERMO_LGPD = "2026-12-01-v1"`) não era centralizada entre cadastro, atualização/revogação e avaliação de autorização.
4. No comparativo científico (`evals/runners/semana4_comparativo.py`), bloqueios de autorização não podem distorcer médias ou aparecer como qualidade de LLM.

## Decisão

- **Avaliação única no domínio (`backend/app/domain/usuario.py`):** introduzidos `TermoDesatualizado`, `AvaliacaoConsentimento` e `avaliar_consentimento(usuario, versao_vigente=VERSAO_TERMO_LGPD)`. O consentimento externo só é válido quando `registrado`, `termo_vigente` (`termo_versao == VERSAO_TERMO_LGPD`), `consentido_em is not None`, `consentimento_revogado_em is None` e `consentimento_ia is True`.
- **Bloqueio de versão obsoleta na escrita (`backend/app/application/autenticacao.py` e `backend/app/api/autenticacao.py`):** `cadastrar` e `atualizar_consentimento(..., aceito=True)` rejeitam termos diferentes de `VERSAO_TERMO_LGPD` com `TermoDesatualizado` (mapeado para HTTP `422`), preservando o direito de revogação (`aceito=False`) para qualquer versão. `ConsentimentoEstadoDTO` passa a expor `termo_vigente: bool`.
- **Resolução fail-closed por requisição (`consentimento_ia_externa_ativo`):** `agents.py` e `multimodal.py` recebem `usuario_id: UUID | None = Depends(exigir_usuario)` e resolvem `autorizar_ia_externa = consentimento_ia_externa_ativo(usuario_id)`. Em ausência de usuário autenticado ou em falha de banco/infraestrutura, a função retorna `False` (registrando apenas a classe da exceção, sem PII); tokens inválidos mantêm HTTP `401`.
- **Classificação conservadora de provedores externos (`provedor_externo = True` por padrão):** `GeneratorPort.provedor_externo`, `RESTGenerator.provedor_externo` e o helper `adaptador_usa_terceiro_externo` assumem `True` sempre que um adaptador ou wrapper não declara explicitamente `provedor_externo = False`. Loopback (`127.0.0.1`/`localhost`) não gera confiança automática em terceiros; Ollama e `whisper_http` permanecem externos até declaração explícita de implantação local controlada via `APP_AGENTS_LOCAL_VERIFICADO=true` / `APP_STT_LOCAL_VERIFICADO=true` (`agents_local_verificado` / `stt_local_verificado` em `backend/app/core/config.py`, conectados no `container.py`). `FasterWhisperTranscriberAdapter` local declara `provedor_externo = False`.
- **Aplicação antes de qualquer chamada externa:**
  - Em `AgentOrchestrator.executar(..., autorizar_ia_externa=False)` (propagado por requisição em `AgentState`, sem mutação compartilhada): guardrails e bloqueios rodam primeiro; ao exigir gerador externo sem autorização, o modo `strict=True` levanta `GenerationFailure(status="FALHA_PROVEDOR", error_code="CONSENTIMENTO_IA_EXTERNA_NECESSARIO")` e o modo padrão (`strict=False`) degrada com segurança para síntese determinística sem chamar o gerador.
  - Em `ProcessMultimodalUseCase.executar(..., autorizar_ia_externa=False)`: adaptadores STT externos são bloqueados antes de `transcrever(...)` com `motivo_falha_ou_bloqueio="CONSENTIMENTO_IA_EXTERNA_NECESSARIO"`, mesmo em requisições mistas com PDF + áudio, além de repassar `autorizar_ia_externa` para a orquestração.
- **Integridade de CLI e avaliação (`demo.py`, `evals/`):** `demo.py` e `evals/runners/semana4_comparativo.py` usam `--autorizar-ia-externa` com padrão `False` (exigindo opt-in explícito para chamar o provedor, mantendo `--synthetic-smoke` executável offline). `semana4_comparativo.py` registra `autorizar_ia_externa` nos metadados (`bind_manifest`, relatório JSON e Markdown), evita warmup quando bloqueado e contabiliza bloqueios de consentimento como falha explícita (`GenerationFailure`), nunca como métrica de qualidade de LLM.

## Consequências e validação

- **Testes automatizados e limite de evidência:** os testes com dublês/spies (`test_f01_consentimento_ia_externa_bloqueia_e_libera_spies_por_requisicao`, `test_sem_autorizacao_externa_strict_falha_e_nao_chama_gerador`, `test_classificacao_conservadora_adaptadores_llm_e_stt`, `test_semana4_comparativo_bloqueio_consentimento_entra_como_falha_nao_como_llm`) provam o bloqueio/liberação do controle de autorização e a ausência de chamadas externas quando negado; eles **não** substituem validação de qualidade real de modelos LLM ou STT.
- **Reversão:** segura em código revertendo os commits da etapa M1 na branch `fix/revisao-entregas-semana6`; caso revertida antes de nova proteção equivalente, não habilitar provedores externos (`Gemini`, Ollama remoto ou `whisper_http`) em ambiente com usuários reais.
