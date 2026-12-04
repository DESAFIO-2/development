# Fase 1 — CEP → UBS (SPEC-16)

Base do consumidor: `development/feat/fechamento-nucleo-dados-20261204 @ 88aa553`. Origem: `data-engineering/main @ 94be88d90f80a95a045d5eca631a91281a524519`.

| Artefato | Decisão |
|---|---|
| `unidades_sus_df_v1/{release.json,units.jsonl}` | Importados com normalização LF. O consumidor valida hashes dos arquivos e do conjunto canônico. O catálogo tem 228 unidades e a rota sugere somente as 184 classificadas como UBS. |
| `vocab/{df_ra_territorio,pfpb_ra_aliases}.json` | Importados e fixados por hash no manifesto. Usados para aliases e fallback por faixas conhecidas do DF. |
| Resolvedor territorial | Adaptado em domínio, caso de uso, cliente HTTP e rota pública. Consulta `mapas_df:CEPS_2024` e `dgie:ubs_sesdf_area`, com fallback BrasilAPI v2 e ViaCEP. O CNES territorial precisa existir no catálogo. Resultado é sugestão para confirmação de adscrição. |

## Contrato HTTP e privacidade

`GET /api/v1/locations/cep?cep=NNNNN-NNN` aceita CEP com ou sem hífen, retorna fonte, RA, subárea, critério e até três UBS. CEP malformado recebe 422 e CEP sem sugestão recebe 404. O rate limit tem grupo próprio (`APP_RATE_LIMIT_CEP_POR_MINUTO`, 10 por padrão quando o limitador está ativo).

O CEP pode ser enviado aos provedores listados na descrição OpenAPI. As consultas não encaminham identificadores, headers de sessão nem o IP do cidadão como parâmetro. O cache guarda somente a sugestão em memória, com chave HMAC, expiração de 24h e teto de 1.024 entradas. O logger e os traces de saída do cliente são suprimidos nesse fluxo, e a query de entrada é redigida como `cep=REDACTED`. A resposta usa `Cache-Control: no-store`.

O cliente usa destinos fixos, redirects desabilitados, timeouts explícitos e teto total para a cadeia. Solicita codificação sem compressão e rejeita outra codificação antes de ler o corpo. Limita a leitura incremental a 128 KiB. Coordenadas fora do DF ou próximas ao centroide genérico de Brasília não determinam a unidade territorial.

## Validação e reversão

Os testes usam `httpx.MockTransport` para validar consulta SES-DF, fallback, redirects, timeout e excesso de resposta. Também exercitam o cache, a redação e o rate limit. O smoke Docker carrega o catálogo montado e verifica a rota pública com um CEP fora do DF sem acionar provedores externos. Estas verificações não medem disponibilidade dos serviços externos.

Reverter este commit retira a rota e os artefatos adicionados. A pesquisa legada de unidades e as rotas PFPB, CEAF e UBS permanecem disponíveis.
