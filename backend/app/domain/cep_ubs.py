"""Regras territoriais determinísticas para sugerir unidades SUS-DF."""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import isfinite

from app.retrieval.text_normalizer import normalizar_texto_pt


def normalizar_cep(cep: str) -> str:
    if not re.fullmatch(r"[0-9]{5}-?[0-9]{3}", cep) or cep.replace("-", "") == "00000000":
        raise ValueError("CEP inválido. Informe oito dígitos.")
    return cep.replace("-", "")


def ponto_valido(lat: float | None, lng: float | None) -> bool:
    return (
        lat is not None
        and lng is not None
        and isfinite(lat)
        and isfinite(lng)
        and -16.15 <= lat <= -15.40
        and -48.35 <= lng <= -47.25
        and (abs(lat + 15.77972) >= 0.002 or abs(lng + 47.92972) >= 0.002)
    )


@dataclass(frozen=True)
class Territorio:
    ra: str
    subarea: str | None = None


@dataclass(frozen=True)
class FaixaCep:
    inicio: int
    fim: int
    territorio: Territorio


@dataclass(frozen=True)
class Unidade:
    cnes: str
    nome: str
    endereco: str
    territorio: Territorio
    cep_digits: str | None
    latitude: float | None
    longitude: float | None
    coordenada_verificada: bool


@dataclass(frozen=True)
class PublicUnitsCatalog:
    unidades: tuple[Unidade, ...]
    aliases: dict[str, Territorio]
    faixas: tuple[FaixaCep, ...]

    def por_nome(self, nome: str | None) -> Territorio | None:
        return self.aliases.get(normalizar_texto_pt(nome)) if nome else None

    def por_faixa(self, cep: str) -> Territorio | None:
        prefixo = int(cep[:3])
        correspondencias = {f.territorio for f in self.faixas if f.inicio <= prefixo <= f.fim}
        return next(iter(correspondencias)) if len(correspondencias) == 1 else None
