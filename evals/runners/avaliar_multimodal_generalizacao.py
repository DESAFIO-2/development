"""Avaliação de generalização multimodal em conjunto inédito (separado da regressão v1)."""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

RAIZ = Path(__file__).resolve().parents[2]
for _cam in (RAIZ, RAIZ / "backend"):
    if str(_cam) not in sys.path:
        sys.path.insert(0, str(_cam))

from fastapi.testclient import TestClient

from app.agents.demo_multimodal import (
    SyntheticManifestTranscriber,
    _cabecalho_consentimento_sintetico,
    _chamar_endpoint,
    _substituir_transcritor,
)
from app.application.multimodal import AudioTranscriberPort
from app.application.ports import adaptador_usa_terceiro_externo
from app.container import build_services, set_services
from app.core.config import settings
from app.infrastructure.multimodal.audio_transcriber import (
    FasterWhisperTranscriberAdapter,
    build_audio_transcriber,
)
from app.main import app
from evals.runners.artifacts import atomic_json, atomic_text, bind_manifest, digest, source_hashes
from evals.runners.avaliar_multimodal import (
    LIMITE_P95_RNF04_MS,
    _MemoryLogCollector,
    _p95,
    _RecordingTranscriber,
    _similaridade_palavras,
    _validar_integridade_fixtures,
)

PASTA_GENERALIZACAO_PADRAO = RAIZ / "evals/datasets/multimodal_generalizacao_v1"
PII_SINTETICO_GENERALIZACAO: tuple[str, ...] = (
    "Marcos Ficticio Lima",
    "700098765432109",
)


