import subprocess
import tempfile
import unittest
from pathlib import Path

from nomes_figurinhas import BASE, eh_figurinha_legada, nome_figurinha, normalizar_nome

try:
    from gerar_figurinhas import (
        achar_executavel,
        proximo_numero,
        processar_video,
        quadrado_320,
    )
    _TEM_PILLOW = True
except ImportError:  # pragma: no cover - Pillow fora do ambiente do bot
    _TEM_PILLOW = False


class NomesFigurinhasTests(unittest.TestCase):
    def test_todas_exibem_o_mesmo_nome(self):
        for i in range(0, 10100, 7):
            self.assertEqual(normalizar_nome(nome_figurinha(i)), BASE)
        self.assertEqual(BASE, "discord.gg/" + "itinder")

    def test_nomes_distintos_e_dentro_do_limite_do_discord(self):
        nomes = [nome_figurinha(i) for i in range(10100)]
        self.assertEqual(len(set(nomes)), 10100)
        for nome in nomes[:200]:
            self.assertTrue(2 <= len(nome) <= 30, nome)
            self.assertNotEqual(nome, BASE)  # sempre tem o invisivel

    def test_indice_invalido(self):
        with self.assertRaises(ValueError):
            nome_figurinha(-1)

    def test_legada_detecta_asta_e_variantes_invisiveis(self):
        self.assertTrue(eh_figurinha_legada("asta-1"))
        self.assertTrue(eh_figurinha_legada(BASE))
        self.assertTrue(eh_figurinha_legada(nome_figurinha(42)))
        self.assertFalse(eh_figurinha_legada("qualquer-outra"))


@unittest.skipUnless(_TEM_PILLOW, "Pillow nao instalado")
class QuadradoTests(unittest.TestCase):
    def test_recorte_central_sem_esticar(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            fonte = Path(tmp) / "fonte.png"
            destino = Path(tmp) / "fig.png"
            Image.new("RGB", (640, 480), (255, 0, 0)).save(fonte)
            quadrado_320(fonte, destino)
            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
            self.assertLess(destino.stat().st_size, 512 * 1024)

    def test_proximo_numero_continua_da_pasta(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            (pasta / "fig-01.png").touch()
            (pasta / "fig-09.png").touch()
            self.assertEqual(proximo_numero(pasta), 10)


@unittest.skipUnless(_TEM_PILLOW, "Pillow nao instalado")
class AnimadoTests(unittest.TestCase):
    def test_video_vira_apng_320x320(self):
        ffmpeg = achar_executavel("ffmpeg", None)
        if not ffmpeg:
            self.skipTest("ffmpeg nao encontrado")
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            video = tmp / "teste.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=640x480:rate=10",
                 "-pix_fmt", "yuv420p", str(video)],
                capture_output=True, check=True, timeout=120,
            )
            pasta = tmp / "figs"
            pasta.mkdir()
            destino = processar_video(
                ffmpeg, video, pasta, tempo=0.5, meio=False,
                duracao=1.0, fps=10,
            )
            self.assertEqual(destino.name, "fig-01.png")
            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertGreaterEqual(getattr(im, "n_frames", 1), 2)
            self.assertLess(destino.stat().st_size, 512 * 1024)


if __name__ == "__main__":
    unittest.main()
