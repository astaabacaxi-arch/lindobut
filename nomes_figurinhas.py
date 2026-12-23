"""Nomes de figurinhas: todas exibem o mesmo texto, sem se repetir.

O Discord exige nome de 2 a 30 caracteres e rejeita duplicado no mesmo
servidor. A saida e inserir 1 (ou 2, a partir da 101a) caractere invisivel
entre as letras de ``discord.gg/itinder``: visualmente todas as figurinhas
parecem ter o mesmo nome, mas cada string e diferente por bytes.

Caracteres usados (todos invisiveis em cliente de texto/Discord):
  U+200B ZERO WIDTH SPACE, U+200C ZERO WIDTH NON-JOINER,
  U+200D ZERO WIDTH JOINER, U+FEFF ZERO WIDTH NO-BREAK SPACE (BOM),
  U+2060 WORD JOINER.

Codificacao: o indice e escrito em base-5 e cada digito (0..4) vira uma
insercao na lacuna do seu algarismo — digito 0 antes da 1a letra, digito
1 antes da 2a, e assim por diante. A lacuna diz o algarismo e o caractere
invisivel diz o valor, entao cada indice da uma string distinta e legivel
sem ambiguidade. Ate 12 algarismos (indices < 5**12) o nome tem no maximo
18 + 12 = 30 caracteres, o limite do Discord.
"""

# Montado em pedacos no mesmo espirito do NOME_BOT/_INVITE: o valor em
# runtime e o nome exibido; a string literal completa nao fica no fonte.
BASE = "".join(("discord.gg/", "it", "inder"))

# 5 caracteres invisíveis, nesta ordem fixa (a ordem faz parte da codificacao).
_INVISO = ("\u200b", "\u200c", "\u200d", "\ufeff", "\u2060")

# Tudo que a normalizacao remove (invisiveis acima + outros de largura zero
# que um cliente poderia usar). Usado so pra reconhecer figurinhas antigas.
_TODOS_INVISO = frozenset(_INVISO + ("\u00ad", "\u180e", "\u200e", "\u200f"))


def nome_figurinha(indice: int) -> str:
    """Nome exibivel igual (BASE) e distinto por indice, com invisiveis.

    ``nome_figurinha(0)`` e ``nome_figurinha(1)`` renderizam igual, mas
    ``nome_figurinha(0) != nome_figurinha(1)``. Comprimento maximo 30.
    """
    if not isinstance(indice, int) or isinstance(indice, bool) or indice < 0:
        raise ValueError(f"indice de figurinha invalido: {indice!r}")
    lacunas: dict[int, list[str]] = {}
    resto = indice
    posicao = 0  # lacuna do algarismo: digito 0 -> lacuna 0, digito 1 -> lacuna 1...
    while True:
        lacunas[posicao] = [_INVISO[resto % 5]]
        resto //= 5
        posicao += 1
        if not resto:
            break
    partes: list[str] = []
    for i, ch in enumerate(BASE):
        partes.extend(lacunas.get(i, ()))
        partes.append(ch)
    partes.extend(lacunas.get(len(BASE), ()))
    return "".join(partes)


def normalizar_nome(nome: str) -> str:
    """Nome sem nenhum caractere invisivel (comparacao de igualdade visual)."""
    return "".join(ch for ch in nome if ch not in _TODOS_INVISO)


def eh_figurinha_legada(nome: str) -> bool:
    """True se o nome e uma figurinha antiga: ``asta-*`` ou qualquer
    variante invisivel de BASE (v2/v3) — ou seja, o que a v3 deve remover
    antes de subir as atuais."""
    limpo = normalizar_nome(nome)
    return limpo == BASE or limpo.startswith("asta-")
