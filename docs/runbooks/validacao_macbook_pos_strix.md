# Validação pendente no MacBook — terça-feira, 01/12/2026

Executar na revisão exata da candidata `fix/seguranca-pos-strix`, depois de
transportar/publicar as alterações locais por fluxo revisado. A branch local
não fica automaticamente disponível em outro computador. Registrar `git rev-parse HEAD`
e `git status --short`; diff não commitado também faz parte da identidade avaliada.

## 1. Engenharia, sem modelos

```bash
uv sync --locked --project backend
cd backend
uv run ruff check . ../evals ../observability
uv run ruff format --check . ../evals ../observability
uv run mypy app tests ../evals/runners ../evals/baselines ../observability
uv run pytest
cd ..
```

Para o banco, usar PostgreSQL de teste, nunca dados reais. Configurar
`APP_TESTE_DATABASE_URL` conforme [autenticação](../security/autenticacao.md) e executar:

```bash
uv run --project backend pytest backend/tests/integration/test_usuario_repository_contrato.py -v
```

Confirmar que os casos `[postgres]` executaram. O teste de rollback específico
do PostgreSQL pula no parâmetro memória por desenho; isso não é teste de banco.
Os demais skips de PostgreSQL por ausência de DSN impedem aprovação desse gate.

## 2. Container e ambiente implantado

```bash
docker build -t remedia:pos-strix -f backend/Dockerfile .
docker run --rm --name remedia-smoke -p 127.0.0.1:8000:8000 remedia:pos-strix
# Em outro terminal, a partir da raiz:
uv run --project backend python backend/tests/smoke_http.py --base-url http://127.0.0.1:8000
```

Este smoke é local/determinístico. Depois, validar com Tayrine configuração
não local, PostgreSQL, cadeia de proxy, 401/413/429/CORS, clientes distintos,
ausência de query strings nos logs e fluxo login/refresh/logout. Não publicar
porta de banco. Testar restore/rollback no ambiente de teste.

## 3. Strix

Executar manualmente o workflow na candidata, perfil `autenticado`, quando
credenciais e orçamento estiverem disponíveis. Ele usa banco efêmero, auth
obrigatória e geração determinística; docs expostos e rate limit desligado são
exceções de fuzzing registradas no relatório. O perfil `local` continua disponível.
Rate limit/deploy exigem testes separados. Decifrar o relatório fora de logs
públicos, vincular ao SHA e realizar triagem antes de concluir segurança.

## 4. Modelos — somente quando houver capacidade

O runner existente usa `qwen3.5:4b` por padrão nesta base. Portanto, para o
comparativo solicitado, informar os modelos explicitamente. Não alterar o padrão
da aplicação nem misturar a coleta com relatórios antigos.

```bash
ollama pull qwen2.5:7b
ollama pull qwen2.5:14b
ollama list
ollama show qwen2.5:7b
ollama show qwen2.5:14b
uv run --project backend python evals/runners/semana4_comparativo.py \
  --models qwen2.5:7b qwen2.5:14b --pilot \
  --run-dir evals/reports/pos_strix_qwen_piloto_20261201
uv run --project backend python evals/runners/semana4_comparativo.py \
  --models qwen2.5:7b qwen2.5:14b \
  --run-dir evals/reports/pos_strix_qwen_completo_20261201
```

Servidor Ollama precisa estar ativo. Registrar hardware/RAM, versões, digest,
quantização, configurações do runner, corpus/dataset/prompt e carga concorrente.
Se faltar memória, interromper e registrar falha; não reduzir silenciosamente
contexto/quantização de um braço e comparar como se fossem condições iguais.
Retomada deve usar os mesmos parâmetros e manifesto; outra configuração exige
outro diretório. Piloto e coleta completa permanecem separados.

Coleta não é aprovação científica. Aplicar avaliação e revisão factual conforme
[ADR 0004](../adr/0004_integridade_comparativo_semana3.md) e guia dos agentes.
Nenhum resultado real desse comparativo foi gerado nesta intervenção Windows.
