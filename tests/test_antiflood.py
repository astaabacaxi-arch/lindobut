import unittest

from antiflood import AntiFlood


class AntiFloodTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.filtro = AntiFlood(clock=lambda: self.now)

    def check(self, canal=1, usuario=1):
        return self.filtro.bloqueada(canal, usuario)

    def test_sexta_mensagem_bloqueia_e_cooldown_tem_fim_fixo(self):
        for _ in range(5):
            self.assertFalse(self.check())
        self.assertTrue(self.check())
        self.now += 9
        self.assertTrue(self.check())
        self.now += 1
        self.assertFalse(self.check())

    def test_janela_desliza(self):
        for _ in range(5):
            self.assertFalse(self.check())
        self.now += 5
        self.assertFalse(self.check())

    def test_usuarios_e_canais_independentes(self):
        for _ in range(6):
            self.check()
        self.assertFalse(self.check(canal=2))
        self.assertFalse(self.check(usuario=2))

    def test_estados_inativos_sao_removidos(self):
        self.assertFalse(self.check())
        self.now += 61
        self.assertFalse(self.check(canal=2))
        self.assertNotIn((1, 1), self.filtro._estados)


if __name__ == '__main__':
    unittest.main()
