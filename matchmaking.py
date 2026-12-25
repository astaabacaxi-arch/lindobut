"""Regras de ordenação dos candidatos do casamenteiro."""

import random


# Online vem primeiro, statuses ativos vêm em segundo e offline/invisível
# (ou desconhecido) fica por último. O embarque antes da ordenação também
# garante um desempate aleatório dentro de cada grupo.
PRIORIDADE_ONLINE = 0
PRIORIDADE_ATIVO = 1
PRIORIDADE_OFFLINE = 2


def prioridade_presenca(pessoa) -> int:
    """Retorna a prioridade do status de um membro ou de um status."""
    status = getattr(pessoa, "status", pessoa)
    valor = getattr(status, "value", status)
    if valor is None:
        return PRIORIDADE_OFFLINE

    valor = str(valor).strip().lower()
    if valor.startswith("status."):
        valor = valor.split(".", 1)[1]

    if valor == "online":
        return PRIORIDADE_ONLINE
    if valor in {"idle", "dnd"}:
        return PRIORIDADE_ATIVO
    return PRIORIDADE_OFFLINE


def ordenar_por_presenca(candidatos, obter_pessoa, *, rng=random):
    """Embaralha e ordena candidatos sem modificar a lista recebida.

    ``obter_pessoa`` extrai o membro (ou status) de cada candidato. A
    ordenação é estável, então o embarque inicial também randomiza os
    empates entre pessoas com o mesmo grupo de presença.
    """
    resultado = list(candidatos)
    rng.shuffle(resultado)
    resultado.sort(key=lambda item: prioridade_presenca(obter_pessoa(item)))
    return resultado
