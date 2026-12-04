# Fase 1 — catálogo PFPB e estoque UBS

Base do consumidor: development @ f61105f, com o PR #71 integrado. Origem de código e catálogo: data-engineering/main @ 94be88d90f80a95a045d5eca631a91281a524519.

| Entrega | Decisão e contrato |
|---|---|
| PFPB Gold | Importação dos 328 aprovados em 30 RAs. Os 84 suspensos e os demais dados de auditoria ficam em staging fora da imagem. O teste da release cruza IDs e hashes; a imagem usa só cadastro, release e manifesto de consumo. Distância, verificação de coordenadas e estoque em tempo real respeitam as limitações do cadastro. |
| UBS | Adaptação da coleta positiva com RestartTokens, preservação do snapshot no caso de falha de rede/página e filtro de farmácias. A coleta de 04/12 obteve 42.828 linhas elegíveis. A normalização dos CNES preenche zeros à esquerda; duas linhas exatamente repetidas foram removidas, deixando 42.826 registros no snapshot versionado. |
| API | PFPB, UBS e nearby exigem sessão quando a política de autenticação estiver ligada. Nearby mantém a consulta SUS-DF como default. A ordenação é aplicada por rede, SUS-DF primeiro em todas, e a paginação ocorre sobre a união. |

A data global UBS é 2026-12-04T16:16:09.220000+00:00. A ausência em um catálogo apenas positivo não prova que o produto é coberto por uma unidade específica. A API informa a data e retorna ausência de confirmação para essa situação. Uma regra de saldo zero explícito requer evidência de cobertura por produto e unidade.

Para atualização UBS, o responsável pela curadoria executa sob demanda:

```sh
PYTHONPATH=backend uv run --project backend python -m app.ingestion.infosaude_sync --sync-ubs
uv run --project backend python orquestracao/tarefas/validar_infosaude.py data/processed --exigir-ubs
```

Em caso de regressão, revertam juntos os contratos HTTP, o catálogo e snapshot com seus manifestos, e o consumo Docker. O sync CEAF e seu contrato anterior ficam disponíveis após o revert.
