"""
Tinder Discord Bot - matchmaking estilo Tinder no Discord.
Painel Components V2 (discord.py 2.6+), filas texto/call, canais privados,
timer anti-skip, anti-repetição e gambiarra GitHub Actions infinito.
REMOVIDO (não implementar): denunciar, idioma, bloquear.
"""
import asyncio
import os
import re
import subprocess
import time
import discord
from discord import app_commands, ui
from discord.components import MediaGalleryItem

import config
import db

db.init_db()

intents = discord.Intents.default()
intents.guilds = True
intents.guild_messages = True
intents.voice_states = True

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

BANNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "banner.png")

fila_texto: set[int] = set()
fila_call: set[int] = set()
cooldowns: dict[int, float] = {}
matches_ativos: dict[int, dict] = {}  # text_channel_id -> info
fila_lock = asyncio.Lock()
_last_click: dict[tuple[int, str], float] = {}
_last_ephemeral: dict[int, dict] = {}
_ui_locks: dict[int, asyncio.Lock] = {}
RESTAURADO = False
PERSIST_STARTED = False


def _get_ui_lock(user_id: int) -> asyncio.Lock:
    lock = _ui_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _ui_locks[user_id] = lock
    if len(_ui_locks) > 2000:
        for uid, candidate in list(_ui_locks.items()):
            if not candidate.locked() and uid != user_id:
                _ui_locks.pop(uid, None)
    return lock


def _debounce(user_id: int, key: str, window: float = 3.0) -> bool:
    """Retorna True se o clique deve ser ignorado (muito rápido/repetido)."""
    now = time.monotonic()
    k = (user_id, key)
    last = _last_click.get(k)
    _last_click[k] = now
    # limpeza oportunista
    if len(_last_click) > 2000:
        cutoff = now - 60
        for kk, ts in list(_last_click.items()):
            if ts < cutoff:
                _last_click.pop(kk, None)
    if last is not None and (now - last) < window:
        return True
    return False


async def _silent_ack(interaction: discord.Interaction):
    """Reconhece a interação sem mostrar mensagem nova.

    IMPORTANTE: em interações de componente, defer() sem thinking
    aponta para a MENSAGEM DO PAINEL. Nunca chamar
    delete_original_response() depois disso, senão apaga o painel.
    """
    try:
        if not interaction.response.is_done():
            # Em discord.py 2.6+, defer() sem thinking em componente envia DEFERRED_UPDATE_MESSAGE.
            await interaction.response.defer()
            return
    except Exception:
        pass
    # fallback: thinking=True cria uma NOVA mensagem (type 5), segura para deletar.
    try:
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)
            await interaction.delete_original_response()
        else:
            msg = await interaction.followup.send("ok", ephemeral=True, wait=True)
            await msg.delete()
    except Exception:
        # último recurso: não responder com delete_original_response() aqui.
        pass


async def _status_exists(entry: dict) -> bool:
    ix, mid, kind = entry["ix"], entry["mid"], entry["kind"]
    try:
        if kind == "original":
            await ix.fetch_original_response()
        else:
            await ix.followup.fetch_message(mid)
        return True
    except Exception:
        return False


async def _status_destroy(entry: dict) -> bool:
    """Apaga a mensagem de status. True somente se ela realmente sumiu."""
    ix, mid, kind = entry["ix"], entry["mid"], entry["kind"]
    if kind == "original":
        # Mensagem criada via response.send_message: só a rota @original alcança
        # (delete por ID numérico devolve 404 mesmo com a mensagem viva).
        try:
            await ix.delete_original_response()
            return True
        except discord.NotFound:
            return True
        except Exception:
            pass
        try:
            await ix.followup.delete_message(mid)
            return True
        except discord.NotFound:
            return True
        except Exception:
            pass
        return not await _status_exists(entry)
    # followup: só por ID. NUNCA tocar o @original deste ix — em clique de botão
    # reconhecido com defer() sem thinking, o @original é a mensagem do PAINEL.
    try:
        await ix.followup.delete_message(mid)
        return True
    except discord.NotFound:
        return True
    except Exception:
        return not await _status_exists(entry)


def _status_components(content: str) -> ui.LayoutView:
    """Render every queue/status reply as a Components V2 card."""
    layout = ui.LayoutView(timeout=None)
    card = ui.Container(accent_color=config.ACCENT_COLOR)
    card.add_item(ui.TextDisplay(f"### {content or ''}"))
    layout.add_item(card)
    return layout


EPHEMERAL_TTL = 14


async def _delete_ephemeral(entry: dict):
    try:
        if entry["kind"] == "original":
            await entry["ix"].delete_original_response()
        else:
            await entry["ix"].followup.delete_message(entry["mid"])
    except discord.NotFound:
        pass
    except Exception as e:
        print(f"[ui] não foi possível apagar a resposta efêmera: {e}", flush=True)


async def _expire_ephemeral(uid: int, entry: dict):
    await asyncio.sleep(EPHEMERAL_TTL)
    await _delete_ephemeral(entry)
    if _last_ephemeral.get(uid) is entry:
        _last_ephemeral.pop(uid, None)


def _schedule_ephemeral_expiry(uid: int, entry: dict):
    asyncio.create_task(_expire_ephemeral(uid, entry))


