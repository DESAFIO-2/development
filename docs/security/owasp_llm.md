# OWASP Top 10 para LLM aplicado à RemedIA

Referência: [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/), edição 2026 (com o número da edição 2025 entre parênteses). Situação em 29/11/2026, na branch `fix/owasp-llm`.

| Item | Situação | Onde |
| --- | --- | --- |
| **LLM01** Injeção de prompt | Coberto | `app/seguranca/injecao.py`, texto do usuário delimitado como não confiável, red team no CI (`injecao_v1.jsonl`, meta 100%). Medido só no conjunto de desenvolvimento. |
| **LLM02** Vazamento de dado sensível | **Corrigido nesta branch** | Mascaramento ampliado (`app/guardrails/pii.py`) e medido em `evals/datasets/pii_v1.jsonl` (63 casos): de 56% para 100%, sem apagar remédio, região ou data de receita. Gate no CI. Traces sem query string (`app/core/telemetry.py`). Gemini fora do local exige plano pago declarado. |
| **LLM03** Agência excessiva (06) | Não se aplica | A LLM não tem ferramentas nem ações. |
| **LLM04** Cadeia de suprimentos (03) | **Corrigido nesta branch** | Fora do local, o Whisper só carrega modelo já presente na máquina (`make stt-modelo`); falta de modelo vira `STT_INDISPONIVEL`. Actions do CI fixadas por SHA; Dependabot para npm e Docker. |
| **LLM05** Envenenamento de dados (04) | Pendente (Engenharia de Dados) | Conferir os hashes de `data/manifests` na subida da API. |
| **LLM06** Consumo sem limite (10) | **Corrigido nesta branch** | Além do rate limit e do teto de corpo: cota diária do Gemini (`APP_GEMINI_COTA_DIARIA`); esgotada, a chamada não sai e a resposta registra `COTA_DIARIA_ESGOTADA`. |
| **LLM07** Desinformação (09) | **Corrigido nesta branch** | Fora do local, geração só com `APP_GERACAO_LIBERADA=true` (gates do RAGAS + revisão humana). O padrão determinístico, com citação validada, é o único servido sem essa declaração. |
| **LLM08** Contexto oculto (07) | Coberto | Prompt de sistema sem segredo; contexto só com documento público. |
| **LLM09** Vetores e embeddings (08) | Não se aplica | Sem banco vetorial em execução. |
| **LLM10** Saída sem tratamento (05) | Coberto | `validar_saida` (dado pessoal, posologia, citação fora do contexto); o app só exibe texto. |

## Como ligar a geração fora do local

A API se recusa a subir fora de `APP_ENVIRONMENT=local` com `APP_AGENTS_PROVIDER` diferente de `deterministic` sem as declarações abaixo. A mensagem de erro diz o que falta.

```bash
APP_AGENTS_PROVIDER=gemini
APP_GERACAO_LIBERADA=true              # gates do RAGAS e revisão humana aprovados
APP_GEMINI_PLANO_PAGO_CONFIRMADO=true  # conta paga + termo cobrindo o envio ao Gemini
APP_GEMINI_COTA_DIARIA=500             # teto por dia, por processo
```

Com várias réplicas, o teto total é a cota vezes o número de réplicas. Para um teto global, configure também a cota do projeto no Google Cloud.

## Limites conhecidos

- O conjunto de PII é de desenvolvimento (as regras foram ajustadas nele). Generalização se mede num holdout cego fora do repositório, como no guardrail clínico.
- Dado de saúde no texto livre (ex.: "tenho HIV") não é mascarado: o roteiro de gratuidade depende do remédio e da condição. A exposição desse dado ao provedor externo é coberta pela declaração de plano pago e pelo termo de consentimento (auditoria A05).
- `APP_GERACAO_LIBERADA` e `APP_GEMINI_PLANO_PAGO_CONFIRMADO` são declarações: a API confia nelas. Quem liga assume a evidência (relatório do RAGAS, contrato da conta).
