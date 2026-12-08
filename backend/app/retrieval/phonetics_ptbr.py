"""Fonética determinística Metaphone-BR e métricas léxicas para nomes farmacêuticos (stdlib)."""

from __future__ import annotations

import re
import unicodedata

_VOGAIS = frozenset("aeiou")


def _apenas_letras_ascii(palavra: str) -> str:
    nfkd = unicodedata.normalize("NFKD", palavra.lower())
    sem_acento = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-z]", "", sem_acento)


def metaphone_ptbr(palavra: str) -> str:
    """Gera chave fonética Metaphone-BR determinística (nunca usar sobre dígitos/unidades)."""
    if any(ch.isdigit() for ch in palavra):
        return ""
    limpa = _apenas_letras_ascii(palavra)
    if not limpa:
        return ""

    # Substituições de dígrafos e grafias comuns em fármacos pt-BR.
    texto = limpa
    if texto.startswith("h"):
        texto = texto[1:]
    if not texto:
        return ""

    texto = texto.replace("ph", "f")
    texto = texto.replace("th", "t")
    texto = texto.replace("ch", "x")
    texto = texto.replace("sh", "x")
    texto = texto.replace("lh", "l")
    texto = texto.replace("nh", "n")
    texto = re.sub(r"qu([ei])", r"k\1", texto)
    texto = re.sub(r"gu([ei])", r"g\1", texto)
    texto = texto.replace("qu", "k")
    texto = re.sub(r"c([ei])", r"s\1", texto)
    texto = re.sub(r"g([ei])", r"j\1", texto)
    texto = texto.replace("c", "k")
    texto = texto.replace("z", "s")
    texto = texto.replace("x", "s")
    texto = texto.replace("w", "v")
    texto = texto.replace("y", "i")
    texto = re.sub(r"m([pb]|$)", r"n\1", texto)
    texto = texto.replace("h", "")

    # Colapsa letras consecutivas idênticas (ex.: ss -> s, rr -> r, tt -> t).
    colapsado: list[str] = []
    for ch in texto:
        if not colapsado or colapsado[-1] != ch:
            colapsado.append(ch)
    if not colapsado:
        return ""

    # Preserva vogal inicial e descarta vogais internas (compressão Metaphone padrão).
    codigo = [colapsado[0]]
    for ch in colapsado[1:]:
        if ch not in _VOGAIS:
            codigo.append(ch)
    return "".join(codigo).upper()


def distancia_edicao(origem: str, destino: str) -> int:
    """Distância Damerau-Levenshtein (inserção, remoção, substituição e transposição)."""
    n, m = len(origem), len(destino)
    if origem == destino:
        return 0
    if n == 0:
        return m
    if m == 0:
        return n

    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            custo = 0 if origem[i - 1] == destino[j - 1] else 1
            melhor = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + custo,
            )
            if (
                i > 1
                and j > 1
                and origem[i - 1] == destino[j - 2]
                and origem[i - 2] == destino[j - 1]
            ):
                melhor = min(melhor, dp[i - 2][j - 2] + 1)
            dp[i][j] = melhor
    return dp[n][m]


def similaridade_bigramas(a: str, b: str) -> float:
    """Coeficiente de Dice sobre bigramas de caracteres (em [0.0, 1.0])."""
    a_norm = _apenas_letras_ascii(a)
    b_norm = _apenas_letras_ascii(b)
    if not a_norm or not b_norm:
        return 0.0
    if a_norm == b_norm:
        return 1.0
    if len(a_norm) < 2 or len(b_norm) < 2:
        return 0.0
    big_a = {a_norm[i : i + 2] for i in range(len(a_norm) - 1)}
    big_b = {b_norm[i : i + 2] for i in range(len(b_norm) - 1)}
    return (2.0 * len(big_a & big_b)) / (len(big_a) + len(big_b))


__all__ = ["distancia_edicao", "metaphone_ptbr", "similaridade_bigramas"]