async def _replace_ephemeral(interaction: discord.Interaction, content: str = None, *, embed=None, view=None, delete_after: int = 14):
    """Mantém só uma resposta efêmera por usuário; apaga em 14s ou ao substituí-la."""
    uid = interaction.user.id
    content = (content or "").rstrip().rstrip(".")
    status_view = _status_components(str(content or ""))
    async with _get_ui_lock(uid):
        previous = _last_ephemeral.get(uid)
        if previous is not None:
            await _delete_ephemeral(previous)
            if _last_ephemeral.get(uid) is previous:
                _last_ephemeral.pop(uid, None)
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(view=status_view, ephemeral=True)
                msg = await interaction.original_response()
                kind = "original"
            else:
                msg = await interaction.followup.send(view=status_view, ephemeral=True, wait=True)
                kind = "followup"
            entry = {"ix": interaction, "mid": msg.id, "kind": kind}
            _last_ephemeral[uid] = entry
        except Exception as e:
            print(f"[ui] falha ao enviar mensagem efêmera: {e}", flush=True)

GENEROS = [
    "homem",
    "mulher",
    "homem trans",
    "mulher trans",
    "não-binário",
    "agênero",
    "gênero fluido",
]

PROCURANDO = list(GENEROS)

GENERO_EMOJI = {
    "homem": "👦",
    "mulher": "👩",
    "homem trans": "👦",
    "mulher trans": "👩",
    "não-binário": "🧑",
    "agênero": "⚪",
    "gênero fluido": "🌈",
}


def genero_emoji(genero: str) -> str:
    return GENERO_EMOJI.get(_normaliza_genero(genero), "🧑")


# Mapeamento de preferência -> gêneros aceitos (inclui equivalências respeitosas).
# "homens" inclui homem cis e homem trans; "mulheres" inclui mulher cis e mulher trans.
PROCURANDO_MATCH = {
    "homens": {"homem", "homem trans"},
    "mulheres": {"mulher", "mulher trans"},
    "pessoas não-binárias": {"não-binário"},
    "pessoas agênero": {"agênero"},
    "pessoas de gênero fluido": {"gênero fluido"},
    "todo mundo": {"homem", "mulher", "homem trans", "mulher trans", "não-binário", "agênero", "gênero fluido"},
    # compatibilidade com valores antigos
    "Todos": {"homem", "mulher", "homem trans", "mulher trans", "não-binário", "agênero", "gênero fluido",
              "Masculino", "Feminino", "Não-binário"},
    "Masculino": {"homem", "homem trans", "Masculino"},
    "Feminino": {"mulher", "mulher trans", "Feminino"},
    "Não-binário": {"não-binário", "Não-binário"},
}

FAIXAS_ETARIAS = [
    ("18-20", 18, 20),
    ("21-25", 21, 25),
    ("26-30", 26, 30),
    ("31-35", 31, 35),
    ("36-40", 36, 40),
    ("41-45", 41, 45),
    ("46-55", 46, 55),
    ("56+", 56, 120),
    ("18+ (qualquer)", 18, 120),
]


def sanitize_nome(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9À-ÿ ]", "", s or "user").strip()
    return (s[:20] or "user")


def _procurando_lista(valor) -> list[str]:
    """Aceita string (novo formato csv ou valor antigo) e retorna lista normalizada."""
    if valor is None:
        return []
    if isinstance(valor, list):
        return [str(v).strip() for v in valor if str(v).strip()]
    s = str(valor).strip()
    if not s:
        return []
    # suporta csv ("homens,mulheres") e valor único antigo ("Masculino")
    return [p.strip() for p in s.split(",") if p.strip()]


def _genero_aceito_por(preferencias: list[str], genero_alvo: str) -> bool:
    """True se as preferências incluem o gênero alvo (com mapeamento respeitoso)."""
    if not preferencias:
        return False
    genero_alvo_norm = (genero_alvo or "").strip()
    for pref in preferencias:
        pref_norm = pref.strip()
        if pref_norm == "todo mundo" or pref_norm == "Todos":
            return True
        allowed = PROCURANDO_MATCH.get(pref_norm)
        if allowed is not None:
            if genero_alvo_norm in allowed:
                return True
        else:
            # fallback: comparação direta (retrocompatibilidade)
            if pref_norm == genero_alvo_norm:
                return True
    return False




def perfil_completo(p: dict | None) -> bool:
    if not p:
        return False
    try:
        idade = int(p.get("idade"))
        idade_min = int(p.get("idade_min"))
        idade_max = int(p.get("idade_max"))
    except (TypeError, ValueError):
        return False
    if not (14 <= idade <= 30 and 14 <= idade_min <= idade_max <= 30):
        return False
    if not _normaliza_genero(p.get("genero")):
        return False
    return bool(_normaliza_procurando_lista(p.get("procurando")))


def compativel(a: dict, b: dict) -> bool:
    try:
        if not (int(a["idade_min"]) <= int(b["idade"]) <= int(a["idade_max"])):
            return False
        if not (int(b["idade_min"]) <= int(a["idade"]) <= int(b["idade_max"])):
            return False
    except Exception:
        return False

    a_proc = _procurando_lista(a.get("procurando"))
    b_proc = _procurando_lista(b.get("procurando"))
    a_genero = a.get("genero")
    b_genero = b.get("genero")

    # compatibilidade mútua: A quer conhecer o gênero de B e B quer conhecer o gênero de A.
    if not _genero_aceito_por(a_proc, b_genero):
        return False
    if not _genero_aceito_por(b_proc, a_genero):
        return False
    return True


