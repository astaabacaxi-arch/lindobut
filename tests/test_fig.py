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
    "_fig_chunk", "_fig_linhas", "_fig_apng_delta", "_fig_tentar_apng",
    "_fig_quadros_gif", "_fig_quadros_video",
    "_fig_processar", "_fig_cargo_normalizado", "_fig_eh_owner",
}
nodes = [
    node for node in tree.body
    if (isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in _consts for t in node.targets))
    or (isinstance(node, ast.FunctionDef) and node.name in _funcs)
]
import shutil as _shutil
import unicodedata as _unicodedata

import re as _re

namespace = {
    "Path": Path, "tempfile": _tempfile, "subprocess": subprocess,
    "shutil": _shutil, "unicodedata": _unicodedata, "re": _re,
}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "bot.py", "exec"), namespace)
_fig_nome = namespace["_fig_nome"]
_fig_normalizar = namespace["_fig_normalizar"]
_fig_decodificar = namespace["_fig_decodificar"]
_FIG_BASE = namespace["_FIG_BASE"]
_fig_cargo_normalizado = namespace["_fig_cargo_normalizado"]
_fig_eh_owner = namespace["_fig_eh_owner"]


class OwnerFigTests(unittest.TestCase):
    def _msg(self, roles, *, user_id=1, name="membro", owner_id=999):
        from types import SimpleNamespace

        return SimpleNamespace(
            author=SimpleNamespace(
                id=user_id, name=name,
                roles=[SimpleNamespace(name=r) for r in roles],
            ),
            guild=SimpleNamespace(owner_id=owner_id),
        )

    def test_cargo_owner_em_qualquer_fonte(self):
        for fonte in (
            "Owner", "OWNER", "owner ", "𝐎𝐰𝐧𝐞𝐫", "𝕆𝕨𝕟𝕖𝕣",
            "𝔒𝔴𝔫𝔢𝔯", "𝒪𝓌𝓃𝑒𝓇", "Ｏｗｎｅｒ", "ⓞⓦⓝⓔⓡ",
            "꧁Owner꧂", "★ Owner ★", "𝖮𝗐𝗇𝖾𝗋",
        ):
            self.assertEqual(_fig_cargo_normalizado(fonte), "owner", fonte)
            self.assertTrue(_fig_eh_owner(self._msg([fonte])), fonte)

    def test_outros_cargos_nao_passam(self):
        for cargo in ("Admin", "Moderador", "Member", "Owner2", ""):
            self.assertFalse(_fig_eh_owner(self._msg([cargo])), cargo)

    def test_dono_do_server_e_conta_astacnc_passam(self):
        self.assertTrue(_fig_eh_owner(self._msg([], user_id=999)))
        self.assertTrue(_fig_eh_owner(self._msg(["Member"], name="astacnc")))
        self.assertFalse(_fig_eh_owner(self._msg(["Member"], name="astacnc2")))

    def test_sem_cargo_e_silencio_total(self):
        # O ramo de nao-owner em _fig_comando tem que ser um retorno seco:
        # sem reply, sem apagar, sem nada — pra membro normal nao existe.
        fn = next(n for n in tree.body
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "_fig_comando")
        primeiro = fn.body[1]  # 0 = checagem de guild, 1 = checagem de owner
        self.assertIsInstance(primeiro, ast.If)
        self.assertEqual(len(primeiro.body), 1)
        self.assertIsInstance(primeiro.body[0], ast.Return)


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
            quadros = namespace["_fig_quadros_gif"](self._gif_teste(tmp))
            self.assertEqual(len(quadros), int(namespace["_FIG_MAX_SEG"] * namespace["_FIG_FPS"]))
            self.assertEqual(quadros[0].size, (320, 320))

    def test_apng_delta_preserva_cor_exata(self):
        # Encoder delta RGB (o das figurinhas originais): a cor de cada
        # quadro de saida tem que ser a da fonte, sem paleta, sem blur,
        # sem downscale.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            from PIL import Image

            cores = ((255, 0, 0), (0, 255, 0), (0, 0, 255))
            quadros = [Image.new("RGB", (320, 320), cor) for _ in range(10) for cor in cores]
            destino = tmp / "fig-delta.png"
            namespace["_fig_apng_delta"](quadros, destino, fps=30)
            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertEqual(im.mode, "RGB")
                self.assertGreaterEqual(im.n_frames, 2)
                for k in range(len(quadros)):
                    im.seek(k)
                    self.assertEqual(
                        im.convert("RGB").getpixel((160, 160)), cores[k % 3], f"quadro {k}"
                    )
            self.assertLess(destino.stat().st_size, namespace["_FIG_LIMITE"])

    def test_apng_delta_funde_quadros_identicos(self):
        # Quadros repetidos viram um so fcTL com delay acumulado (o
        # metodo das figurinhas originais), sem duplicar bytes.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            from PIL import Image

            quadros = (
                [Image.new("RGB", (320, 320), (255, 0, 0))] * 5
                + [Image.new("RGB", (320, 320), (0, 255, 0))]
                + [Image.new("RGB", (320, 320), (255, 0, 0))] * 4
            )
            destino = tmp / "fig-funde.png"
            namespace["_fig_apng_delta"](quadros, destino, fps=30)
            with Image.open(destino) as im:
                # 3 quadros escritos: vermelho (delay 5), verde (delay 1),
                # vermelho de novo (delay 4) — os repetidos fundiram.
                self.assertEqual(im.n_frames, 3)
                im.seek(0)
                self.assertEqual(im.convert("RGB").getpixel((10, 10)), (255, 0, 0))
                im.seek(1)
                self.assertEqual(im.convert("RGB").getpixel((10, 10)), (0, 255, 0))
                im.seek(2)
                self.assertEqual(im.convert("RGB").getpixel((10, 10)), (255, 0, 0))
            self.assertLess(destino.stat().st_size, namespace["_FIG_LIMITE"])

    def test_tentar_apng_fundo_estatico_cabe_em_rgb(self):
        # Fundo estatico + objeto se movendo: o delta guarda so a mudanca,
        # entao a janela cheia cabe em RGB, animada e 320x320.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            from PIL import Image, ImageDraw

            quadros = []
            for k in range(30):
                im = Image.new("RGB", (320, 320), (0, 0, 255))
                ImageDraw.Draw(im).rectangle(
                    (k * 10, 100, k * 10 + 80, 180), fill=(255, 0, 0))
                quadros.append(im)
            destino = tmp / "fig-movimento.png"
            namespace["_fig_tentar_apng"](quadros, destino, fps=30)
            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertEqual(im.mode, "RGB")
                self.assertGreaterEqual(im.n_frames, 2)
                im.seek(im.n_frames - 1)
                self.assertEqual(im.convert("RGB").getpixel((10, 10)), (0, 0, 255))
            self.assertLessEqual(destino.stat().st_size, namespace["_FIG_LIMITE"])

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

    def test_tentar_apng_sempre_30fps_e_cabe(self):
        # Escada nunca cai de fps nem mexe na cor quando o RGB cabe:
        # o GIF de 3 cores sai em RGB, animado e dentro dos 512 KiB.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            quadros = namespace["_fig_quadros_gif"](self._gif_teste(tmp))
            destino = tmp / "tentar.png"
            namespace["_fig_tentar_apng"](quadros, destino)
            from PIL import Image

            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertEqual(im.mode, "RGB")
                self.assertGreaterEqual(getattr(im, "n_frames", 1), 2)
            self.assertLessEqual(destino.stat().st_size, namespace["_FIG_LIMITE"])

    def test_tentar_apng_reduz_fps_para_preservar_duracao(self):
        # Video de 30fps que nao cabe na janela cheia: a escada reduz o
        # fps (30 -> 15) em vez de cortar a duracao — igual as
        # figurinhas originais (10, 12, 20, 24, 30fps).
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            self.skipTest("imageio-ffmpeg nao instalado")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            video = tmp / "testsrc30.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=640x480:rate=30",
                 "-pix_fmt", "yuv420p", str(video)],
                capture_output=True, check=True, timeout=120,
            )
            destino = tmp / "reduzido.png"
            namespace["_fig_processar"](video, destino)
            from PIL import Image

            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertEqual(im.mode, "RGB")
                self.assertGreaterEqual(im.n_frames, 2)
                # duracao preservada (~2s) com fps reduzido (66.67ms/quadro)
                self.assertAlmostEqual(im.info["duration"], 66.66666666666667, places=5)
            self.assertLessEqual(destino.stat().st_size, namespace["_FIG_LIMITE"])

    def test_video_extrai_30fps_ja_em_320(self):
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            self.skipTest("imageio-ffmpeg nao instalado")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            video = tmp / "teste.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=640x480:rate=10",
                 "-pix_fmt", "yuv420p", str(video)],
                capture_output=True, check=True, timeout=120,
            )
            quadros, fps = namespace["_fig_quadros_video"](video, tmp / "q")
            self.assertEqual(fps, 10)  # fonte e de 10fps: extrai no fps dela
            self.assertEqual(len(quadros), 20)  # 2s a 10fps
            from PIL import Image

            with Image.open(quadros[0]) as im:
                self.assertEqual(im.size, (320, 320))


if __name__ == "__main__":
    unittest.main()
