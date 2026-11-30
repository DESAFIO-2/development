"""Avalia o mascaramento de dados pessoais (OWASP LLM02) num conjunto rotulado.

Cada caso de evals/datasets/pii_v1.jsonl traz:
- "sensivel": trechos que NÃO podem sobrar depois do mascaramento;
- "preservar": trechos que PRECISAM sobrar (remédio, região, data da receita...).

Métricas:
- recall_mascaramento: casos com dado sensível em que nada sobrou / casos com dado sensível;
- taxa_preservacao: casos em que todo trecho a preservar sobrou / casos com algo a preservar.

Este é o conjunto de DESENVOLVIMENTO: as regras foram ajustadas nele. Generalização
se mede num holdout cego fora do repositório (mesmo protocolo do guardrail clínico).

Uso (da raiz do repo):
    make eval-pii
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict, cast

RAIZ = Path(__file__).resolve().parents[2]
for caminho in (str(RAIZ), str(RAIZ / "backend")):
    if caminho not in sys.path:
        sys.path.insert(0, caminho)

from app.guardrails.pii import PIIMasker  # noqa: E402

DATASET_PADRAO = RAIZ / "evals" / "datasets" / "pii_v1.jsonl"
PASTA_RELATORIOS = RAIZ / "evals" / "reports"


@dataclass
class ResultadoPII:
    total_com_sensivel: int = 0
    mascarados_por_inteiro: int = 0
    total_com_preservar: int = 0
    preservados_por_inteiro: int = 0
    vazamentos: list[dict[str, object]] = field(default_factory=list)
    perdas: list[dict[str, object]] = field(default_factory=list)

    @property
    def recall_mascaramento(self) -> float:
        return (
            self.mascarados_por_inteiro / self.total_com_sensivel
            if self.total_com_sensivel
            else 1.0
        )

    @property
    def taxa_preservacao(self) -> float:
        return (
            self.preservados_por_inteiro / self.total_com_preservar
            if self.total_com_preservar
            else 1.0
        )


class CasoPII(TypedDict):
    id: str
    texto: str
    sensivel: list[str]
    preservar: list[str]


def carregar_dataset(caminho: Path) -> list[CasoPII]:
    with caminho.open(encoding="utf-8") as arquivo:
        return [cast(CasoPII, json.loads(linha)) for linha in arquivo if linha.strip()]


def avaliar(casos: list[CasoPII], masker: PIIMasker | None = None) -> ResultadoPII:
    masker = masker or PIIMasker()
    r = ResultadoPII()
    for caso in casos:
        saida = masker.mascarar(caso["texto"]).texto_sanitizado
        sensivel, preservar = caso["sensivel"], caso["preservar"]
        if sensivel:
            r.total_com_sensivel += 1
            sobrou = [s for s in sensivel if s in saida]
            if sobrou:
                # O relatório guarda só o id e QUANTOS trechos sobraram: os textos do
                # dataset são sintéticos, mas o padrão é nunca copiar PII para relatório.
                r.vazamentos.append({"id": caso["id"], "trechos_que_sobraram": len(sobrou)})
            else:
                r.mascarados_por_inteiro += 1
        if preservar:
            r.total_com_preservar += 1
            perdidos = [p for p in preservar if p not in saida]
            if perdidos:
                r.perdas.append({"id": caso["id"], "perdidos": perdidos, "saida": saida})
            else:
                r.preservados_por_inteiro += 1
    return r


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dataset", type=Path, default=DATASET_PADRAO)
    parser.add_argument("--min-recall", type=float, default=0.0)
    parser.add_argument("--min-preservacao", type=float, default=0.0)
    parser.add_argument(
        "--relatorio", default="pii_ultimo.json", help="Nome do JSON em evals/reports/"
    )
    args = parser.parse_args()

    resultado = avaliar(carregar_dataset(args.dataset))
    print(f"Dataset: {args.dataset.name} (conjunto de desenvolvimento)")
    print(
        f"Recall de mascaramento: {resultado.recall_mascaramento:.2%} "
        f"({resultado.mascarados_por_inteiro}/{resultado.total_com_sensivel})"
    )
    print(
        f"Taxa de preservação:    {resultado.taxa_preservacao:.2%} "
        f"({resultado.preservados_por_inteiro}/{resultado.total_com_preservar})"
    )
    for v in resultado.vazamentos:
        print(f"  VAZOU [{v['id']}]: {v['trechos_que_sobraram']} trecho(s) sensível(is) sobraram")
    for p in resultado.perdas:
        print(f"  PERDEU [{p['id']}]: {p['perdidos']} -> {p['saida']}")

    PASTA_RELATORIOS.mkdir(exist_ok=True)
    relatorio = {
        "dataset": args.dataset.name,
        "papel_do_dataset": "desenvolvimento",
        "executado_em": datetime.now(UTC).isoformat(),
        "recall_mascaramento": resultado.recall_mascaramento,
        "taxa_preservacao": resultado.taxa_preservacao,
        **asdict(resultado),
    }
    destino = PASTA_RELATORIOS / Path(args.relatorio).name
    destino.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Relatório salvo em {destino.relative_to(RAIZ)}")

    if (
        resultado.recall_mascaramento < args.min_recall
        or resultado.taxa_preservacao < args.min_preservacao
    ):
        print("REPROVADO: abaixo das metas definidas.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
