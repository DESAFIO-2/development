"""União aditiva com slots protegidos sobre HybridRetriever + Parent-Child (SPEC-17 Seção 3)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.application.ports import RetrievalHitDTO, RetrieverPort
from app.domain.stock_dates import parse_source_timestamp_utc
from app.retrieval.complementary_retriever import (
    PREFIXO_FILHO,
    PREFIXO_PAI,
    SECOES_BLOQUEADAS,
    ComplementaryLexicalRetriever,
    texto_aprovado,
)
from app.retrieval.free_text_extractor import _DOSE_NEAR_TOKEN_RE, _NON_DRUG_COMMON_WORDS
from app.retrieval.tabular_matcher import TabularDCBMatcher
from app.retrieval.text_normalizer import normalizar_texto_pt
from app.seguranca.saida import validar_saida

_DATE_ONLY_RE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})$")


def _contem_secao_bloqueada(chunk_id: str) -> bool:
    return any(secao in chunk_id for secao in SECOES_BLOQUEADAS)


def _expandir_exclusoes(excluded_chunk_ids: Iterable[str]) -> frozenset[str]:
    """Normaliza exclusões aceitando IDs curtos (C02-S01-C03 / C02-S01) ou completos."""
    expandidos: set[str] = set()
    for raw in excluded_chunk_ids:
        limpo = raw.strip()
        if not limpo:
            continue
        expandidos.add(limpo)
        sem_filho = limpo.removeprefix(PREFIXO_FILHO)
        sem_pai = limpo.removeprefix(PREFIXO_PAI)
        expandidos.add(sem_filho)
        expandidos.add(sem_pai)
        if not limpo.startswith(PREFIXO_FILHO):
            expandidos.add(f"{PREFIXO_FILHO}{sem_filho}")
        if not limpo.startswith(PREFIXO_PAI):
            expandidos.add(f"{PREFIXO_PAI}{sem_pai}")
    return frozenset(expandidos)


def _vigencia_bitemporal_ativa(
    hit: RetrievalHitDTO,
    reference_utc: datetime,
) -> bool:
    """Filtra normas revogadas (superseded_by) ou fora da janela valid_from..valid_to (fail-closed).

    Qualquer data bitemporal preenchida porém ilegível/inválida é rejeitada (fail-closed).
    Datas puras (YYYY-MM-DD ou DD/MM/YYYY) em valid_to vigoram até o fim do dia (23:59:59).
    """
    if hit.superseded_by and hit.superseded_by.strip():
        return False
    if hit.valid_from is not None and hit.valid_from.strip():
        inicio = parse_source_timestamp_utc(hit.valid_from)
        if inicio is None or reference_utc < inicio:
            return False
    if hit.valid_to is not None and hit.valid_to.strip():
        texto_fim = hit.valid_to.strip()
        fim = parse_source_timestamp_utc(texto_fim)
        if fim is None:
            return False
        if _DATE_ONLY_RE.fullmatch(texto_fim):
            fim = fim + timedelta(hours=23, minutes=59, seconds=59)
        if reference_utc > fim:
            return False
    return True


def _consulta_farmaco_fora_catalogo(query: str, tabular: TabularDCBMatcher | None) -> bool:
    """Detecta menção de fármaco + concentração sem correspondência no catálogo SUS.

    Usa adjacência `<candidato_farmaco> <dose>` (ignorando termos comuns como '100% gratuito')
    para preservar abstenção diante de medicamentos fora do elenco (ex.: tirzepatida 5 mg,
    minoxidil 5%) sem bloquear consultas normativas que apenas contenham percentuais.
    """
    if tabular is None:
        return False
    norm_q = normalizar_texto_pt(query)
    # Restaura '%' e ',' para detecção exata de padrões como "minoxidil 5%" ou "zolpramida 2,5 mg".
    mencoes_com_dose = [
        m.group("cand").lower()
        for m in _DOSE_NEAR_TOKEN_RE.finditer(query)
        if normalizar_texto_pt(m.group("cand")) not in _NON_DRUG_COMMON_WORDS
    ]
    if not mencoes_com_dose:
        mencoes_com_dose = [
            m.group("cand").lower()
            for m in _DOSE_NEAR_TOKEN_RE.finditer(norm_q)
            if m.group("cand").lower() not in _NON_DRUG_COMMON_WORDS
        ]
    if not mencoes_com_dose:
        return False
    return len(tabular.casar(query)) == 0


class NormativeUnionRetriever(RetrieverPort):
    """Adaptador de união aditiva com slots protegidos (k_base + k_pc) e filtro pós-expansão.

    Regras contratuais (SPEC-17 Seção 3):
    - Reserva k_base slots protegidos (padrão 3) para o ranking legado do HybridRetriever,
      preservando integralmente a ordem relativa validada nos Golden Sets v1/v2.
    - Aloca até k_pc slots complementares (padrão 2) para seções-pai promovidas pelo
      ComplementaryLexicalRetriever quando habilitado.
    - Deduplica pai/filho in-place no próprio slot base quando o pai cobre um filho já presente
      nos slots protegidos, sem deslocar evidências dos Golden Sets legados.
    - Reafirma filtro pós-expansão: SECOES_BLOQUEADAS (C10-S01), excluded_chunk_ids,
      texto_aprovado() / validar_saida() e vigência bitemporal (superseded_by / valid_to).
    - Suporta k=0 (top_k <= 0 retorna lista vazia imediatamente).
    """

    def __init__(
        self,
        base_retriever: RetrieverPort,
        complementary_retriever: ComplementaryLexicalRetriever | None = None,
        *,
        k_base: int = 3,
        k_pc: int = 2,
        excluded_chunk_ids: Iterable[str] = (),
        reference_utc: datetime | None = None,
    ) -> None:
        if k_base < 0 or k_pc < 0:
            raise ValueError("k_base e k_pc devem ser não negativos.")
        self._base = base_retriever
        self._complementary = complementary_retriever
        self._k_base = k_base
        self._k_pc = k_pc
        self._excluded_ids = _expandir_exclusoes(excluded_chunk_ids)
        self._reference_utc = reference_utc

    @property
    def tabular(self) -> TabularDCBMatcher | None:
        """Expõe o matcher tabular subjacente para compatibilidade com consult_norms."""
        cand = getattr(self._base, "tabular", None)
        return cand if isinstance(cand, TabularDCBMatcher) else None

    @property
    def default_top_k(self) -> int:
        """Orçamento total padrão de evidências (k_base protegido + k_pc quando ativo)."""
        if self._complementary is None:
            return self._k_base
        return self._k_base + self._k_pc

    def _agora_utc(self) -> datetime:
        if self._reference_utc is not None:
            ref = self._reference_utc
            return ref.replace(tzinfo=UTC) if ref.tzinfo is None else ref.astimezone(UTC)
        return datetime.now(UTC)

    def _hit_aprovado(
        self,
        hit: RetrievalHitDTO,
        ref_utc: datetime,
        *,
        exigir_validar_saida: bool = False,
    ) -> bool:
        if hit.chunk_id in self._excluded_ids or _contem_secao_bloqueada(hit.chunk_id):
            return False
        if not _vigencia_bitemporal_ativa(hit, ref_utc):
            return False
        if not hit.text.strip():
            return False
        if exigir_validar_saida:
            return validar_saida(hit.text).aprovada and texto_aprovado(hit.text)
        return True

    def search(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 0.18,
    ) -> list[RetrievalHitDTO]:
        """Executa união aditiva com slots protegidos, respeitando k=0 e pós-expansão."""
        if top_k <= 0:
            return []

        ref_utc = self._agora_utc()
        margem = len(self._excluded_ids) + 3 if self._excluded_ids else 0
        if self._complementary is None or self._k_pc == 0:
            base_raw = self._base.search(query, top_k=top_k + margem, min_score=min_score)
            return [h for h in base_raw if self._hit_aprovado(h, ref_utc)][:top_k]

        base_limit = min(top_k, self._k_base)
        base_raw = (
            self._base.search(query, top_k=base_limit + margem, min_score=min_score)
            if base_limit > 0
            else []
        )
        base_slots = [h for h in base_raw if self._hit_aprovado(h, ref_utc)][:base_limit]

        # Se o recuperador base absteve para uma consulta com dose específica de medicamento
        # fora do elenco SUS, preservar abstenção (não promover normas genéricas).
        if not base_slots and _consulta_farmaco_fora_catalogo(query, self.tabular):
            return []

        secoes = self._complementary.search(
            query,
            top_k=self._k_pc + len(base_slots) + margem + 2,
        )

        # Deduplicação pai/filho preservando a ordem e os slots protegidos do ranking base.
        pais_inseridos: set[str] = set()
        comp_slots: list[RetrievalHitDTO] = []
        base_atual: list[RetrievalHitDTO] = list(base_slots)

        for secao in secoes:
            ev = secao.evidencia
            pai_id = ev.chunk_id.removeprefix(PREFIXO_PAI)
            if (
                pai_id in SECOES_BLOQUEADAS
                or pai_id in self._excluded_ids
                or ev.chunk_id in self._excluded_ids
                or any(cid in self._excluded_ids for cid in secao.child_ids)
                or not self._hit_aprovado(ev, ref_utc, exigir_validar_saida=True)
            ):
                continue
            if ev.chunk_id in pais_inseridos:
                continue

            filhos_set = set(secao.child_ids)
            indices_cobertos = [
                idx
                for idx, h in enumerate(base_atual)
                if h.chunk_id == ev.chunk_id or h.chunk_id in filhos_set
            ]
            if indices_cobertos:
                primeiro_idx = indices_cobertos[0]
                slot_score = base_atual[primeiro_idx].score
                base_atual[primeiro_idx] = replace(ev, score=slot_score)
                # Remove apenas filhos extras do MESMO pai que estivessem duplicados depois.
                extras = set(indices_cobertos[1:])
                if extras:
                    base_atual = [h for i, h in enumerate(base_atual) if i not in extras]
                pais_inseridos.add(ev.chunk_id)
                continue

            if len(comp_slots) < self._k_pc:
                comp_slots.append(ev)
                pais_inseridos.add(ev.chunk_id)

        combinado = [*base_atual, *comp_slots]
        return combinado[:top_k]


__all__ = ["NormativeUnionRetriever"]
