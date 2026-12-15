"""Cliente HTTP da cadeia territorial. URL e payload do cidadão não são registrados."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
from opentelemetry import context

from app.application.cep_lookup import LocalizacaoCep
from app.domain.cep_ubs import normalizar_cep, ponto_valido

_WFS = "https://infomapas.saude.df.gov.br/proxy_geoserver/wfs"
_BRASILAPI = "https://brasilapi.com.br/api/cep/v2/"
_VIACEP = "https://viacep.com.br/ws/"
_MAX_BYTES = 128 * 1024


class _OmitirHttpComCep(logging.Filter):
    """HTTPX registra URLs inteiras no INFO; HTTP Core inclui detalhes no DEBUG."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not bool(context.get_value(_CLIENTE_CEP_PRIVADO))


_CLIENTE_CEP_PRIVADO = context.create_key("remedia_cep_sem_logs_http")
_FILTRO = _OmitirHttpComCep()


class HttpxCepProvider:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport
        logging.getLogger("httpx").addFilter(_FILTRO)
        # Os loggers do HTTP Core emitem dos próprios submódulos.
        for nome in ("connection", "http11", "http2", "proxy", "socks"):
            logging.getLogger(f"httpcore.{nome}").addFilter(_FILTRO)

    async def consultar(self, cep: str) -> LocalizacaoCep | None:
        cep = normalizar_cep(cep)
        if not 700 <= int(cep[:3]) <= 736:
            return None
        # CEP aparece no caminho dos dois provedores de fallback e no filtro WFS.
        ctx = context.set_value(context._SUPPRESS_INSTRUMENTATION_KEY, True)
        token = context.attach(context.set_value(_CLIENTE_CEP_PRIVADO, True, ctx))
        try:
            async with (
                asyncio.timeout(10),
                httpx.AsyncClient(
                    transport=self.transport,
                    timeout=httpx.Timeout(connect=3.0, read=3.5, write=1.0, pool=0.5),
                    follow_redirects=False,
                    trust_env=False,
                    headers={"Accept": "application/json", "Accept-Encoding": "gzip, deflate"},
                ) as client,
            ):
                return await self._consultar(client, cep)
        except TimeoutError:
            return None
        finally:
            context.detach(token)

    async def _consultar(self, client: httpx.AsyncClient, cep: str) -> LocalizacaoCep | None:
        dados: dict[str, Any] | None
        props = await self._wfs(client, "mapas_df:CEPS_2024", f"CEP={int(cep)}")
        if len(props) == 1:
            dados = props[0]
            lat, lng = _float(dados.get("Y_FINAL")), _float(dados.get("X_FINAL"))
            cnes = None
            if lat is not None and lng is not None and ponto_valido(lat, lng):
                # Em WFS 1.1.0 o GeoServer da SES-DF usa ordem de eixos EPSG:4326 (lat lng).
                areas = await self._wfs(
                    client, "dgie:ubs_sesdf_area", f"INTERSECTS(geom, POINT({lat} {lng}))"
                )
                ids = {
                    str(area["cnes"]).zfill(7)
                    for area in areas
                    if str(area.get("cnes", "")).isascii() and str(area.get("cnes", "")).isdigit()
                }
                cnes = (
                    next(iter(ids))
                    if areas
                    and len(ids) == 1
                    and all(str(area.get("cnes", "")).zfill(7) in ids for area in areas)
                    else None
                )
            ra = _str(dados.get("Região_Ad"))
            bairro = _str(dados.get("BAIRRO"))
            if cnes or ra or bairro:
                return _local("ses_df", ra, bairro, cnes, lat, lng)

        dados = await self._json(client, _BRASILAPI + cep)
        if dados and dados.get("state") == "DF":
            localizacao = dados.get("location")
            coords = localizacao.get("coordinates") if isinstance(localizacao, dict) else None
            coords = coords if isinstance(coords, dict) else {}
            bairro = _str(dados.get("neighborhood"))
            cidade = _str(dados.get("city"))
            if bairro or (cidade and cidade.casefold() not in {"brasília", "brasilia"}):
                return _local(
                    "brasilapi",
                    cidade,
                    bairro,
                    None,
                    _float(coords.get("latitude")),
                    _float(coords.get("longitude")),
                )
        dados = await self._json(client, f"{_VIACEP}{cep}/json/")
        if dados and not dados.get("erro") and dados.get("uf") == "DF":
            return LocalizacaoCep(
                "viacep", _str(dados.get("localidade")), _str(dados.get("bairro"))
            )
        return None

    async def _wfs(
        self,
        client: httpx.AsyncClient,
        camada: str,
        filtro: str,
    ) -> list[dict[str, Any]]:
        dados = await self._json(
            client,
            _WFS,
            params={
                "service": "WFS",
                "version": "1.1.0",
                "request": "GetFeature",
                "typeName": camada,
                "outputFormat": "application/json",
                "CQL_FILTER": filtro,
                "maxFeatures": "3",
            },
        )
        features = dados.get("features") if dados else None
        if not isinstance(features, list):
            return []
        props: list[dict[str, Any]] = []
        for feature in features:
            item = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(item, dict):
                return []
            props.append(item)
        return props

    async def _json(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        try:
            async with client.stream("GET", url, params=params) as response:
                if response.status_code != 200:
                    return None
                # Recusar codificações fora do padrão suportado pelo streaming do httpx
                # para manter o teto de bytes descomprimidos aplicável.
                encoding = response.headers.get("content-encoding", "identity").lower()
                if encoding not in {"identity", "gzip", "deflate"}:
                    return None
                declared = response.headers.get("content-length")
                if declared is not None and not 0 <= int(declared) <= _MAX_BYTES:
                    return None
                data = bytearray()
                async for bloco in response.aiter_bytes(chunk_size=8192):
                    if len(data) + len(bloco) > _MAX_BYTES:
                        return None
                    data.extend(bloco)
                objeto = json.loads(data)
                return objeto if isinstance(objeto, dict) else None
        except (httpx.HTTPError, ValueError, RecursionError):
            return None


def _str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _local(
    fonte: str,
    ra: str | None,
    bairro: str | None,
    cnes: str | None,
    lat: float | None,
    lng: float | None,
) -> LocalizacaoCep:
    if not ponto_valido(lat, lng):
        lat, lng = None, None
    if fonte == "ses_df":
        return LocalizacaoCep("ses_df", ra, bairro, cnes, lat, lng)
    return LocalizacaoCep("brasilapi", ra, bairro, cnes, lat, lng)
