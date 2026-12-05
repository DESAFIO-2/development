"""Cache do CEP: o paliativo por faixa não pode esconder a resposta dos provedores por 24 h."""

from __future__ import annotations

import asyncio

from app.application.cep_lookup import LocalizacaoCep, ResolveCepToUbsUseCase
from app.infrastructure.persistence.repositories.public_units_catalog import carregar_catalogo_ubs

CEP = "72225-000"


class _ProvedorRoteirizado:
    """Devolve as respostas na ordem dada; None simula timeout/erro de todos os serviços."""

    def __init__(self, respostas: list[LocalizacaoCep | None]) -> None:
        self.respostas = respostas
        self.chamadas = 0

    async def consultar(self, cep: str) -> LocalizacaoCep | None:
        resposta = self.respostas[min(self.chamadas, len(self.respostas) - 1)]
        self.chamadas += 1
        return resposta


def test_faixa_por_falha_dos_provedores_nao_fica_no_cache() -> None:
    catalogo = carregar_catalogo_ubs()
    assert not any(u.cep_digits == CEP.replace("-", "") for u in catalogo.unidades)
    cnes = catalogo.unidades[0].cnes
    provedor = _ProvedorRoteirizado([None, LocalizacaoCep(fonte="ses_df", cnes_referencia=cnes)])
    resolver = ResolveCepToUbsUseCase(catalogo, provedor)

    durante_a_queda = asyncio.run(resolver.resolver(CEP))
    depois_da_volta = asyncio.run(resolver.resolver(CEP))

    assert durante_a_queda is not None and durante_a_queda.fonte == "faixa_cep"
    assert provedor.chamadas == 2, "a segunda consulta precisa ir aos provedores de novo"
    assert depois_da_volta is not None
    assert depois_da_volta.criterio == "referencia_territorial"
    assert depois_da_volta.unidades[0].cnes == cnes


def test_resposta_real_dos_provedores_continua_no_cache() -> None:
    catalogo = carregar_catalogo_ubs()
    provedor = _ProvedorRoteirizado(
        [LocalizacaoCep(fonte="ses_df", cnes_referencia=catalogo.unidades[0].cnes)]
    )
    resolver = ResolveCepToUbsUseCase(catalogo, provedor)

    asyncio.run(resolver.resolver(CEP))
    asyncio.run(resolver.resolver(CEP))

    assert provedor.chamadas == 1
