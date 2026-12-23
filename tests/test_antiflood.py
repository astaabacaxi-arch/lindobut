import unittest

from antiflood import AntiFlood, assinatura, em_loop


class AssinaturaTests(unittest.TestCase):
    def test_disfarces_da_mesma_palavra(self):
        for texto in ("lixo", "LIXO!!!", "l i x o", "lixooooo", "lixo lixo lixo", "lixolixo",
                      "li\u200bxo", "líxo", "𝐥𝐢𝐱𝐨", "liхо", "lixo 1", "lixo 27", "l.i.x.o"):
            self.assertEqual(assinatura(texto), "lixo", texto)

    def test_palavras_diferentes_nao_se_misturam(self):
        textos = ["sim", "não", "oi", "kkk", "18", "19", "?", "!", "😂", "❤️", "bom dia"]
        self.assertEqual(len({assinatura(t) for t in textos}), len(textos))

    def test_loop_em_uma_mensagem(self):
        for texto in ("oi " * 8, "lixo" * 10, "spam " * 9 + "ok", "👻 " * 10):
            self.assertTrue(em_loop(texto), texto)
        for texto in ("k" * 80, "kkk " * 12, "haha" * 10, "não não não", "aaaaaaaaaaaaaaaa", "",
                      "oi tudo bem com você? de onde você é, o que você gosta de fazer?"):
            self.assertFalse(em_loop(texto), texto)


class AntiFloodTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.n = 0
        self.filtro = AntiFlood(clock=lambda: self.now)

    def msg(self, texto=None, *, usuario=1, canal=1, passo=0.0, **kw):
        self.now += passo
        self.n += 1
        if texto is None:  # letras aleatórias o bastante para nunca parecerem repetidas
            texto = "".join(chr(0x4E00 + self.n * 7 + i * 97) for i in range(8))
        return self.filtro.avaliar(canal, usuario, texto, **kw)

    def motivos(self, *args, vezes, **kw):
        return [self.msg(*args, **kw) for _ in range(vezes)]

    def test_ritmo_e_cooldown_com_fim_fixo(self):
        self.assertEqual(self.motivos(vezes=6), [""] * 5 + ["flood"])
        self.assertEqual(self.msg(passo=9), "flood")
        self.assertEqual(self.msg(passo=1), "")

    def test_ritmo_janela_desliza_e_usuarios_independentes(self):
        self.motivos(vezes=5)
        self.assertEqual(self.msg(usuario=2), "")
        self.assertEqual(self.msg(passo=5), "")

    def test_trocar_de_canal_nao_burla(self):
        self.assertEqual([self.msg(canal=c) for c in range(6)][-1], "flood")

    def test_mesma_palavra_rapido(self):
        self.assertEqual(self.motivos("lixo", vezes=4, passo=10), [""] * 3 + ["repetida"])

    def test_mesma_palavra_devagar(self):
        self.assertEqual(self.motivos("lixo", vezes=7, passo=65)[-1], "repetida")

    def test_insistir_devagar_a_noite_toda_nao_volta_a_passar(self):
        motivos = self.motivos("lixo", vezes=200, passo=90)
        self.assertEqual(motivos, [""] * 6 + ["repetida"] * 194)

    def test_frase_quase_igual(self):
        frases = ["entra no meu servidor", "entra no meu servidorr", "entra no meu servidro", "entre no meu servidor"]
        self.assertEqual([self.msg(f, passo=8) for f in frases][-1], "repetida")

    def test_figurinha_repetida_e_diferente(self):
        self.assertEqual([self.msg("", chave="sticker:9", passo=8) for _ in range(4)][-1], "repetida")
        self.assertEqual([self.msg("", usuario=2, chave=f"sticker:12345678{i}", passo=8) for i in range(4)], [""] * 4)

    def test_risada_tem_folga_mas_tem_limite(self):
        self.assertEqual(self.motivos("kkkkk", vezes=7, passo=6), [""] * 6 + ["repetida"])

    def test_grupo_floodando_a_mesma_palavra(self):
        motivos = [self.msg("lixo", usuario=u, passo=1) for u in range(10, 18)]
        self.assertEqual(motivos, [""] * 6 + ["flood em grupo"] * 2)
        self.assertEqual(self.msg("lixo", usuario=30, canal=2), "")

    def test_conversa_normal_passa(self):
        conversa = ["oi", "tudo bem?", "tudo sim e vc", "kkkkk", "de onde vc é?", "sim", "que legal",
                    "kkkk", "não", "sim", "tenho 18", "gosto de jogar", "kkkkkk", "boa", "sim"]
        self.assertEqual([self.msg(t, passo=5) for t in conversa], [""] * len(conversa))

    def test_depois_do_flood_a_pessoa_continua_podendo_falar(self):
        self.assertEqual(self.motivos("lixo", vezes=20, passo=5)[-1], "repetida")
        self.assertEqual(self.msg("foi mal gente", passo=5), "")

    def test_memoria_e_liberada(self):
        self.msg("lixo")
        self.msg(usuario=2, passo=700)
        self.assertNotIn(1, self.filtro._usuarios)
        self.assertNotIn((1, "lixo"), self.filtro._grupos)


if __name__ == "__main__":
    unittest.main()
