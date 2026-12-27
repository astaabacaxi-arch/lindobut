"""Regras de ordenação dos candidatos do casamenteiro."""

import asyncio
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


# Limite do gateway para busca de membros com presença por lote.
LOTE_PRESENCA = 100


async def buscar_presencas_reais(guild, user_ids, *, timeout=5.0):
    """Busca membros com a presença real (online/idle/dnd) via gateway.

    `get_member`/`fetch_member` podem devolver o membro como "offline" por
    padrão (member via REST não traz presence, e membro chunkado na subida
    do bot só ganha status quando chega um PRESENCE_UPDATE). Pedir os
    membros com `presences=True` força o Discord a responder com o status
    atual de cada um: quem estiver conectado volta como online/idle/dnd;
    quem estiver offline/invisível volta sem presence (offline aqui).

    Retorna `{user_id: membro}` apenas com os membros que o gateway
    devolveu. Qualquer falha (timeout, intent desligado, guild inválida)
    é ignorada por lote e resulta em dict vazio/parcial — quem chama deve
    manter os membros que já tinha.
    """
    if guild is None or not callable(getattr(guild, "query_members", None)):
        return {}

    ids: list[int] = []
    vistos: set[int] = set()
    for bruto in user_ids or []:
        if bruto is None:
            continue
        try:
            uid = int(bruto)
        except (TypeError, ValueError):
            continue
        if uid in vistos:
            continue
        vistos.add(uid)
        ids.append(uid)
    if not ids:
        return {}

    encontrados = {}
    for inicio in range(0, len(ids), LOTE_PRESENCA):
        lote = ids[inicio : inicio + LOTE_PRESENCA]
        try:
            busca = guild.query_members(
                user_ids=lote,
                limit=len(lote),
                presences=True,
                cache=True,
            )
            membros = (
                await busca
                if timeout is None
                else await asyncio.wait_for(busca, timeout=timeout)
            )
        except Exception:
            continue
        for membro in membros or []:
            mid = getattr(membro, "id", None)
            if mid is None:
                continue
            try:
                encontrados[int(mid)] = membro
            except (TypeError, ValueError):
                continue
    return encontrados
