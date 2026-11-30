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

## Consequências e validação

Novas APIs nativas não são consideradas validadas só pelo mock. Exigir novo APK,
atualização sobre versão anterior, lockscreen, encerramento de sessão, falha de
SecureStore e reinício. Alertas de teste/adiamento antigos não sobrevivem à
reinicialização; diários são restaurados após carregar a conta. Cancelamento nativo
que falhar deve ser investigado no aparelho; logout não é impedido por essa falha.
Consentimento A05 permanece um requisito independente.

Não há migração destrutiva de dados nem mudança de banco. Reversão técnica repõe
os módulos do SHA base juntos, mas restaura exposição em notificações e os defeitos
do cofre; versões antigas desconhecem os metadados novos. Não fazer downgrade com
dados reais sem decisão de recuperação e validação de privacidade.
