"""Testa o comando .fig isolado (fig.py), sem cliente Discord nem banco."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import fig

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


class Cargo:
    def __init__(self, name="", id=0):
        self.name = name
        self.id = id


class Membro:
    def __init__(self, *cargos):
        self.roles = list(cargos)


class ComandoTests(unittest.TestCase):
    def test_sozinho_e_com_texto(self):
        self.assertTrue(fig.eh_comando_fig(".fig"))
        self.assertEqual(fig.texto_do_comando(".fig"), "")
        self.assertEqual(fig.texto_do_comando(".fig  qualquer coisa"), "qualquer coisa")
        self.assertTrue(fig.eh_comando_fig(".Fig"))

    def test_quase_comandos_nao_sao(self):
        for texto in (".figurinha", "fig", ".fi", "oi .fig", "", None):
            self.assertFalse(fig.eh_comando_fig(texto), texto)


class CargoOwnerTests(unittest.TestCase):
    def test_nome_do_cargo_sem_caixa(self):
        for nome in ("owner", "Owner", "OWNER", " owner "):
            self.assertTrue(fig.tem_cargo_owner(Membro(Cargo(nome))), nome)

    def test_sem_cargo_owner_e_silencio(self):
        self.assertFalse(fig.tem_cargo_owner(Membro(Cargo("membro"))))
        self.assertFalse(fig.tem_cargo_owner(Membro()))
        self.assertFalse(fig.tem_cargo_owner(None))

    def test_id_configurado_tambem_libera(self):
        membro = Membro(Cargo("qualquer nome", id=12345))
        self.assertTrue(fig.tem_cargo_owner(membro, role_id=12345))
        self.assertFalse(fig.tem_cargo_owner(membro, role_id=999))

    def test_com_id_configurado_so_o_id_exato_libera(self):
        dono = Membro(Cargo("nome qualquer", id=1580314169297600613))
        self.assertTrue(fig.tem_cargo_owner(dono, role_id=1580314169297600613))
        # outro cargo chamado "owner" (ID diferente) NÃO libera com ID configurado
        homonimo = Membro(Cargo("owner", id=999))
        self.assertFalse(fig.tem_cargo_owner(homonimo, role_id=1580314169297600613))
        # sem ID configurado, o nome volta a valer
        self.assertTrue(fig.tem_cargo_owner(homonimo))


class MidiaTests(unittest.TestCase):
    def test_extensoes_e_tipos(self):
        for nome in ("a.gif", "a.MP4", "a.webm", "a.mov", "a.webp", "a.png"):
            self.assertTrue(fig.eh_midia_suportada(nome), nome)
        self.assertTrue(fig.eh_midia_suportada("sem_extensao", "video/mp4"))
        self.assertTrue(fig.eh_midia_suportada("sem_extensao", "image/gif"))
        self.assertFalse(fig.eh_midia_suportada("a.txt", "text/plain"))
        self.assertFalse(fig.eh_midia_suportada("a.svg", "image/svg+xml"))
        self.assertFalse(fig.eh_midia_suportada(None, None))

    def test_nome_fallback_sem_caractere_proibido(self):
        nome = fig.nome_arquivo_fallback("discord.gg/abc:def", ".PNG")
        self.assertNotIn("/", nome)
        self.assertNotIn(":", nome)
        self.assertTrue(nome.endswith(".png"))


@unittest.skipIf(Image is None, "Pillow não instalado")
class ConversaoTests(unittest.TestCase):
    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp(prefix="fig_test_"))

    def _gif(self, nome, cores, duracao_ms=100, tamanho=(120, 80)):
        quadros = [Image.new("RGBA", tamanho, c) for c in cores]
        caminho = self.pasta / nome
        quadros[0].save(caminho, save_all=True, append_images=quadros[1:],
                        duration=duracao_ms, loop=0)
        return caminho

    def _duracao_total(self, caminho):
        with Image.open(caminho) as im:
            total = 0
            for i in range(getattr(im, "n_frames", 1)):
                im.seek(i)
                total += im.info.get("duration") or 0
            return total

    def _info(self, caminho):
        with Image.open(caminho) as im:
            return im.size, bool(im.is_animated), getattr(im, "n_frames", 1)

    def test_gif_vira_apng_animado_quadrado(self):
        cores = [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255),
                 (255, 255, 0, 255), (0, 255, 255, 255), (255, 0, 255, 255)]
        gif = self._gif("animado.gif", cores)
        saida = fig.converter(gif, self.pasta / "saida", max_bytes=10 * 1024 * 1024)
        tamanho, animado, n_quadros = self._info(saida)
        self.assertEqual(tamanho, (512, 512))
        self.assertTrue(animado)
        self.assertGreaterEqual(n_quadros, 3)
        self.assertLessEqual(self._duracao_total(saida), 1000)

    def test_gif_longo_e_cortado_na_duracao_maxima(self):
        cores = [(i * 8, 255 - i * 8, 128, 255) for i in range(30)]  # 3 s
        gif = self._gif("longo.gif", cores)
        saida = fig.converter(gif, self.pasta / "saida", max_segundos=1,
                              max_bytes=10 * 1024 * 1024)
        self.assertLessEqual(self._duracao_total(saida), 1500)

    def test_imagem_estatica_tambem_converte(self):
        foto = self.pasta / "foto.png"
        Image.new("RGB", (200, 100), (10, 20, 30)).save(foto)
        saida = fig.converter(foto, self.pasta / "saida", max_bytes=10 * 1024 * 1024)
        tamanho, _, _ = self._info(saida)
        self.assertEqual(tamanho, (512, 512))
        self.assertTrue(saida.exists())

    def test_arquivo_corrompido_levanta_fig_erro(self):
        lixo = self.pasta / "lixo.mp4"
        lixo.write_bytes(b"isso nao e uma midia de verdade")
        with self.assertRaises(fig.FigErro):
            fig.converter(lixo, self.pasta / "saida")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg não instalado")
    def test_mp4_vira_figurinha_animada(self):
        cores = [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255),
                 (255, 255, 0, 255), (0, 255, 255, 255), (255, 0, 255, 255)]
        gif = self._gif("origem.gif", cores)
        mp4 = self.pasta / "origem.mp4"
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", str(gif), "-c:v", "mpeg4", str(mp4)],
            capture_output=True)
        if r.returncode != 0:
            self.skipTest("ffmpeg não conseguiu gerar o mp4 de teste")
        saida = fig.converter(mp4, self.pasta / "saida", max_bytes=10 * 1024 * 1024)
        tamanho, animado, _ = self._info(saida)
        self.assertEqual(tamanho, (512, 512))
        self.assertTrue(animado)


if __name__ == "__main__":
    unittest.main()
