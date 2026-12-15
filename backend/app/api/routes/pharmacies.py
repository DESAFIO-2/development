"""Rotas HTTP para unidades geolocalizadas e estoque CEAF-DF (InfoSaúde-DF)."""

from __future__ import annotations

import math

from fastapi import APIRouter, HTTPException, Query, status

from app.api.autenticacao import ROTA_COM_LOGIN
from app.api.schemas.erro import (
    MUITAS_REQUISICOES,
    NAO_AUTENTICADO,
    SERVICO_INDISPONIVEL,
    ErroDTO,
)
from app.application.pharmacy_stock import (
    CeafStockResponseDTO,
    NearbyPharmaciesResponseDTO,
    PharmacyLocationDTO,
    PharmacyNetwork,
    PharmacyStockRepositoryPort,
    UbsStockResponse,
)
from app.container import get_cep_lookup, get_services
from app.infrastructure.persistence.repositories.pfpb_repository import LocalPfpbRepository
from app.infrastructure.persistence.repositories.pharmacy_stock_repository import (
    LocalPharmacyStockRepository,
)
from app.infrastructure.persistence.repositories.ubs_stock_repository import LocalUbsStockRepository
from app.retrieval.text_normalizer import normalizar_texto_pt

router = APIRouter(prefix="/api/v1", tags=["pharmacies"])


def _stock_repo() -> PharmacyStockRepositoryPort:
    return get_services().pharmacy_stock_repo or LocalPharmacyStockRepository()


@router.get(
    "/pharmacies/nearby",
    response_model=NearbyPharmaciesResponseDTO,
    responses={
        422: {"model": ErroDTO, "description": "Coordenadas ou parâmetros inválidos"},
        **MUITAS_REQUISICOES,
        **NAO_AUTENTICADO,
        **SERVICO_INDISPONIVEL,
    },
    dependencies=ROTA_COM_LOGIN,
)
async def nearby_pharmacies(
    ra: str = Query(default="", max_length=150, description="Região Administrativa (RA) no DF"),
    q: str = Query(default="", max_length=150, description="Filtro por nome, tipo ou endereço"),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, description="Latitude decimal"),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, description="Longitude decimal"),
    cep: str | None = Query(
        default=None,
        pattern=r"^[0-9]{5}-?[0-9]{3}$",
        description="CEP no Distrito Federal para busca territorial ou por perímetro",
    ),
    raio_km: float | None = Query(
        default=None, gt=0.0, le=100.0, description="Raio máximo em quilômetros"
    ),
    limite: int = Query(default=8, ge=1, le=50),
    rede: PharmacyNetwork = "sus_df",
    offset: int = Query(default=0, ge=0),
) -> NearbyPharmaciesResponseDTO:
    """Lista unidades públicas e farmácias do DF próximas ou associadas à RA."""
    if (lat is not None and not math.isfinite(lat)) or (lng is not None and not math.isfinite(lng)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Coordenadas lat/lng devem ser números finitos.",
        )
    if raio_km is not None and not math.isfinite(raio_km):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Parâmetro raio_km deve ser número finito.",
        )
    if (lat is None) != (lng is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Informe lat e lng juntos ao filtrar por GPS.",
        )
    guardrail = get_services().guardrail
    ra_segura = guardrail.desidentificar_dados_pessoais(ra).texto_sanitizado if ra else ""
    q_seguro = guardrail.desidentificar_dados_pessoais(q).texto_sanitizado if q else ""

    ra_rotulo = ra_segura
    if cep is not None and lat is None and lng is None:
        try:
            cep_resolvido = await get_cep_lookup().resolver_com_coordenadas(cep)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="CEP inválido. Informe oito dígitos.",
            ) from None
        if cep_resolvido is None:
            if not ra_segura:
                return _paginar([], "Fora do Distrito Federal", rede, offset, limite, total=0)
        else:
            cep_resp, coords = cep_resolvido
            if not ra_rotulo:
                ra_rotulo = cep_resp.ra_canonica
            if coords is not None:
                lat, lng = coords
            elif not ra_segura:
                ra_segura = cep_resp.ra_canonica

    if rede == "pfpb":
        pfpb_items = _pfpb_repo().search(
            ra=ra_segura,
            q=q_seguro,
            lat=lat,
            lng=lng,
            raio_km=raio_km,
        )
        return _paginar(pfpb_items, ra_rotulo or ra_segura, rede, offset, limite)

    repo = _stock_repo()
    has_gps = lat is not None and lng is not None
    janela = max(offset + limite, 500) if has_gps and raio_km is not None else offset + limite
    sus = repo.find_nearby(ra=ra_segura, q=q_seguro, lat=lat, lng=lng, limite=janela)
    sus_items = (
        [
            it
            for it in sus.items
            if it.coord_verified is True
            and it.distance_km is not None
            and it.distance_km <= raio_km
        ]
        if has_gps and raio_km is not None
        else sus.items
    )
    pfpb = (
        _pfpb_repo().search(
            ra=ra_segura,
            q=q_seguro,
            lat=lat,
            lng=lng,
            raio_km=raio_km,
        )
        if rede == "todas"
        else []
    )
    if rede == "todas" and has_gps:
        combinados = sorted(
            sus_items + pfpb,
            key=lambda it: (
                it.distance_km is None,
                it.distance_km if it.distance_km is not None else float("inf"),
                normalizar_texto_pt(it.name),
            ),
        )
    else:
        combinados = sus_items + pfpb
    # Sem raio, `sus.items` vem cortado na janela da página: o total da rede SUS é `sus.total`,
    # senão o total mudaria a cada página. Com raio, a janela já cobre todas as unidades.
    total_combinado = (len(sus_items) if has_gps and raio_km is not None else sus.total) + len(pfpb)

    return _paginar(
        combinados,
        ra_rotulo or sus.ra,
        rede,
        offset,
        limite,
        total=total_combinado,
        schedule=sus.update_schedule,
    )