def perfil_texto(p: dict) -> str:
    faixa = _faixa_label(p.get("idade_min"), p.get("idade_max"))
    nome = (p.get("nome") or "").strip()
    titulo = f"**{nome}**, {p.get('idade','?')} anos" if nome else f"**{p.get('idade','?')} anos**"
    proc = ", ".join(_normaliza_procurando_lista(p.get("procurando"))) or "-"
    genero = _normaliza_genero(p.get("genero")) or "-"
    return (
        f"{titulo}\n"
        f"gênero: {genero}\n"
        f"procura: {proc} (faixa {faixa})"
    )


def perfil_bonito(p: dict) -> tuple[str, str]:
    """Retorna (linha do nome com emoji, linha de detalhe) para o embed do match."""
    nome = (p.get("nome") or "").strip() or "usuário"
    idade = p.get("idade", "?")
    genero = _normaliza_genero(p.get("genero")) or "-"
    return f"{genero_emoji(genero)} **{nome}**", f"{idade} anos • {genero}"


def _faixa_label(idade_min, idade_max) -> str:
    try:
        mn, mx = int(idade_min), int(idade_max)
    except Exception:
        return "-"
    for label, a, b in FAIXAS_ETARIAS:
        if (a, b) == (mn, mx):
            return label
    return f"{mn}-{mx}"


def _faixa_value(idade_min, idade_max) -> str | None:
    try:
        mn, mx = int(idade_min), int(idade_max)
    except Exception:
        return None
    for label, a, b in FAIXAS_ETARIAS:
        if (a, b) == (mn, mx):
            return label
    return "__custom__"


def usuario_em_match(uid: int) -> int | None:
    """Retorna o channel_id do match ativo do usuário, se houver."""
    for ch_id, info in matches_ativos.items():
        if uid in (info.get("u1"), info.get("u2")):
            return ch_id
    return None


# ---------- perfil (1 formulário) ----------
# faixas antigas (compat de exibição para perfis já salvos)
FAIXAS = [
    ("14-17", 14, 17),
    ("18-20", 18, 20),
    ("18-24", 18, 24),
    ("21-25", 21, 25),
    ("25-30+", 25, 99),
    ("18-30+", 18, 99),
    ("14+ (qualquer)", 14, 99),
]

FAIXAS_ETARIAS = [
    ("18-20", 18, 20),
    ("21-25", 21, 25),
    ("26-30", 26, 30),
    ("31-35", 31, 35),
    ("36-40", 36, 40),
    ("41-45", 41, 45),
    ("46-55", 46, 55),
    ("56+", 56, 120),
    ("18+ (qualquer)", 18, 120),
]

_GENERO_OLD = {
    "Masculino": "homem",
    "Feminino": "mulher",
    "Não-binário": "não-binário",
}
_SEX_OLD = {
    "Hétero": "hétero",
    "Gay": "gay",
    "Lésbica": "lésbica",
    "Bissexual": "bi",
    "Pansexual": "pan",
    "Assexual": "assexual",
    "Demissexual": "demissexual",
    "Questionando": "tô descobrindo",
    "Queer": "queer",
}
_PROC_OLD = {
    "Todos": "todo mundo",
    "Masculino": "homens",
    "Feminino": "mulheres",
    "Não-binário": "pessoas não-binárias",
}


def _normaliza_genero(v):
    v = (v or "").strip()
    return _GENERO_OLD.get(v, v)


def _normaliza_sex(v):
    v = (v or "").strip()
    return _SEX_OLD.get(v, v)


def _normaliza_procurando_lista(valor):
    vals = _procurando_lista(valor)
    out = []
    for v in vals:
        out.append(_PROC_OLD.get(v, v))
    seen = set()
    res = []
    for v in out:
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


def _faixa_label(idade_min, idade_max) -> str:
    try:
        mn, mx = int(idade_min), int(idade_max)
    except Exception:
        return "-"
    for label, a, b in FAIXAS:
        if (a, b) == (mn, mx):
            return label
    for label, a, b in FAIXAS_ETARIAS:
        if (a, b) == (mn, mx):
            return label
    if mx >= 99:
        return f"{mn}+"
    return f"{mn}-{mx}"


def _age_select_options(default_value, *, min_age=14, max_age=30):
    """Opções de idade (rolável)."""
    opts = []
    try:
        dv = int(default_value) if default_value not in (None, "", 0) else None
    except (TypeError, ValueError):
        dv = None
    for i in range(min_age, max_age + 1):
        opts.append(discord.SelectOption(label=str(i), value=str(i), default=(dv == i)))
    return opts


