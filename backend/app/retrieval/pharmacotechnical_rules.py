"""Regras farmacotécnicas controladas, pares LASA e tipos de resolução (SPEC-17 Seção 2.2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.application.ports import CanonicalMedicationItem
from app.retrieval.text_normalizer import normalizar_texto_pt

ResolutionStatus = Literal[
    "RESOLVIDO_APRESENTACAO",
    "RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO",
    "AMBIGUO_DESAMBIGUACAO",
    "NAO_RESOLVIDO",
]

MatchStage = Literal["exato", "fonetico_aproximado", "nenhum"]

# Pares LASA (Look-Alike, Sound-Alike) de alto risco: qualquer casamento não exato ou
# colisão envolvendo membro destes pares exige confirmação explícita (proibido chutar).
LASA_PAIRS: tuple[tuple[str, str], ...] = (
    ("clonazepam", "clozapina"),
    ("losartana", "loratadina"),
    ("hidralazina", "hidroxizina"),
    ("prednisona", "prednisolona"),
    ("carbamazepina", "oxcarbazepina"),
    ("metformina", "metoclopramida"),
    ("atenolol", "alopurinol"),
    ("amoxicilina", "amitriptilina"),
    ("sinvastatina", "sertralina"),
    ("enalapril", "escitalopram"),
    ("captopril", "carvedilol"),
    ("furosemida", "fluoxetina"),
)

LASA_LOOKUP: dict[str, tuple[str, str]] = {}
for _a, _b in LASA_PAIRS:
    LASA_LOOKUP[_a] = (_a, _b)
    LASA_LOOKUP[_b] = (_a, _b)

# Vocabulário controlado de sais farmacêuticos (sem fuzzy aberto).
CONTROLLED_SALTS: dict[str, str] = {
    "succinato": "succinato",
    "tartarato": "tartarato",
    "cloridrato": "cloridrato",
    "maleato": "maleato",
    "besilato": "besilato",
    "sulfato": "sulfato",
    "fumarato": "fumarato",
    "hemifumarato": "hemifumarato",
    "potassica": "potassico",
    "potassico": "potassico",
    "sodica": "sodico",
    "sodico": "sodico",
    "calcica": "calcico",
    "calcico": "calcico",
    "dipropionato": "dipropionato",
    "fosfato": "fosfato",
    "acetato": "acetato",
    "brometo": "brometo",
    "mesilato": "mesilato",
    "oxalato": "oxalato",
    "citrato": "citrato",
    "lactato": "lactato",
    "nitrato": "nitrato",
    "valerato": "valerato",
}

# Vocabulário controlado de formas farmacêuticas (sinônimos explícitos, sem fuzzy aberto).
CONTROLLED_FORMS: dict[str, str] = {
    "comprimido": "comprimido",
    "comprimidos": "comprimido",
    "comp": "comprimido",
    "cp": "comprimido",
    "capsula": "capsula",
    "capsulas": "capsula",
    "cap": "capsula",
    "dragea": "dragea",
    "gotas": "solucao oral",
    "solucao oral": "solucao oral",
    "sol oral": "solucao oral",
    "xarope": "xarope",
    "suspensao oral": "suspensao oral",
    "spray nasal": "nasal",
    "solucao nasal": "nasal",
    "suspensao nasal": "nasal",
    "aerossol nasal": "nasal",
    "nasal": "nasal",
    "inalacao oral": "inalacao oral",
    "po para inalacao oral": "inalacao oral",
    "capsula para inalacao oral": "inalacao oral",
    "solucao aerossol para inalacao oral": "inalacao oral",
    "aerossol oral": "inalacao oral",
    "bombinha": "inalacao oral",
    "injetavel": "injetavel",
    "solucao injetavel": "injetavel",
    "suspensao injetavel": "injetavel",
    "po para solucao injetavel": "injetavel",
    "ampola": "injetavel",
    "injecao": "injetavel",
    "pomada": "pomada",
    "creme": "creme",
    "gel": "gel",
    "colirio": "oftalmica",
    "solucao oftalmica": "oftalmica",
    "adesivo": "adesivo transdermico",
    "adesivo transdermico": "adesivo transdermico",
}

# Vocabulário controlado de perfis de liberação (sem fuzzy aberto).
CONTROLLED_RELEASE_PROFILES: dict[str, str] = {
    "liberacao prolongada": "prolongada",
    "acao prolongada": "prolongada",
    "liberacao controlada": "prolongada",
    "liberacao modificada": "prolongada",
    "ap": "prolongada",
    "xr": "prolongada",
    "cr": "prolongada",
    "sr": "prolongada",
    "lp": "prolongada",
    "retard": "prolongada",
    "liberacao imediata": "imediata",
}

NON_NUMERIC_CONCENTRATIONS: frozenset[str] = frozenset(
    {"", "padronizada", "padronizado", "nao se aplica", "unica", "unico", "nao informada"}
)


@dataclass(frozen=True)
class MedicationResolution:
    """Resultado tipado da resolução farmacotécnica (4 estados explícitos da SPEC-17)."""

    status: ResolutionStatus
    query_original: str
    dcb_canonica: str | None = None
    item_resolvido: CanonicalMedicationItem | None = None
    apresentacoes_padronizadas: tuple[CanonicalMedicationItem, ...] = ()
    candidatos_desambiguacao: tuple[str, ...] = ()
    lasa_alerta: bool = False
    lasa_par: tuple[str, str] | None = None
    motivo: str = ""
    sal_detectado: str | None = None
    concentracao_detectada: str | None = None
    forma_detectada: str | None = None
    perfil_liberacao_detectado: str | None = None
    estagio_match: MatchStage = "nenhum"


def extrair_sal_controlado(texto: str) -> str | None:
    """Extrai sal farmacêutico exclusivamente do vocabulário controlado (sem fuzzy)."""
    for tok in normalizar_texto_pt(texto).split():
        sal = CONTROLLED_SALTS.get(tok)
        if sal is not None:
            return sal
    return None


def extrair_forma_controlada(texto: str) -> str | None:
    """Extrai forma farmacêutica do vocabulário controlado (mais longo primeiro)."""
    norm = normalizar_texto_pt(texto)
    if not norm:
        return None
    padded = f" {norm} "
    for chave in sorted(CONTROLLED_FORMS, key=len, reverse=True):
        if f" {chave} " in padded:
            return CONTROLLED_FORMS[chave]
    return None


def extrair_perfil_liberacao(texto: str) -> str | None:
    """Extrai perfil de liberação controlada/prolongada/imediata (sem fuzzy)."""
    norm = normalizar_texto_pt(texto)
    if not norm:
        return None
    padded = f" {norm} "
    for chave in sorted(CONTROLLED_RELEASE_PROFILES, key=len, reverse=True):
        if f" {chave} " in padded:
            return CONTROLLED_RELEASE_PROFILES[chave]
    return None


__all__ = [
    "CONTROLLED_FORMS",
    "CONTROLLED_RELEASE_PROFILES",
    "CONTROLLED_SALTS",
    "LASA_LOOKUP",
    "LASA_PAIRS",
    "NON_NUMERIC_CONCENTRATIONS",
    "MatchStage",
    "MedicationResolution",
    "ResolutionStatus",
    "extrair_forma_controlada",
    "extrair_perfil_liberacao",
    "extrair_sal_controlado",
]
