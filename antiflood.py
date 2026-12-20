"""Limite de mensagens por usuário e canal, em memória."""
from collections import deque
import time


class AntiFlood:
    def __init__(self, limite=5, janela=5.0, cooldown=10.0, clock=time.monotonic):
        self.limite = limite
        self.janela = janela
        self.cooldown = cooldown
        self.clock = clock
        self._estados = {}
        self._proxima_limpeza = 0.0

    def bloqueada(self, canal_id, usuario_id):
        """Permite até `limite` mensagens por janela; bloqueia a próxima por cooldown."""
        agora = self.clock()
        if agora >= self._proxima_limpeza:
            for chave, (mensagens, bloqueado_ate) in list(self._estados.items()):
                if bloqueado_ate <= agora and (not mensagens or mensagens[-1] <= agora - self.janela):
                    del self._estados[chave]
            self._proxima_limpeza = agora + 60.0

        chave = (canal_id, usuario_id)
        mensagens, bloqueado_ate = self._estados.setdefault(chave, (deque(), 0.0))
        if agora < bloqueado_ate:
            return True
        while mensagens and mensagens[0] <= agora - self.janela:
            mensagens.popleft()
        if len(mensagens) >= self.limite:
            mensagens.clear()
            self._estados[chave] = (mensagens, agora + self.cooldown)
            return True
        mensagens.append(agora)
        return False
