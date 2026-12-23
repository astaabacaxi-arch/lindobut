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
    "_fig_apng", "_fig_tentar_apng", "_fig_quadros_gif", "_fig_quadros_video",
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

    def test_apng_rgb_preserva_cor_exata(self):
        # RGB puro: a cor do quadro de saida tem que ser a da fonte,
        # sem paleta, sem blur, sem downscale.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            from PIL import Image

            cores = ((255, 0, 0), (0, 255, 0), (0, 0, 255))
            quadros = [Image.new("RGB", (320, 320), cor) for _ in range(10) for cor in cores]
            destino = tmp / "fig-rgb.png"
            namespace["_fig_apng"](quadros, destino, fps=30)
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

    def test_apng_paleta_e_so_ultimo_recurso(self):
        # Ruido puro nao cabe em RGB nem a 1s: cai pra paleta (modo P),
        # mas continua animado, 320x320 e dentro dos 512 KiB.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            from PIL import Image
            import random

            rng = random.Random(42)
            quadros = [
                Image.frombytes("RGB", (320, 320), rng.randbytes(320 * 320 * 3))
                for _ in range(10)
            ]
            destino = tmp / "fig-ruido.png"
            namespace["_fig_tentar_apng"](quadros, destino, fps=30)
            with Image.open(destino) as im:
                self.assertEqual(im.size, (320, 320))
                self.assertEqual(im.mode, "P")
                self.assertGreaterEqual(im.n_frames, 2)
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
            self.assertEqual(fps, 30)
            self.assertEqual(len(quadros), 60)  # 2s a 30fps
            from PIL import Image

            with Image.open(quadros[0]) as im:
                self.assertEqual(im.size, (320, 320))


if __name__ == "__main__":
    unittest.main()
