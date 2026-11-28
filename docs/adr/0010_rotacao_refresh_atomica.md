# ADR 0010 — rotação atômica de refresh

Data: 28/11/2026. Status: implementado na candidata; contrato PostgreSQL e revisão humana pendentes.

## Problema demonstrado

Na base `85cf06f`, o serviço consumia um refresh e emitia o sucessor em operações
separadas. Uma reprodução com eventos, sem sleeps, pausou depois do consumo:
reuso/logout revogou a família, mas a primeira requisição inseriu depois um
sucessor renovável. Os dois cenários falharam no teste de segurança em memória.
Isso demonstra o problema do fluxo; não equivale a reprodução no PostgreSQL.

## Decisão

Adicionar `UsuarioRepositoryPort.trocar_sessao(anterior, nova, agora) -> bool`.
O adaptador revalida token, família, usuário e validade, consome o anterior e
insere o sucessor indivisivelmente. Reuso revoga a família e retorna `False`;
a exceção de credencial é levantada pelo serviço **depois** do retorno para
que a revogação seja confirmada, e não desfeita por rollback.

PostgreSQL usa `pg_advisory_xact_lock` com chave derivada da família, na mesma
transação da leitura, consumo e inserção. Logout/revogação familiar adquire o
mesmo lock. A chave de 63 bits pode colidir: isso apenas serializa famílias
distintas; todas as consultas continuam filtrando pelo UUID completo. Não há
mudança de schema. O contrato pressupõe isolamento READ COMMITTED do pool atual.

Memória usa a seção crítica existente. Locks locais não são a solução de produção.
Falha de inserção no PostgreSQL deve reverter também o consumo; há teste específico.
Limpeza de tokens expirados da família ocorre na rotação. `salvar_sessao` fica
reservado à criação de uma família nova pelo serviço; não o usar para renovar.

## Limites e validação

Access JWT continua válido até expirar conforme política existente (15 minutos
por padrão). Este ADR não implementa revogação imediata de access token.

Testes incluem decisão obsoleta no serviço, refresh simultâneo, logout simultâneo,
preservação de outro aparelho, expiração, família incorreta e rollback de INSERT.
Os cenários PostgreSQL exigem `APP_TESTE_DATABASE_URL` e usam schema efêmero.
Não promover esta alteração sem executar esses testes no banco e revisão do squad.

## Implantação e reversão

Não misturar réplicas antigas e novas: versões antigas não respeitam o lock
familiar durante a rotação. Drenar/substituir a versão antiga em uma janela
controlada antes de validar a candidata.

Reverter serviço, porta e adaptadores juntos ao SHA anterior, sem migrar dados.
Isso restaura a corrida conhecida; não é uma reversão de segurança aprovada.
Se a candidata falhar, restringir temporariamente a superfície de autenticação
no ambiente afetado até uma decisão de recuperação, sem declarar o risco resolvido.
