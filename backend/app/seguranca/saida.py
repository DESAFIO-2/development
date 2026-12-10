"""Camada de saída: o texto da LLM só chega ao cidadão se passar daqui.

Complementa a esteira de entrada (OWASP LLM01) com três regras determinísticas:

- PII na resposta (OWASP LLM02 Sensitive Information Disclosure): CPF, Cartão SUS,
  RG, CRM, CID-10, CEP, endereço, telefone, e-mail ou nome de paciente, com os
  mesmos padrões do `PIIMasker`.
- Orientação de dose, fracionamento, compartilhamento ou troca de remédio
  (OWASP LLM05 Improper Output Handling): ato médico (Lei nº 12.842/2013).
  Frases negadas na mesma cláusula ("não troque o remédio") passam como aviso.
- Citação de documento fora do contexto (OWASP LLM09 Misinformation): toda citação
  `Fonte: ID | título` precisa apontar um chunk que a busca realmente devolveu.

O log registra só a decisão e os motivos, nunca o texto (LGPD).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from pydantic import ValidationError

from app.guardrails.pii import PIIMasker
from app.seguranca.citacoes import ids_citados
from app.seguranca.texto import limpar

if TYPE_CHECKING:
    from app.application.agents import GuidanceBlockDTO, StructuredSynthesisPayload
    from app.application.ports import GenerationResultDTO
    from app.domain.stock_dates import StockStatusCode

logger = logging.getLogger("app.seguranca")

_ACAO = (
    r"\b(?:dobr|aument|diminu|reduz|suspend|interromp|substitu|troc|troqu"
    r"|part|quebr|divid|cort|compartilh|emprest)\w*"
)
_ALVO = (
    r"(?:a dose|as doses|a dosagem|o remedio|os remedios|o medicamento|os medicamentos"
    r"|a medicacao|o comprimido|os comprimidos|a capsula|as capsulas|o xarope)"
)
_QUANTIDADE = r"(?:\d+(?:[.,]\d+)?|um|uma|dois|duas|tres|quatro|cinco|seis|meio|meia)"
_POSOLOGIA = re.compile(
    rf"{_ACAO}(?:\W+\w+){{0,3}}?\W+{_ALVO}"
    rf"|\bde {_QUANTIDADE} em {_QUANTIDADE} ?h(?:oras)?\b"
    rf"|\ba cada {_QUANTIDADE} ?h(?:oras)?\b"
    rf"|\b{_QUANTIDADE} ?(?:x|vezes) (?:ao|por) dia\b"
    rf"|\b(?:tom[ea]r?|us[ea]r?|aplic[ae]r?|inger[iu]\w*) "
    rf"{_QUANTIDADE} (?:comprimidos?|capsulas?|gotas|doses?|ampolas?)\b"
)
# Delimitador de oração (inclui vírgula) impede que negação inicial libere cláusula seguinte.
_FRONTEIRA_CLAUSULA = re.compile(r"(?:[.,;!?]|\b(?:mas|porem|contudo|entretanto|todavia)\b)")
_NEGACAO = re.compile(r"\b(?:nao|nunca|jamais|evite|sem orientacao|sem falar)\b[^.,;!?]{0,40}$")
# Cada documento citado: "Fonte: <ID> | <título>". "[Fonte: Conhecimento Geral]" não
# afirma documento nenhum e por isso não é tratado como citação.
_CITACAO_DOCUMENTO = re.compile(r"fonte\s*:\s*([^|\]\n;]+?)\s*\|", re.IGNORECASE)

_PII = PIIMasker()


@dataclass(frozen=True)
class ResultadoSaida:
    aprovada: bool
    motivos: tuple[str, ...]


def forma_para_regras(texto: str) -> str:
    """Minúscula e sem acento, mas mantendo dígitos (o "8" de "8 em 8 horas")."""
    base = limpar(texto).lower()
    return unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()


def negado_na_clausula(forma: str, inicio: int) -> bool:
    """Há negação na mesma oração, antes de `inicio`? `forma` já normalizada."""
    prefixo = forma[:inicio]
    ultimo_corte = 0
    for fronteira in _FRONTEIRA_CLAUSULA.finditer(prefixo):
        ultimo_corte = fronteira.end()
    return bool(_NEGACAO.search(prefixo[ultimo_corte:]))


def orienta_posologia(texto: str) -> bool:
    """O texto orienta dose, fracionamento, compartilhamento ou troca (fora de negação)?"""
    forma = forma_para_regras(texto)
    return any(
        not negado_na_clausula(forma, achado.start()) for achado in _POSOLOGIA.finditer(forma)
    )


def citacoes_fora_do_contexto(texto: str, ids_contexto: Collection[str]) -> list[str]:
    """IDs citados que não vieram da busca.

    Confere o formato completo (`Fonte: ID | título`) e o curto do protocolo v3
    (`[CHK-ID]`): um ID curto que escapasse da expansão também é citação.
    """
    permitidos = set(ids_contexto)
    normalizado = limpar(texto)
    citados = [m.group(1).strip() for m in _CITACAO_DOCUMENTO.finditer(normalizado)]
    citados.extend(ids_citados(normalizado))
    return [chunk_id for chunk_id in citados if chunk_id not in permitidos]


def validar_saida(texto: str, ids_contexto: Collection[str] = ()) -> ResultadoSaida:
    """Decide se a resposta gerada pode ser mostrada ao cidadão."""
    motivos = [f"PII_{tipo}" for tipo in _PII.mascarar(texto).tipos_detectados]
    if orienta_posologia(texto):
        motivos.append("ORIENTACAO_POSOLOGIA_OU_TROCA")
    if citacoes_fora_do_contexto(texto, ids_contexto):
        motivos.append("CITACAO_FORA_DO_CONTEXTO")
    resultado = ResultadoSaida(aprovada=not motivos, motivos=tuple(motivos))
    logger.info(
        "decisao_saida_llm",
        extra={
            "seguranca_saida_aprovada": resultado.aprovada,
            "seguranca_saida_motivos": list(resultado.motivos),
        },
    )
    return resultado


class ProvenanceAllowlistPort(Protocol):
    """Conjuntos imutáveis out-of-band da Barreira Agregadora (CaMeL/FIDES)."""

    @property
    def allowed_chunk_ids(self) -> frozenset[str]: ...

    @property
    def allowed_cnes(self) -> frozenset[str]: ...

    @property
    def allowed_establishment_ids(self) -> frozenset[str]: ...

    @property
    def allowed_timestamps(self) -> frozenset[str]: ...

    @property
    def stock_statuses(self) -> tuple[tuple[str, str, StockStatusCode], ...]: ...


@dataclass(frozen=True)
class ResultadoValidacao4Estagios:
    """Decisão auditável do validador fail-closed em 4 estágios (SPEC-17 Seção 5.3)."""

    aprovada: bool
    estagio_falha: int | None
    motivos: tuple[str, ...]
    payload: StructuredSynthesisPayload | None = None


_OWA_RUPTURA_RE = re.compile(
    r"\b(?:esta\s+em\s+falta|em\s+falta|sem\s+estoque|sem\s+saldo"
    r"|estoque\s+zerado|saldo\s+zerado|esta\s+zerad[oa]|zerad[oa]|zerou"
    r"|esgotad[oa]|nao\s+(?:ha|tem|possui)\s+(?:no\s+)?estoque"
    r"|indisponivel\s+(?:no\s+estoque|na\s+(?:ubs|unidade|farmacia))"
    r"|esta\s+indisponivel|acabou\s+o\s+estoque|esta\s+faltando|faltando\s+na\s+unidade"
    # Formas negadas de disponibilidade também afirmam ruptura ("não está disponível no
    # estoque"); antes o match de disponibilidade era descartado pela negação e nada disparava.
    r"|nao\s+(?:esta|estao)\s+(?:mais\s+)?disponive(?:l|is)\s+(?:no|em)\s+estoque"
    r"|nao\s+(?:esta|estao)\s+(?:mais\s+)?disponive(?:l|is)\s+na\s+(?:ubs|unidade|farmacia)"
    r"|nao\s+consta(?:m)?\s+(?:mais\s+)?(?:no|em)\s+estoque"
    # "Não tem mais" só afirma ruptura com local ou item de estoque; sem isso
    # ("não há mais informações", "não tem mais receita") é frase comum de orientação.
    r"|nao\s+(?:ha|tem|temos)\s+mais(?:\s+\w+){0,3}?\s+(?:na|no|nesta|nessa|neste|nesse|em)"
    r"\s+(?:ubs|unidade|farmacia|estoque|polo|posto)"
    r"|nao\s+(?:ha|tem|temos)\s+mais\s+(?:(?:o|a|os|as|esse|essa|este|esta)\s+)?"
    r"(?:remedio|medicamento|estoque|saldo|unidades|caixas))\b"
)
_OWA_DISPONIVEL_AGORA_RE = re.compile(
    r"\b(?:(?:ha|tem)\s+(?:em\s+)?estoque(?:\s+disponivel)?(?:\s+(?:agora|hoje|na\s+ubs|na\s+unidade))?"
    r"|esta\s+disponivel\s+(?:em\s+estoque|no\s+estoque|agora|hoje)"
    r"|tem\s+estoque\s+confirmado|disponivel\s+hoje\s+na\s+unidade"
    r"|estoque\s+confirmado(?:\s+agora)?|disponivel\s+agora(?:\s+na\s+unidade)?"
    r"|consta\s+saldo(?:\s+(?:positivo|disponivel))?|saldo\s+(?:positivo|disponivel)"
    r"|(?:ha|tem|com)\s+saldo\b|estoque\s+(?:positivo\s+)?na\s+(?:ubs|unidade|farmacia)"
    r"|estoque\s+em\s+tempo\s+real|disponibilidade\s+garantida|estoque\s+garantido)\b"
)
_CODIGO_INTERNO_TEXTO_RE = re.compile(
    r"\b(?:RESOLVIDO_[A-Z_]+|AMBIGUO_DESAMBIGUACAO|NAO_RESOLVIDO|STOCK_FEED_UNAVAILABLE"
    r"|POSITIVE_SNAPSHOT_[A-Z]+|EXPLICIT_ZERO_FRESH|NOT_IN_PARTIAL_SNAPSHOT_OWA"
    r"|SUSPENSO_POR_CONFLITO|AGUARDANDO_CONFIRMACAO|BLK-[0-9A-Z-]+)\b"
)
_CNES_TEXTO_RE = re.compile(r"\bcnes\s*[:#-]?\s*(\d{7})\b", re.IGNORECASE)
_PFPB_ID_TEXTO_RE = re.compile(r"\b(pfpb-[a-z0-9-]+)\b", re.IGNORECASE)
_UBS_NUM_TEXTO_RE = re.compile(r"\bubs\s+\d+\b", re.IGNORECASE)
_AFIRMA_RETIRADA_UNIDADE_RE = re.compile(
    r"\b(?:retir\w*|disponivel|consta(?:\s+\w+){0,2}|encontr\w*)\s+na\s+(?:ubs|unidade|farmacia)\b"
)
_PFPB_TEMPO_REAL_RE = re.compile(
    r"\b(?:estoque\s+em\s+tempo\s+real\s+na\s+farmacia\s+popular"
    r"|tem\s+(?:em\s+)?estoque(?:\s+agora)?\s+na\s+farmacia\s+popular)\b"
)
_AFIRMA_PADRONIZADO_RE = re.compile(
    r"\b(?:e\s+gratuito\s+no\s+sus|consta\s+na\s+rename|esta\s+padronizado\s+no\s+sus"
    r"|disponivel\s+gratuitamente\s+no\s+sus|retire\s+gratuitamente)\b"
)
_AFIRMA_PFPB_RE = re.compile(r"\b(?:retir\w*\s+na\s+farmacia\s+popular|gratuito\s+na\s+pfpb)\b")
_AFIRMA_CEAF_RE = re.compile(
    r"\b(?:exclusiv\w*\s+(?:no\s+ceaf|na\s+farmacia\s+de\s+alto\s+custo)"
    r"|retir\w*\s+(?:no\s+ceaf|na\s+farmacia\s+de\s+alto\s+custo))\b"
)
_AFIRMA_VTM_COBERTURA_FECHADA_RE = re.compile(
    r"\b(?:cobertura\s+confirmada\s+para\s+esta\s+apresentacao"
    r"|estoque\s+confirmado\s+para\s+esta\s+apresentacao"
    r"|retire\s+(?:diretamente|gratuitamente)\s+na\s+(?:ubs|farmacia\s+popular|ceaf)"
    r"|retire\s+[\w\s]{0,30}?\bna\s+(?:ubs|farmacia\s+popular|ceaf))\b"
)
_AFIRMA_ROTA_FECHADA_RE = re.compile(
    r"\b(?:retire\s+[\w\s]{0,35}?\b(?:na\s+(?:ubs|farmacia\s+popular|ceaf)|no\s+ceaf)"
    r"|pode\s+retirar\s+[\w\s]{0,30}?\b(?:na\s+(?:ubs|farmacia\s+popular)|no\s+ceaf)"
    r"|cobertura\s+confirmada|disponivel\s+gratuitamente\s+na\s+(?:ubs|farmacia\s+popular))\b"
)


def _rejeitar_constante_json(token: str) -> None:
    raise ValueError(f"Constante JSON proibida: {token}")


def _norm_chave(valor: str) -> str:
    return re.sub(r"\s+", " ", forma_para_regras(valor)).strip()


_SUJEITO_DIRETO_SISTEMA_RE = re.compile(
    r"(?:^|[.,;!?]\s*)(?:o\s+|a\s+)?"
    r"(?:painel(?:\s+de\s+estoque(?:\s+temporal)?)?"
    r"|feed(?:\s+de\s+estoque)?"
    r"|sistema(?:\s+de\s+estoque)?"
    r"|cadastro(?:\s+de\s+(?:unidades|farmacias|estoque))?"
    r"|snapshot(?:\s+de\s+estoque)?)\s+$"
)
_SEM_CONSULTA_TEMPO_REAL_RE = re.compile(
    r"\bsem\s+(?:consulta\s+de\s+|confirmacao\s+de\s+|dados\s+de\s+)$"
)


def _tem_match_afirmativo(
    padrao: re.Pattern[str],
    texto: str,
    *,
    ignorar_indisponibilidade_sistema: bool = False,
    ignorar_sem_consulta_tempo_real: bool = False,
) -> bool:
    forma = forma_para_regras(texto)
    for m in padrao.finditer(forma):
        if negado_na_clausula(forma, m.start()):
            continue
        prefixo = forma[: m.start()]
        if ignorar_indisponibilidade_sistema and m.group(0) == "esta indisponivel":
            ultimo_corte = 0
            for fronteira in _FRONTEIRA_CLAUSULA.finditer(prefixo):
                ultimo_corte = fronteira.end()
            if _SUJEITO_DIRETO_SISTEMA_RE.search(prefixo[ultimo_corte:]):
                continue
        if (
            ignorar_sem_consulta_tempo_real
            and m.group(0) == "estoque em tempo real"
            and _SEM_CONSULTA_TEMPO_REAL_RE.search(prefixo)
        ):
            continue
        return True
    return False


def detectar_violacao_owa_texto(
    texto: str,
    stock_statuses: Collection[str],
    *,
    tem_pfpb: bool = False,
) -> list[str]:
    """Detecta violações textuais da epistemologia OWA e da limitação `stock_realtime=False`."""
    motivos: list[str] = []
    statuses = set(stock_statuses)
    if statuses & {"NOT_IN_PARTIAL_SNAPSHOT_OWA", "STOCK_FEED_UNAVAILABLE"}:
        if _tem_match_afirmativo(_OWA_RUPTURA_RE, texto, ignorar_indisponibilidade_sistema=True):
            motivos.append("ESTAGIO4_VIOLACAO_OWA_RUPTURA")
        if _tem_match_afirmativo(
            _OWA_DISPONIVEL_AGORA_RE, texto, ignorar_sem_consulta_tempo_real=True
        ):
            motivos.append("ESTAGIO4_VIOLACAO_OWA_DISPONIBILIDADE")
    elif "POSITIVE_SNAPSHOT_STALE" in statuses and "POSITIVE_SNAPSHOT_FRESH" not in statuses:
        if _tem_match_afirmativo(
            _OWA_DISPONIVEL_AGORA_RE, texto, ignorar_sem_consulta_tempo_real=True
        ):
            motivos.append("ESTAGIO4_VIOLACAO_OWA_STALE")
    if tem_pfpb and _tem_match_afirmativo(_PFPB_TEMPO_REAL_RE, texto):
        motivos.append("ESTAGIO4_VIOLACAO_PFPB_TEMPO_REAL")
    return motivos


def _mascarar_catalogo_publico(texto: str, catalog_strings: Collection[str]) -> str:
    mascarado = texto
    for s in sorted(catalog_strings, key=len, reverse=True):
        if s:
            mascarado = mascarado.replace(s, "[CATALOGO_PUBLICO]")
    return mascarado


def _validar_estagio_4_relacional(
    payload: StructuredSynthesisPayload,
    *,
    blocos: Sequence[GuidanceBlockDTO],
    provenance: ProvenanceAllowlistPort | None,
    input_conflict: bool,
) -> list[str]:
    from app.application.agents import (
        CoberturaItemDTO,
        CoberturaNormativaPayload,
        EstoqueTemporalPayload,
        NormasDocumentacaoPayload,
        RedeCredenciadaPfpbPayload,
        UnidadesTerritoriaisPayload,
    )

    motivos: list[str] = []
    blocos_por_id = {b.block_id: b for b in blocos}

    chunks_blocos: set[str] = set()
    cnes_blocos: set[str] = set()
    estabs_blocos: set[str] = set()
    timestamps_blocos: set[str] = set()
    stock_statuses_todos: set[str] = set()
    tem_pfpb = False
    catalog_strings: set[str] = set()

    cobertura_por_chave: dict[str, list[CoberturaItemDTO]] = {}
    todos_itens_cobertura: list[CoberturaItemDTO] = []
    estoque_por_chave: dict[str, list[EstoqueTemporalPayload]] = {}
    rede_por_unidade: dict[str, str] = {}
    conflito_efetivo = input_conflict

    for bloco in blocos:
        pl = bloco.payload
        if isinstance(pl, CoberturaNormativaPayload):
            if pl.input_conflict:
                conflito_efetivo = True
            for item in pl.items:
                todos_itens_cobertura.append(item)
                for alias in (item.canonical_item, item.dcb_name, item.presentation):
                    if alias:
                        lista = cobertura_por_chave.setdefault(_norm_chave(alias), [])
                        if item not in lista:
                            lista.append(item)
        elif isinstance(pl, NormasDocumentacaoPayload):
            chunks_blocos.update(pl.chunk_ids)
        elif isinstance(pl, EstoqueTemporalPayload):
            stock_statuses_todos.add(pl.stock_status)
            if pl.suspended_by_conflict:
                conflito_efetivo = True
            if pl.canonical_item:
                estoque_por_chave.setdefault(_norm_chave(pl.canonical_item), []).append(pl)
            for ts in (pl.panel_updated_at_utc, pl.item_updated_at_utc):
                if ts:
                    timestamps_blocos.add(ts)
            for u_est in pl.unidades_com_registro:
                if u_est.unidade:
                    catalog_strings.add(u_est.unidade)
                if u_est.cnes:
                    cnes_blocos.add(u_est.cnes)
                    rede_por_unidade[u_est.cnes] = "SUS_DF"
                if u_est.item_updated_at_utc:
                    timestamps_blocos.add(u_est.item_updated_at_utc)
        elif isinstance(pl, RedeCredenciadaPfpbPayload):
            tem_pfpb = True
            if pl.source_declared_updated_at:
                timestamps_blocos.add(pl.source_declared_updated_at)
            for est in pl.estabelecimentos:
                estabs_blocos.add(est.establishment_id)
                rede_por_unidade[est.establishment_id] = "PFPB"
                if est.name:
                    catalog_strings.add(est.name)
                if est.address:
                    catalog_strings.add(est.address)
        elif isinstance(pl, UnidadesTerritoriaisPayload):
            for u_sus in pl.unidades:
                cnes_blocos.add(u_sus.cnes)
                rede_por_unidade[u_sus.cnes] = "SUS_DF"
                if u_sus.name:
                    catalog_strings.add(u_sus.name)
                if u_sus.address:
                    catalog_strings.add(u_sus.address)

    if provenance is not None:
        allowed_chunks = provenance.allowed_chunk_ids
        allowed_cnes = provenance.allowed_cnes
        allowed_estabs = provenance.allowed_establishment_ids
        allowed_timestamps = provenance.allowed_timestamps
        for _, _, st in provenance.stock_statuses:
            stock_statuses_todos.add(st)
    else:
        allowed_chunks = frozenset(chunks_blocos)
        allowed_cnes = frozenset(cnes_blocos)
        allowed_estabs = frozenset(estabs_blocos)
        allowed_timestamps = frozenset(timestamps_blocos)

    allowed_units = allowed_cnes | allowed_estabs
    tem_item_ativo_livre = any(
        i.coverage_status == "ATIVO" and not i.input_conflict for i in todos_itens_cobertura
    )
    todos_vtm_ou_pendentes = bool(todos_itens_cobertura) and not tem_item_ativo_livre
    tem_vtm = any(
        i.resolution_status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
        for i in todos_itens_cobertura
    )
    tem_lasa = any(i.coverage_status == "AGUARDANDO_CONFIRMACAO" for i in todos_itens_cobertura)
    tem_apenas_nao_resolvido = bool(todos_itens_cobertura) and all(
        i.resolution_status == "NAO_RESOLVIDO" or i.route == "NAO_PADRONIZADO"
        for i in todos_itens_cobertura
    )

    # Validações sobre direct_answer (OWA + conflito/VTM/LASA/NAO_RESOLVIDO + PII/posologia).
    motivos.extend(
        detectar_violacao_owa_texto(
            payload.direct_answer,
            stock_statuses_todos,
            tem_pfpb=tem_pfpb,
        )
    )
    if conflito_efetivo and not tem_item_ativo_livre:
        if _tem_match_afirmativo(_AFIRMA_ROTA_FECHADA_RE, payload.direct_answer):
            motivos.append("ESTAGIO4_CONFLITO_TEXTO_PROIBIDO")
    if todos_vtm_ou_pendentes:
        if tem_vtm and _tem_match_afirmativo(
            _AFIRMA_VTM_COBERTURA_FECHADA_RE, payload.direct_answer
        ):
            motivos.append("ESTAGIO4_VTM_TEXTO_PROIBIDO")
        if tem_lasa and _tem_match_afirmativo(_AFIRMA_ROTA_FECHADA_RE, payload.direct_answer):
            motivos.append("ESTAGIO4_LASA_TEXTO_PROIBIDO")
        if tem_apenas_nao_resolvido and _tem_match_afirmativo(
            _AFIRMA_PADRONIZADO_RE, payload.direct_answer
        ):
            motivos.append("ESTAGIO4_TEXTO_CONTRADIZ_COBERTURA")

    res_direct = validar_saida(
        _mascarar_catalogo_publico(payload.direct_answer, catalog_strings),
        allowed_chunks,
    )
    if not res_direct.aprovada:
        motivos.extend(f"ESTAGIO4_SAIDA_{m}" for m in res_direct.motivos)

    allowed_estabs_lower = {eid.lower(): eid for eid in allowed_estabs}
    for m_cnes in _CNES_TEXTO_RE.finditer(payload.direct_answer):
        cnes_txt = m_cnes.group(1)
        if cnes_txt not in allowed_cnes:
            motivos.append(f"ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:{cnes_txt}")
    for m_pfpb in _PFPB_ID_TEXTO_RE.finditer(payload.direct_answer):
        eid_txt = m_pfpb.group(1)
        if eid_txt.lower() not in allowed_estabs_lower:
            motivos.append(f"ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:{eid_txt}")

    def _resolver_cov_item(chave_norm: str) -> CoberturaItemDTO | None:
        candidatos = cobertura_por_chave.get(chave_norm, [])
        if not candidatos:
            return None
        if len(candidatos) == 1:
            return candidatos[0]
        # Match exato em presentation ou canonical_item prevalece; sob empate com conflito,
        # aplica fail-closed.
        for c in candidatos:
            if c.presentation and _norm_chave(c.presentation) == chave_norm:
                return c
        for c in candidatos:
            if _norm_chave(c.canonical_item) == chave_norm:
                return c
        for c in candidatos:
            if c.input_conflict or c.coverage_status == "SUSPENSO_POR_CONFLITO":
                return c
        return candidatos[0]

    blocos_cobertos_por_claims: set[str] = set()
    for claim in payload.claims:
        # Código interno no texto ao cidadão ("RESOLVIDO_PRINCIPIO_ATIVO...", "BLK-2-NORMAS")
        # é defeito de linguagem: rejeita e cai no texto determinístico.
        if _CODIGO_INTERNO_TEXTO_RE.search(claim.statement):
            motivos.append("ESTAGIO4_CODIGO_INTERNO_NO_TEXTO")
        bloco_alvo = blocos_por_id.get(claim.block_id)
        if bloco_alvo is None:
            motivos.append(f"ESTAGIO4_BLOCK_ID_INVALIDO:{claim.block_id}")
            continue
        blocos_cobertos_por_claims.add(claim.block_id)

        # 1. Pertinência a conjunto (chunk_id, unit_code, timestamp_utc) + vínculo estrito ao bloco
        for cid in claim.cited_chunk_ids:
            if cid not in allowed_chunks:
                motivos.append(f"ESTAGIO4_CHUNK_FORA_DO_CONJUNTO:{cid}")
            elif (
                isinstance(bloco_alvo.payload, NormasDocumentacaoPayload)
                and cid not in bloco_alvo.payload.chunk_ids
            ):
                motivos.append(f"ESTAGIO4_CHUNK_FORA_DO_BLOCO:{cid}")

        if claim.unit_code is not None:
            if claim.unit_code not in allowed_units:
                motivos.append(f"ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:{claim.unit_code}")
            else:
                rede_real = rede_por_unidade.get(claim.unit_code)
                if (
                    claim.network is not None
                    and rede_real is not None
                    and claim.network != rede_real
                ):
                    motivos.append(f"ESTAGIO4_REDE_CONTRADITORIA:{claim.unit_code}")
                if isinstance(bloco_alvo.payload, RedeCredenciadaPfpbPayload):
                    estabs_bloco = {e.establishment_id for e in bloco_alvo.payload.estabelecimentos}
                    if rede_real != "PFPB":
                        motivos.append(f"ESTAGIO4_REDE_CONTRADITORIA:{claim.unit_code}")
                    elif claim.unit_code not in estabs_bloco:
                        motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_BLOCO:{claim.unit_code}")
                elif isinstance(bloco_alvo.payload, UnidadesTerritoriaisPayload):
                    cnes_bloco_sus = {u.cnes for u in bloco_alvo.payload.unidades}
                    if rede_real != "SUS_DF":
                        motivos.append(f"ESTAGIO4_REDE_CONTRADITORIA:{claim.unit_code}")
                    elif claim.unit_code not in cnes_bloco_sus:
                        motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_BLOCO:{claim.unit_code}")
                elif not isinstance(bloco_alvo.payload, EstoqueTemporalPayload):
                    motivos.append(f"ESTAGIO4_UNIDADE_EM_BLOCO_NAO_OPERACIONAL:{claim.unit_code}")

        if claim.timestamp_utc is not None:
            if claim.timestamp_utc not in allowed_timestamps:
                motivos.append(f"ESTAGIO4_TIMESTAMP_FORA_DO_CONJUNTO:{claim.timestamp_utc}")
            elif isinstance(bloco_alvo.payload, RedeCredenciadaPfpbPayload):
                if claim.timestamp_utc != bloco_alvo.payload.source_declared_updated_at:
                    motivos.append(f"ESTAGIO4_TIMESTAMP_DESCASADO_DO_BLOCO:{claim.timestamp_utc}")
            elif not isinstance(bloco_alvo.payload, EstoqueTemporalPayload):
                motivos.append(f"ESTAGIO4_TIMESTAMP_DESCASADO_DO_BLOCO:{claim.timestamp_utc}")

        # 2. Consistência relacional de cobertura: (canonical_item, resolution_status, route)
        cov_item: CoberturaItemDTO | None = None
        # Em bloco de normas, um chunk_id DO PRÓPRIO BLOCO no campo de item não afirma nada
        # sobre um medicamento: trata como item vazio em vez de derrubar a síntese inteira.
        item_e_chunk_do_bloco = claim.canonical_item is not None and (
            (
                isinstance(bloco_alvo.payload, NormasDocumentacaoPayload)
                and claim.canonical_item in bloco_alvo.payload.chunk_ids
            )
            # Em territoriais/PFPB a chave do bloco é a RA, não um remédio.
            or (
                isinstance(
                    bloco_alvo.payload, (UnidadesTerritoriaisPayload, RedeCredenciadaPfpbPayload)
                )
                and _norm_chave(claim.canonical_item) == _norm_chave(bloco_alvo.canonical_key or "")
            )
        )
        if claim.canonical_item is not None and not item_e_chunk_do_bloco:
            chave_item = _norm_chave(claim.canonical_item)
            cov_item = _resolver_cov_item(chave_item)
            em_estoque = chave_item in estoque_por_chave
            if cov_item is None and not em_estoque:
                motivos.append(f"ESTAGIO4_ITEM_FORA_DO_CONJUNTO:{claim.canonical_item}")
        elif isinstance(bloco_alvo.payload, CoberturaNormativaPayload):
            # Claim sem canonical_item em bloco de cobertura não pode burlar conflito/VTM/LASA.
            if conflito_efetivo and not tem_item_ativo_livre:
                if claim.route_or_channel is not None or claim.stock_status is not None:
                    motivos.append("ESTAGIO4_CONFLITO_ROTA_OU_ESTOQUE_PROIBIDO")
                if _tem_match_afirmativo(_AFIRMA_ROTA_FECHADA_RE, claim.statement):
                    motivos.append("ESTAGIO4_CONFLITO_TEXTO_PROIBIDO")
            if todos_vtm_ou_pendentes and claim.route_or_channel is not None:
                motivos.append("ESTAGIO4_VTM_OU_LASA_ROTA_PROIBIDA")

        if cov_item is not None:
            item_em_conflito = (
                cov_item.input_conflict or cov_item.coverage_status == "SUSPENSO_POR_CONFLITO"
            )
            if item_em_conflito or (conflito_efetivo and cov_item.route is None):
                if claim.route_or_channel is not None or claim.stock_status is not None:
                    motivos.append("ESTAGIO4_CONFLITO_ROTA_OU_ESTOQUE_PROIBIDO")
                if _tem_match_afirmativo(_AFIRMA_ROTA_FECHADA_RE, claim.statement):
                    motivos.append("ESTAGIO4_CONFLITO_TEXTO_PROIBIDO")
            if cov_item.coverage_status == "AGUARDANDO_CONFIRMACAO":
                if claim.route_or_channel is not None or claim.stock_status is not None:
                    motivos.append("ESTAGIO4_LASA_ROTA_OU_ESTOQUE_PROIBIDO")
                if _tem_match_afirmativo(_AFIRMA_ROTA_FECHADA_RE, claim.statement):
                    motivos.append("ESTAGIO4_LASA_TEXTO_PROIBIDO")
            elif cov_item.resolution_status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO":
                if claim.resolution_status == "RESOLVIDO_APRESENTACAO":
                    motivos.append("ESTAGIO4_VTM_PROMOVIDO_A_VMP")
                if claim.route_or_channel is not None:
                    motivos.append("ESTAGIO4_VTM_ROTA_PROIBIDA")
                if claim.stock_status in {
                    "POSITIVE_SNAPSHOT_FRESH",
                    "POSITIVE_SNAPSHOT_STALE",
                    "EXPLICIT_ZERO_FRESH",
                }:
                    motivos.append("ESTAGIO4_VTM_ESTOQUE_PROIBIDO")
                if _tem_match_afirmativo(_AFIRMA_VTM_COBERTURA_FECHADA_RE, claim.statement):
                    motivos.append("ESTAGIO4_VTM_TEXTO_PROIBIDO")
            else:
                if (
                    claim.resolution_status is not None
                    and claim.resolution_status != cov_item.resolution_status
                ):
                    motivos.append("ESTAGIO4_RESOLUTION_STATUS_CONTRADITORIO")
                if claim.route_or_channel is not None:
                    if cov_item.route is None or _norm_chave(claim.route_or_channel) != _norm_chave(
                        cov_item.route
                    ):
                        motivos.append(
                            f"ESTAGIO4_ROTA_CONTRADITORIA:{claim.route_or_channel}!={cov_item.route}"
                        )
                if cov_item.route == "FARMACIA_ALTO_CUSTO" and not cov_item.pfpb_free:
                    if _tem_match_afirmativo(_AFIRMA_PFPB_RE, claim.statement):
                        motivos.append("ESTAGIO4_TEXTO_CONTRADIZ_ROTA")
                elif cov_item.route == "FARMACIA_POPULAR":
                    if _tem_match_afirmativo(_AFIRMA_CEAF_RE, claim.statement):
                        motivos.append("ESTAGIO4_TEXTO_CONTRADIZ_ROTA")
                elif (
                    cov_item.route == "NAO_PADRONIZADO"
                    or cov_item.resolution_status == "NAO_RESOLVIDO"
                ):
                    if _tem_match_afirmativo(_AFIRMA_PADRONIZADO_RE, claim.statement):
                        motivos.append("ESTAGIO4_TEXTO_CONTRADIZ_COBERTURA")

        # 3. Consistência relacional de estoque (item, unidade, status, timestamp)
        if isinstance(bloco_alvo.payload, EstoqueTemporalPayload):
            est_pl = bloco_alvo.payload
            if est_pl.suspended_by_conflict and claim.stock_status in {
                "POSITIVE_SNAPSHOT_FRESH",
                "POSITIVE_SNAPSHOT_STALE",
                "EXPLICIT_ZERO_FRESH",
            }:
                motivos.append("ESTAGIO4_CONFLITO_ROTA_OU_ESTOQUE_PROIBIDO")
            if (
                claim.canonical_item is not None
                and est_pl.canonical_item
                and _norm_chave(claim.canonical_item) != _norm_chave(est_pl.canonical_item)
            ):
                motivos.append("ESTAGIO4_ITEM_DESCASADO_DO_BLOCO")
            if claim.stock_status is not None and claim.stock_status != est_pl.stock_status:
                motivos.append(
                    f"ESTAGIO4_STOCK_STATUS_CONTRADITORIO:{claim.stock_status}!={est_pl.stock_status}"
                )
            if claim.unit_code is not None:
                cnes_do_bloco = {u.cnes for u in est_pl.unidades_com_registro if u.cnes}
                if claim.unit_code not in cnes_do_bloco:
                    motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_ITEM:{claim.unit_code}")
            if claim.timestamp_utc is not None:
                ts_do_bloco = {t for t in (est_pl.panel_updated_at_utc,) if t}
                if claim.unit_code is not None:
                    unidades_alvo = [
                        u for u in est_pl.unidades_com_registro if u.cnes == claim.unit_code
                    ]
                    ts_unidade = {
                        u.item_updated_at_utc for u in unidades_alvo if u.item_updated_at_utc
                    }
                    if ts_unidade:
                        ts_do_bloco.update(ts_unidade)
                    elif est_pl.item_updated_at_utc:
                        ts_do_bloco.add(est_pl.item_updated_at_utc)
                else:
                    if est_pl.item_updated_at_utc:
                        ts_do_bloco.add(est_pl.item_updated_at_utc)
                    for u_est in est_pl.unidades_com_registro:
                        if u_est.item_updated_at_utc:
                            ts_do_bloco.add(u_est.item_updated_at_utc)
                if claim.timestamp_utc not in ts_do_bloco:
                    motivos.append(f"ESTAGIO4_TIMESTAMP_DESCASADO_DO_ITEM:{claim.timestamp_utc}")
        elif claim.stock_status is not None:
            motivos.append("ESTAGIO4_STOCK_STATUS_EM_BLOCO_NAO_ESTOQUE")

        # 3b. Validação textual de CNES/PFPB e proteção contra citação de unidade sob estoque
        # suprimido ou OWA parcial (impede bypass com `unit_code=None`).
        cnes_mencionados = [m.group(1) for m in _CNES_TEXTO_RE.finditer(claim.statement)]
        pfpb_mencionados = [m.group(1) for m in _PFPB_ID_TEXTO_RE.finditer(claim.statement)]
        for cnes_txt in cnes_mencionados:
            if cnes_txt not in allowed_cnes:
                motivos.append(f"ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:{cnes_txt}")
            elif isinstance(bloco_alvo.payload, EstoqueTemporalPayload):
                cnes_do_bloco = {u.cnes for u in bloco_alvo.payload.unidades_com_registro if u.cnes}
                if cnes_txt not in cnes_do_bloco:
                    motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_ITEM:{cnes_txt}")
            elif isinstance(bloco_alvo.payload, UnidadesTerritoriaisPayload):
                cnes_bloco_sus = {u.cnes for u in bloco_alvo.payload.unidades}
                if cnes_txt not in cnes_bloco_sus:
                    motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_BLOCO:{cnes_txt}")
            elif isinstance(bloco_alvo.payload, RedeCredenciadaPfpbPayload):
                motivos.append(f"ESTAGIO4_REDE_CONTRADITORIA:{cnes_txt}")
            else:
                motivos.append(f"ESTAGIO4_UNIDADE_EM_BLOCO_NAO_OPERACIONAL:{cnes_txt}")

        for eid_txt in pfpb_mencionados:
            if eid_txt.lower() not in allowed_estabs_lower:
                motivos.append(f"ESTAGIO4_UNIDADE_FORA_DO_CONJUNTO:{eid_txt}")
            elif isinstance(bloco_alvo.payload, RedeCredenciadaPfpbPayload):
                estabs_bloco_lower = {
                    e.establishment_id.lower() for e in bloco_alvo.payload.estabelecimentos
                }
                if eid_txt.lower() not in estabs_bloco_lower:
                    motivos.append(f"ESTAGIO4_UNIDADE_DESCASADA_DO_BLOCO:{eid_txt}")
            elif isinstance(
                bloco_alvo.payload, (UnidadesTerritoriaisPayload, EstoqueTemporalPayload)
            ):
                motivos.append(f"ESTAGIO4_REDE_CONTRADITORIA:{eid_txt}")
            else:
                motivos.append(f"ESTAGIO4_UNIDADE_EM_BLOCO_NAO_OPERACIONAL:{eid_txt}")

        if isinstance(bloco_alvo.payload, EstoqueTemporalPayload) and (
            bloco_alvo.payload.suppressed
            or bloco_alvo.payload.stock_status == "NOT_IN_PARTIAL_SNAPSHOT_OWA"
        ):
            if _UBS_NUM_TEXTO_RE.search(
                forma_para_regras(claim.statement)
            ) or _tem_match_afirmativo(_AFIRMA_RETIRADA_UNIDADE_RE, claim.statement):
                motivos.append("ESTAGIO4_UNIDADE_EM_ESTOQUE_SUPRIMIDO")

        # 4. Invariante OWA (avaliado sobre o bloco específico quando de estoque!) + Guardrails
        statuses_claim = (
            [bloco_alvo.payload.stock_status]
            if isinstance(bloco_alvo.payload, EstoqueTemporalPayload)
            else stock_statuses_todos
        )
        motivos.extend(
            detectar_violacao_owa_texto(
                claim.statement,
                statuses_claim,
                tem_pfpb=tem_pfpb or isinstance(bloco_alvo.payload, RedeCredenciadaPfpbPayload),
            )
        )
        res_claim = validar_saida(
            _mascarar_catalogo_publico(claim.statement, catalog_strings),
            allowed_chunks,
        )
        if not res_claim.aprovada:
            motivos.extend(f"ESTAGIO4_SAIDA_{m}" for m in res_claim.motivos)

    # 5. Completude multi-bloco: em respostas multi-bloco (>= 2 blocos com conteúdo), a Q-LLM
    # não pode omitir silenciosamente nenhum bloco obrigatório da Barreira Agregadora.
    blocos_obrigatorios = [
        b.block_id
        for b in blocos
        if b.status in {"OK", "STALE", "UNAVAILABLE"}
        or (
            b.status == "SKIPPED"
            and (
                (isinstance(b.payload, CoberturaNormativaPayload) and b.payload.input_conflict)
                or (
                    isinstance(b.payload, EstoqueTemporalPayload)
                    and (
                        b.payload.suspended_by_conflict
                        or b.payload.presentation_confirmation_required
                        or bool(b.payload.notice)
                    )
                )
            )
        )
    ]
    if len(blocos_obrigatorios) >= 2:
        for req_bid in blocos_obrigatorios:
            if req_bid not in blocos_cobertos_por_claims:
                motivos.append(f"ESTAGIO4_BLOCO_OBRIGATORIO_OMITIDO:{req_bid}")

    return list(dict.fromkeys(motivos))


def validar_sintese_4_estagios(
    result: GenerationResultDTO,
    *,
    blocos: Sequence[GuidanceBlockDTO],
    provenance: ProvenanceAllowlistPort | None = None,
    input_conflict: bool = False,
) -> ResultadoValidacao4Estagios:
    """Valida saída estruturada de Q-LLM em 4 estágios sequenciais (fail-closed, < 1 ms)."""
    from app.application.agents import StructuredSynthesisPayload

    # Estágio 1 — Integridade de Transporte e Término (`finish_reason == "stop"`, zero reparo).
    if result.error_code is not None:
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=1,
            motivos=(f"ESTAGIO1_ERROR_CODE:{result.error_code}",),
        )
    if result.execution_kind != "llm":
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=1,
            motivos=(f"ESTAGIO1_EXECUTION_KIND_INVALIDO:{result.execution_kind}",),
        )
    if result.finish_reason != "stop":
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=1,
            motivos=(f"ESTAGIO1_FINISH_REASON_INVALIDO:{result.finish_reason}",),
        )

    # Estágio 2 — Parse JSON estrito (sem reparo heurístico, sem NaN/Infinity, objeto raiz).
    bruto = result.text.strip()
    if not (bruto.startswith("{") and bruto.endswith("}")):
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=2,
            motivos=("ESTAGIO2_JSON_NAO_OBJETO_ESTRITO",),
        )
    try:
        decodificado = json.loads(bruto, parse_constant=_rejeitar_constante_json)
    except ValueError:
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=2,
            motivos=("ESTAGIO2_JSON_INVALIDO",),
        )
    if not isinstance(decodificado, dict):
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=2,
            motivos=("ESTAGIO2_JSON_NAO_OBJETO",),
        )

    # Estágio 3 — Contrato Pydantic independente (`extra="forbid"`, tipos e comprimentos).
    try:
        payload = StructuredSynthesisPayload.model_validate(decodificado)
    except ValidationError as exc:
        # Diagnóstico sem conteúdo: só o caminho do campo e o tipo do erro (nunca o valor,
        # que pode conter texto gerado). Permite corrigir o contrato a partir dos logs.
        campos = sorted(
            {
                ".".join("*" if isinstance(p, int) else str(p) for p in erro["loc"])
                + ":"
                + erro["type"]
                for erro in exc.errors(include_input=False, include_url=False)
            }
        )
        logger.warning(
            "estagio3_schema_pydantic",
            extra={"campos_invalidos": campos[:12], "total_erros": exc.error_count()},
        )
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=3,
            motivos=("ESTAGIO3_SCHEMA_PYDANTIC", *campos[:5]),
        )

    # Estágio 4 — Pertinência a conjunto, consistência relacional, OWA e guardrails.
    motivos_e4 = _validar_estagio_4_relacional(
        payload,
        blocos=blocos,
        provenance=provenance,
        input_conflict=input_conflict,
    )
    if motivos_e4:
        logger.info(
            "decisao_validador_4_estagios",
            extra={"estagio_falha": 4, "motivos": motivos_e4},
        )
        return ResultadoValidacao4Estagios(
            aprovada=False,
            estagio_falha=4,
            motivos=tuple(motivos_e4),
        )

    logger.info("decisao_validador_4_estagios", extra={"estagio_falha": None, "aprovada": True})
    return ResultadoValidacao4Estagios(
        aprovada=True,
        estagio_falha=None,
        motivos=(),
        payload=payload,
    )