class PerfilModal(ui.Modal, title="seu perfil"):
    def __init__(self, user_id: int):
        super().__init__()
        p = db.get_profile(user_id) or {}

        # 1) gênero — Label (em cima) = nome curto; placeholder (dentro) = dica de toque.
        genero_atual = _normaliza_genero(p.get("genero"))
        genero_opts = [
            discord.SelectOption(label=g, value=g, default=(genero_atual == g))
            for g in GENEROS
        ]
        self.genero = ui.Select(
            placeholder="toque pra selecionar seu gênero",
            options=genero_opts,
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(ui.Label(text="seu gênero", component=self.genero))

        # 2) quem procura: pode marcar vários gêneros, mas pelo menos um é obrigatório.
        procurando_atual = _normaliza_procurando_lista(p.get("procurando"))
        procurando_opts = [
            discord.SelectOption(label=g, value=g, default=(g in procurando_atual))
            for g in GENEROS
        ]
        self.procurando = ui.Select(
            placeholder="toque pra selecionar o gênero que você procura",
            options=procurando_opts,
            min_values=1,
            max_values=len(GENEROS),
            required=True,
        )
        self.add_item(ui.Label(text="quem você procura", component=self.procurando))

        # 3) sua idade
        self.idade = ui.Select(
            placeholder="toque pra selecionar sua idade",
            options=_age_select_options(p.get("idade"), min_age=14, max_age=30),
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(ui.Label(text="sua idade", component=self.idade))

        # 4) idade mínima
        self.idade_min = ui.Select(
            placeholder="toque pra selecionar",
            options=_age_select_options(p.get("idade_min"), min_age=14, max_age=30),
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(ui.Label(text="idade mínima de quem você procura", component=self.idade_min))

        # 5) idade máxima
        self.idade_max = ui.Select(
            placeholder="toque pra selecionar",
            options=_age_select_options(p.get("idade_max"), min_age=14, max_age=30),
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(ui.Label(text="idade máxima de quem você procura", component=self.idade_max))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            idade = int(self.idade.values[0])
            idade_min = int(self.idade_min.values[0])
            idade_max = int(self.idade_max.values[0])
        except (ValueError, IndexError):
            await _replace_ephemeral(interaction, "algo deu errado. tenta de novo.", delete_after=8)
            return

        if idade < 14 or idade > 30:
            await _replace_ephemeral(interaction, "sua idade precisa ser entre 14 e 30.", delete_after=8)
            return
        if idade_min < 14 or idade_max > 30:
            await _replace_ephemeral(interaction, "a faixa de idade precisa ser entre 14 e 30.", delete_after=8)
            return
        if idade_min > idade_max:
            await _replace_ephemeral(interaction, "a idade mínima não pode ser maior que a máxima.", delete_after=8)
            return

        genero = self.genero.values[0]
        procurando = ",".join(self.procurando.values)

        db.save_profile(
            interaction.user.id,
            idade=idade,
            idade_min=idade_min,
            idade_max=idade_max,
            genero=genero,
            procurando=procurando,
        )

        await _replace_ephemeral(
            interaction,
            "perfil pronto. agora é só entrar na fila.",
            delete_after=10,
        )


# ---------- painel principal (Components V2) ----------
class PainelRow1(ui.ActionRow):
    @ui.button(
        label="💬 fila de texto",
        custom_id="btn_fila_texto",
        style=discord.ButtonStyle.success,
    )
    async def fila_texto_btn(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "fila_texto"):
            await _silent_ack(interaction)
            return
        await toggle_fila(interaction, "texto")

    @ui.button(
        label="🎧 fila de call",
        custom_id="btn_fila_call",
        style=discord.ButtonStyle.success,
    )
    async def fila_call_btn(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "fila_call"):
            await _silent_ack(interaction)
            return
        await toggle_fila(interaction, "call")


class PainelRow2(ui.ActionRow):
    @ui.button(
        label="⚙️ editar perfil",
        custom_id="btn_perfil",
        style=discord.ButtonStyle.primary,
    )
    async def perfil_btn(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "perfil"):
            await _silent_ack(interaction)
            return
        try:
            await interaction.response.send_modal(PerfilModal(interaction.user.id))
        except Exception as e:
            print(f"[perfil] erro ao abrir modal: {e}", flush=True)
            try:
                if not interaction.response.is_done():
                    await _replace_ephemeral(interaction, "não consegui abrir o perfil agora. tenta de novo.", delete_after=8)
            except Exception:
                pass

    @ui.button(
        label="🚪 sair das filas",
        custom_id="btn_sair",
        style=discord.ButtonStyle.danger,
    )
    async def sair_btn(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "sair"):
            await _silent_ack(interaction)
            return
        async with fila_lock:
            estava_texto = interaction.user.id in fila_texto
            estava_call = interaction.user.id in fila_call
            fila_texto.discard(interaction.user.id)
            fila_call.discard(interaction.user.id)
            db.fila_remove_user(interaction.user.id)

        if estava_texto or estava_call:
            partes = []
            if estava_texto:
                partes.append("texto")
            if estava_call:
                partes.append("call")
            await _replace_ephemeral(
                interaction,
                f"você saiu da fila de {' e '.join(partes)}.",
                delete_after=8,
            )
        else:
            await _replace_ephemeral(
                interaction,
                "você não tava em nenhuma fila.",
                delete_after=6,
            )


class PainelView(ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        container = ui.Container(accent_color=config.ACCENT_COLOR)
        container.add_item(
            ui.TextDisplay(
                "## **Seja bem-vindo ao iTinder**\nEstá se sentindo carente? Entre na fila e encontre alguém para conversar"
            )
        )
        container.add_item(PainelRow1())
        container.add_item(PainelRow2())
        self.add_item(container)


# ---------- Lógica de fila/match ----------
async def toggle_fila(interaction: discord.Interaction, tipo: str):
    """Alterna a participação na fila do tipo pedido (texto/call)."""
    uid = interaction.user.id
    fila = fila_texto if tipo == "texto" else fila_call
    nome_fila = "texto" if tipo == "texto" else "call"

    match_info = None  # (outro_member, p_self, p_outro)

    async with fila_lock:
        # Bloqueia quem já está em um match ativo.
        canal_match = usuario_em_match(uid)
        if canal_match is not None:
            await _replace_ephemeral(
                interaction,
                "você já tá conversando com alguém. encerra a conversa pra entrar na fila.",
                delete_after=10,
            )
            return

        # Já está na fila: só o botão "sair das filas" (vermelho) tira.
        if uid in fila:
            await _replace_ephemeral(
                interaction,
                f"você já tá na fila de **{nome_fila}**.",
                delete_after=8,
            )
            return

        # Entrando na fila: checa cooldown e perfil.
        agora = asyncio.get_event_loop().time()
        restante = cooldowns.get(uid, 0) - agora
        if restante > 0:
            segundos = int(restante) + 1
            await _replace_ephemeral(
                interaction,
                f"espera {segundos}s pra entrar de novo.",
                delete_after=8,
            )
            return

        p = db.get_profile(uid)
        if not perfil_completo(p):
            await _replace_ephemeral(
                interaction,
                "configure seu perfil antes de continuar.",
                delete_after=12,
            )
            return

        # Procura alguém compatível na mesma fila.
        for outro_id in list(fila):
            if outro_id == uid:
                continue
            if usuario_em_match(outro_id) is not None:
                # Defesa: não casa com quem já está em match ativo.
                fila.discard(outro_id)
                db.fila_remove(tipo, outro_id)
                continue
            outro_p = db.get_profile(outro_id)
            if not outro_p or not perfil_completo(outro_p):
                continue
            if not compativel(p, outro_p):
                continue

            # MATCH encontrado: resolve o membro e reserva.
            outro = interaction.guild.get_member(outro_id) if interaction.guild else None
            if outro is None and interaction.guild is not None:
                try:
                    outro = await interaction.guild.fetch_member(outro_id)
                except Exception:
                    outro = None
            if outro is None:
                fila.discard(outro_id)
                db.fila_remove(tipo, outro_id)
                continue

            # Remove ambos das duas filas para evitar dois matches simultâneos.
            fila_texto.discard(uid)
            fila_call.discard(uid)
            fila_texto.discard(outro_id)
            fila_call.discard(outro_id)
            db.fila_remove_user(uid)
            db.fila_remove_user(outro_id)
            db.record_match(uid, outro_id)
            match_info = (outro, p, outro_p)
            break

        if match_info is None:
            # Ninguém compatível agora: entra na fila.
            fila.add(uid)
            db.fila_add(tipo, uid)
            await _replace_ephemeral(
                interaction,
                f"você entrou na fila de **{nome_fila}**.",
                delete_after=10,
            )
            return

    # Fora do lock: cria o match (chamadas de API podem demorar).
    outro, p, outro_p = match_info
    nome_outro = (outro_p.get("nome") or getattr(outro, "display_name", "alguém")).strip()
    await _replace_ephemeral(
        interaction,
        f"match com **{nome_outro}**. abre o canal privado.",
        delete_after=15,
    )
    try:
        await criar_match(interaction.guild, interaction.user, outro, p, outro_p, tipo)
    except Exception as e:
        print(f"[match] erro ao criar match: {e}", flush=True)
        try:
            await _replace_ephemeral(
                interaction,
                "deu erro ao criar o canal do match. tenta de novo.",
                delete_after=15,
            )
        except Exception:
            pass


async def criar_match(
    guild: discord.Guild,
    u1: discord.Member,
    u2: discord.Member,
    p1: dict,
    p2: dict,
    tipo: str,
):
    categoria = discord.utils.get(guild.categories, name="💞 Matches Ativos")
    if categoria is None:
        categoria = await guild.create_category("💞 Matches Ativos")

    n1 = (p1.get("nome") or getattr(u1, "display_name", "user")).strip()
    n2 = (p2.get("nome") or getattr(u2, "display_name", "user")).strip()
    base_nome = f"{sanitize_nome(n1)} ᰔ {sanitize_nome(n2)}"

    # Preenche o nome do perfil com o display_name do Discord (evita "desconhecido").
    p1 = dict(p1) if p1 else {}
    p2 = dict(p2) if p2 else {}
    if not (p1.get("nome") or "").strip():
        p1["nome"] = getattr(u1, "display_name", "") or "usuário"
    if not (p2.get("nome") or "").strip():
        p2["nome"] = getattr(u2, "display_name", "") or "usuário"

    # @everyone escondido; os dois só enxergam. Texto: escrevem. Call: só falam no voice.
    if tipo == "call":
        user_perms = discord.PermissionOverwrite(
            view_channel=True, connect=True, speak=True, send_messages=False
        )
    else:
        user_perms = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, connect=True, speak=True
        )
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        u1: user_perms,
        u2: user_perms,
        guild.me: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            manage_channels=True,
            manage_messages=True,
            move_members=True,
        ),
    }

    # Nome com ᰔ; se o Discord rejeitar (ex.: espaço), cai pra hífen.
    nome_canal = base_nome[:90]
    try:
        canal_texto = await guild.create_text_channel(
            nome_canal,
            category=categoria,
            overwrites=overwrites,
            topic=f"Match {n1} & {n2}",
        )
    except discord.HTTPException:
        nome_canal = base_nome.replace(" ", "-")[:90]
        canal_texto = await guild.create_text_channel(
            nome_canal,
            category=categoria,
            overwrites=overwrites,
            topic=f"Match {n1} & {n2}",
        )

    canal_voz = None
    if tipo == "call":
        try:
            canal_voz = await guild.create_voice_channel(
                nome_canal,
                category=categoria,
                overwrites=overwrites,
            )
        except discord.HTTPException:
            canal_voz = await guild.create_voice_channel(
                nome_canal.replace(" ", "-")[:90],
                category=categoria,
                overwrites=overwrites,
            )
        for u in (u1, u2):
            if u.voice and u.voice.channel:
                try:
                    await u.move_to(canal_voz)
                except discord.Forbidden:
                    pass
                except Exception:
                    pass

    duracao = config.MATCH_TIMER_TEXTO if tipo == "texto" else config.MATCH_TIMER_CALL
    started_at = time.time()
    matches_ativos[canal_texto.id] = {
        "u1": u1.id,
        "u2": u2.id,
        "voz": canal_voz.id if canal_voz else None,
        "tipo": tipo,
        "duracao": duracao,
        "started_at": started_at,
        "confirmacoes": set(),
        "tick": asyncio.Event(),
    }
    try:
        db.open_session(
            canal_texto.id,
            canal_voz.id if canal_voz else None,
            u1.id,
            u2.id,
            tipo,
            started_at,
            duracao,
        )
    except Exception as e:
        print(f"[db] erro ao abrir sessao: {e}", flush=True)
    asyncio.create_task(_persist_now())

    timer_min = max(1, duracao // 60)
    _, n1_det = perfil_bonito(p1)
    _, n2_det = perfil_bonito(p2)
    emoji1 = genero_emoji(_normaliza_genero(p1.get("genero")) or "-")
    emoji2 = genero_emoji(_normaliza_genero(p2.get("genero")) or "-")
    duracao_txt = "1 hora" if tipo == "call" else f"{timer_min} minutos"
    # card Components V2: menções DENTRO do card (nos nomes), sem ping separado
    com_banner = os.path.exists(BANNER)
    await canal_texto.send(
        view=MatchView(
            f"{emoji1} <@{u1.id}> • {n1_det}",
            f"{emoji2} <@{u2.id}> • {n2_det}",
            duracao_txt,
            com_banner=com_banner,
        ),
        **({"file": discord.File(BANNER)} if com_banner else {}),
    )
    asyncio.create_task(timer_match(canal_texto))


async def timer_match(canal_texto: discord.TextChannel):
    info = matches_ativos.get(canal_texto.id)
    if not info:
        return
    end_at = info["started_at"] + info["duracao"]

    def _mencoes():
        g = canal_texto.guild
        m1 = g.get_member(info["u1"])
        m2 = g.get_member(info["u2"])
        return (
            f"{(m1.mention if m1 else f'<@{info['u1']}>')} "
            f"{(m2.mention if m2 else f'<@{info['u2']}>')}"
        )

    while True:
        if matches_ativos.get(canal_texto.id) != info:
            return
        restante = end_at - time.time()
        if restante <= 0:
            break
        info["confirmacoes"] = set()
        info["tick"].clear()

        # fase 1: espera quase todo o tempo
        try:
            await asyncio.wait_for(info["tick"].wait(), timeout=max(1, restante - 60))
        except asyncio.TimeoutError:
            pass
        else:
            return  # encerramento antecipado (tick disparado)
        if matches_ativos.get(canal_texto.id) != info:
            return

        # fase 2: aviso de ~1 minuto (menções dentro do card)
        info["confirmacoes"] = set()
        aviso_msg = None
        try:
            aviso_msg = await canal_texto.send(
                view=montar_aviso(info, canal_texto.guild)
            )
        except Exception as e:
            print(f"[timer] erro ao enviar aviso: {e}", flush=True)

        try:
            await asyncio.wait_for(
                info["tick"].wait(), timeout=max(0.1, min(60, end_at - time.time()))
            )
        except asyncio.TimeoutError:
            break  # tempo esgotado
        # ambos confirmaram -> estende tudo de novo e reinicia o ciclo
        for m in (aviso_msg,):
            if m:
                try:
                    await m.delete()
                except Exception:
                    pass
        try:
            await canal_texto.send(
                "✅ Conversa estendida! Os dois confirmaram — o tempo recomeçou."
            )
        except Exception:
            pass
        end_at = time.time() + info["duracao"]
        continue

    # fim de jogo
    try:
        await canal_texto.send("tempo acabou. encerrando o chat.")
    except Exception:
        pass
    await asyncio.sleep(3)
    await encerrar_match(canal_texto, motivo="tempo acabou", ja_avisou=True)


async def encerrar_match(canal, motivo="encerrada", ja_avisou=False):
    if canal is None:
        return
    cid = getattr(canal, "id", None)
    info = matches_ativos.get(cid)
    if info is None:
        return  # canal não é um match rastreado: não apaga
    tick = info.get("tick")
    if tick:
        try:
            tick.set()
        except Exception:
            pass
    agora = asyncio.get_event_loop().time()
    for uid in (info.get("u1"), info.get("u2")):
        if uid:
            cooldowns[uid] = agora + config.COOLDOWN_SECONDS
    matches_ativos.pop(cid, None)
    try:
        db.end_session(cid)
    except Exception:
        pass
    asyncio.create_task(_persist_now())

    if not ja_avisou:
        try:
            await canal.send(f"conversa {motivo}. apagando o canal em instantes.")
            await asyncio.sleep(2)
        except Exception:
            pass

    # Deleta canal de voz primeiro.
    if info and info.get("voz"):
        voz = canal.guild.get_channel(info["voz"]) if getattr(canal, "guild", None) else None
        if voz:
            try:
                await voz.delete()
            except Exception:
                pass

    try:
        await canal.delete()
    except Exception:
        pass


# ---------- Persistência e restauração de matches (sobrevive ao reinicio) ----------
REPO_PUSH_URL = None


def _init_repo_push():
    global REPO_PUSH_URL
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPOSITORY")
    if token and repo:
        REPO_PUSH_URL = f"https://x-access-token:{token}@github.com/{repo}.git"


def _git_push_db():
    """Empurra o arquivo do banco pro repo (armazenamento que sobrevive ao runner)."""
    if not REPO_PUSH_URL:
        return
    try:
        db_path = os.getenv("DB_PATH", "tinder.db")
        if not os.path.exists(db_path):
            return
        cwd = os.getcwd()
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            db.cleanup_sessions(days=7)
        except Exception:
            pass
        subprocess.run(["git", "config", "user.email", "bot@local"], cwd=cwd, capture_output=True, env=env)
        subprocess.run(["git", "config", "user.name", "bot"], cwd=cwd, capture_output=True, env=env)
        subprocess.run(["git", "add", "-f", db_path], cwd=cwd, capture_output=True, env=env)
        res = subprocess.run(["git", "commit", "-m", "chore: persist db"], cwd=cwd, capture_output=True, env=env)
        if res.returncode != 0:
            return  # nada mudou
        # empurra via URL com token em argumento (nao salva no .git/config)
        subprocess.run(["git", "push", REPO_PUSH_URL, "HEAD:main"], cwd=cwd, capture_output=True, env=env)
    except Exception:
        pass


async def _persist_now():
    try:
        await asyncio.to_thread(_git_push_db)
    except Exception:
        pass


async def _persist_db_task():
    while True:
        await asyncio.sleep(120)
        await _persist_now()


async def restaurar_matches(guild: discord.Guild):
    # 1) reanexa sessoes abertas do banco
    for s in db.list_open_sessions():
        cid = int(s["channel_id"])
        ch = guild.get_channel(cid)
        if ch is None:
            try:
                db.end_session(cid)
            except Exception:
                pass
            continue
        matches_ativos[cid] = {
            "u1": int(s["u1"]),
            "u2": int(s["u2"]),
            "voz": int(s["voice_id"]) if s["voice_id"] else None,
            "tipo": s["tipo"],
            "duracao": int(s["duration"]),
            "started_at": float(s["started_at"]),
            "confirmacoes": set(),
            "tick": asyncio.Event(),
        }
        asyncio.create_task(timer_match(ch))
    # 2) fecha canais orfaos (sem sessao) na categoria de matches
    cat = discord.utils.get(guild.categories, name="💞 Matches Ativos")
    if cat:
        for ch in list(cat.text_channels):
            if ch.id in matches_ativos:
                continue
            for v in list(cat.voice_channels):
                if v.name == ch.name:
                    try:
                        await v.delete()
                    except Exception:
                        pass
            try:
                await ch.delete()
            except Exception:
                pass


# ---------- Match: card Components V2 (padrao do painel) ----------
class EncerrarRow(ui.ActionRow):
    @ui.button(label="encerrar", custom_id="btn_encerrar", style=discord.ButtonStyle.danger)
    async def encerrar(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "encerrar", window=3.0):
            await _silent_ack(interaction)
            return
        ch = interaction.channel
        info = matches_ativos.get(getattr(ch, "id", None))
        if info and (time.time() - info.get("started_at", 0)) < 30:
            await _replace_ephemeral(
                interaction,
                "você só pode encerrar a conversa depois de 30 segundos.",
                delete_after=8,
            )
            return
        await _replace_ephemeral(interaction, "encerrando...", delete_after=5)
        await encerrar_match(interaction.channel, motivo="encerrada por alguém do match")


class ContinuarRow(ui.ActionRow):
    @ui.button(label="continuar", custom_id="btn_continuar", style=discord.ButtonStyle.success)
    async def continuar(self, interaction: discord.Interaction, button: ui.Button):
        ch = interaction.channel
        info = matches_ativos.get(getattr(ch, "id", None)) if ch else None
        if not info or interaction.user.id not in (info.get("u1"), info.get("u2")):
            await _silent_ack(interaction)
            return
        # já confirmou: só acena (check verde), não repete a mensagem
        if interaction.user.id in info["confirmacoes"]:
            try:
                if not interaction.response.is_done():
                    await interaction.response.defer()
            except Exception:
                pass
            return
        info["confirmacoes"].add(interaction.user.id)
        try:
            if not interaction.response.is_done():
                await interaction.response.defer()
        except Exception:
            pass
        # atualiza o card: quem confirmou vira ✅ (sem menção)
        try:
            await interaction.message.edit(
                view=montar_aviso(info, getattr(interaction, "guild", None))
            )
        except Exception:
            pass
        if len(info["confirmacoes"]) >= 2:
            tick = info.get("tick")
            if tick:
                try:
                    tick.set()
                except Exception:
                    pass
            try:
                await interaction.followup.send("os dois confirmaram! estendendo a conversa.", ephemeral=True)
            except Exception:
                pass
        else:
            try:
                await interaction.followup.send("você confirmou! falta o outro confirmar.", ephemeral=True)
            except Exception:
                pass


class MatchView(ui.LayoutView):
    def __init__(self, p1="", p2="", duracao="", com_banner=True):
        super().__init__(timeout=None)
        c = ui.Container(accent_color=config.ACCENT_COLOR)
        if com_banner:
            c.add_item(ui.MediaGallery(MediaGalleryItem("attachment://banner.png")))
        c.add_item(ui.TextDisplay(f"- {p1}\n- {p2}"))
        if duracao:
            c.add_item(ui.TextDisplay(f"*a conversa acaba em {duracao}*"))
        c.add_item(ui.Separator())
        c.add_item(EncerrarRow())
        self.add_item(c)


class AvisoView(ui.LayoutView):
    def __init__(self, linha1="", linha2="", duracao_txt="25 minutos"):
        super().__init__(timeout=None)
        c = ui.Container(accent_color=config.ACCENT_COLOR)
        c.add_item(ui.TextDisplay("## ⏰ Falta 1 minuto!"))
        c.add_item(ui.TextDisplay(
            "A conversa vai acabar em **1 minuto**.\n\n"
            f"se os dois clicarem em continuar podem conversar por mais {duracao_txt}."
        ))
        if linha1 and linha2:
            c.add_item(ui.TextDisplay(f"{linha1}\n{linha2}"))
        c.add_item(ui.Separator())
        c.add_item(ContinuarRow())
        self.add_item(c)


def montar_aviso(info: dict, guild) -> AvisoView:
    """Card do aviso: menção em quem falta confirmar, ✅ em quem já confirmou."""
    dur = int(info.get("duracao") or 1500)
    duracao_txt = "1 hora" if info.get("tipo") == "call" else f"{max(1, dur // 60)} minutos"
    linhas = []
    for key in ("u1", "u2"):
        uid = info.get(key)
        m = guild.get_member(uid) if (guild and uid) else None
        p = db.get_profile(uid) or {}
        nome = (p.get("nome") or "").strip() or (getattr(m, "display_name", "") or "") or "usuário"
        emoji = genero_emoji(_normaliza_genero(p.get("genero")) or "-")
        if uid in info.get("confirmacoes", set()):
            linhas.append(f"{emoji} **{nome}** • ✅")
        else:
            linhas.append(f"{emoji} <@{uid}> • ?")
    return AvisoView(linhas[0], linhas[1], duracao_txt)


@bot.event
async def on_ready():
    print(f"🔥 {bot.user} online! Servidores: {len(bot.guilds)}", flush=True)
    bot.add_view(PainelView())
    bot.add_view(MatchView(com_banner=False))
    bot.add_view(AvisoView())
    try:
        # Sincroniza a árvore vazia para remover o antigo slash /setup.
        await tree.sync()
        if config.GUILD_ID:
            guild_obj = discord.Object(id=int(config.GUILD_ID))
            tree.copy_global_to(guild=guild_obj)
            synced = await tree.sync(guild=guild_obj)
            print(f"Comandos sincronizados no guild {config.GUILD_ID}: {len(synced)}", flush=True)
        else:
            print("Comandos globais sincronizados: 0", flush=True)
    except Exception as e:
        print(f"[sync] erro: {e}", flush=True)

    # Restaura matches do banco (sobrevive ao reinicio do Actions) e persiste.
    global RESTAURADO, PERSIST_STARTED
    if not RESTAURADO:
        RESTAURADO = True
        try:
            fila_texto.clear()
            fila_texto.update(db.fila_load("texto"))
            fila_call.clear()
            fila_call.update(db.fila_load("call"))
            print(f"[fila] restauradas: texto={len(fila_texto)} call={len(fila_call)}", flush=True)
        except Exception as e:
            print(f"[fila] erro ao restaurar: {e}", flush=True)
        guild = None
        for g in bot.guilds:
            if config.GUILD_ID and str(g.id) == str(config.GUILD_ID):
                guild = g
                break
        if guild is None and bot.guilds:
            guild = bot.guilds[0]
        if guild:
            try:
                await restaurar_matches(guild)
            except Exception as e:
                print(f"[restore] erro: {e}", flush=True)
    _init_repo_push()
    if not PERSIST_STARTED:
        PERSIST_STARTED = True
        asyncio.create_task(_persist_db_task())



if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        raise SystemExit("DISCORD_TOKEN não definido!")
    bot.run(config.DISCORD_TOKEN)
