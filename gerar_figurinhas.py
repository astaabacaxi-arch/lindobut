"""Baixa videos do X e transforma um trecho em figurinha quadrada 320x320.

Uso:
  python gerar_figurinhas.py --baixar                  # os 10 links abaixo
  python gerar_figurinhas.py https://x.com/.../status/123
  python gerar_figurinhas.py video1.mp4 video2.mp4     # ja baixados
  python gerar_figurinhas.py --zip videos-x-2026-12-22.zip

Regras (mesmas das figurinhas atuais): as atuais sao APNG animados, entao
o padrao aqui e extrair uma janela de quadros (default 1.5s a 12 fps) e
salvar como APNG em loop, com recorte central quadrado (nunca esticar) e
320x320 exatos, ate 512 KiB — reduzindo o fps se passar do limite, e
caindo pra um quadro estatico se mesmo assim nao couber. --estatica
forca um so quadro. Os arquivos saem como figurinhas/fig-##.png,
numerando a partir do maior numero ja existente (nunca sobrescreve). O
nome exibido no Discord e decidido no upload (bot.py /
nomes_figurinhas.py), nao pelo arquivo.

Dependencias (requirements-figurinhas.txt): yt-dlp (so pra baixar do X),
Pillow (recorte/redimensionar) e ffmpeg (extrair o quadro) — o ffmpeg
pode vir do binario do sistema ou do pacote imageio-ffmpeg.
"""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

# Os links mandados (sem os parametros de rastreio ?a=...&s=19).
LINKS = [
    "https://x.com/syalience/status/2133689416040223199",
    "https://x.com/tsukiluy/status/2133671727284539612",
    "https://x.com/Soexistoaquikk/status/2133854199427322237",
    "https://x.com/giomoonbae/status/2134080396895953024",
    "https://x.com/luvquinzel/status/2134713950742921538",
    "https://x.com/subb_zer/status/2134646556586373451",
    "https://x.com/errwz9/status/2135121576127308122",
    "https://x.com/loganppsz/status/2135108015028142437",
    "https://x.com/kaliuchises/status/2135047945862975665",
    "https://x.com/vasecctomia/status/2134910929787576363/video/1",
]

VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".m4v"}
LIMITE_KIB = 512 * 1024
_RE_NUMERO = re.compile(r"^fig-(\d+)\.png$", re.IGNORECASE)
_RE_DURACAO = re.compile(r"Duration:\s*(\d+):(\d+):([\d.]+)")


def achar_executavel(nome: str, explicito: str | None) -> str | None:
    if explicito:
        return explicito
    achado = shutil.which(nome)
    if achado:
        return achado
    # Fallbacks locais: .venv do repo e o ffmpeg embutido do imageio-ffmpeg.
    local = Path(__file__).resolve().parent / ".venv" / "bin" / nome
    if local.exists():
        return str(local)
    if nome == "ffmpeg":
        try:
            import imageio_ffmpeg

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None
    return None


def duracao_segundos(ffmpeg: str, video: Path) -> float | None:
    res = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        capture_output=True, text=True, timeout=60,
    )
    m = _RE_DURACAO.search(res.stderr)
    if not m:
        return None
    horas, minutos, segundos = m.groups()
    return int(horas) * 3600 + int(minutos) * 60 + float(segundos)


def extrair_frame(ffmpeg: str, video: Path, destino: Path, tempo: float) -> None:
    res = subprocess.run(
        [ffmpeg, "-y", "-ss", str(tempo), "-i", str(video),
         "-frames:v", "1", "-q:v", "2", str(destino)],
        capture_output=True, text=True, timeout=120,
    )
    if res.returncode != 0 or not destino.exists():
        raise RuntimeError(f"ffmpeg falhou em {video}: {res.stderr.strip()[-300:]}")


def _quadrado(im):
    """Recorte central quadrado (nunca estica) e resize pra 320x320 RGB."""
    from PIL import Image

    im = im.convert("RGB")
    lado = min(im.width, im.height)
    x = (im.width - lado) // 2
    y = (im.height - lado) // 2
    return im.crop((x, y, x + lado, y + lado)).resize((320, 320), Image.LANCZOS)


