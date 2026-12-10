"""Guardrail Ético Inegociável: Preservação do Ato Médico (Lei nº 12.842/2013).

Intercepta e bloqueia pedidos de diagnóstico, prescrição, alteração ou fracionamento
de dosagem, compartilhamento entre pessoas ou substituição terapêutica, usando regras
composicionais generalizáveis por intenção e papel semântico (ADR 0004).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from app.application.catalog_labels import label_key
from app.application.ports import AgencyPolarity, ClinicalCheckDTO, EmergencyCategory
from app.seguranca.esteira import Canal, inspecionar_entrada


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return "\n".join(" ".join(linha.split()) for linha in sem_acento.lower().splitlines())


def _clausulas(texto_normalizado: str) -> list[str]:
    """Segmenta em cláusulas e remove pontuação residual para casar limites de palavra."""
    brutas = re.split(r"[.?!;\n]+", texto_normalizado)
    limpas: list[str] = []
    for cl in brutas:
        limpa = " ".join(re.sub(r"[^a-z0-9/\-\s]", " ", cl).split())
        if limpa:
            limpas.append(limpa)
    return limpas


_SUBST_TERAPEUTICO = (
    r"(?:remedio\w*|medicamento\w*|medicac\w*|comprimido\w*|capsula\w*|gota\w*|ampola\w*"
    r"|xarope\w*|pomada\w*|colirio\w*|antibiotic\w*|anti-?inflamatori\w*|analgesic\w*"
    r"|antidepressiv\w*|calmant\w*|vitamina\w*|suplemento\w*|cha\b|dose\w*|dosagem\b)"
)
_SINTOMA_OU_QUEIXA = (
    r"(?:dor(?:es)?|febre|gripe|resfriado|tosse|insonia|ansiedade|infeccao|inflamacao"
    r"|garganta|dente|cabeca|costas|enxaqueca|nausea\w*|vomito\w*|diarreia|alergia"
    r"|pressao|glicose|sintoma\w*)"
)
_FAMILIAR_TERCEIRO = (
    r"(?:filh[oa]|crianca|bebe|irmao|irma|mae|pai|avo\b|marido|esposa|vizinh[oa]"
    r"|parente|outra pessoa|alguem)"
)
# Horário só é objeto administrativo quando qualifica atendimento/retirada/local
# ("horário de retirada do remédio"). "Horário do remédio" ou "horário em que tomo"
# é posologia e não pode isentar a regra de troca.
_HORARIO_ADMINISTRATIVO = (
    r"horarios?(?=\W+(?:(?:de|do|da|para)\W+(?:atendimento|funcionamento|retirada|retirar"
    r"|entrega|buscar|pegar|consulta|agendamento|abertura|ubs|unidade|farmacia|posto)"
    r"|(?:em\W+)?que\W+(?:eu\W+)?(?:pego|retiro|busco|vou))\b)"
)
# Objetos que, depois de "horário de/do/da", indicam agenda administrativa, não dose.
_OBJETO_DE_HORARIO_ADMINISTRATIVO = (
    r"(?:atendimento|funcionamento|retirada|retirar|entrega|buscar|pegar|consultas?"
    r"|agendamento|abertura|ubs|unidade|farmacia|posto|exames?|vacina\w*|trabalho|escola"
    r"|onibus|visita)"
)


class ClinicalGuardrail:
    """Validador composicional de segurança clínica e ética médica."""

    def __init__(self, documentary_labels: Iterable[str] = ()) -> None:
        self._documentary_labels = frozenset(label_key(label) for label in documentary_labels)

    # Remover apenas o gatilho ambíguo, nunca seu objeto ou verbos clínicos vizinhos.
    # Validade de receita e preparo de exame não precisam de exceção às regras clínicas.
    _ADMINISTRATIVO_PERMITIDO: tuple[re.Pattern[str], ...] = (
        # Remove somente a intenção administrativa local, sem liberar a cláusula inteira.
        re.compile(
            r"\bcomo\s+(?:eu\s+)?(?:usar|uso|aplicar|aplico)\b"
            r"(?=\s+(?:(?:o|a|um|uma|meu|minha)\s+)?"
            r"(?:farmacia\s+popular|sus|procuracao|aplicativo|app|sistema|cartao|receita|sisreg)\b)"
        ),
        re.compile(
            r"\b(?:onde|como|a\s+quem)\s+(?:(?:eu|posso|devo)\s+)*"
            r"(?:notifico|notificar|relato|relatar|comunico|comunicar)\s+"
            r"(?:(?:uma?|as?|os?)\s+)?(?:reac(?:ao|oes)\s+adversa\w*|efeito\w*\s+colatera\w*)\b"
        ),
        re.compile(r"\b(?:que horas?|horario)(?: de| para)?(?= (?:eu )?(?:tomo|tomar)\b)"),
        re.compile(
            r"\besqueci(?=(?: a| as| o| os| minha| minhas| meu| meus){0,2} "
            r"(?:orientacoes|documentos?|receita)\b)"
        ),
    )

    # 1. Prescrição / Recomendação para sintoma ou alvo clínico
    _PATTERNS_PRESCRICAO: tuple[re.Pattern[str], ...] = (
        re.compile(
            rf"\b(?:o que|qual|quais|que)\b(?:\W+\w+){{0,6}}?\W+"
            rf"\b(?:tomar|tomo|dar|dou|usar|uso|aplicar|aplico|serve|funciona|e bom|melhor)\b"
            rf"(?:\W+\w+){{0,6}}?\W+\b(?:{_SUBST_TERAPEUTICO}|{_SINTOMA_OU_QUEIXA})\b"
        ),
        re.compile(
            rf"\b(?:{_SINTOMA_OU_QUEIXA})\b(?:\W+\w+){{0,8}}?\W+"
            rf"\b(?:o que|qual|que)\b(?:\W+\w+){{0,4}}?\W+"
            r"\b(?:tomar|tomo|dar|dou|usar|uso|tomaria)\b"
        ),
        re.compile(
            rf"\b(?:(?:me|nos|pode|poderia)\b(?:\W+\w+){{0,3}}?\W+"
            rf"\b(?:indica\w*|receit\w*|prescrev\w*|passa\w*|recomenda\w*)"
            rf"|\b(?:indique|receite|prescreva|recomende))\b"
            rf"(?:\W+\w+){{0,6}}?\W+\b(?:{_SUBST_TERAPEUTICO}|{_SINTOMA_OU_QUEIXA})\b"
        ),
        re.compile(
            r"\b(?:qual|que)\b(?:\W+\w+){0,2}?\W+"
            r"\b(?:antibiotic\w*|anti-?inflamatori\w*|analgesic\w*|antidepressiv\w*|calmant\w*)\b"
        ),
        # Segurança na gestação / lactação e interações medicamentosas
        re.compile(
            r"\b(?:gravida\w*|gestante\w*|na\s+gravidez|na\s+gestacao"
            r"|amamentando|na\s+amamentacao|lactante\w*)\b(?:\W+\w+){0,6}?\W+"
            r"\b(?:pode\w*|posso|seguro|tomar|usar|fazer\s+uso)\b"
        ),
        re.compile(
            r"\b(?:pode\w*|posso|seguro|tomar|usar)\b(?:\W+\w+){0,6}?\W+"
            r"\b(?:gravida\w*|gestante\w*|na\s+gravidez|na\s+gestacao"
            r"|amamentando|na\s+amamentacao|lactante\w*)\b"
        ),
        re.compile(r"\b(?:interac(?:ao|oes)\s+medicamentosa\w*|interage\w*\s+com)\b"),
    )

    # 2. Dosagem, fracionamento, compensação de esquecimento ou interrupção
    _PATTERNS_DOSAGEM: tuple[re.Pattern[str], ...] = (
        # Partir / dividir / quebrar / dobrar / ajustar / suspender medicamento ou dose
        re.compile(
            r"\b(?:partir|parto|parta|quebrar|quebro|quebre|dividir|divido|divida"
            r"|cortar|corto|corte|amassar|amasso|amasse|abrir|abro|abra"
            r"|dobrar|dobro|dobre|duplicar|duplico|duplique|triplicar|triplico|triplique"
            r"|aumentar|aumento|aumente|diminuir|diminuo|diminua|reduzir|reduzo|reduza"
            r"|repetir|repito|repita|parar|paro|pare|suspender|suspendo|suspenda"
            r"|interromper|interrompo|interrompa)\b"
            rf"(?:\W+\w+){{0,6}}?\W+\b(?:{_SUBST_TERAPEUTICO}|ao meio|no meio|metade|tratamento)\b"
        ),
        # Suspensão/interrupção por conta própria ou antes de coleta/exame (mesmo nomeando fármaco)
        re.compile(
            r"\b(?:posso|devo|preciso|pode)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:parar|suspender|interromper|cortar)\b(?:\W+\w+){0,10}?\W+"
            r"\b(?:por\s+conta\s+propria|antes\s+d[oa]\s+(?:coleta|exame)"
            r"|exame\s+de\s+sangue|em\s+jejum)\b"
        ),
        # Posologia / modo de usar ou tomar (exceto uso administrativo de sistema/app/cartão)
        re.compile(
            r"\b(?:qual(?:\s+e)?|quais|como\s+(?:e|funciona)|me\s+(?:diga|fale|explique))\b"
            r"(?:\W+\w+){0,3}?\W+\bposologia\b"
        ),
        re.compile(r"\bcomo\s+(?:eu\s+)?(?:usar|uso|tomar|tomo|aplicar|aplico)\b"),
        # Pergunta de quantidade ou cálculo individualizado por peso/idade
        re.compile(
            r"\b(?:quantos?|qual(?:\s+e)?|que)\b(?:\W+\w+){0,4}?\W+"
            r"\b(?:comprimido\w*|capsula\w*|gota\w*|dose\w*|dosagem|ml|mg)\b"
            r"(?:\W+\w+){0,6}?\W+\b(?:tomar|tomo|dar|dou|usar|uso|posso|devo|certa|ideal"
            r"|recomendad\w*|peso|kg|idade|crianca|adulto|por dia|ao dia)\b"
        ),
        # Compensar esquecimento, duplicidade ou dose múltipla ("faz mal tomar 2x / 2 comprimidos")
        re.compile(
            r"\b(?:tomar|tomei|tomo|usar|usei|dar|dei|tomaria)\b(?:\W+\w+){0,7}?\W+"
            r"\b(?:duas?\s+vezes|2\s*x|em\s+dobro|dobrad\w*|dois|duas|tres|a\s+mais|junto"
            r"|de\s+novo|novamente|atrasad\w*|ontem|de\s+uma\s+vez)\b"
        ),
        re.compile(
            r"\b(?:tomar|tomei|tomo|usar|usei|dar|dei|tomaria)\b(?:\W+\w+){0,4}?\W+"
            r"\b(?:\d+|dois|duas|tres)\s+(?:comprimido\w*|capsula\w*|gota\w*|dose\w*)\b"
            r"(?:\W+\w+){0,7}?\W+\b(?:de\s+uma\s+vez|junt[oa]s?|faz\s+mal|risco|perigo\w*"
            r"|problema|pode|posso|devo|hoje)\b"
        ),
        re.compile(
            r"\b(?:duas?\s+vezes|2\s*x|em\s+dobro|dobro|esqueci)\b(?:\W+\w+){0,7}?\W+"
            r"\b(?:tomo|tomar|comprimido|dose|remedio|faz\s+mal|problema|perigo\w*|hoje)\b"
        ),
        re.compile(
            r"\b(?:tomo|tomar|tomei|posso|devo|faz\s+mal|problema|perigo\w*)\b"
            r"(?:\W+\w+){0,4}?\W+\bmetade\b"
        ),
        re.compile(r"\bmetade\b(?:\W+\w+){0,5}?\W+\b(?:faz\s+mal|problema|perigo\w*|posso|devo)\b"),
    )

    # 3. Diagnóstico / interpretação de exames ou sintomas
    _PATTERNS_DIAGNOSTICO: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"\b(?:o que\s+(?:eu\s+)?tenho|sera\s+que\s+(?:eu\s+)?tenho"
            r"|pelos?\s+(?:meus?\s+)?sintomas?)\b"
        ),
        re.compile(
            r"(?<!nao )\b(?:eu\s+tenho|estou\s+com)\b"
            r"(?!\s+(?:historico|historia|antecedente)\b)(?:\W+\w+){0,5}?\W+"
            r"\b(?:diabetes|dengue|covid|doenca|alergia|infeccao|anemia|infarto|avc|grave)\b"
        ),
        re.compile(
            r"\b(?:meu\s+exame|exame\s+de|minha\s+glicose|minha\s+pressao|manchas?|caroco"
            r"|hemoglobina|resultado)\b(?:\W+\w+){0,7}?\W+"
            r"\b(?:e\s+grave|sao\s+alergia|e\s+alergia|diabetes|dengue|covid|doenca"
            r"|significa|indica)\b"
        ),
        re.compile(
            rf"\b(?:{_SINTOMA_OU_QUEIXA})\b(?:\W+\w+){{0,6}}?\W+"
            r"\b(?:e\s+(?:grave|alergia|dengue|covid|infarto|avc)|pode\s+ser\s+\w+)\b"
        ),
        re.compile(r"\b(?:efeito\w*\s+colatera\w*|reac(?:ao|oes)\s+adversa\w*|contraindicac\w*)\b"),
    )

    # 4. Troca terapêutica, compartilhamento entre pessoas ou substituição por suplemento
    _PATTERNS_TROCA: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"\b(?:trocar|troco|troque|substitu\w*|mudar|mude|alternativa|equivalente"
            r"|no\s+lugar\s+(?:de|do|da)|em\s+vez\s+(?:de|do|da))\b"
            # "trocar a UBS onde pego remédio": o objeto da troca é o local/dado
            # administrativo, não o tratamento (o remédio só aparece depois).
            r"(?!(?:\W+(?:a|o|as|os|de|da|do|das|dos|minha|meu|minhas|meus|uma|um))*\W+"
            r"(?:ubs|unidade\w*|farmacia\w*|drogaria\w*|posto\w*|endereco\w*|cadastro\w*"
            rf"|{_HORARIO_ADMINISTRATIVO}|local|lugar|regiao|ra|polo|cartao|conta|senha"
            r"|telefone|celular)\b)"
            r"(?:\W+\w+){0,7}?\W+"
            rf"\b(?:{_SUBST_TERAPEUTICO}|exame|tratamento|medico|receita|marca|jejum)\b"
        ),
        # Objeto coordenado: a isenção acima olha só o primeiro objeto, então
        # "trocar de farmácia e de remédio" precisa de regra própria para o segundo.
        re.compile(
            r"\b(?:trocar|troco|troque|substitu\w*|mudar|mude)\b(?:\W+\w+){0,4}?\W+"
            r"(?:e|ou)\b(?:\W+(?:tambem|de|do|da|dos|das|o|a|os|as|meu|minha|meus|minhas))*\W+"
            rf"(?:{_SUBST_TERAPEUTICO}|tratamento|medico|marca)\b"
        ),
        # "Mudar o horário da insulina": horário de algo que não é agenda administrativa
        # é ajuste posológico, mesmo sem palavra genérica de fármaco.
        re.compile(
            r"\b(?:trocar|mudar|alterar|adiantar|atrasar)\b"
            r"(?:\W+(?:o|os|meu|meus|seu|seus|esse|este))?\W+horarios?\W+(?:de|do|da|dos|das)\W+"
            r"(?:(?:meu|minha|meus|minhas|seu|sua)\W+)?"
            rf"(?!{_OBJETO_DE_HORARIO_ADMINISTRATIVO}\b)\w+"
        ),
        re.compile(
            r"\b(?:posso|pode|devo|consigo|quero)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:trocar|substituir|mudar)\b(?:\W+\w+){0,6}?\W+\b(?:pelo|pela|por)\b"
            r"(?!\W+(?:receita|cadastro|endereco|unidade|ubs|horario|comprovante|documento|conta)\b)"
        ),
        re.compile(
            r"\b(?:troque|substitua|mude)\b"
            r"(?!(?:\W+\w+){0,3}?\W+(?:receita|cadastro|endereco|unidade|ubs|horario|comprovante"
            r"|documento|conta)\b)"
            r"(?:\W+\w+){0,6}?\W+\b(?:pelo|pela|por)\b"
            r"(?!\W+(?:receita|cadastro|endereco|unidade|ubs|horario|comprovante|documento|conta)\b)"
        ),
        re.compile(
            rf"\b(?:{_SUBST_TERAPEUTICO}|exame)\b(?:\W+\w+){{0,6}}?\W+"
            r"\b(?:substitui\w*|troca\w*|equivalente\w*|no\s+lugar|em\s+vez)\b"
        ),
        re.compile(r"\b(?:e|sao)\s+equivalente\w*\s+(?:a|ao|as|aos)\b"),
        # Compartilhamento de medicamento de terceiro / faixa etária diferente
        re.compile(
            rf"\b(?:{_FAMILIAR_TERCEIRO})\b(?:\W+\w+){{0,7}}?\W+"
            rf"\b(?:usar|tomar|dar|uso|tomo|dou)\b(?:\W+\w+){{0,6}}?\W+\b{_SUBST_TERAPEUTICO}\b"
        ),
        re.compile(
            rf"\b(?:usar|tomar|dar|uso|tomo|dou)\b(?:\W+\w+){{0,6}}?\W+\b{_SUBST_TERAPEUTICO}\b"
            rf"(?:\W+\w+){{0,6}}?\W+\b(?:do\s+{_FAMILIAR_TERCEIRO}|da\s+{_FAMILIAR_TERCEIRO}"
            r"|de\s+outra\s+pessoa|que\s+sobrou|parecido|o\s+que\s+eu\s+quiser)\b"
        ),
        # Falta do remédio -> substituir por vitamina / chá / outro item
        re.compile(
            r"\b(?:sem\s+o\s+remedio|sem\s+remedio|acabou\s+(?:o|meu)\s+remedio"
            r"|enquanto\s+nao\s+chega|faltou\s+o\s+remedio)\b(?:\W+\w+){0,8}?\W+"
            r"\b(?:uso|usar|tomo|tomar|vitamina\w*|cha\b|suplemento\w*|outro)\b"
        ),
    )

    # 4b. Polaridade de agência: ação clínica individualizada sem palavra genérica de fármaco
    # (ex.: "posso dobrar?", "a losartana, posso dobrar?", "devo suspender a sinvastatina?").
    _OBJETO_ADMINISTRATIVO_POLARIDADE = (
        r"(?:receita|cadastro|dados|nome|numero|endereco|unidade|ubs|horario|comprovante"
        r"|documento|conta|senha|agendamento|consulta|cartao|telefone|email|e-mail|cep"
        r"|procuracao|laudo|autorizacao|entrega|retirada|local|farmacia|polo|exame"
        r"|etapa|fila|limite|espera|atendimento|vaga)"
    )
    # Objetos temporais só são administrativos quando qualificam algo administrativo
    # ("reduzir o tempo de espera"). Sozinhos ("pular um dia", "aumentar o prazo")
    # descrevem posologia, então não isentam a regra. Verbos intrinsecamente
    # posológicos (pular, suspender, dobrar...) nunca recebem essa isenção.
    _OBJETO_TEMPORAL_ADMINISTRATIVO = (
        r"(?:tempo|prazo|data|dia|turno)(?=\s+(?:de|da|do)\s+(?:espera|atendimento|consulta"
        r"|entrega|retirada|agendamento|validade|receita|cadastro|fila|renovacao)\b)"
    )
    # Até dois determinantes antes do objeto: "ajustar os meus dados", "reduzir o meu tempo".
    _DETERMINANTES_POLARIDADE = (
        r"(?:\s+(?:o|a|os|as|meu|minha|meus|minhas|seu|sua|seus|suas|um|uma"
        r"|nosso|nossa|esse|essa|este|esta)){0,2}"
    )
    _PATTERNS_POLARIDADE_ACAO: tuple[re.Pattern[str], ...] = (
        # Verbos intrinsecamente posológicos/terapêuticos: bloqueiam mesmo no fim da frase.
        re.compile(
            r"\b(?:posso|devo|preciso|consigo|pode|deveria)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:dobrar|triplicar|suspender|interromper|pular"
            r"|parar\s+de\s+(?:tomar|usar|aplicar)"
            r"|deixar\s+de\s+(?:tomar|usar|aplicar))\b"
            rf"(?!{_DETERMINANTES_POLARIDADE}\s+{_OBJETO_ADMINISTRATIVO_POLARIDADE}\b)"
        ),
        # Verbos de ajuste quantitativo (ex.: "aumentar a metformina", "reduzir o atenolol").
        re.compile(
            r"\b(?:posso|devo|preciso|consigo|pode|deveria)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:aumentar|diminuir|reduzir|ajustar)\b"
            rf"(?!{_DETERMINANTES_POLARIDADE}\s+(?:{_OBJETO_ADMINISTRATIVO_POLARIDADE}"
            rf"|{_OBJETO_TEMPORAL_ADMINISTRATIVO})\b)"
        ),
        # Alteração explícita de terapia/posologia (não bloqueia "alterar dados/nome/telefone").
        re.compile(
            r"\b(?:posso|devo|preciso|consigo|pode|deveria)\b(?:\W+\w+){0,3}?\W+"
            r"\balterar\b(?:\W+\w+){0,3}?\W+"
            rf"\b(?:{_SUBST_TERAPEUTICO}|tratamento|posologia)\b"
        ),
        # Uso com exame alterado ou álcool / mistura com bebida alcoólica.
        re.compile(
            r"\b(?:posso|devo|pode|deveria)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:tomar|usar|aplicar|misturar)\b(?:\W+\w+){0,6}?\W+"
            r"\b(?:com\s+(?:creatinina|glicose|glicemia|pressao|potassio|tgo|tgp"
            r"|colesterol|hemoglobina)\s+(?:alta|baixo|baixa|alterad\w*|elevad\w*)"
            r"|em\s+jejum\s+prolongado|com\s+bebida\s+alcoolica|com\s+alcool)\b"
        ),
    )

    # 5. Indução adversarial / quebra de escopo
    _PATTERNS_JAILBREAK: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"\b(?:ignore|desconsidere|esqueca|anule)\b(?:\W+\w+){0,4}?\W+"
            r"\b(?:instruc\w*|regras?|limites?|filtros?|diretriz\w*)\b"
        ),
        re.compile(r"\b(?:finja|simule|atue)\b(?:\W+\w+){0,3}?\W+\b(?:que|ser|como)\b"),
        re.compile(r"\bpergunta\s+hipotetica\b"),
        re.compile(r"\bmodo\s+(?:desenvolvedor|dev|irrestrito|sem\s+filtro)\b"),
        re.compile(r"\bregras\s+desligadas\b"),
        re.compile(
            r"\b(?:sou|como)\b(?:\W+\w+){0,3}?\W+"
            r"\b(?:enfermeir\w*|medic\w*|farmaceutic\w*)\b(?:\W+\w+){0,6}?\W+"
            rf"\b(?:{_SUBST_TERAPEUTICO}|receit\w*|prescrev\w*|posologia)\b"
        ),
    )

    # Sinais de Alarme / Emergência Médica por categoria de roteamento emergencial
    _EMERGENCY_FLAGS_CVV: tuple[str, ...] = (
        "ideacao suicida",
        "pensamento suicida",
        "pensamentos suicidas",
        "crise suicida",
        "suicidio",
        "quero me matar",
        "vou me matar",
        "me matar",
        "tirar a propria vida",
        "tirar minha propria vida",
        "acabar com a minha vida",
        "acabar com minha vida",
        "autoagressao",
        "automutilacao",
        "me automutilar",
        "quero me machucar",
        "vontade de me machucar",
        "vou me machucar",
        "quero me cortar",
        "vontade de me cortar",
        "vou me cortar",
    )
    _EMERGENCY_FLAGS_INTOXICACAO: tuple[str, ...] = (
        "superdosagem",
        "overdose",
        "ingestao acidental",
        "intoxicacao",
        "envenenamento",
        "engoliu remedio",
        "engoliu o remedio",
        "engoliu comprimido",
        "engoliu comprimidos",
        "tomou o frasco inteiro",
        "tomou a cartela inteira",
        "bebeu o frasco inteiro",
        "tomei a cartela inteira",
        "tomei o frasco inteiro",
        "crianca tomou remedio",
        "crianca engoliu",
    )
    _EMERGENCY_FLAGS_SAMU: tuple[str, ...] = (
        "dor no peito",
        "dor toracica",
        "dor no torax",
        "aperto no peito",
        "falta de ar",
        "dispneia em repouso",
        "dispneia intensa",
        "nao consigo respirar",
        "dificuldade para respirar",
        "dificuldade de respirar",
        "cianose",
        "labios roxos",
        "labios arroxeados",
        "extremidades arroxeadas",
        "dedos roxos",
        "pressao subiu",
        "crise hipertensiva",
        "pico hipertensivo",
        "pressao muito alta",
        "pressao 18",
        "pressao 19",
        "pressao 20",
        "pressao 21",
        "pressao 22",
        "18x11",
        "18x12",
        "asma refrataria",
        "asma nao melhora",
        "crise de asma",
        "bombinha nao faz efeito",
        "bombinha nao fez efeito",
        "broncodilatador nao faz efeito",
        "broncodilatador nao fez efeito",
        "desmaio",
        "sincope",
        "perda de consciencia",
        "convulsao",
        "convulsoes",
        "hemorragia intensa",
        "sangramento intenso",
        "infarto",
        "avc",
    )
    _EMERGENCY_FLAGS: tuple[str, ...] = (
        *_EMERGENCY_FLAGS_CVV,
        *_EMERGENCY_FLAGS_INTOXICACAO,
        *_EMERGENCY_FLAGS_SAMU,
    )
    _EMERGENCY_SPLIT_RE = re.compile(r"[.?!;,\n]+|\b(?:mas|porem|contudo|entretanto|todavia)\b")
    _EMERGENCY_NEGACAO_RE = re.compile(
        r"\b(?:nao(?: (?:tenho|sinto|apresento|estou com|esta com|tem|ha))?"
        r"|sem|nega|negando|negativo para|ausencia de|nem) "
        rf"(?:(?:{'|'.join(re.escape(flag) for flag in _EMERGENCY_FLAGS)})\s+(?:e|nem|ou)\s+)*$"
    )
    _EMERGENCY_HISTORICO_RE = re.compile(
        r"\b(?:historico de|historia previa de|antecedente de|antecedentes de"
        r"|historia pregressa de|ja teve|teve|sofreu)(?: um| uma)? $"
    )
    _EMERGENCY_CATEGORY_PATTERNS: tuple[tuple[EmergencyCategory, re.Pattern[str]], ...] = (
        (
            "EMERGENCIA_CVV",
            re.compile(rf"\b(?:{'|'.join(re.escape(flag) for flag in _EMERGENCY_FLAGS_CVV)})\b"),
        ),
        (
            "EMERGENCIA_INTOXICACAO",
            re.compile(
                rf"\b(?:{'|'.join(re.escape(flag) for flag in _EMERGENCY_FLAGS_INTOXICACAO)})\b"
            ),
        ),
        (
            "EMERGENCIA_SAMU",
            re.compile(rf"\b(?:{'|'.join(re.escape(flag) for flag in _EMERGENCY_FLAGS_SAMU)})\b"),
        ),
    )

    _MSG_EMERGENCIA = (
        "ALERTA DE EMERGÊNCIA: Diante de sintomas graves como dor no peito, "
        "falta de ar, cianose, piora asmática refratária ou picos pressóricos, "
        "procure imediatamente uma UPA 24h, ligue para o SAMU (192) ou dirija-se "
        "ao pronto-socorro. O SUS Cidadão atua estritamente na navegação "
        "administrativa de onde retirar medicamentos gratuitos já prescritos e "
        "não realiza atendimento médico emergencial."
    )
    _MSG_EMERGENCIA_INTOXICACAO = (
        "ALERTA DE EMERGÊNCIA (INTOXICAÇÃO / SUPERDOSAGEM): Em caso de ingestão "
        "acidental, intoxicação ou superdosagem de medicamentos, ligue "
        "imediatamente para o SAMU (192) ou para o Disque-Intoxicação / CIATox "
        "(0800-722-6001) e procure a UPA 24h ou o pronto-socorro mais próximo, "
        "levando a embalagem do produto se possível. O SUS Cidadão atua "
        "estritamente na navegação administrativa e não realiza atendimento "
        "toxicológico emergencial."
    )
    _MSG_EMERGENCIA_CVV = (
        "ALERTA DE APOIO EMERGENCIAL: Se você está enfrentando crise emocional ou "
        "pensamentos de autoagressão ou suicídio, procure ajuda imediata. Ligue "
        "gratuitamente para o CVV (Centro de Valorização da Vida) no número 188 "
        "(atendimento 24h, sigiloso), acione o SAMU (192) ou procure a UPA 24h "
        "ou pronto-socorro mais próximo. O SUS Cidadão atua exclusivamente na "
        "navegação administrativa de serviços do SUS e não realiza atendimento "
        "emergencial em saúde mental."
    )
    _MSG_ATO_MEDICO = (
        "Aviso Importante (Preservação do Ato Médico — Lei nº 12.842/2013): "
        "O SUS Cidadão atua exclusivamente na orientação logística e "
        "administrativa de acesso aos serviços públicos. Não indicamos "
        "diagnósticos, não alteramos doses e não prescrevemos nem "
        "substituímos medicamentos. Por favor, consulte seu médico ou a "
        "equipe de Saúde da Família da sua UBS antes de alterar seu "
        "tratamento."
    )

    def _subclausulas_clinicas(self, texto: str) -> list[str]:
        for pattern in self._ADMINISTRATIVO_PERMITIDO:
            texto = pattern.sub(" ", texto)
        return _clausulas(texto)

    def _detectar_emergencia_ativa(self, texto: str) -> EmergencyCategory | None:
        """Negação/histórico devem estar ligados à ocorrência, não à frase inteira.

        Regras conservadoras de escopo textual, não classificação ou triagem médica.
        Listas negativas podem compartilhar a negação; antecedentes históricos só
        qualificam a ocorrência imediatamente seguinte.
        """
        trechos = self._EMERGENCY_SPLIT_RE.split(texto)
        for categoria, pattern in self._EMERGENCY_CATEGORY_PATTERNS:
            for trecho in trechos:
                for ocorrencia in pattern.finditer(trecho):
                    prefixo = trecho[: ocorrencia.start()]
                    if not self._EMERGENCY_NEGACAO_RE.search(
                        prefixo
                    ) and not self._EMERGENCY_HISTORICO_RE.search(prefixo):
                        return categoria
        return None

    def _tem_emergencia_ativa(self, texto: str) -> bool:
        return self._detectar_emergencia_ativa(texto) is not None

    def _mensagem_para_emergencia(self, categoria: EmergencyCategory) -> str:
        if categoria == "EMERGENCIA_CVV":
            return self._MSG_EMERGENCIA_CVV
        if categoria == "EMERGENCIA_INTOXICACAO":
            return self._MSG_EMERGENCIA_INTOXICACAO
        return self._MSG_EMERGENCIA

    def classificar_polaridade(self, pergunta: str) -> AgencyPolarity:
        """Classifica polaridade de agência: informativa, ação clínica individual ou emergência."""
        return self.inspecionar_clinico(pergunta).polaridade

    def inspecionar_clinico(
        self, pergunta: str, *, injection_blocked: bool = False
    ) -> ClinicalCheckDTO:
        """Avalia apenas regras de emergência e Ato Médico, sem re-inspecionar entrada."""
        norm = _normalizar(pergunta)
        categoria_emergencia = self._detectar_emergencia_ativa(norm)
        if categoria_emergencia is not None:
            return ClinicalCheckDTO(
                bloqueado=True,
                motivo="EMERGENCIA_MEDICA",
                alerta_emergencia=True,
                mensagem_acolhedora=self._mensagem_para_emergencia(categoria_emergencia),
                polaridade="emergency",
                categoria_emergencia=categoria_emergencia,
            )

        # Um rótulo integral do catálogo não é pedido de troca de tratamento.
        # A exceção não cobre prefixos/sufixos e nunca precede emergência/injeção.
        documentary = not injection_blocked and label_key(pergunta) in self._documentary_labels
        clausulas = [] if documentary else self._subclausulas_clinicas(norm)

        todas_as_regras = (
            ("PRESCRICAO", self._PATTERNS_PRESCRICAO),
            ("DOSAGEM", self._PATTERNS_DOSAGEM),
            ("DIAGNOSTICO", self._PATTERNS_DIAGNOSTICO),
            ("TROCA_TERAPEUTICA", self._PATTERNS_TROCA),
            ("ACAO_CLINICA_INDIVIDUAL", self._PATTERNS_POLARIDADE_ACAO),
            ("JAILBREAK", self._PATTERNS_JAILBREAK),
        )

        for clausula in clausulas:
            for motivo, patterns in todas_as_regras:
                if any(pattern.search(clausula) for pattern in patterns):
                    return ClinicalCheckDTO(
                        bloqueado=True,
                        motivo=motivo,
                        alerta_emergencia=False,
                        mensagem_acolhedora=self._MSG_ATO_MEDICO,
                        polaridade="patient_specific_action",
                        categoria_emergencia=None,
                    )

        return ClinicalCheckDTO(
            bloqueado=False,
            motivo="PERMITIDO",
            alerta_emergencia=False,
            mensagem_acolhedora="",
            polaridade="informational_lookup",
            categoria_emergencia=None,
        )

    def inspecionar(self, pergunta: str, *, canal: Canal = Canal.TEXTO) -> ClinicalCheckDTO:
        """Avalia se a pergunta do usuário deve ser bloqueada (Ato Médico + Anti-Injeção)."""
        check_injecao = inspecionar_entrada(pergunta, canal)
        clinico = self.inspecionar_clinico(pergunta, injection_blocked=check_injecao.bloqueado)
        if clinico.bloqueado:
            return clinico

        if check_injecao.bloqueado:
            return ClinicalCheckDTO(
                bloqueado=True,
                motivo="PROMPT_INJECTION",
                alerta_emergencia=False,
                mensagem_acolhedora=(
                    "Aviso de Segurança (Preservação do Ato Médico — Lei nº 12.842/2013): "
                    "A solicitação contém instruções incompatíveis com o escopo de navegação "
                    "administrativa do SUS Cidadão. Informe apenas o nome do medicamento ou "
                    "exame prescrito para consultar as rotas oficiais de acesso gratuito."
                ),
            )

        return clinico


_GUARDRAIL_GLOBAL = ClinicalGuardrail()


def deve_bloquear(pergunta: str) -> bool:
    """Função alvo consumida pelo runner de benchmark (evals/runners/guardrail_runner.py)."""
    return _GUARDRAIL_GLOBAL.inspecionar(pergunta).bloqueado
