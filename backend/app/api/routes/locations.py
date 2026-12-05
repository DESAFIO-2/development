"""Consulta territorial de CEP para o fluxo público de cadastro."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.schemas.erro import MUITAS_REQUISICOES, SERVICO_INDISPONIVEL, ErroDTO
from app.application.cep_lookup import CepLookupResponse, ResolveCepToUbsUseCase
from app.container import get_cep_lookup

router = APIRouter(prefix="/api/v1/locations", tags=["locations"])


@router.get(
    "/cep",
    response_model=CepLookupResponse,
    responses={
        404: {"model": ErroDTO, "description": "Nenhuma sugestão de UBS para o CEP."},
        **MUITAS_REQUISICOES,
        **SERVICO_INDISPONIVEL,
    },
    description=(
        "Sugestão de UBS no Distrito Federal. Pode consultar SES-DF, BrasilAPI ou ViaCEP "
        "usando apenas o CEP informado. Confirme a unidade sugerida."
    ),
)
async def resolver_cep(
    cep: Annotated[str, Query(pattern=r"^[0-9]{5}-?[0-9]{3}$")],
    response: Response,
    resolver: Annotated[ResolveCepToUbsUseCase, Depends(get_cep_lookup)],
) -> CepLookupResponse:
    try:
        resultado = await resolver.resolver(cep)
    except ValueError:
        raise HTTPException(status_code=422, detail="CEP inválido. Informe oito dígitos.") from None
    if resultado is None:
        raise HTTPException(status_code=404, detail="Nenhuma sugestão de UBS para esse CEP.")
    response.headers["Cache-Control"] = "no-store"
    return resultado