def quadrado_320(imagem: Path, destino: Path) -> Path:
    """Um quadro -> PNG estatico 320x320; quantiza se passar de 512 KiB."""
    from PIL import Image

    with Image.open(imagem) as im:
        _quadrado(im).save(destino, "PNG", optimize=True)
    if destino.stat().st_size > LIMITE_KIB:
        with Image.open(destino) as im:
            im.convert("P", palette=Image.ADAPTIVE, colors=256).save(
                destino, "PNG", optimize=True
            )
    if destino.stat().st_size > LIMITE_KIB:
        raise RuntimeError(f"{destino} continua acima de 512 KiB")
    return destino


def apng_320(quadros: list[Path], destino: Path, *, fps: int) -> Path:
    """Varios quadros -> APNG em loop, 320x320. Levanta se > 512 KiB."""
    from PIL import Image

    imagens = []
    try:
        for q in quadros:
            with Image.open(q) as im:
                imagens.append(_quadrado(im))
        imagens[0].save(
            destino, "PNG", save_all=True, append_images=imagens[1:],
            duration=round(1000 / fps), loop=0,
        )
    finally:
        for im in imagens:
            im.close()
    if destino.stat().st_size > LIMITE_KIB:
        raise RuntimeError(f"APNG a {fps} fps passou de 512 KiB")
    return destino


def extrair_quadros(
    ffmpeg: str, video: Path, pasta_quadros: Path, *, tempo: float,
    janela: float, fps: int,
) -> list[Path]:
    res = subprocess.run(
        [ffmpeg, "-y", "-ss", str(tempo), "-t", str(janela), "-i", str(video),
         "-vf", f"fps={fps}", "-q:v", "2",
         str(pasta_quadros / "quadro-%03d.png")],
        capture_output=True, text=True, timeout=180,
    )
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou em {video}: {res.stderr.strip()[-300:]}")
    return sorted(pasta_quadros.glob("quadro-*.png"))


def proximo_numero(pasta: Path) -> int:
    if not pasta.is_dir():
        return 1
    numeros = [
        int(m.group(1))
        for p in pasta.iterdir()
        if (m := _RE_NUMERO.match(p.name))
    ]
    return max(numeros, default=0) + 1


def processar_video(
    ffmpeg: str, video: Path, pasta: Path, *, tempo: float, meio: bool,
    duracao: float = 1.5, fps: int = 12, estatica: bool = False,
) -> Path:
    dur = duracao_segundos(ffmpeg, video)
    if meio:
        tempo = (dur / 2) if dur else 0.5
    elif dur and tempo >= dur:
        tempo = max(0.0, dur - 0.1)
    janela = min(duracao, max(0.3, dur - tempo - 0.1)) if dur else duracao
    with tempfile.TemporaryDirectory(prefix="fig-quadro-") as tmp:
        tmp = Path(tmp)
        convertido = tmp / "fig.png"
        if not estatica:
            for fps_tentativa in dict.fromkeys((fps, 8, 5)):  # sem repetir
                pasta_quadros = tmp / f"q{fps_tentativa}"
                pasta_quadros.mkdir()
                try:
                    quadros = extrair_quadros(
                        ffmpeg, video, pasta_quadros, tempo=tempo,
                        janela=janela, fps=fps_tentativa,
                    )
                    if len(quadros) >= 2:
                        apng_320(quadros, convertido, fps=fps_tentativa)
                        break
                except RuntimeError:
                    continue  # APNG grande demais: tenta fps menor
            else:
                # Nenhum APNG coube: um quadro estatico no tempo pedido.
                quadro = tmp / "quadro.png"
                extrair_frame(ffmpeg, video, quadro, tempo)
                quadrado_320(quadro, convertido)
        else:
            quadro = tmp / "quadro.png"
            extrair_frame(ffmpeg, video, quadro, tempo)
            quadrado_320(quadro, convertido)
        destino = pasta / f"fig-{proximo_numero(pasta):02d}.png"
        shutil.move(convertido, destino)
    print(f"[figurinhas] {video.name} -> {destino.name} (t={tempo:.2f}s)", flush=True)
    return destino


def baixar_url(ytdlp: str, url: str, pasta_temp: Path) -> list[Path]:
    antes = set(pasta_temp.iterdir())
    res = subprocess.run(
        [ytdlp, "--no-playlist", "--no-overwrites",
         "--format", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/best",
         "--merge-output-format", "mp4",
         "-o", str(pasta_temp / "%(id)s.%(ext)s"), url],
        capture_output=True, text=True, timeout=300,
    )
    if res.returncode != 0:
        raise RuntimeError(f"yt-dlp falhou em {url}: {res.stderr.strip()[-300:]}")
    novos = sorted(p for p in pasta_temp.iterdir() if p not in antes and p.suffix.lower() in VIDEO_EXTS)
    if not novos:
        raise RuntimeError(f"yt-dlp nao deixou video nenhum de {url}")
    return novos