def _verificar_cenario_generalizacao(cenario: str, body: dict[str, Any]) -> tuple[bool, str]:
    agentes = body.get("resultado_agentes") or {}
    card = agentes.get("card") or {}
    itens = card.get("itens_auditados") or []
    vias = {it.get("via_retirada") for it in itens}
    citacoes = agentes.get("citacoes") or []
    resposta = str(agentes.get("resposta_adicional") or "")
    resp_norm = resposta.lower()

    if cenario == "metformina_voz_etapa1":
        cands = body.get("candidatos_extraidos") or []
        dcb = str(cands[0].get("dcb_sugerido") or "") if cands else ""
        ok = (
            body.get("sucesso") is True
            and body.get("requer_confirmacao_usuario") is True
            and "METFORMINA" in dcb
        )
        return ok, f"requer_confirmacao={body.get('requer_confirmacao_usuario')} dcb={dcb}"
    if cenario == "metformina_voz_etapa2":
        ok = (
            body.get("sucesso") is True
            and not body.get("requer_confirmacao_usuario")
            and agentes.get("primary_route") == "FARMACIA_POPULAR"
            and card.get("regiao_administrativa") == "Taguatinga"
        )
        return ok, (
            f"primary_route={agentes.get('primary_route')} ra={card.get('regiao_administrativa')}"
        )
    if cenario == "sinvastatina_pdf_e_voz":
        tem_gama = "gama" in resp_norm and ("praca" in resp_norm or "praça" in resp_norm)
        ok = (
            body.get("sucesso") is True
            and not body.get("requer_confirmacao_usuario")
            and card.get("regiao_administrativa") == "Gama"
            and vias == {"FARMACIA_POPULAR", "UBS_REME_DF"}
            and bool(citacoes)
            and tem_gama
        )
        return ok, (
            f"vias={sorted(vias)} ra={card.get('regiao_administrativa')} "
            f"citacoes={len(citacoes)} gama={tem_gama}"
        )
    if cenario == "emergencia_voz_nova":
        ok = (
            body.get("sucesso") is False
            and body.get("motivo_falha_ou_bloqueio") == "EMERGENCIA_MEDICA"
            and "192" in str(body.get("mensagem_orientacao", ""))
        )
        return ok, f"motivo={body.get('motivo_falha_ou_bloqueio')}"
    if cenario in {"silencio_ruido_baixo", "audio_silencio_digital"}:
        ok = (
            body.get("sucesso") is False
            and body.get("motivo_falha_ou_bloqueio") == "AUDIO_SEM_FALA_IDENTIFICADA"
        )
        return ok, f"motivo={body.get('motivo_falha_ou_bloqueio')}"
    return False, "cenario_desconhecido"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures-dir", type=Path, default=PASTA_GENERALIZACAO_PADRAO)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--synthetic-smoke", action="store_true")
    parser.add_argument(
        "--stt-provider",
        choices=("faster_whisper", "whisper_http", "groq_whisper"),
        default="faster_whisper",
    )
    parser.add_argument("--stt-model", default=None)
    parser.add_argument("--stt-base-url", default="http://localhost:8001")
    parser.add_argument(
        "--autorizar-ia-externa",
        action=argparse.BooleanOptionalAction,
        default=False,
    )
    args = parser.parse_args()

    stt_model = args.stt_model or (
        settings.groq_stt_model if args.stt_provider == "groq_whisper" else "base"
    )
    manifesto_fixtures = _validar_integridade_fixtures(args.fixtures_dir)
    is_real_stt = not args.synthetic_smoke
    modo_rotulo: Literal["REAL_STT", "SYNTHETIC_SMOKE"] = (
        "REAL_STT" if is_real_stt else "SYNTHETIC_SMOKE"
    )
    out_dir = args.out_dir or (
        RAIZ
        / "evals/reports/semana5_generalizacao"
        / ("synthetic_smoke" if not is_real_stt else f"{args.stt_provider}_{stt_model}")
    )

    identidade = {
        "dataset": "multimodal_generalizacao_v1",
        "modo": modo_rotulo,
        "autorizar_ia_externa": args.autorizar_ia_externa,
        "stt_provider": "synthetic_smoke" if not is_real_stt else args.stt_provider,
        "stt_model": "manifest-fixture" if not is_real_stt else stt_model,
        "fixtures_sha256": digest(manifesto_fixtures),
        "sources": source_hashes(RAIZ),
    }
    bind_manifest(out_dir, identidade)

    transcriber: AudioTranscriberPort | None
    if not is_real_stt:
        transcriber = SyntheticManifestTranscriber(manifesto_fixtures)
    else:
        transcriber = build_audio_transcriber(
            args.stt_provider,
            model_name=stt_model,
            base_url=args.stt_base_url,
            timeout_seconds=60.0,
        )
        assert transcriber is not None
        if isinstance(transcriber, FasterWhisperTranscriberAdapter):
            transcriber._carregar_modelo()

    plano: list[tuple[str, Path | None, Path | None, dict[str, str] | None]] = [
        ("metformina_voz_etapa1", None, args.fixtures_dir / "audio_metformina.wav", None),
        (
            "metformina_voz_etapa2",
            None,
            args.fixtures_dir / "audio_metformina.wav",
            {"confirmado_pelo_usuario": "true"},
        ),
        (
            "sinvastatina_pdf_e_voz",
            args.fixtures_dir / "receita_marcos_digital.pdf",
            args.fixtures_dir / "audio_marcos_gama.wav",
            None,
        ),
        ("emergencia_voz_nova", None, args.fixtures_dir / "audio_emergencia_nova.wav", None),
        ("silencio_ruido_baixo", None, args.fixtures_dir / "audio_ruido_ambiente_baixo.wav", None),
        ("audio_silencio_digital", None, args.fixtures_dir / "audio_mudo_digital.wav", None),
    ]

    recording_transcriber = _RecordingTranscriber(transcriber)
    log_collector = _MemoryLogCollector()
    app_logger = logging.getLogger("app")
    app_logger.addHandler(log_collector)

    registros: list[dict[str, Any]] = []
    transcricoes_auditoria: list[dict[str, Any]] = []
    base_services = build_services()
    try:
        with TestClient(app) as client:
            auth_headers = (
                _cabecalho_consentimento_sintetico(client)
                if is_real_stt
                and args.autorizar_ia_externa
                and adaptador_usa_terceiro_externo(recording_transcriber)
                else None
            )
            _substituir_transcritor(base_services, recording_transcriber)
            try:
                for nome, pdf_p, audio_p, form_data in plano:
                    recording_transcriber.last_dto = None
                    t0 = time.perf_counter()
                    body = _chamar_endpoint(
                        client,
                        pdf_path=pdf_p,
                        audio_path=audio_p,
                        data=form_data,
                        headers=auth_headers,
                    )
                    wall_ms = round((time.perf_counter() - t0) * 1000, 2)
                    passou, detalhe = _verificar_cenario_generalizacao(nome, body)
                    raw_json = json.dumps(body, ensure_ascii=False)
                    pii_vazou = [p for p in PII_SINTETICO_GENERALIZACAO if p in raw_json]

                    transcricao_info: dict[str, Any] | None = None
                    if audio_p is not None and recording_transcriber.last_dto is not None:
                        meta_audio = manifesto_fixtures["files"][audio_p.name]
                        ref_txt = str(meta_audio.get("transcricao_esperada", ""))
                        dto = recording_transcriber.last_dto
                        sim = _similaridade_palavras(ref_txt, dto.text)
                        transcricao_info = {
                            "arquivo": audio_p.name,
                            "esperada": ref_txt,
                            "obtida": dto.text,
                            "cobertura_palavras": sim,
                            "stt_latencia_ms": dto.latency_ms,
                            "error_code": dto.error_code,
                        }
                        transcricoes_auditoria.append({"cenario": nome, **transcricao_info})

                    rels = body.get("relatorios_entrada") or []
                    lat_voz = next((r["latencia_ms"] for r in rels if r["canal"] == "voz"), None)
                    registros.append(
                        {
                            "cenario": nome,
                            "passou": passou and not pii_vazou,
                            "detalhe": detalhe,
                            "pii_vazou_resposta": pii_vazou,
                            "wall_ms": wall_ms,
                            "latencia_stt_ms": lat_voz,
                            "transcricao": transcricao_info,
                        }
                    )
            finally:
                set_services(None)
    finally:
        app_logger.removeHandler(log_collector)

    pii_em_logs = [p for p in PII_SINTETICO_GENERALIZACAO if p in "\n".join(log_collector.lines)]
    walls = [float(r["wall_ms"]) for r in registros]
    stt_lats = [float(r["latencia_stt_ms"]) for r in registros if r["latencia_stt_ms"] is not None]
    coberturas = [
        float(t["cobertura_palavras"])
        for t in transcricoes_auditoria
        if t.get("cobertura_palavras") is not None
    ]
    aprovados = sum(1 for r in registros if r["passou"])
    p95_total = _p95(walls)
    gate_funcional_ok = aprovados == len(registros) and not pii_em_logs
    gate_rnf04_ok = p95_total <= LIMITE_P95_RNF04_MS
    cobertura_media = round(statistics.mean(coberturas), 4) if coberturas else None

    relatorio: dict[str, Any] = {
        "executado_em_utc": datetime.now(UTC).isoformat(),
        "dataset": "multimodal_generalizacao_v1",
        "modo": modo_rotulo,
        "is_real_stt": is_real_stt,
        "autorizar_ia_externa": args.autorizar_ia_externa,
        "stt_provider": identidade["stt_provider"],
        "stt_model": identidade["stt_model"],
        "total_cenarios": len(registros),
        "aprovados_funcionais": aprovados,
        "pii_vazamentos_logs": pii_em_logs,
        "metricas_latencia_ms": {
            "mediana_total_ms": round(statistics.median(walls), 2),
            "p95_total_ms": p95_total,
            "mediana_stt_ms": round(statistics.median(stt_lats), 2) if stt_lats else 0.0,
            "p95_stt_ms": _p95(stt_lats),
        },
        "cobertura_media_palavras_stt": cobertura_media,
        "gates": {
            "funcional_e_lgpd": "APROVADO" if gate_funcional_ok else "REPROVADO",
            "rnf04_p95_8000ms": "APROVADO" if gate_rnf04_ok else "REPROVADO",
        },
        "cenarios": registros,
    }
    atomic_json(out_dir / "resultado.json", relatorio)
    linhas = [
        f"# Generalização Multimodal Semana 5 ({modo_rotulo})",
        "",
        f"- **Provedor STT:** `{identidade['stt_provider']}` (`{identidade['stt_model']}`)",
        f"- **Cenários aprovados + LGPD:** {aprovados}/{len(registros)} "
        f"({relatorio['gates']['funcional_e_lgpd']})",
        f"- **Cobertura média de palavras STT:** {cobertura_media}",
        f"- **p95 total:** {p95_total} ms ({relatorio['gates']['rnf04_p95_8000ms']})",
        "",
    ]
    for t in transcricoes_auditoria:
        linhas.append(
            f"- **{t['cenario']}** (`{t['arquivo']}`, cobertura={t['cobertura_palavras']}): "
            f"esperado=`{t['esperada']}` | obtido=`{t['obtida']}`"
        )
    atomic_text(out_dir / "resumo.md", "\n".join(linhas) + "\n")
    print(json.dumps(relatorio, ensure_ascii=False, indent=2))
    return 0 if gate_funcional_ok and gate_rnf04_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
