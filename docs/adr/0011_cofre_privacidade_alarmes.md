# ADR 0011 — consistência do cofre e privacidade dos alarmes

Data: 30/11/2026. Status: implementado na candidata local; testes nativos pendentes.

## Contexto

No SHA `ccaad4f`, o cofre alterna gerações a/b, mas exclusão só conhece a geração
ativa. Escrita interrompida deixa fragmentos. Leituras não participam da fila e
podem intercalar com a troca/limpeza da geração. Alarmes expõem nome/dose e o canal
Android original é público; apenas modificar propriedades do canal existente
não é uma estratégia suficiente de migração a validar em aparelhos já instalados.

## Decisão

- Preservar formato do cabeçalho e separação por CPF/espaço, acrescentando contagem
  durável por geração antes dos pedaços. Leituras, gravações e exclusões usam a
  mesma fila do processo. A exclusão trata ambas as gerações e pode ser retomada.
- Para legado sem contagem, usar cabeçalho existente e sequência contígua. Não
  prometer eliminação de restos arbitrariamente esparsos sem inventário de chaves.
- Manter a diferença explícita entre SecureStore nativo e RAM volátil na web.
- Canal novo `alarmes-remedios-v2`, conteúdo genérico e ID opaco sem dado clínico
  no payload. Limpar agendamentos/apresentados na inicialização e ao encerrar sessão;
  diários são reconstruídos da conta autenticada. Serializar agenda e cancelamento.
- Conservar ações sobre IDs somente quando pertencem à conta carregada; não
  implementar novas funcionalidades clínicas ou persistência remota.
- Em `01/12/2026`, corrigido o ciclo de vida no bloqueio de 5 minutos em segundo
  plano por meio de `deveCancelarAlarmesQuandoDescarregado(sessaoVerificada, sessaoSalva)`
  para preservar os alarmes diários enquanto a sessão salva permanece no cofre,
  cancelando apenas em encerramento real ou troca de CPF.
- Em `01/12/2026`, implementado registro e revogação versionados de consentimento
  LGPD (`A05`: `VERSAO_TERMO_LGPD = "2026-12-01-v1"`, timestamps, escopo opcional de IA
  externa e tela `Perfil`) sem armazenar PII ou texto clínico no banco.
- Em `01/12/2026`, após revisão do PR #59 (sobre `c079e46`; a vigência do termo
  segue a ADR 0012):
  - A limpeza total de agendados/apresentados vira **migração única** por aparelho
    (marca `remedia.alarmes.migracao` no SecureStore). Limpar a cada inicialização
    apagava os diários sempre que o app subia sem desbloqueio (tela de bloqueio
    fechada, ação "Tomei"/"Adiar" acordando o processo), e nenhum alarme tocava até
    o próximo desbloqueio.
  - Falha ao criar o canal privado cai no canal padrão em vez de interromper os
    alarmes; o conteúdo já é genérico, então o canal padrão não expõe nome ou dose.
  - Trilha A05: mudar só o escopo de IA de um aceite ativo preserva `consentido_em`;
    revogar de novo preserva a primeira `revogado_em`; revogar sem aceite não cria
    registro. `/auth/consentimento` exige token e sai do balde de rate limit do login.
  - App: o interruptor de IA só altera escopo de aceite ativo e trava ao salvar; o
    reaceite pede confirmação explícita; no login, o estado do servidor prevalece
    sobre a cópia local, que só é exibida (sem gravar no cofre) se a consulta falhar.

## Consequências e validação

Novas APIs nativas não são consideradas validadas só pelo mock. Exigir novo APK,
atualização sobre versão anterior, lockscreen, encerramento de sessão, falha de
SecureStore e reinício. Na primeira abertura após a atualização, alertas de
teste/adiamento antigos são removidos e os diários voltam ao carregar a conta; nas
aberturas seguintes nada agendado é apagado. Cancelamento nativo
que falhar deve ser investigado no aparelho; logout não é impedido por essa falha.
Consentimento A05 permanece um requisito independente.

Para o cofre local e notificações não há migração destrutiva de dados; no backend
PostgreSQL, a trilha A05 acrescentou apenas colunas aditivas opcionais de
consentimento (`termo_versao`, `consentido_em`, `consentimento_ia`,
`consentimento_revogado_em`), mantendo retrocompatibilidade. Reversão técnica repõe
os módulos do SHA base juntos, mas restaura exposição em notificações e os defeitos
do cofre; versões antigas desconhecem os metadados novos. Não fazer downgrade com
dados reais sem decisão de recuperação e validação de privacidade.
