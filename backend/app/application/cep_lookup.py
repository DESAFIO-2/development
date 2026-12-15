"""Resolve uma sugestão territorial, mantendo CEP e endereço do cidadão fora do resultado."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel

from app.domain.cep_ubs import PublicUnitsCatalog, Territorio, Unidade, normalizar_cep, ponto_valido


@dataclass(frozen=True)
class LocalizacaoCep:
    fonte: Literal["ses_df", "brasilapi", "viacep"]
    ra: str | None = None
    bairro: str | None = None
    cnes_referencia: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class CepProviderPort(Protocol):
    async def consultar(self, cep: str) -> LocalizacaoCep | None: ...


class UbsSugerida(BaseModel):
    cnes: str
    nome: str
    endereco: str
    ra_canonica: str
    subarea: str | None


class CepLookupResponse(BaseModel):
    fonte: Literal["ses_df", "brasilapi", "viacep", "cep_unidade", "faixa_cep"]
    ra_canonica: str
    subarea: str | None
    criterio: Literal["referencia_territorial", "cep_unidade", "sugestao_territorial"]
    confirmacao_necessaria: bool = True
    unidades: list[UbsSugerida]


class ResolveCepToUbsUseCase:
    def __init__(
        self,
        catalogo: PublicUnitsCatalog,
        provider: CepProviderPort,
        *,
        relogio: Callable[[], float] = time.monotonic,
        ttl: float = 86400,
        max_cache: int = 1024,
    ) -> None:
        self.catalogo = catalogo
        self.provider = provider
        self.relogio = relogio
        self.ttl = ttl
        self.max_cache = max_cache
        self._chave = secrets.token_bytes(32)
        self._cache: OrderedDict[
            bytes, tuple[float, CepLookupResponse, tuple[float, float] | None]
        ] = OrderedDict()

    async def resolver(self, cep: str) -> CepLookupResponse | None:
        resolved = await self.resolver_com_coordenadas(cep)
        return resolved[0] if resolved is not None else None

    async def resolver_com_coordenadas(
        self, cep: str
    ) -> tuple[CepLookupResponse, tuple[float, float] | None] | None:
        cep = normalizar_cep(cep)
        if not 700 <= int(cep[:3]) <= 736:
            return None
        chave = hmac.digest(self._chave, cep.encode(), hashlib.sha256)
        cached = self._cache.pop(chave, None)
        if cached and self.relogio() < cached[0]:
            self._cache[chave] = cached
            return cached[1].model_copy(deep=True), cached[2]

        local = await self.provider.consultar(cep)
        resultado = self._sugerir(cep, local)
        if resultado is None:
            return None
        coords = (
            (local.latitude, local.longitude)
            if local
            and local.latitude is not None
            and local.longitude is not None
            and ponto_valido(local.latitude, local.longitude)
            else None
        )
        # Sem resposta dos provedores (timeout/erro), a faixa de CEP é um paliativo:
        # não fica 24 h no cache, senão a sugestão grossa vence a referência
        # territorial mesmo depois que os serviços voltam.
        if not (local is None and resultado.fonte == "faixa_cep"):
            self._cache[chave] = (self.relogio() + self.ttl, resultado, coords)
            while len(self._cache) > self.max_cache:
                self._cache.popitem(last=False)
        return resultado.model_copy(deep=True), coords

    def _sugerir(self, cep: str, local: LocalizacaoCep | None) -> CepLookupResponse | None:
        if local and local.cnes_referencia:
            for unidade in self.catalogo.unidades:
                if unidade.cnes == local.cnes_referencia:
                    alternativas = sorted(
                        (u for u in self.catalogo.unidades if u.cnes != unidade.cnes),
                        key=lambda u: (
                            self._distancia_relativa(local, u),
                            u.territorio.ra != unidade.territorio.ra,
                            u.nome,
                            u.cnes,
                        ),
                    )
                    return self._resposta(
                        local.fonte,
                        unidade.territorio,
                        "referencia_territorial",
                        [unidade, *alternativas[:2]],
                    )
        exatas = [u for u in self.catalogo.unidades if u.cep_digits == cep]
        territorios = {u.territorio for u in exatas}
        if len(territorios) == 1:
            return self._resposta("cep_unidade", territorios.pop(), "cep_unidade", exatas)

        territorio = self.catalogo.por_nome(local.ra) if local else None
        bairro = self.catalogo.por_nome(local.bairro) if local else None
        if bairro and (not territorio or bairro.ra == territorio.ra):
            territorio = bairro
        fonte: Literal["ses_df", "brasilapi", "viacep", "cep_unidade", "faixa_cep"]
        if territorio and local:
            fonte = local.fonte
        else:
            territorio = self.catalogo.por_faixa(cep)
            fonte = "faixa_cep"
        if not territorio:
            return None
        unidades = [u for u in self.catalogo.unidades if u.territorio.ra == territorio.ra]
        unidades.sort(
            key=lambda u: (
                u.territorio.subarea != territorio.subarea if territorio.subarea else False,
                self._distancia_relativa(local, u),
                u.nome,
                u.cnes,
            )
        )
        return self._resposta(fonte, territorio, "sugestao_territorial", unidades)

    @staticmethod
    def _distancia_relativa(local: LocalizacaoCep | None, unidade: Unidade) -> float:
        if (
            not local
            or local.latitude is None
            or local.longitude is None
            or unidade.latitude is None
            or unidade.longitude is None
            or not unidade.coordenada_verificada
        ):
            return float("inf")
        return (local.latitude - unidade.latitude) ** 2 + (local.longitude - unidade.longitude) ** 2

    @staticmethod
    def _resposta(
        fonte: Literal["ses_df", "brasilapi", "viacep", "cep_unidade", "faixa_cep"],
        territorio: Territorio,
        criterio: Literal["referencia_territorial", "cep_unidade", "sugestao_territorial"],
        unidades: list[Unidade],
    ) -> CepLookupResponse:
        return CepLookupResponse(
            fonte=fonte,
            criterio=criterio,
            ra_canonica=territorio.ra,
            subarea=territorio.subarea,
            unidades=[
                UbsSugerida(
                    cnes=u.cnes,
                    nome=u.nome,
                    endereco=u.endereco,
                    ra_canonica=u.territorio.ra,
                    subarea=u.territorio.subarea,
                )
                for u in unidades[:3]
            ],
        )
