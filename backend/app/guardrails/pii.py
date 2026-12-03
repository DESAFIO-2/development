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

from app.application.ports import PIIMaskingDTO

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
    # Só data PERTO de "nascimento": a data de emissão da receita é usada no cálculo
    # de validade e não pode ser mascarada.
    _NASCIMENTO_PATTERN = re.compile(
        r"(?i)\b(?P<rotulo>(?:data\s+de\s+)?nascimento|nascid[oa]\s+em|nasci\s+em|nasc\.?|dn)"
        r"(?P<sep>\s*[:\-]?\s*)"
        r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+de\s+[a-zç]+\s+de\s+\d{4})"
    )
    _CRM_PATTERN = re.compile(r"(?i)\bCRM(?:[-/\s]*[A-Z]{2})?[:\s#-]*\d{4,7}\b")
    _CID10_PATTERN = re.compile(r"(?i)\bCID(?:-?10)?[:\s#-]*[A-TV-Z]\d{2}(?:\.\d{1,2})?\b")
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
            "conselho",
        }
    )
    # Rótulos de instruções de preenchimento do formulário LME (Portaria 13/2020), nunca nomes.
    _INSTRUCAO_FORMULARIO_RE = re.compile(
        r"^(?:preencher|assinalar|numero\s+do\s+(?:cnes|documento))\b", re.IGNORECASE
    )

    def _substituir_nome_rotulado(self, match: re.Match[str], cont: list[int]) -> str:
        valor = unicodedata.normalize("NFKD", match.group(2)).encode("ascii", "ignore").decode()
        if self._INSTRUCAO_FORMULARIO_RE.search(valor.strip()):
            return match.group(0)
        cont[0] += 1
        return f"{match.group(1)}: [PACIENTE_DESIDENTIFICADO_LGPD]"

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
        if match.group("prefixo_cap") and nome_ascii.split()[0] in self._NAO_NOME_APOS_TRATAMENTO:
            return match.group(0)
        cont[0] += 1
        return f"{prefixo_bruto}[PACIENTE_DESIDENTIFICADO_LGPD]"

    def mascarar(self, texto: str) -> PIIMaskingDTO:
        """Sanitiza PII no texto informado."""
        sanitizado = texto
        tipos_detectados: list[str] = []
        total = 0

        rotulados = [0]
        candidato_rotulado = self._PATIENT_NAME_PATTERN.sub(
            lambda m: self._substituir_nome_rotulado(m, rotulados), sanitizado
        )
        if rotulados[0] > 0:
            sanitizado = candidato_rotulado
            total += rotulados[0]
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

        padroes: tuple[tuple[re.Pattern[str], str, str], ...] = (
            (self._CNS_PATTERN, "[CNS_MASCARADO_LGPD]", "CNS_CARTAO_SUS"),
            (self._CPF_PATTERN, "[CPF_MASCARADO_LGPD]", "CPF"),
            (self._RG_PATTERN, "[RG_MASCARADO_LGPD]", "RG"),
            (self._CRM_PATTERN, "[CRM_MASCARADO_LGPD]", "CRM"),
            (self._CID10_PATTERN, "[CID_MASCARADO_LGPD]", "CID10"),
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
