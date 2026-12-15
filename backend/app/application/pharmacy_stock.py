"""Contratos e porta para consulta de farmácias geolocalizadas e estoque CEAF-DF."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.domain.stock_dates import StockStatusCode

STALE_AFTER_HOURS = 48


class SnapshotIndisponivelError(RuntimeError):
    """Snapshot local de farmácias ou estoque CEAF ausente, ilegível ou inválido."""


AVISO_ESTOQUE_CEAF = (
    "Consulta cobre exclusivamente o estoque das farmácias de Alto Custo (CEAF-DF: Asa Sul, "
    "Ceilândia e Gama) no último snapshot coletado do painel InfoSaúde-DF. "
    "Unidades Básicas de Saúde (UBS / REME-DF) ainda não possuem consulta geral de estoque ao vivo."
)


class PharmacyLocationDTO(BaseModel):
    """Estabelecimento público de dispensação / farmácia no DF."""

    cnes: str
    name: str
    address: str
    neighborhood_or_ra: str
    pharmacy_type: str
    latitude: float | None = None
    longitude: float | None = None
    google_maps_url: str = ""
    covered_ras: list[str] | None = None
    distance_km: float | None = None
    ra_canonica: str | None = None
    subarea: str | None = None
    cep: str | None = None
    phone: str | None = None
    unit_category: str | None = None
    coord_verified: bool | None = None
    establishment_id: str | None = None
    rede: Literal["sus_df", "pfpb"] = "sus_df"
    coordinates_verified: bool | None = None
    stock_realtime: bool | None = None
    source_declared_updated_at: str | None = None


PharmacyNetwork = Literal["sus_df", "pfpb", "todas"]
SusPharmacyCategory = Literal["todos", "ubs", "alto_custo"]
NearbyScopeApplied = Literal["perimetro", "ra", "df"]


class NearbyPharmaciesResponseDTO(BaseModel):
    """Lista de unidades próximas ou compatíveis com a Região Administrativa."""

    ra: str
    total: int
    update_schedule: str | None = None
    rede: PharmacyNetwork = "sus_df"
    tipo_sus: SusPharmacyCategory = "todos"
    escopo_aplicado: NearbyScopeApplied = "df"
    raio_km_aplicado: float | None = None
    offset: int = 0
    limite: int = 8
    has_more: bool = False
    next_offset: int | None = None
    items: list[PharmacyLocationDTO] = Field(default_factory=list)


class CeafStockItemDTO(BaseModel):
    """Disponibilidade de apresentação nas farmácias CEAF-DF."""

    cod_produto: str = ""
    desc_produto: str = ""
    unidade: str = ""
    disp_estoque: str = ""
    origem_abastecimento: str = ""
    psicotropico: str = ""
    ultima_atualizacao: str = ""
    updated_at: str | None = None
    stale_warning: bool = True


class CeafStockResponseDTO(BaseModel):
    """Resposta da consulta ao snapshot InfoSaúde-DF do Alto Custo (CEAF)."""

    query: str
    unidade: str
    updated_at: str | None = None
    synced_at_utc: str | None = None
    stale_warning: bool = True
    stale_after_hours: int = STALE_AFTER_HOURS
    cobertura_escopo: Literal["CEAF_ALTO_CUSTO"] = "CEAF_ALTO_CUSTO"
    cobertura_ubs_disponivel: bool = False
    aviso_cobertura: str = AVISO_ESTOQUE_CEAF
    total: int
    items: list[CeafStockItemDTO] = Field(default_factory=list)
    stock_status: StockStatusCode | None = None
    age_hours: float | None = None
    panel_updated_at_utc: str | None = None
    suppressed: bool = False


class PharmacyStockRepositoryPort(Protocol):
    """Porta de leitura para estabelecimentos geolocalizados e estoque CEAF-DF."""

    def find_nearby(
        self,
        *,
        ra: str = "",
        q: str = "",
        lat: float | None = None,
        lng: float | None = None,
        limite: int = 8,
    ) -> NearbyPharmaciesResponseDTO: ...

    def query_ceaf_stock(
        self,
        *,
        q: str = "",
        unidade: str = "",
        limite: int = 15,
    ) -> CeafStockResponseDTO: ...


class UbsStockRow(BaseModel):
    codigo_produto: str = Field(min_length=1)
    medicamento: str = Field(min_length=1)
    unidade: str = Field(min_length=1)
    cnes: str = Field(min_length=1)
    ra: str = ""
    quantidade: int = Field(gt=0, strict=True)
    updated_at: str | None = None
    stale_warning: bool = True


class UbsStockResponse(BaseModel):
    data_extracao: str | None = None
    stale_warning: bool = True
    stale_after_hours: int = STALE_AFTER_HOURS
    aviso_cobertura: str = (
        "O snapshot lista saldos positivos de farmácias UBS na data de extração. "
        "Ausência de linha não confirma saldo zero nem disponibilidade em tempo real."
    )
    total: int
    items: list[UbsStockRow] = Field(default_factory=list)
    stock_status: StockStatusCode | None = None
    age_hours: float | None = None
    panel_updated_at_utc: str | None = None
    suppressed: bool = False
