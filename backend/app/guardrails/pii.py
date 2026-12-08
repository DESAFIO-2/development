"""Mascaramento de Dados Pessoais Sensíveis de Saúde (LGPD Art. 11).

Sanitiza CPF, Cartão Nacional de Saúde (CNS), RG, CRM, CID-10, CEP, endereço,
telefone, e-mail, data de nascimento e identificação do paciente antes de
qualquer etapa de recuperação ou processamento por IA generativa.

É a única barreira antes de um provedor externo (OWASP LLM02). A cobertura é
medida em evals/datasets/pii_v1.jsonl pelo evals/runners/pii_runner.py.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from app.application.ports import PIIMaskingDTO

CnsTipo = Literal["definitivo", "provisorio"]

_CID10_CODE_RE = re.compile(r"^[A-Z]\d{2}(?:\.\d{1,2})?$")
_CID10_TEXT_RE = re.compile(r"(?i)\bCID(?:-?10)?[:\s#-]*([A-Z]\d{2}(?:\.\d{1,2})?)\b")


def validar_cpf_mod11(valor: str) -> bool:
    """Valida CPF pelos dígitos verificadores oficiais (Módulo 11)."""
    digitos = re.sub(r"\D", "", valor)
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    soma1 = sum(int(d) * peso for d, peso in zip(digitos[:9], range(10, 1, -1), strict=True))
    resto1 = (soma1 * 10) % 11
    dv1 = 0 if resto1 == 10 else resto1
    if int(digitos[9]) != dv1:
        return False
    soma2 = sum(int(d) * peso for d, peso in zip(digitos[:10], range(11, 1, -1), strict=True))
    resto2 = (soma2 * 10) % 11
    dv2 = 0 if resto2 == 10 else resto2
    return int(digitos[10]) == dv2


def classificar_cns(valor: str) -> CnsTipo | None:
    """Valida CNS (Módulo 11) distinguindo definitivo ([1-2]..00[0-1]d) de provisório ([7-9]..)."""
    digitos = re.sub(r"\D", "", valor)
    if len(digitos) != 15:
        return None
    primeiro = digitos[0]
    if primeiro in {"1", "2"}:
        pis = digitos[:11]
        soma = sum(int(d) * peso for d, peso in zip(pis, range(15, 4, -1), strict=True))
        resto = soma % 11
        dv = 0 if resto == 0 else 11 - resto
        if dv == 10:
            soma_ajustada = soma + 2
            resto_ajustado = soma_ajustada % 11
            dv_ajustado = 0 if resto_ajustado == 0 else 11 - resto_ajustado
            esperado = f"{pis}001{dv_ajustado}"
        else:
            esperado = f"{pis}000{dv}"
        return "definitivo" if digitos == esperado else None
    if primeiro in {"7", "8", "9"}:
        soma = sum(int(d) * peso for d, peso in zip(digitos, range(15, 0, -1), strict=True))
        return "provisorio" if soma % 11 == 0 else None
    return None


def validar_cns_mod11(valor: str) -> bool:
    """Retorna True se o Cartão Nacional de Saúde (definitivo ou provisório) passar no Mod-11."""
    return classificar_cns(valor) is not None


def validar_cid10(codigo: str) -> bool:
    """Valida formato e capítulo oficial CID-10 DATASUS/OMS (A00–T99, V00–Z99 e U04–U99)."""
    norm = codigo.strip().upper()
    if not _CID10_CODE_RE.fullmatch(norm):
        return False
    letra = norm[0]
    numero = int(norm[1:3])
    if letra == "U":
        return numero >= 4
    return True


def extrair_cids_para_roteamento_local(texto: str) -> tuple[str, ...]:
    """Extrai CIDs-10 válidos para roteamento local em memória (nunca logar ou exportar)."""
    encontrados: list[str] = []
    vistos: set[str] = set()
    for match in _CID10_TEXT_RE.finditer(texto):
        codigo = match.group(1).upper()
        if validar_cid10(codigo) and codigo not in vistos:
            vistos.add(codigo)
            encontrados.append(codigo)
    return tuple(encontrados)


_TERMOS_NAO_PESSOA: frozenset[str] = frozenset(
    {
        "distrito federal",
        "farmacia popular",
        "alto custo",
        "atencao primaria",
        "sistema unico",
        "hospital dia",
        "asa sul",
        "asa norte",
        "taguatinga sul",
        "taguatinga norte",
        "ceilandia norte",
        "santa maria",
        "lago sul",
        "lago norte",
        "nucleo bandeirante",
        "riacho fundo",
        "sao sebastiao",
        "jardim botanico",
        "vicente pires",
        "sol nascente",
        "aguas claras",
        "sus cidadao",
        "endoscopia digestiva alta",
        "ecocardiograma transtoracico",
        "ressonancia magnetica",
        "centro especializado",
        "centro especializado em doencas",
        "assistencia farmaceutica",
        "policlinica",
        "policlinica de planaltina",
        "policlinica de taguatinga",
        "policlinica do gama",
        "policlinica de ceilandia",
        "hospital universitario de brasilia",
        "farmacia escola",
    }
)


class PIIMasker:
    """Aplica desidentificação determinística preservando fármacos e localidades."""

    # CPF com ponto, espaço, hífen ou barra antes do dígito verificador.
    _CPF_PATTERN = re.compile(r"\b\d{3}[.\s]?\d{3}[.\s]?\d{3}\s?[-/.\s]?\s?\d{2}\b")
    # CNS: 15 dígitos em qualquer agrupamento (3-4-4-4, 4-4-4-3, corrido). Roda antes
    # do CPF e do telefone, senão eles mascaram só um pedaço e sobra número.
    _CNS_PATTERN = re.compile(r"\b[12789](?:[\s.-]?\d){14}\b")
    _RG_PATTERN = re.compile(
        r"(?i)\b(?:RG|identidade|carteira\s+de\s+identidade|registro\s+geral)"
        r"\s*(?:n[º°o.]\s*)?[:#-]?\s*\d{1,2}\.?\d{3}\.?\d{3}(?:-?[\dX])?\b"
    )
    # Só data PERTO de "nascimento": data de emissão da receita e durações administrativas
    # ("validade de 180 dias", "há 3 dias") não podem ser mascaradas.
    _NASCIMENTO_PATTERN = re.compile(
        r"(?i)\b(?P<rotulo>(?:data\s+de\s+)?nascimento|nascid[oa]\s+em|nasci\s+em|nasc\.?|dn)"
        r"(?P<sep>\s*[:\-]?\s*)"
        r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+de\s+[a-zç]+\s+de\s+\d{4})"
    )
    _CRM_PATTERN = re.compile(r"(?i)\bCRM(?:[-/\s]*[A-Z]{2})?[:\s#-]*\d{4,7}\b")
    _CID10_PATTERN = _CID10_TEXT_RE
    _CEP_PATTERN = re.compile(r"(?i)(?:\bCEP[:\s#-]*)?\b\d{2}\.?\d{3}-\d{3}\b")
    _ADDRESS_PATTERN = re.compile(
        r"(?i)\b(?:endere[cç]o\s*:\s*[^\n;]{4,80}"
        r"|(?:quadra|qnm|qnn|qno|qnj|qnl|qs|csb|cnb|sqs|sqn|shis|shin|cln|cls"
        r"|rua|avenida|av\.?)\s+[A-Za-zÀ-Ú0-9][^\n,;]{2,45})"
    )
    _PHONE_PATTERN = re.compile(
        r"(?i:\b(?:fone|tel(?:efone)?|cel(?:ular)?|zap|whatsapp)[:\s]*)"
        r"(?:\+?55\s?)?(?:\(?\d{2}\)?[.\s]?)?(?:9\s?\d{4}|\d{4})[-.\s]?\d{4}\b"
        r"|(?<!\w)(?:\+?55\s?)?(?:\(?\d{2}\)?[.\s]?)?(?:9\s?\d{4}|\d{4})[-.\s]?\d{4}\b"
    )
    _EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
    _PATIENT_NAME_PATTERN = re.compile(
        r"(?i)\b(paciente|nome\s+do\s+paciente|titular)\s*:\s*"
        r"([A-ZÀ-Úa-zà-ú]+(?:\s+[A-ZÀ-Úa-zà-ú]+){1,4})"
    )
    _FREE_NAME_PATTERN = re.compile(
        # Identificação explícita: um nome já basta, em qualquer caixa.
        r"\b(?P<prefixo>(?i:meu nome [eé]|me chamo|chamo-me)\s+)"
        r"(?P<nome>[A-Za-zÀ-Úà-ú]{2,21}"
        r"(?:\s+(?:da|de|do|dos|das|[A-Za-zÀ-Úà-ú]{2,21})){0,3})\b"
        # "Para o/a" é ambíguo (serviços): exige dois nomes com inicial maiúscula.
        r"|\b(?P<prefixo_para>(?i:para [oa])\s+)"
        r"(?P<nome_para>[A-ZÀ-Ú][a-zà-ú]{1,20}"
        r"(?:\s+(?:da|de|do|dos|das|[A-ZÀ-Ú][a-zà-ú]{1,20})){1,3})\b"
        # Tratamento ou apresentação: um nome com inicial maiúscula já é pessoa.
        r"|\b(?P<prefixo_cap>(?i:sou [oa]|dona|seu|sr\.?|sra\.?|paciente)\s+)"
        r"(?P<nome_cap>[A-ZÀ-Ú][a-zà-ú]{1,20}"
        r"(?:\s+(?:da|de|do|dos|das|e|[A-ZÀ-Ú][a-zà-ú]{1,20})){0,3})\b"
    )
    # Palavras com inicial maiúscula que seguem "Seu"/"Sou a" sem ser nome de pessoa.
    _NAO_NOME_APOS_TRATAMENTO: frozenset[str] = frozenset(
        {
            "cartao",
            "remedio",
            "medicamento",
            "exame",
            "pedido",
            "cadastro",
            "acesso",
            "favor",
        }
    )

    def _substituir_nome_livre(self, match: re.Match[str], cont: list[int]) -> str:
        prefixo_bruto = (
            match.group("prefixo")
            or match.group("prefixo_para")
            or match.group("prefixo_cap")
            or ""
        )
        nome = match.group("nome") or match.group("nome_para") or match.group("nome_cap") or ""
        nome_ascii = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
        # Só a preposição ambígua recebe exceções de serviços. Identificação
        # explícita ("me chamo", "paciente:") continua sensível mesmo com esse nome.
        if match.group("prefixo_para") and nome_ascii in _TERMOS_NAO_PESSOA:
            return match.group(0)
        if match.group("prefixo_cap") and (
            nome_ascii.split()[0] in self._NAO_NOME_APOS_TRATAMENTO
            or nome_ascii == "conselho de classe"
        ):
            return match.group(0)
        cont[0] += 1
        return f"{prefixo_bruto}[PACIENTE_DESIDENTIFICADO_LGPD]"

    def _substituir_cid10(
        self, match: re.Match[str], mapa_tokens: dict[str, str], cont: list[int]
    ) -> str:
        codigo = match.group(1).upper()
        token = mapa_tokens.get(codigo)
        if token is None:
            token = f"[CID_{len(mapa_tokens) + 1}]"
            mapa_tokens[codigo] = token
        cont[0] += 1
        return token

    def mascarar(self, texto: str) -> PIIMaskingDTO:
        """Sanitiza PII fail-closed (CPF/CNS sempre mascarados; Mod-11 apenas para validação)."""
        sanitizado = texto
        tipos_detectados: list[str] = []
        total = 0

        sanitizado, rotulados = self._PATIENT_NAME_PATTERN.subn(
            r"\1: [PACIENTE_DESIDENTIFICADO_LGPD]", sanitizado
        )
        if rotulados > 0:
            total += rotulados
            tipos_detectados.append("PATIENT_NAME")

        livres = [0]
        candidato = self._FREE_NAME_PATTERN.sub(
            lambda m: self._substituir_nome_livre(m, livres), sanitizado
        )
        if livres[0] > 0:
            sanitizado = candidato
            total += livres[0]
            if "PATIENT_NAME" not in tipos_detectados:
                tipos_detectados.append("PATIENT_NAME")

        if self._NASCIMENTO_PATTERN.search(sanitizado):
            sanitizado, count = self._NASCIMENTO_PATTERN.subn(
                r"\g<rotulo>\g<sep>[NASCIMENTO_MASCARADO_LGPD]", sanitizado
            )
            total += count
            tipos_detectados.append("DATA_NASCIMENTO")

        cid_count = [0]
        cid_tokens: dict[str, str] = {}
        sanitizado = self._CID10_PATTERN.sub(
            lambda m: self._substituir_cid10(m, cid_tokens, cid_count), sanitizado
        )
        if cid_count[0] > 0:
            total += cid_count[0]
            tipos_detectados.append("CID10")

        padroes: tuple[tuple[re.Pattern[str], str, str], ...] = (
            (self._CNS_PATTERN, "[CNS_MASCARADO_LGPD]", "CNS_CARTAO_SUS"),
            (self._CPF_PATTERN, "[CPF_MASCARADO_LGPD]", "CPF"),
            (self._RG_PATTERN, "[RG_MASCARADO_LGPD]", "RG"),
            (self._CRM_PATTERN, "[CRM_MASCARADO_LGPD]", "CRM"),
            (self._CEP_PATTERN, "[CEP_MASCARADO_LGPD]", "CEP"),
            (self._ADDRESS_PATTERN, "[ENDERECO_MASCARADO_LGPD]", "ADDRESS"),
            (self._EMAIL_PATTERN, "[EMAIL_MASCARADO_LGPD]", "EMAIL"),
            (self._PHONE_PATTERN, "[TELEFONE_MASCARADO_LGPD]", "PHONE"),
        )
        for regex, placeholder, tipo in padroes:
            if regex.search(sanitizado):
                sanitizado, count = regex.subn(placeholder, sanitizado)
                total += count
                tipos_detectados.append(tipo)

        return PIIMaskingDTO(
            texto_sanitizado=sanitizado,
            tipos_detectados=tipos_detectados,
            total_substituicoes=total,
        )


_PII_GLOBAL = PIIMasker()


def mascarar_pii(texto: str) -> str:
    """Função utilitária rápida para higienização de strings."""
    return _PII_GLOBAL.mascarar(texto).texto_sanitizado