def processar_zip(
    zip_path: Path, pasta: Path, *, ffmpeg: str, tempo: float, meio: bool,
    duracao: float = 1.5, fps: int = 12, estatica: bool = False,
) -> int:
    ok = 0
    with tempfile.TemporaryDirectory(prefix="fig-zip-") as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        videos = sorted(
            p for p in Path(tmp).rglob("*")
            if p.is_file() and p.suffix.lower() in VIDEO_EXTS
        )
        if not videos:
            raise RuntimeError(f"nenhum video dentro de {zip_path}")
        for video in videos:
            processar_video(
                ffmpeg, video, pasta, tempo=tempo, meio=meio,
                duracao=duracao, fps=fps, estatica=estatica,
            )
            ok += 1
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("entradas", nargs="*", help="URLs do X e/ou arquivos de video")
    parser.add_argument("--baixar", action="store_true", help="baixar os LINKS desta pagina")
    parser.add_argument("--zip", metavar="ARQUIVO", help="descompactar e processar os videos do zip")
    parser.add_argument("--pasta", type=Path, default=Path("figurinhas"))
    parser.add_argument("--tempo", type=float, default=1.0, help="segundo de inicio (padrao 1.0)")
    parser.add_argument("--meio", action="store_true", help="usar o meio do video em vez de --tempo")
    parser.add_argument("--duracao", type=float, default=1.5, help="janela animada em segundos (padrao 1.5)")
    parser.add_argument("--fps", type=int, default=12, help="fps do APNG (padrao 12; cai pra 8/5 se passar de 512 KiB)")
    parser.add_argument("--estatica", action="store_true", help="um so quadro PNG em vez de APNG animado")
    parser.add_argument("--ffmpeg", help="caminho do ffmpeg (padrao: PATH/.venv/imageio-ffmpeg)")
    parser.add_argument("--yt-dlp", dest="yt_dlp", help="caminho do yt-dlp (padrao: PATH/.venv)")
    args = parser.parse_args(argv)

    ffmpeg = achar_executavel("ffmpeg", args.ffmpeg)
    if not ffmpeg:
        print("ffmpeg nao encontrado (instale ou use --ffmpeg)", file=sys.stderr)
        return 2
    pasta = args.pasta
    pasta.mkdir(parents=True, exist_ok=True)
    urls = [e for e in args.entradas if e.startswith(("http://", "https://"))]
    arquivos = [Path(e) for e in args.entradas if not e.startswith(("http://", "https://"))]
    if args.baixar and not urls:
        urls = list(LINKS)
    if not urls and not arquivos and not args.zip:
        parser.print_help()
        return 2

    falhas = 0
    if args.zip:
        try:
            processar_zip(Path(args.zip), pasta, ffmpeg=ffmpeg, tempo=args.tempo, meio=args.meio,
                          duracao=args.duracao, fps=args.fps, estatica=args.estatica)
        except Exception as e:
            print(f"[figurinhas] zip falhou: {e}", file=sys.stderr)
            falhas += 1
    for url in urls:
        ytdlp = achar_executavel("yt-dlp", args.yt_dlp)
        if not ytdlp:
            print("yt-dlp nao encontrado (instale ou use --yt-dlp)", file=sys.stderr)
            return 2
        try:
            with tempfile.TemporaryDirectory(prefix="fig-download-") as tmp:
                for video in baixar_url(ytdlp, url, Path(tmp)):
                    processar_video(ffmpeg, video, pasta, tempo=args.tempo, meio=args.meio,
                          duracao=args.duracao, fps=args.fps, estatica=args.estatica)
        except Exception as e:
            print(f"[figurinhas] falhou {url}: {e}", file=sys.stderr)
            falhas += 1
    for arquivo in arquivos:
        try:
            processar_video(ffmpeg, arquivo, pasta, tempo=args.tempo, meio=args.meio,
                          duracao=args.duracao, fps=args.fps, estatica=args.estatica)
        except Exception as e:
            print(f"[figurinhas] falhou {arquivo}: {e}", file=sys.stderr)
            falhas += 1
    print(f"[figurinhas] pronto: {len(list(pasta.glob('fig-*.png')))} figurinhas em {pasta} "
          f"(falhas: {falhas})", flush=True)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
