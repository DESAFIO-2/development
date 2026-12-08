"""Renderização determinística de resumos operacionais da Barreira Agregadora (Onda 4)."""

from __future__ import annotations

from app.agents.specialists import AggregatorBarrierResult
from app.application.input_merge import MergedMedicationItem


def renderizar_resumo_operacional(
    *,
    barrier: AggregatorBarrierResult,
    merged_items: tuple[MergedMedicationItem, ...],
    conflict_warnings: tuple[str, ...],
    disambiguation_candidates: tuple[str, ...],
    unresolved_items: tuple[str, ...],
    include_vtm_summary: bool,
) -> list[str]:
    """Formata trechos determinísticos objetivos da Barreira (OWA estrito, sem inferir falta)."""
    linhas: list[str] = []

    if conflict_warnings:
        linhas.append("Atenção — divergência detectada nos dados informados:")
        linhas.extend(f"- {aviso}" for aviso in conflict_warnings)

    if disambiguation_candidates:
        opcoes = ", ".join(disambiguation_candidates[:6])
        linhas.append(
            "Confirmação necessária antes de indicar cobertura ou estoque (possível semelhança "
            f"entre nomes de medicamentos): você quis dizer {opcoes}? Confirme o nome exato e a "
            "concentração na receita."
        )

    if unresolved_items:
        nomes_nr = ", ".join(unresolved_items[:5])
        linhas.append(
            f"Não foi possível identificar com segurança no catálogo oficial do SUS: {nomes_nr}. "
            "Por isso não é possível confirmar cobertura nem consultar estoque específico; "
            "verifique a grafia exata e a concentração na receita."
        )

    dcbs_vtm_no_estoque: set[str] = set()
    for out in barrier.ordered_outcomes:
        if out.specialist == "specialist_stock":
            for entry in out.payload.get("entries", []):
                if entry.get("presentation_confirmation_required"):
                    dcb_e = str(entry.get("canonical_item") or "").strip().lower()
                    if dcb_e:
                        dcbs_vtm_no_estoque.add(dcb_e)

    if include_vtm_summary:
        for item in merged_items:
            if (
                item.coverage_status == "ATIVO_APENAS_PRINCIPIO_ATIVO"
                and item.resolution.status == "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO"
                and item.resolution.dcb_canonica
                and item.resolution.dcb_canonica.lower() not in dcbs_vtm_no_estoque
            ):
                aprs = ", ".join(
                    f"{m.dcb_name} {m.concentration} ({m.pharmaceutical_form})"
                    for m in item.resolution.apresentacoes_padronizadas[:5]
                )
                linhas.append(
                    f"Princípio ativo identificado ({item.resolution.dcb_canonica}), mas sem "
                    "apresentação completa confirmada. Apresentações padronizadas no catálogo: "
                    f"{aprs}. Informe a concentração e forma farmacêutica da receita para "
                    "confirmar a cobertura e a rota específica."
                )

    for out in barrier.ordered_outcomes:
        if out.specialist == "specialist_stock":
            if (
                out.payload.get("suspended_by_conflict")
                or out.payload.get("territorio_nao_resolvido")
            ) and not out.payload.get("entries"):
                notice = out.payload.get("notice")
                if isinstance(notice, str) and notice and notice not in linhas:
                    linhas.append(notice)
                continue
            for entry in out.payload.get("entries", []):
                item_nome = str(entry.get("canonical_item") or "item consultado")
                status_owa = str(entry.get("stock_status") or "STOCK_FEED_UNAVAILABLE")
                panel_ts = entry.get("panel_updated_at_utc")
                item_ts = entry.get("item_updated_at_utc")
                unidades = entry.get("unidades_com_registro", [])

                if entry.get("presentation_confirmation_required"):
                    aprs = ", ".join(entry.get("apresentacoes_padronizadas", [])[:5])
                    linhas.append(
                        f"Princípio ativo identificado ({item_nome}), mas sem apresentação "
                        "completa confirmada — estoque específico não consultado. "
                        f"Apresentações padronizadas no catálogo: {aprs}. Informe a concentração "
                        "e forma farmacêutica da receita para confirmar cobertura, rota e "
                        "disponibilidade específica."
                    )
                elif status_owa == "STOCK_FEED_UNAVAILABLE":
                    linhas.append(
                        f"Estoque temporal indisponível ou desatualizado (>24h) para {item_nome}: "
                        "números vencidos foram suprimidos por segurança. Confirme diretamente "
                        "na UBS, no polo CEAF, no Meu SUS Digital ou pelo Disque 136."
                    )
                elif status_owa == "NOT_IN_PARTIAL_SNAPSHOT_OWA":
                    ts_info = f" (coleta global do painel: {panel_ts})" if panel_ts else ""
                    linhas.append(
                        f"Retrato parcial de estoque UBS para {item_nome}{ts_info}: o item não "
                        "aparece listado no recorte positivo consultado, o que não permite afirmar "
                        "ruptura ou indisponibilidade na unidade. Confirme diretamente na UBS "
                        "de referência."
                    )
                elif status_owa == "POSITIVE_SNAPSHOT_FRESH":
                    nomes_u = ", ".join(
                        str(u.get("unidade") or "") for u in unidades[:3] if u.get("unidade")
                    )
                    linhas.append(
                        f"Registro positivo recente de estoque para {item_nome} "
                        f"(atualização do item: {item_ts}; coleta do painel: {panel_ts}): "
                        f"{nomes_u}. O saldo pode variar ao longo do dia."
                    )
                elif status_owa == "POSITIVE_SNAPSHOT_STALE":
                    nomes_u = ", ".join(
                        str(u.get("unidade") or "") for u in unidades[:3] if u.get("unidade")
                    )
                    nota_ts = (
                        f"coleta global do painel em {panel_ts} sem confirmação individual recente"
                        if not item_ts
                        else f"última atualização do item em {item_ts}"
                    )
                    linhas.append(
                        f"Registro histórico de estoque (aviso de defasagem — {nota_ts}) para "
                        f"{item_nome}: {nomes_u}. A data do painel não comprova disponibilidade "
                        "atual; confirme antes de se deslocar."
                    )
                elif status_owa == "EXPLICIT_ZERO_FRESH":
                    linhas.append(
                        f"A fonte oficial registrou indisponibilidade recente para {item_nome} "
                        f"(atualização: {item_ts}). Verifique alternativas na rede credenciada "
                        "ou confirme com a unidade."
                    )

        elif out.specialist == "specialist_territorial":
            if out.payload.get("territorio_nao_resolvido"):
                notice_terr = out.payload.get("notice")
                if isinstance(notice_terr, str) and notice_terr and notice_terr not in linhas:
                    linhas.append(notice_terr)
                continue
            ra_label = out.payload.get("ra_consultada") or "Distrito Federal"
            sus_data = out.payload.get("sus_df", {})
            pfpb_data = out.payload.get("pfpb", {})
            if sus_data.get("status") == "OK":
                nomes_sus = "; ".join(
                    f"{u['name']} ({u['address']})" for u in sus_data.get("unidades", [])[:3]
                )
                linhas.append(f"Unidades públicas SUS-DF em {ra_label}: {nomes_sus}.")
            elif sus_data.get("status") == "UNAVAILABLE":
                linhas.append(
                    "Cadastro de unidades públicas SUS-DF temporariamente indisponível "
                    "para consulta local."
                )
            if pfpb_data.get("status") == "OK":
                nomes_pfpb = "; ".join(
                    f"{u['name']} ({u['address']})"
                    for u in pfpb_data.get("estabelecimentos", [])[:3]
                )
                linhas.append(
                    f"Rede credenciada Farmácia Popular (PFPB) em {ra_label} "
                    f"(sem consulta de estoque em tempo real): {nomes_pfpb}."
                )
            elif pfpb_data.get("status") == "UNAVAILABLE":
                linhas.append(
                    "Cadastro da rede credenciada Farmácia Popular (PFPB) temporariamente "
                    "indisponível para consulta local."
                )

    for notice in barrier.abstention_notices:
        if notice not in conflict_warnings and notice not in linhas:
            linhas.append(notice)

    return linhas


__all__ = ["renderizar_resumo_operacional"]
