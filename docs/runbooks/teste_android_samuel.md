# Teste Android — Samuel, com dados sintéticos

Não precisa conectar o Android ao PC. Cabo/ADB só se surgir uma falha que exija
logs. Não enviar senha, token ou conteúdo pessoal em screenshots.

## Antes de testar

1. Confirmar com Tayrine URL pública, janela ligada e IDs/SHA do deploy e build EAS.
2. Conferir APK recebido e instalação permitida para a fonte escolhida. Anotar
   versão/Android/modelo do aparelho, sem identificadores pessoais.
3. Abrir uma conta de teste nova: deve começar **vazia**. Dados de demonstração
   sugerem APK anterior à remoção de mocks, mas somente o ID/SHA identifica a revisão.
4. Candidata de segurança local ainda exige novo APK. O link anterior não incorpora
   correções de alarmes/cofre automaticamente.

## Roteiro curto

| Teste | Resultado esperado / evidência |
| --- | --- |
| Cadastro e login | Conta sintética criada; erro claro para senha incorreta; não fazer tentativas em massa. |
| Fechar e reabrir | Biometria/senha conforme política; nada da conta aparece antes de desbloquear. |
| Conta A / conta B | A cadastra remédio sintético; logout; B entra e não vê A; A retorna e recupera seu cofre. |
| Autocomplete | Sugestões reais; rede desligada mostra falha, não sucesso inventado. |
| Farmácias | Busca por RA/DF com vazio/erro distintos; não confundir com GPS ou estoque UBS. |
| Chat | Pergunta administrativa; depois fora do escopo; verificar aviso/citação e falha de rede. |
| Alarmes no APK novo | Conteúdo público genérico, sem nome/dose; atualizar sobre APK antigo e testar novamente. |
| Logout e cancelamento | Agendar teste/adiamento/diário, sair e confirmar que não resta notificação da conta A; conta B não recebe ação sobre dados de A. |
| Apagar dados | Exclusão confirmada; reabrir e verificar ausência dos itens. Perfil/conta de servidor seguem seu contrato próprio. |
| Funções ausentes | Gov.br, recuperação, PDF/voz e demais telas não podem confirmar ações inexistentes. |

Registrar para cada linha: APROVADO / REPROVADO / NÃO EXECUTADO, build, passos e
evidência sintética. Uma falha interrompe apenas a jornada afetada, salvo exposição
de dados ou autenticação quebrada. APK Android não aprova Expo Web: nesta versão,
Web guarda sessão **e cofre** somente em RAM e perde ambos ao recarregar.

Ao terminar, preparar resumo para Tayrine e combinar a parada do trial; não assumir
que ele pode ser derrubado enquanto outros integrantes ainda testam.
