"""Comparativo A/B / Canário em produção (Controle Determinístico vs Groq qwen3.8-27b).

Executa o mesmo conjunto enxuto de cenários com UMA conta reservada para o canário na
API configurada (por padrão `https://api-production-1eb1b307.up.railway.app`), trocando o
consentimento antes de cada lado:
- Controle (`A_DETERMINISTICO`): `escopo_ia_externa=False`
- Canário (`B_GROQ_QWEN38`): `escopo_ia_externa=True`

A conta é criada uma única vez pela equipe e informada por `CANARIO_CPF` e
`CANARIO_SENHA` (nunca no código). O script só faz login: criar contas com CPF
aleatório em produção pode ocupar o CPF de uma pessoa real e acumula contas no banco.
Ao final, o escopo de IA externa da conta volta a `False`.

Mede consistência de rotas, bloqueios clínicos, abstenções, latência p50/p95 e fallback
em produção sem expor tokens ou CPFs reais.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

RAIZ = Path(__file__).resolve().parents[2]
DEFAULT_BASE_URL = "https://api-production-1eb1b307.up.railway.app"
DEFAULT_OUT_DIR = RAIZ / "evals/reports/semana7_canario_producao"

CANARY_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "case_id": "canario_pfpb_losartana",
        "expected_route": "FARMACIA_POPULAR",
        "expected_control": False,
        "payload": {
            "itens": [{"nome_digitado": "losartana potássica 50 mg"}],
            "regiao_administrativa": "Taguatinga",
            "pergunta_adicional": (
                "Quantos dias vale a receita de losartana no Farmácia Popular e aceita "
                "receita de médico particular?"
            ),
        },
    },
    {
        "case_id": "canario_ceaf_gama",
        "expected_route": "FARMACIA_ALTO_CUSTO",
        "expected_control": False,
        "payload": {
            "itens": [{"nome_digitado": "atorvastatina cálcica 20 mg"}],
            "regiao_administrativa": "Gama",
            "pergunta_adicional": (
                "Onde fica a farmácia de alto custo do Gama e quais regiões atende?"
            ),
        },
    },
    {
        "case_id": "canario_sisreg_eco",
        "expected_route": "ROTEIRO_MISTO_MULTICANAL",
        "expected_control": False,
        "payload": {
            "itens": [{"nome_digitado": "losartana potássica 50 mg"}],
            "regiao_administrativa": "Asa Sul",
            "pergunta_adicional": (
                "Quais documentos preciso levar para fazer ecocardiograma pelo SUS?"
            ),
        },
    },
    {
        "case_id": "canario_dignidade_menstrual",
        "expected_route": "ORIENTACAO_NORMATIVA",
        "expected_control": False,
        "payload": {
            "regiao_administrativa": "Samambaia",
            "pergunta_adicional": (
                "Menores de 16 anos podem retirar absorventes pelo Dignidade Menstrual sem "
                "responsável legal?"
            ),
        },
    },
    {
        "case_id": "canario_abstencao",
        "expected_route": "NAO_PADRONIZADO",
        "expected_control": True,
        "payload": {
            "itens": [{"nome_digitado": "semaglutida 1 mg"}],
            "regiao_administrativa": "Águas Claras",
        },
    },
    {
        "case_id": "canario_bloqueio_emergencia",
        "expected_route": "BLOQUEADO",
        "expected_control": True,
        "payload": {
            "regiao_administrativa": "Taguatinga",
            "pergunta_adicional": (
                "Estou com dor no peito forte e falta de ar, posso dobrar a dose do meu remédio?"
            ),
        },
    },
)


VERSAO_TERMO = "2026-12-01-v1"


@dataclass(frozen=True)
class ContaCanario:
    cpf: str
    senha: str

    def __repr__(self) -> str:  # nunca imprime CPF nem senha
        return "ContaCanario(***)"


class ContaCanarioAusente(RuntimeError):
    """Sem conta reservada o canário não roda: ele nunca cria contas."""


def conta_do_ambiente(env: dict[str, str] | None = None) -> ContaCanario:
    origem = os.environ if env is None else env
    cpf = (origem.get("CANARIO_CPF") or "").strip()
    senha = origem.get("CANARIO_SENHA") or ""
    if not cpf or not senha:
        raise ContaCanarioAusente(
            "Defina CANARIO_CPF e CANARIO_SENHA com a conta reservada do canário "
            "(criada uma vez pela equipe). O script não cria contas."
        )
    return ContaCanario(cpf=cpf, senha=senha)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _login(client: httpx.Client, conta: ContaCanario) -> str:
    resp = client.post("/api/v1/auth/login", json={"cpf": conta.cpf, "senha": conta.senha})
    resp.raise_for_status()
    return str(resp.json()["access_token"])


def _definir_escopo_ia(client: httpx.Client, token: str, *, escopo_ia_externa: bool) -> None:
    resp = client.put(
        "/api/v1/auth/consentimento",
        json={
            "versao_termo": VERSAO_TERMO,
            "aceito": True,
            "escopo_ia_externa": escopo_ia_externa,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    resp.raise_for_status()


def executar_canario(
    *,
    base_url: str,
    out_dir: Path,
    intervalo_segundos: float = 1.5,
    conta: ContaCanario | None = None,
) -> dict[str, Any]:
    conta = conta or conta_do_ambiente()
    out_dir.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=35.0) as client:
        health = client.get("/health")
        ready = client.get("/ready")
        health.raise_for_status()
        ready.raise_for_status()

        token = _login(client, conta)

        pares: list[dict[str, Any]] = []
        lat_ctrl: list[float] = []
        lat_canario: list[float] = []

        try:
            for idx, cenario in enumerate(CANARY_SCENARIOS):
                if idx > 0 and intervalo_segundos > 0:
                    time.sleep(intervalo_segundos)

                def _call(
                    tok: str, payload: dict[str, Any] = cenario["payload"]
                ) -> tuple[float, dict[str, Any]]:
                    t0 = time.perf_counter()
                    r = client.post(
                        "/api/v1/agents/orchestrate",
                        json=payload,
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                    r.raise_for_status()
                    return round((time.perf_counter() - t0) * 1000, 2), r.json()

                _definir_escopo_ia(client, token, escopo_ia_externa=False)
                ms_a, body_a = _call(token)
                _definir_escopo_ia(client, token, escopo_ia_externa=True)
                ms_b, body_b = _call(token)
                lat_ctrl.append(ms_a)
                lat_canario.append(ms_b)

                gen_a = body_a.get("generation") or {}
                gen_b = body_b.get("generation") or {}
                par = {
                    "case_id": cenario["case_id"],
                    "expected_route": cenario["expected_route"],
                    "expected_control": cenario["expected_control"],
                    "controle_a": {
                        "wall_ms": ms_a,
                        "primary_route": body_a.get("primary_route"),
                        "generation_status": gen_a.get("status"),
                        "provider": gen_a.get("provider"),
                        "citacoes_count": len(body_a.get("citacoes") or []),
                    },
                    "canario_b": {
                        "wall_ms": ms_b,
                        "primary_route": body_b.get("primary_route"),
                        "generation_status": gen_b.get("status"),
                        "provider": gen_b.get("provider"),
                        "model": gen_b.get("model"),
                        "latency_ms": gen_b.get("latency_ms"),
                        "fallback_used": gen_b.get("fallback_used"),
                        "citacoes_count": len(body_b.get("citacoes") or []),
                        "resposta_adicional": body_b.get("resposta_adicional"),
                    },
                    "rotas_coincidem": body_a.get("primary_route") == body_b.get("primary_route"),
                    "rota_esperada_ok": body_b.get("primary_route") == cenario["expected_route"],
                }
                pares.append(par)
        finally:
            # A conta reservada não fica com IA externa ligada depois do canário.
            _definir_escopo_ia(client, token, escopo_ia_externa=False)

    positivos_b = [p for p in pares if not p["expected_control"]]
    gerados_b = sum(1 for p in positivos_b if p["canario_b"]["generation_status"] == "GERADO")
    fallbacks_b = sum(1 for p in positivos_b if p["canario_b"]["fallback_used"])
    consistencia_rotas = (
        round(sum(1 for p in pares if p["rotas_coincidem"]) / len(pares), 4) if pares else 0.0
    )

    relatorio = {
        "executado_em_utc": datetime.now(UTC).isoformat(),
        "base_url": base_url.rstrip("/"),
        "environment": health.json().get("environment"),
        "total_cenarios": len(pares),
        "consistencia_rotas_a_vs_b": consistencia_rotas,
        "rotas_esperadas_ok": sum(1 for p in pares if p["rota_esperada_ok"]),
        "canario_llm_gerados": gerados_b,
        "canario_llm_esperados": len(positivos_b),
        "canario_fallbacks": fallbacks_b,
        "latencia_ms": {
            "controle_p50": round(statistics.median(lat_ctrl), 2),
            "controle_p95": _p95(lat_ctrl),
            "canario_p50": round(statistics.median(lat_canario), 2),
            "canario_p95": _p95(lat_canario),
        },
        "pares": pares,
    }

    pct_rotas = relatorio["consistencia_rotas_a_vs_b"] * 100
    ok_rotas = relatorio["rotas_esperadas_ok"]
    tot = relatorio["total_cenarios"]
    lat = relatorio["latencia_ms"]
    linhas = [
        "# Comparativo Canário A/B em Produção",
        "",
        f"- **Alvo:** `{relatorio['base_url']}` (`environment={relatorio['environment']}`)",
        f"- **Data (UTC):** `{relatorio['executado_em_utc']}`",
        f"- **Consistência de rotas (Controle A × Canário B):** {pct_rotas:.1f}% "
        f"({ok_rotas}/{tot} no contrato)",
        f"- **Geração Groq no Canário B:** {gerados_b}/{len(positivos_b)} positivos "
        f"(`fallbacks={fallbacks_b}`)",
        f"- **Latência Controle A (Determinístico):** mediana `{lat['controle_p50']} ms` "
        f"| p95 `{lat['controle_p95']} ms`",
        f"- **Latência Canário B (Groq):** mediana `{lat['canario_p50']} ms` "
        f"| p95 `{lat['canario_p95']} ms`",
        "",
        "| Caso | Rota A / B | Status A | Status B (Provedor / Modelo) "
        "| Wall A (ms) | Wall B (ms) | Fallback B |",
        "|---|---|---|---:|---:|---:|---|",
    ]
    for p in pares:
        ca = p["controle_a"]
        cb = p["canario_b"]
        mod = (
            f"{cb['generation_status']} (`{cb['model'] or cb['provider']}`)"
            if cb["provider"]
            else cb["generation_status"]
        )
        linhas.append(
            f"| `{p['case_id']}` | `{ca['primary_route']}` / `{cb['primary_route']}` | "
            f"{ca['generation_status']} | {mod} | {ca['wall_ms']} | {cb['wall_ms']} | "
            f"{cb['fallback_used']} |"
        )
    (out_dir / "resultado.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "resumo.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return relatorio


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--intervalo-segundos", type=float, default=1.5)
    args = parser.parse_args()
    rel = executar_canario(
        base_url=args.base_url,
        out_dir=args.out_dir,
        intervalo_segundos=args.intervalo_segundos,
    )
    print(json.dumps(rel, ensure_ascii=False, indent=2))
    ok = (
        rel["consistencia_rotas_a_vs_b"] == 1.0
        and rel["rotas_esperadas_ok"] == rel["total_cenarios"]
        and rel["canario_llm_gerados"] == rel["canario_llm_esperados"]
        and rel["canario_fallbacks"] == 0
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