def _pfpb_repo() -> LocalPfpbRepository:
    return get_services().pfpb_repo or LocalPfpbRepository()


def _paginar(
    items: list[PharmacyLocationDTO],
    ra: str,
    rede: PharmacyNetwork,
    offset: int,
    limite: int,
    *,
    total: int | None = None,
    schedule: str | None = None,
) -> NearbyPharmaciesResponseDTO:
    total = len(items) if total is None else total
    fim = offset + limite
    return NearbyPharmaciesResponseDTO(
        ra=ra or "Distrito Federal",
        rede=rede,
        offset=offset,
        limite=limite,
        total=total,
        update_schedule=schedule,
        has_more=fim < total,
        next_offset=fim if fim < total else None,
        items=items[offset:fim],
    )


@router.get(
    "/pharmacies/pfpb",
    response_model=NearbyPharmaciesResponseDTO,
    responses={**MUITAS_REQUISICOES, **NAO_AUTENTICADO, **SERVICO_INDISPONIVEL},
    dependencies=ROTA_COM_LOGIN,
)
def pfpb_pharmacies(
    ra: str = Query(default="", max_length=150),
    q: str = Query(default="", max_length=150),
    cnpj: str = Query(default="", pattern=r"^(?:[0-9]{14})?$"),
    offset: int = Query(default=0, ge=0),
    limite: int = Query(default=8, ge=1, le=50),
) -> NearbyPharmaciesResponseDTO:
    guardrail = get_services().guardrail
    ra_segura = guardrail.desidentificar_dados_pessoais(ra).texto_sanitizado if ra else ""
    q_seguro = guardrail.desidentificar_dados_pessoais(q).texto_sanitizado if q else ""
    items = _pfpb_repo().search(ra=ra_segura, q=q_seguro, cnpj=cnpj)
    return _paginar(items, ra_segura, "pfpb", offset, limite)


@router.get(
    "/ceaf-stock",
    response_model=CeafStockResponseDTO,
    responses={**MUITAS_REQUISICOES, **NAO_AUTENTICADO, **SERVICO_INDISPONIVEL},
    dependencies=ROTA_COM_LOGIN,
)
def ceaf_stock(
    q: str = Query(default="", max_length=150, description="Medicamento ou termo de busca DCB"),
    unidade: str = Query(
        default="", max_length=80, description="Polo CEAF (Asa Sul, Ceilândia ou Gama)"
    ),
    limite: int = Query(default=15, ge=1, le=50),
) -> CeafStockResponseDTO:
    """Consulta o último snapshot InfoSaúde-DF de estoque do Alto Custo (CEAF-DF)."""
    guardrail = get_services().guardrail
    q_seguro = guardrail.desidentificar_dados_pessoais(q).texto_sanitizado if q else ""
    unidade_segura = (
        guardrail.desidentificar_dados_pessoais(unidade).texto_sanitizado if unidade else ""
    )
    return _stock_repo().query_ceaf_stock(q=q_seguro, unidade=unidade_segura, limite=limite)


@router.get(
    "/ubs-stock",
    response_model=UbsStockResponse,
    responses={**MUITAS_REQUISICOES, **NAO_AUTENTICADO, **SERVICO_INDISPONIVEL},
    dependencies=ROTA_COM_LOGIN,
)
def ubs_stock(
    q: str = Query(default="", max_length=150),
    codigo_produto: str = Query(default="", pattern=r"^[A-Za-z0-9]{0,20}$"),
    cnes: str = Query(default="", pattern=r"^(?:[0-9]{7})?$"),
    limite: int = Query(default=15, ge=1, le=50),
) -> UbsStockResponse:
    services = get_services()
    q_seguro = services.guardrail.desidentificar_dados_pessoais(q).texto_sanitizado if q else ""
    return (services.ubs_stock_repo or LocalUbsStockRepository()).query(
        q=q_seguro,
        codigo_produto=codigo_produto.upper(),
        cnes=cnes,
        limite=limite,
    )
