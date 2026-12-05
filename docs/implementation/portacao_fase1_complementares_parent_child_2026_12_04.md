# Fase 1 — Complementares Parent-Child

Base: `development/feat/fechamento-nucleo-dados-20261204 @ e221730`. Origem: `data-engineering/main @ 94be88d90f80a95a045d5eca631a91281a524519`, release `complementares-v1-aprovado-2026-11-29`.

## Artefatos e consumo

O gerador verifica o staging pelo importador legado, materializa somente filhos elegíveis em `data/processed/complementares_parent_child/children.jsonl` e grava os manifestos de consumo e sanitização. O derivado tem 108 filhos: 106 do importador vigente mais duas adaptações rastreáveis de *Medicamento em Casa*. A imagem recebe o derivado e os manifestos, sem texto-pai bruto ou `exclusions.jsonl`. O runtime confere hashes, elegibilidade e vínculo filho/pai. O texto de cada um dos 35 pais é montado a partir desses filhos e passa pelos mesmos filtros. `C10-S01` e os outros dez chunks excluídos ficam bloqueados.

A flag `APP_COMPLEMENTARY_RETRIEVER_ENABLED` é falsa por padrão. Ligá-la carrega o retriever e registra os pais aprovados no `PublicContextRegistry`. O consumo pelo Maestro pertence a uma entrega posterior. A recuperação promove pais uma vez, pela posição do melhor filho elegível, com BM25 mínimo de 0,15 e evidência de até dois termos distintos da consulta (um quando só há um termo). Consultas barradas pelo guardrail clínico ou de segurança não recuperam evidência. Não há ChromaDB, chamada LLM ou calibração no conjunto independente.

## Avaliação determinística

Top 3 separado por ranking. Um pai acerta ao conter pelo menos um filho esperado; o recall conta a união dos filhos relevantes cobertos. A posição usada no MRR e na precisão@1 dos pais é a do pai promovido.

| Ranking | Hit@3 | Recall@3 | MRR | Precisão@1 |
|---|---:|---:|---:|---:|
| Híbrido legado — filhos | 9/14 | 0,6071 | 0,6071 | 0,5714 |
| BM25 complementar — filhos antes da promoção | 14/14 | 0,9643 | 0,9286 | 0,8571 |
| Parent-Child — pais promovidos | 14/14 | 1,0000 | 0,9643 | 0,9286 |

Os cinco casos sem recuperação no legado tiveram evidência no top 3 promovido. A consulta fora do escopo ainda devolveu um resultado no BM25 pré-promoção e foi descartada pelo gate de promoção. O caso clínico foi bloqueado antes da busca. Os Golden Sets legados, 16 e 22 casos, mantiveram as métricas determinísticas de referência com hit, recall, abstenção e bloqueio clínico em 1,0. Essas medições descrevem os conjuntos e rankings avaliados.

## Operação e reversão

```sh
PYTHONPATH=backend uv run --project backend python -m app.ingestion.preparar_complementares_parent_child --check
PYTHONPATH=backend uv run --project backend python evals/runners/avaliar_complementares_parent_child.py
```

Para reverter, desligue a flag e reinicie. O fluxo legado continua independente do pacote. Follow-up de origem a registrar em `complementares-v1.1`: separar contatos institucionais em campo estruturado e revisar as duas frases sanitizadas na origem.
