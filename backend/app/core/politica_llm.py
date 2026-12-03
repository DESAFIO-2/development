"""Política de uso de LLM fora do ambiente local (OWASP LLM02, LLM07 e LLM10).

No local nada muda: desenvolvimento, testes e evals usam qualquer provedor.
Fora do local, a API se recusa a subir com geração ligada sem duas declarações
explícitas, porque o padrão determinístico é o único avaliado de ponta a ponta:

- APP_GERACAO_LIBERADA=true: a geração passou nos gates do RAGAS (ADR 0003/0004)
  e na revisão humana. Sem isso, o texto gerado é experimento (diretrizes de
  integridade, regras 1 e 5) e não vai para o cidadão (LLM07, desinformação).
- APP_GEMINI_PLANO_PAGO_CONFIRMADO=true (só com Gemini): a conta é paga e o
  termo de consentimento cobre o envio do texto (já mascarado) a um provedor
  fora do país (LGPD art. 33). Plano gratuito pode usar os prompts (LLM02).
- APP_GROQ_TERMO_CONFIRMADO=true + APP_GROQ_API_KEY (só com Groq): plano sem
  retenção para treino, termo cobrindo envio internacional e chave configurada.
"""

from __future__ import annotations

from app.core.config import Settings


class PoliticaLLMViolada(RuntimeError):
    """Configuração de geração incompatível com o ambiente."""


def validar_politica_llm(cfg: Settings) -> None:
    if cfg.ambiente_local or cfg.agents_provider == "deterministic":
        return
    faltando: list[str] = []
    if not cfg.geracao_liberada:
        faltando.append(
            "APP_GERACAO_LIBERADA=true (geração aprovada nos gates do RAGAS e na revisão humana)"
        )
    if cfg.agents_provider == "gemini" and not cfg.gemini_plano_pago_confirmado:
        faltando.append(
            "APP_GEMINI_PLANO_PAGO_CONFIRMADO=true (conta paga e termo cobrindo o envio ao Gemini)"
        )
    if cfg.agents_provider == "groq":
        if not cfg.groq_termo_confirmado:
            faltando.append(
                "APP_GROQ_TERMO_CONFIRMADO=true "
                "(plano sem uso de prompts para treino e termo cobrindo o envio à Groq)"
            )
        if not cfg.groq_api_key.get_secret_value().strip():
            faltando.append(
                "APP_GROQ_API_KEY=<chave> (chave da API Groq obrigatória fora do local)"
            )
    if faltando:
        raise PoliticaLLMViolada(
            f"APP_AGENTS_PROVIDER={cfg.agents_provider} fora do local exige: "
            + "; ".join(faltando)
            + ". Para servir só o cartão determinístico, use APP_AGENTS_PROVIDER=deterministic."
        )


def validar_politica_stt(cfg: Settings) -> None:
    """Valida ativação de STT externo fora do ambiente local, independente de geração LLM."""
    if cfg.ambiente_local or cfg.stt_provider in {"disabled", "faster_whisper"}:
        return
    if cfg.stt_provider == "whisper_http" and cfg.stt_local_verificado:
        return
    faltando: list[str] = []
    if not cfg.stt_externo_liberado:
        faltando.append(
            "APP_STT_EXTERNO_LIBERADO=true (ativação explícita da capacidade de voz externa)"
        )
    if cfg.stt_provider == "groq_whisper":
        if not cfg.groq_termo_confirmado:
            faltando.append(
                "APP_GROQ_TERMO_CONFIRMADO=true "
                "(plano sem retenção para treino e termo cobrindo envio de áudio à Groq)"
            )
        if not cfg.groq_api_key.get_secret_value().strip():
            faltando.append(
                "APP_GROQ_API_KEY=<chave> (chave da API Groq obrigatória para STT externo)"
            )
    if faltando:
        raise PoliticaLLMViolada(
            f"APP_STT_PROVIDER={cfg.stt_provider} fora do local exige: "
            + "; ".join(faltando)
            + ". Para desativar transcrição externa, use APP_STT_PROVIDER=disabled."
        )
