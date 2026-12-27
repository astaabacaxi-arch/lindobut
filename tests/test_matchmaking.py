import random
import unittest
from types import SimpleNamespace

from matchmaking import (
    PRIORIDADE_ATIVO,
    PRIORIDADE_OFFLINE,
    PRIORIDADE_ONLINE,
    buscar_presencas_reais,
    ordenar_por_presenca,
    prioridade_presenca,
)


class StatusFake:
    def __init__(self, value):
        self.value = value


def membro(status):
    return SimpleNamespace(status=StatusFake(status))


def membro_com_id(uid, status):
    return SimpleNamespace(id=uid, status=StatusFake(status))


class GuildFake:
    """Guild mínima com query_members via gateway (como o discord.py)."""

    def __init__(self, disponiveis=None, *, erro=False, demora=0):
        self.disponiveis = disponiveis or {}
        self.erro = erro
        self.demora = demora
        self.chamadas = []

    async def query_members(self, *, user_ids, limit, presences, cache):
        import asyncio

        self.chamadas.append(
            {
                "user_ids": list(user_ids),
                "limit": limit,
                "presences": presences,
                "cache": cache,
            }
        )
        if self.demora:
            await asyncio.sleep(self.demora)
        if self.erro:
            raise RuntimeError("gateway indisponível")
        return [self.disponiveis[u] for u in user_ids if u in self.disponiveis]


class PrioridadePresencaTests(unittest.TestCase):
    def test_sequencia_de_status(self):
        self.assertEqual(prioridade_presenca(membro("online")), PRIORIDADE_ONLINE)
        self.assertEqual(prioridade_presenca(membro("idle")), PRIORIDADE_ATIVO)
        self.assertEqual(prioridade_presenca(membro("dnd")), PRIORIDADE_ATIVO)
        self.assertEqual(prioridade_presenca(membro("offline")), PRIORIDADE_OFFLINE)
        self.assertEqual(prioridade_presenca(membro("invisible")), PRIORIDADE_OFFLINE)

    def test_status_desconhecido_fica_com_offline(self):
        self.assertEqual(prioridade_presenca(membro("something-new")), PRIORIDADE_OFFLINE)
        self.assertEqual(prioridade_presenca(None), PRIORIDADE_OFFLINE)

    def test_aceita_enum_e_status_em_texto(self):
        self.assertEqual(prioridade_presenca(StatusFake("online")), PRIORIDADE_ONLINE)
        self.assertEqual(prioridade_presenca("Status.dnd"), PRIORIDADE_ATIVO)


class OrdenarPorPresencaTests(unittest.TestCase):
    def test_online_vem_antes_de_ativo_e_offline(self):
        pessoas = {
            "offline": membro("offline"),
            "online_1": membro("online"),
            "dnd": membro("dnd"),
            "online_2": membro("online"),
            "invisible": membro("invisible"),
            "idle": membro("idle"),
        }
        candidatos = list(pessoas)

        resultado = ordenar_por_presenca(
            candidatos, lambda uid: pessoas[uid], rng=random.Random(7)
        )

        self.assertEqual(candidatos, list(pessoas))
        self.assertEqual(
            [prioridade_presenca(pessoas[uid]) for uid in resultado],
            sorted(prioridade_presenca(pessoas[uid]) for uid in resultado),
        )
        self.assertEqual(set(resultado[:2]), {"online_1", "online_2"})
        self.assertEqual(set(resultado[-2:]), {"offline", "invisible"})

    def test_desempate_e_aleatorio_e_nao_altera_entrada(self):
        class Reverte:
            def shuffle(self, itens):
                itens.reverse()

        candidatos = [1, 2, 3]
        resultado = ordenar_por_presenca(
            candidatos, lambda _: "offline", rng=Reverte()
        )

        self.assertEqual(resultado, [3, 2, 1])
        self.assertEqual(candidatos, [1, 2, 3])


class BuscarPresencasReaisTests(unittest.IsolatedAsyncioTestCase):
    async def test_busca_com_presences_e_deduplica_ids(self):
        guild = GuildFake(
            {
                1: membro_com_id(1, "online"),
                2: membro_com_id(2, "idle"),
                3: membro_com_id(3, "dnd"),
            }
        )

        resultado = await buscar_presencas_reais(guild, [3, 1, 2, 1, None])

        self.assertEqual(set(resultado), {1, 2, 3})
        self.assertEqual(prioridade_presenca(resultado[1]), PRIORIDADE_ONLINE)
        self.assertEqual(prioridade_presenca(resultado[2]), PRIORIDADE_ATIVO)
        self.assertEqual(prioridade_presenca(resultado[3]), PRIORIDADE_ATIVO)
        self.assertEqual(len(guild.chamadas), 1)
        chamada = guild.chamadas[0]
        self.assertEqual(chamada["user_ids"], [3, 1, 2])
        self.assertEqual(chamada["limit"], 3)
        self.assertIs(chamada["presences"], True)
        self.assertIs(chamada["cache"], True)

    async def test_lotes_de_no_maximo_100(self):
        ids = list(range(1, 102))
        guild = GuildFake({i: membro_com_id(i, "online") for i in ids})

        resultado = await buscar_presencas_reais(guild, ids)

        self.assertEqual(set(resultado), set(ids))
        self.assertEqual([c["limit"] for c in guild.chamadas], [100, 1])

    async def test_falha_e_guild_invalida_retornam_vazio(self):
        self.assertEqual(await buscar_presencas_reais(GuildFake(erro=True), [1]), {})
        self.assertEqual(await buscar_presencas_reais(None, [1]), {})
        self.assertEqual(await buscar_presencas_reais(object(), [1]), {})

        guild = GuildFake({1: membro_com_id(1, "online")})
        self.assertEqual(await buscar_presencas_reais(guild, []), {})
        self.assertEqual(guild.chamadas, [])

    async def test_timeout_retorna_vazio_sem_quebrar(self):
        guild = GuildFake({1: membro_com_id(1, "online")}, demora=10)

        resultado = await buscar_presencas_reais(guild, [1], timeout=0.05)

        self.assertEqual(resultado, {})


if __name__ == "__main__":
    unittest.main()
