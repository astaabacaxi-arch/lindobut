import random
import unittest
from types import SimpleNamespace

from matchmaking import (
    PRIORIDADE_ATIVO,
    PRIORIDADE_OFFLINE,
    PRIORIDADE_ONLINE,
    ordenar_por_presenca,
    prioridade_presenca,
)


class StatusFake:
    def __init__(self, value):
        self.value = value


def membro(status):
    return SimpleNamespace(status=StatusFake(status))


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


if __name__ == "__main__":
    unittest.main()
