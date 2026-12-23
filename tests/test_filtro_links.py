import os
import unittest

os.environ.setdefault("DB_PATH", ":memory:")

try:
    import bot as _bot
except ImportError:
    raise unittest.SkipTest("discord.py/cryptography não instalado")

SERVER = 111111111111111111
DONO = 222222222222222222
_bot.config.HOME_GUILD_ID = SERVER
_bot.config.LINK_LIBERADO_USER_ID = DONO
violacoes = _bot.violacoes_filtro


class FiltroLinksTests(unittest.TestCase):
    def test_conta_designada_pode_enviar_link_no_servidor(self):
        self.assertEqual(violacoes('https://example.com', guild_id=SERVER, autor_id=DONO), [])

    def test_outra_pessoa_nao_pode(self):
        self.assertIn('link', violacoes('https://example.com', guild_id=SERVER, autor_id=42))

    def test_mesma_conta_nao_tem_excecao_em_outro_servidor(self):
        self.assertIn('link', violacoes('https://example.com', guild_id=42, autor_id=DONO))

    def test_outros_limites_continuam_para_conta_designada(self):
        texto = 'https://example.com\n' + ('x\n' * 5) + ('a' * 201)
        motivos = violacoes(texto, guild_id=SERVER, autor_id=DONO)
        self.assertNotIn('link', motivos)
        self.assertIn('linhas', motivos)
        self.assertIn('caracteres', motivos)

    def test_sem_contexto_continua_bloqueado(self):
        self.assertIn('link', violacoes('https://example.com'))


if __name__ == '__main__':
    unittest.main()
