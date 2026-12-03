"""Fixture de encanamento do runner. Não simula capacidade nem erros de modelos reais."""

from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
from app.seguranca.citacoes import formatar_citacao_evidencia


class SyntheticSmokeGenerator(GeneratorPort):
    provedor_externo = False

    def generate(
        self,
        question: str,
        evidences: tuple[RetrievalHitDTO, ...] = (),
        *,
        rag_mode: bool | None = None,
    ) -> GenerationResultDTO:
        text = "Fixture sintética sem resposta factual."
        if evidences:
            text = formatar_citacao_evidencia(evidences[0])
        return GenerationResultDTO(
            text, "synthetic_fixture", "smoke-v1", bool(evidences), execution_kind="synthetic"
        )
