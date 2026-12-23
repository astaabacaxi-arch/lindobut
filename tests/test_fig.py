"""Testa o .fig isolado (sem inicializar o cliente Discord ou o banco)."""
import ast
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import tempfile as _tempfile

    _TEM_PILLOW = True
except ImportError:  # pragma: no cover
    _TEM_PILLOW = False

source = (Path(__file__).resolve().parents[1] / "bot.py").read_text(encoding="utf-8")
tree = ast.parse(source)
_consts = {
    "_FIG_BASE", "_FIG_INVISO", "_FIG_FPS", "_FIG_MAX_SEG",
    "_FIG_LIMITE", "_FIG_VIDEO_EXTS", "_FIG_IMAGEM_EXTS",
}
_funcs = {
    "_fig_nome", "_fig_normalizar", "_fig_decodificar", "_fig_quadrado",
    "_fig_salvar_apng", "_fig_quadros_gif", "_fig_quadros_video", "_fig_processar",
}
nodes = [
    node for node in tree.body
    if (isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in _consts for t in node.targets))
    or (isinstance(node, ast.FunctionDef) and node.name in _funcs)
]
import shutil as _shutil

namespace = {"Path": Path, "tempfile": _tempfile, "subprocess": subprocess, "shutil": _shutil}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "bot.py", "exec"), namespace)
_fig_nome = namespace["_fig_nome"]
_fig_normalizar = namespace["_fig_normalizar"]
_fig_decodificar = namespace["_fig_decodificar"]
_FIG_BASE = namespace["_FIG_BASE"]


class NomeFigTests(unittest.TestCase):
    def test_base_e_roundtrip(self):
        self.assertEqual(_FIG_BASE, "discord.gg/" + "itinder")
        for i in (0, 1, 4, 5, 24, 25, 100, 10100, 5 ** 12 - 1):
            self.assertEqual(_fig_normalizar(_fig_nome(i)), _FIG_BASE)
            self.assertEqual(_fig_decodificar(_fig_nome(i)), i)
        self.assertIsNone(_fig_decodificar("qualquer-coisa"))

    def test_nomes_distintos_e_limite_30(self):
        nomes = [_fig_nome(i) for i in range(2000)]
        self.assertEqual(len(set(nomes)), 2000)
        self.assertTrue(all(2 <= len(n) <= 30 for n in nomes))


@unittest.skipUnless(_TEM_PILLOW, "Pillow nao instalado")
class QuadradoEAnimadoTests(unittest.TestCase):
    def _gif_teste(self, pasta: Path) -> Path:
        from PIL import Image

        frames = [
            Image.new("RGB", (640, 480), cor)
            for cor in ((255, 0, 0), (0, 255, 0), (0, 0, 255))
        ]
        caminho = pasta / "teste.gif"
        frames[0].save(
            caminho, save_all=True, append_images=frames[1:],
            duration=100, loop=0,
        )
        return caminho

    def test_gif_vira_grade_30fps_quadrada(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            quadros = namespace["_fig_quadros_gif"](self._gif_teste(tmp), tmp / "q")
            self.assertEqual(len(quadros), int(namespace["_FIG_MAX_SEG"] * namespace["_FIG_FPS"]))
            from PIL import Image

            with Image.open(quadros[0]) as im:
                self.assertEqual(im.size, (320, 320))

    def test_apng_30fps_e_paleta_preservam_quadros(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            quadros = namespace["_fig_quadros_gif"](self._gif_teste(tmp), tmp / "q")[:30]
            from PIL import Image

            for paleta in (False, True):
                destino = tmp / f"fig-{paleta}.png"
                namespace["_fig_salvar_apng"](quadros, destino, fps=30, paleta=paleta)
                with Image.open(destino) as im:
                    self.assertEqual(im.size, (320, 320))
                    # animada (o Pillow pode fundir quadros repetidos do GIF
                    # de 3 cores: o essencial e nao virar foto)
                    self.assertGreaterEqual(getattr(im, "n_frames", 1), 2)
                self.assertLess(destino.stat().st_size, namespace["_FIG_LIMITE"])

    def test_processar_gif_e_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            gif = self._gif_teste(tmp)
            destino = tmp / "saida.gif.png"
            namespace["_fig_processar"](gif, destino)
            from PIL import Image

            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertGreaterEqual(getattr(im, "n_frames", 1), 2)
            self.assertLess(destino.stat().st_size, namespace["_FIG_LIMITE"])
            try:
                import imageio_ffmpeg

                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                self.skipTest("imageio-ffmpeg nao instalado")
            video = tmp / "teste.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=640x480:rate=10",
                 "-pix_fmt", "yuv420p", str(video)],
                capture_output=True, check=True, timeout=120,
            )
            destino_mp4 = tmp / "saida.mp4.png"
            namespace["_fig_processar"](video, destino_mp4)
            with Image.open(destino_mp4) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertGreaterEqual(getattr(im, "n_frames", 1), 2)
            self.assertLess(destino_mp4.stat().st_size, namespace["_FIG_LIMITE"])


if __name__ == "__main__":
    unittest.main()
