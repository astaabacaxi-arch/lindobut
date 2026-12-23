"""Conversão do comando `.fig`: GIF/vídeo/imagem -> figurinha animada.

Módulo isolado do cliente Discord (bot.py só baixa o anexo, chama
`converter()` numa thread e tenta criar a figurinha no servidor).
Ordem de preferência:
  1. ffmpeg (qualquer formato: mp4, webm, mov, gif, webp...) -> APNG animado;
  2. Pillow (só imagens animadas: gif/webp/apng) -> APNG;
  3. GIF como último recurso quando o APNG não cabe no limite do Discord.

O Discord aceita figurinha de servidor em APNG (e, nas versões atuais, GIF),
com tamanho máximo de 512 KiB. Por isso a conversão tenta uma escada de
qualidade (maior -> menor) e fica com a primeira versão que couber no limite;
se nenhuma couber, devolve a menor tentativa em vez de falhar — quem chama
ainda pode enviar o arquivo no canal.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

EXTENSOES_SUPORTADAS = {
    ".gif", ".webp", ".apng", ".png", ".jpg", ".jpeg", ".bmp",
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".3gp",
}

# Escada de qualidade: (tamanho px, fps, segundos máx. dessa tentativa).
_TENTATIVAS_APNG = [(512, 20, 10), (384, 16, 10), (256, 12, 8), (192, 10, 5), (160, 10, 4)]
_TENTATIVAS_GIF = [(256, 15, 10), (192, 12, 8), (160, 10, 5), (128, 8, 3)]

_COMANDO_RE = re.compile(r"\.fig(?:\s+(.*))?$", re.DOTALL | re.IGNORECASE)


class FigErro(Exception):
    """Não foi possível converter a mídia em figurinha."""


def texto_do_comando(conteudo) -> str | None:
    """Texto depois de `.fig`, ou None se a mensagem não é o comando.

    `.fig` sozinho devolve "" (comando sem texto). `.figurinha`, `fig` e
    texto sem o ponto não são o comando.
    """
    if not conteudo:
        return None
    m = _COMANDO_RE.match(conteudo.lstrip())
    if not m:
        return None
    return (m.group(1) or "").strip()


def eh_comando_fig(conteudo) -> bool:
    return texto_do_comando(conteudo) is not None


def tem_cargo_owner(member, *, role_id=None, role_name="owner") -> bool:
    """True se o membro tem o cargo owner.

    Com `role_id` configurado, só o cargo com esse ID exato libera (o nome
    não importa). Sem ID, vale o nome (`owner`, sem caixa). Sem cargo nenhum
    (ou fora de servidor) devolve False — quem chama fica em silêncio.
    """
    if member is None:
        return False
    roles = getattr(member, "roles", None) or []
    if role_id is not None:
        try:
            alvo = int(role_id)
        except (TypeError, ValueError):
            alvo = None
        if alvo is not None:
            for role in roles:
                try:
                    if int(getattr(role, "id", 0)) == alvo:
                        return True
                except (TypeError, ValueError):
                    continue
            return False
    nome_alvo = (role_name or "").strip().casefold()
    if not nome_alvo:
        return False
    return any((getattr(role, "name", "") or "").strip().casefold() == nome_alvo
               for role in roles)


def eh_midia_suportada(filename, content_type=None) -> bool:
    """Aceita a mídia pela extensão do arquivo ou pelo tipo declarado."""
    ext = Path(filename or "").suffix.lower()
    if ext in EXTENSOES_SUPORTADAS:
        return True
    tipo = (content_type or "").lower()
    if tipo.startswith("video/"):
        return True
    return tipo in {"image/gif", "image/webp", "image/apng", "image/png",
                    "image/jpeg", "image/bmp"}


def nome_arquivo_fallback(nome: str, extensao: str = ".png") -> str:
    """Nome de arquivo seguro a partir do nome da figurinha.

    O nome usado nas figurinhas pode ter caracteres proibidos em nome de
    arquivo (ex.: `/`); eles viram `_` mantendo o restante legível.
    """
    limpo = re.sub(r"[^0-9A-Za-z.\-_]+", "_", nome or "figurinha").strip("._")
    if not limpo:
        limpo = "figurinha"
    if not extensao.startswith("."):
        extensao = "." + extensao
    return f"{limpo}{extensao.lower()}"


# --- conversão via ffmpeg -------------------------------------------------

def _rodar_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FigErro(f"ffmpeg falhou: {e}") from e


def _quadrado(size: int, fps: int) -> str:
    return (f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=increase,"
            f"crop={size}:{size},setsar=1")


def _converter_ffmpeg(src: Path, out: Path, ffmpeg: str,
                      max_segundos: float, max_bytes: int) -> Path:
    menor: Path | None = None

    def considerar(candidato: Path) -> Path | None:
        nonlocal menor
        if not candidato.exists() or candidato.stat().st_size == 0:
            return None
        if candidato.stat().st_size <= max_bytes:
            return candidato
        if menor is None or candidato.stat().st_size < menor.stat().st_size:
            menor = candidato
        return None

    # 1) APNG animado (estático vira PNG de um quadro só, o que também serve).
    for i, (size, fps, dur) in enumerate(_TENTATIVAS_APNG):
        dur = min(dur, max_segundos)
        destino = out / f"fig_{i}.png"
        r = _rodar_ffmpeg([
            ffmpeg, "-y", "-i", str(src), "-t", f"{dur:g}", "-vf", _quadrado(size, fps),
            "-an", "-loop", "0", "-c:v", "apng", "-f", "apng", str(destino),
        ])
        if r.returncode == 0:
            achou = considerar(destino)
            if achou is not None:
                return achou
    # 2) GIF: comprime muito melhor que APNG em vídeo com muita cor/movimento.
    for i, (size, fps, dur) in enumerate(_TENTATIVAS_GIF):
        dur = min(dur, max_segundos)
        destino = out / f"fig_gif_{i}.gif"
        filtro = (f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=increase,"
                  f"crop={size}:{size},split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
                  f"[s1][p]paletteuse=dither=bayer:bayer_scale=3")
        r = _rodar_ffmpeg([
            ffmpeg, "-y", "-i", str(src), "-t", f"{dur:g}", "-vf", filtro,
            "-an", "-loop", "0", str(destino),
        ])
        if r.returncode == 0:
            achou = considerar(destino)
            if achou is not None:
                return achou
    if menor is not None:
        return menor
    raise FigErro("ffmpeg não conseguiu ler a mídia")


# --- conversão via Pillow (reserva quando não há ffmpeg) ------------------

def _extrair_quadros(src: Path, max_ms: int) -> list[tuple]:
    """[(imagem RGBA, duração ms), ...] respeitando o teto de duração total."""
    from PIL import Image

    quadros = []
    total = 0
    with Image.open(src) as im:
        if im.format not in {"GIF", "WEBP", "PNG", "APNG", "JPEG", "BMP"}:
            raise FigErro(f"formato não suportado: {im.format}")
        animado = bool(getattr(im, "is_animated", False))
        indice = 0
        while True:
            try:
                if indice:
                    im.seek(indice)
            except EOFError:
                break
            dur = int(im.info.get("duration") or 100) if animado else 0
            if quadros and total + dur > max_ms:
                break
            quadros.append((im.convert("RGBA"), dur))
            total += dur
            if not animado:
                break
            indice += 1
            if indice > 600:  # trava de segurança pra gif/webp absurdo
                break
    if not quadros:
        raise FigErro("nenhum quadro legível na mídia")
    return quadros


def _amostrar(quadros: list[tuple], fps: int, max_ms: int) -> list[tuple]:
    """Reduz os quadros pro fps alvo (primeiro quadro sempre entra).

    A duração dos quadros pulados é somada ao quadro mantido anterior,
    então a duração total da animação se mantém (~tetos à parte).
    """
    if len(quadros) == 1:
        return quadros
    passo = 1000 / fps
    mantidos: list[list] = []
    proximo_em = 0.0
    t = 0
    for img, dur in quadros:
        if t >= max_ms and mantidos:
            break
        dur = min(dur, max_ms - t) if t < max_ms else dur
        if t >= proximo_em:
            mantidos.append([img, dur])
            proximo_em = t + passo
        elif mantidos:
            mantidos[-1][1] += dur
        t += dur
    return [(img, int(dur) or 1) for img, dur in mantidos] or quadros[:1]


def _fit(img, size: int):
    from PIL import Image, ImageOps
    return ImageOps.fit(img, (size, size), method=Image.LANCZOS)


def _converter_pillow(src: Path, out: Path, max_segundos: float, max_bytes: int) -> Path:
    try:
        from PIL import Image
    except ImportError as e:  # pragma: no cover - ambiente sem Pillow
        raise FigErro("ffmpeg nem Pillow disponíveis pra converter") from e

    max_ms = int(max_segundos * 1000)
    try:
        quadros = _extrair_quadros(src, max_ms)
    except FigErro:
        raise
    except Exception as e:
        raise FigErro(f"Pillow não conseguiu ler a mídia: {e}") from e
    menor: Path | None = None

    def considerar(candidato: Path) -> Path | None:
        nonlocal menor
        if candidato.exists() and 0 < candidato.stat().st_size <= max_bytes:
            return candidato
        if candidato.exists() and candidato.stat().st_size:
            if menor is None or candidato.stat().st_size < menor.stat().st_size:
                menor = candidato
        return None

    for i, (size, fps, dur) in enumerate(_TENTATIVAS_APNG):
        escolhidos = _amostrar(quadros, fps, min(int(dur * 1000), max_ms))
        prontos = [_fit(img, size) for img, _ in escolhidos]
        destino = out / f"fig_{i}.png"
        if len(prontos) == 1:
            prontos[0].save(destino, format="PNG", optimize=True)
        else:
            prontos[0].save(
                destino, save_all=True, append_images=prontos[1:],
                duration=[d for _, d in escolhidos], loop=0,
                optimize=True, disposal=2, blend=0,
            )
        achou = considerar(destino)
        if achou is not None:
            return achou

    for i, (size, fps, dur) in enumerate(_TENTATIVAS_GIF):
        escolhidos = _amostrar(quadros, fps, min(int(dur * 1000), max_ms))
        prontos = [_fit(img, size).convert("P", palette=Image.ADAPTIVE, colors=256)
                   for img, _ in escolhidos]
        destino = out / f"fig_gif_{i}.gif"
        if len(prontos) == 1:
            prontos[0].save(destino, format="GIF", optimize=True)
        else:
            prontos[0].save(
                destino, save_all=True, append_images=prontos[1:],
                duration=[d for _, d in escolhidos], loop=0, optimize=True,
            )
        achou = considerar(destino)
        if achou is not None:
            return achou

    if menor is not None:
        return menor
    raise FigErro("Pillow não conseguiu converter a mídia")



# --- entrada pública -------------------------------------------------------

def converter(origem, pasta_saida, *, max_segundos: float = 10,
              max_bytes: int = 512 * 1024) -> Path:
    """Converte `origem` (gif/mp4/webm/imagem...) em figurinha APNG ou GIF.

    Devolve o caminho do arquivo pronto (quadrado, sem áudio, em loop).
    Levanta FigErro se a mídia for inválida ou nenhum conversor funcionar.
    """
    src = Path(origem)
    out = Path(pasta_saida)
    out.mkdir(parents=True, exist_ok=True)
    if max_segundos <= 0:
        max_segundos = 10

    ffmpeg = shutil.which(os.getenv("FFMPEG_BIN", "ffmpeg"))
    if ffmpeg:
        try:
            return _converter_ffmpeg(src, out, ffmpeg, max_segundos, max_bytes)
        except FigErro:
            # mídia que o ffmpeg não leu pode ser um gif/webp que o Pillow lê
            try:
                return _converter_pillow(src, out, max_segundos, max_bytes)
            except FigErro:
                raise
    return _converter_pillow(src, out, max_segundos, max_bytes)
