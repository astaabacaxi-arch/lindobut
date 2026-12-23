"""Anti-flood em memória: velocidade, repetição, palavra em loop e flood em grupo.

Não depende do discord.py. Para cada mensagem, `avaliar` devolve o motivo para
apagá-la ("" = mensagem ok). Só apaga: ninguém é silenciado ou punido.
"""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import re
import time
import unicodedata

# Letras cirílicas/gregas idênticas às latinas, usadas para burlar filtro.
_SOSIAS = str.maketrans("аеорсухіјѕκοαν", "aeopcyxijskoav")
_EMOJI_CUSTOM = re.compile(r"<a?:(\w+):\d+>")
_LETRA_REPETIDA = re.compile(r"(.)\1+")
_UNIDADE_REPETIDA = re.compile(r"(.+?)\1+")
# Risadas já reduzidas por `_reduzir`: kkkk, kakaka, ksksks, hahaha, rsrs, aushaush.
_RISADA = re.compile(r"k|k[as]|[as]k|h[aeiu]h?|[aeu]h|rs|(?=.*k.*k)[kasj]{3,}|(?=.*h)[aush]{3,}")


def _limpar(texto):
    """Minúsculas, sem acento, caractere invisível, sósia ou pontuação."""
    texto = _EMOJI_CUSTOM.sub(r" \1 ", texto)
    saida = []
    for ch in unicodedata.normalize("NFKD", texto).lower().translate(_SOSIAS):
        categoria = unicodedata.category(ch)
        if ch.isspace():
            saida.append(" ")
        elif categoria[0] in "LN" or categoria == "So":
            saida.append(ch)
        elif categoria[0] == "P":
            saida.append(" ")
    return "".join(saida)


def _reduzir(texto):
    """'oiiii' -> 'oi'; 'oioioi' -> 'oi'; 'kkkk' -> 'k'."""
    texto = _LETRA_REPETIDA.sub(r"\1", texto)
    inteiro = _UNIDADE_REPETIDA.fullmatch(texto)
    return inteiro.group(1) if inteiro else texto


def assinatura(texto):
    """Forma canônica: variações da mesma palavra/frase dão a mesma assinatura."""
    limpo = _limpar(texto)
    if sum(ch.isalpha() for ch in limpo) >= 3:  # "spam 1", "spam 2" -> "spam"
        limpo = "".join(ch for ch in limpo if not ch.isdigit())
    palavras = dict.fromkeys(_reduzir(p) for p in limpo.split())
    return _reduzir("".join(palavras)) or texto.strip().lower()


def em_loop(texto, minimo=8):
    """True se uma única mensagem é quase só a mesma palavra repetida."""
    palavras = [_reduzir(p) for p in _limpar(texto).split()]
    if len(palavras) >= minimo:
        palavra, vezes = Counter(palavras).most_common(1)[0]
        if vezes >= minimo and vezes / len(palavras) >= 0.7:
            return not _RISADA.fullmatch(palavra)
    junto = _LETRA_REPETIDA.sub(r"\1", _limpar(texto).replace(" ", ""))
    unidade = _reduzir(junto)
    return len(unidade) >= 2 and len(junto) // len(unidade) >= minimo and not _RISADA.fullmatch(unidade)


@dataclass
class _Usuario:
    ritmo: deque = field(default_factory=deque)
    bloqueado_ate: float = 0.0
    historico: deque = field(default_factory=lambda: deque(maxlen=60))  # (t, assinatura)
    visto: float = 0.0


class AntiFlood:
    # Cada regra: (máximo de mensagens permitidas, janela em segundos).
    RITMO = (5, 5)
    COOLDOWN = 10
    REPETIDA = ((3, 60), (6, 600))    # mesma pessoa, mesma mensagem (rápido, devagar)
    GRUPO = ((6, 30), (12, 300))      # várias pessoas, mesma mensagem, mesmo canal
    SEMELHANCA = 0.85

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._usuarios = {}
        self._grupos = defaultdict(lambda: deque(maxlen=60))  # (canal, assinatura) -> (t, usuario)
        self._proxima_limpeza = 0.0

    def avaliar(self, canal_id, usuario_id, texto, *, chave=None):
        """`chave` identifica mensagem sem texto (figurinha, arquivo)."""
        agora = self.clock()
        texto = texto[:300]  # custo limitado: comparar textos gigantes travaria o bot
        self._limpar_memoria(agora)
        u = self._usuarios.setdefault(usuario_id, _Usuario())
        u.visto = agora
        sig = assinatura(texto) if texto.strip() else (chave or "")
        copias = self._copias(u, sig, agora) if sig else []
        # Tentativas barradas também contam: insistir não "zera" o limite.
        if sig:
            u.historico.append((agora, sig))

        folga = 2 if _RISADA.fullmatch(sig) else 1  # risada repete naturalmente
        motivo = ""
        if self._ritmo_estourou(u, agora):
            motivo = "flood"
        elif texto and em_loop(texto):
            motivo = "palavra em loop"
        elif any(
            sum(1 for c in copias if c[0] > agora - janela) >= limite * folga
            for limite, janela in self.REPETIDA
        ):
            motivo = "repetida"
        if sig and self._grupo_estourou(canal_id, sig, usuario_id, agora, folga) and not motivo:
            motivo = "flood em grupo"
        return motivo

    def _copias(self, u, sig, agora):
        janela = max(j for _, j in self.REPETIDA)
        while u.historico and u.historico[0][0] <= agora - janela:
            u.historico.popleft()
        return [h for h in u.historico if h[1] == sig or self._parecidas(h[1], sig)]

    def _parecidas(self, a, b):
        if min(len(a), len(b)) < 6 or ":" in a or ":" in b:
            return False
        comparador = SequenceMatcher(None, a, b, autojunk=False)
        return (
            comparador.real_quick_ratio() >= self.SEMELHANCA
            and comparador.quick_ratio() >= self.SEMELHANCA
            and comparador.ratio() >= self.SEMELHANCA
        )

    def _ritmo_estourou(self, u, agora):
        if agora < u.bloqueado_ate:
            return True
        limite, janela = self.RITMO
        while u.ritmo and u.ritmo[0] <= agora - janela:
            u.ritmo.popleft()
        if len(u.ritmo) >= limite:
            u.ritmo.clear()
            u.bloqueado_ate = agora + self.COOLDOWN
            return True
        u.ritmo.append(agora)
        return False

    def _grupo_estourou(self, canal_id, sig, usuario_id, agora, folga):
        fila = self._grupos[(canal_id, sig)]
        estourou = False
        for limite, janela in self.GRUPO:
            recentes = [uid for t, uid in fila if t > agora - janela]
            if len(recentes) >= limite * folga and len({*recentes, usuario_id}) >= 2:
                estourou = True
        fila.append((agora, usuario_id))
        return estourou

    def _limpar_memoria(self, agora):
        if agora < self._proxima_limpeza:
            return
        self._proxima_limpeza = agora + 60
        for uid, u in list(self._usuarios.items()):
            if u.visto + 600 < agora:
                del self._usuarios[uid]
        janela = max(j for _, j in self.GRUPO)
        for chave, fila in list(self._grupos.items()):
            if fila[-1][0] <= agora - janela:
                del self._grupos[chave]
