"""
Bot do Discord.
Painel Components V2 (discord.py 2.6+), filas texto/call, canais privados,
timer anti-skip, anti-repetição.
REMOVIDO (não implementar): denunciar, idioma, bloquear.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path

import discord
from discord import app_commands, ui
from discord.components import MediaGalleryItem

import config
import db
from antiflood import AntiFlood

db.init_db()

intents = discord.Intents.default()
intents.guilds = True
intents.guild_messages = True
intents.voice_states = True
intents.message_content = True  # necessário pra ler mensagens (filtro de links)

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

BANNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "banner.png")

# Nome exibido no Discord, montado em pedaços de propósito: a busca de código
# do GitHub indexa strings literais, e o dono não quer o bot encontrável lá.
# NÃO trocar por uma string literal.
NOME_BOT = "".join(("i", "T", "in", "der"))

fila_texto: set[int] = set()
fila_call: set[int] = set()
fila_origem: dict[int, int] = {}  # user_id -> guild_id de onde entrou na fila
cooldowns: dict[int, float] = {}
matches_ativos: dict[int, dict] = {}  # text_channel_id -> info (cross: 2 chaves -> mesmo info)
# Usuários com match RESERVADO cujo canal ainda está sendo criado (a API demora
# alguns segundos). Sem isso, nessa janela a pessoa não aparece em matches_ativos
# e outro caminho (clique/casamenteiro) consegue casá-la de novo -> 2 chats.
em_criacao: set[int] = set()
fila_lock = asyncio.Lock()
_last_click: dict[tuple[int, str], float] = {}
_last_ephemeral: dict[int, dict] = {}
_ui_locks: dict[int, asyncio.Lock] = {}
RESTAURADO = False
PERSIST_STARTED = False
MATCHMAKER_STARTED = False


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


def _status_components(content: str) -> ui.LayoutView:
    """Render every queue/status reply as a Components V2 card."""
    layout = ui.LayoutView(timeout=None)
    card = ui.Container(accent_color=config.ACCENT_COLOR)
    card.add_item(ui.TextDisplay(f"### {content or ''}"))
    layout.add_item(card)
    return layout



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


async def _replace_ephemeral(interaction: discord.Interaction, content: str = None):
    """Mantém só uma resposta efêmera por usuário (substitui a anterior)."""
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


def perfil_bonito(p: dict) -> tuple[str, str]:
    """Retorna (linha do nome com emoji, linha de detalhe) para o embed do match."""
    nome = (p.get("nome") or "").strip() or "usuário"
    idade = p.get("idade", "?")
    genero = _normaliza_genero(p.get("genero")) or "-"
    return f"{genero_emoji(genero)} **{nome}**", f"{idade} anos • {genero}"


def usuario_em_match(uid: int) -> int | None:
    """Retorna o channel_id do match ativo do usuário, se houver."""
    for ch_id, info in matches_ativos.items():
        if uid in (info.get("u1"), info.get("u2")):
            return ch_id
    return None


# ---------- perfil (1 formulário) ----------
_GENERO_OLD = {
    "Masculino": "homem",
    "Feminino": "mulher",
    "Não-binário": "não-binário",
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
            await _replace_ephemeral(interaction, "algo deu errado. tenta de novo.")
            return

        if idade < 14 or idade > 30:
            await _replace_ephemeral(interaction, "sua idade precisa ser entre 14 e 30.")
            return
        if idade_min < 14 or idade_max > 30:
            await _replace_ephemeral(interaction, "a faixa de idade precisa ser entre 14 e 30.")
            return
        if idade_min > idade_max:
            await _replace_ephemeral(interaction, "a idade mínima não pode ser maior que a máxima.")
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
        )
        # Se a pessoa já estava na fila, o perfil novo pode destravar um match
        # na hora (ex.: mudou gênero/faixa de idade) — sem precisar sair e voltar.
        asyncio.create_task(_casar_fila("texto"))
        asyncio.create_task(_casar_fila("call"))


# ---------- painel principal (Components V2) ----------
class PainelRow1(ui.ActionRow):
    @ui.button(
        label="💬 fila de texto",
        custom_id="btn_fila_texto",
        style=discord.ButtonStyle.success,
    )
    async def fila_texto_btn(self, interaction: discord.Interaction, button: ui.Button):
        # sem debounce: todo clique responde com o estado atual da fila
        await toggle_fila(interaction, "texto")

    @ui.button(
        label="🎧 fila de call",
        custom_id="btn_fila_call",
        style=discord.ButtonStyle.success,
    )
    async def fila_call_btn(self, interaction: discord.Interaction, button: ui.Button):
        # sem debounce: todo clique responde com o estado atual da fila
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
                    await _replace_ephemeral(interaction, "não consegui abrir o perfil agora. tenta de novo.")
            except Exception:
                pass

    @ui.button(
        label="🚪 sair das filas",
        custom_id="btn_sair",
        style=discord.ButtonStyle.danger,
    )
    async def sair_btn(self, interaction: discord.Interaction, button: ui.Button):
        async with fila_lock:
            estava_texto = interaction.user.id in fila_texto
            estava_call = interaction.user.id in fila_call
            fila_texto.discard(interaction.user.id)
            fila_call.discard(interaction.user.id)
            fila_origem.pop(interaction.user.id, None)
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
            )
        else:
            await _replace_ephemeral(
                interaction,
                "você não tava em nenhuma fila.",
            )


class PainelView(ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        container = ui.Container(accent_color=config.ACCENT_COLOR)
        container.add_item(
            ui.TextDisplay(
                f"## **Seja bem-vindo ao {NOME_BOT}**\n"
                + "Está se sentindo car"
                + "ente? Entre na fila e encontre alguém para conversar"
            )
        )
        container.add_item(PainelRow1())
        container.add_item(PainelRow2())
        self.add_item(container)


# ---------- Lógica de fila/match ----------
async def toggle_fila(interaction: discord.Interaction, tipo: str):
    """Alterna a participação na fila do tipo pedido (texto/call)."""
    # Responde ao Discord JÁ, antes de esperar o fila_lock: se a trava estiver
    # ocupada (ex.: varredura do casamenteiro) por mais de 3s, o Discord
    # mostrava "essa interação falhou" mesmo com o clique sendo processado.
    try:
        if not interaction.response.is_done():
            await interaction.response.defer()
    except Exception:
        pass
    uid = interaction.user.id
    fila = fila_texto if tipo == "texto" else fila_call
    nome_fila = "texto" if tipo == "texto" else "call"

    match_info = None  # (outro_member, p_self, p_outro)

    async with fila_lock:
        # Bloqueia quem já está em um match ativo OU com match sendo criado.
        canal_match = usuario_em_match(uid)
        if canal_match is not None or uid in em_criacao:
            await _replace_ephemeral(
                interaction,
                "você já tá conversando com alguém. encerra a conversa pra entrar na fila.",
            )
            return

        # Já está na fila: só o botão "sair das filas" (vermelho) tira.
        if uid in fila:
            await _replace_ephemeral(
                interaction,
                f"você já tá na fila de **{nome_fila}**.",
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
            )
            return

        p = db.get_profile(uid)
        if not perfil_completo(p):
            await _replace_ephemeral(
                interaction,
                "configure seu perfil antes de continuar.",
            )
            return

        # Procura alguém compatível: PRIMEIRO no mesmo server; se não tiver,
        # procura em outros servers (cross só pra texto — call não atravessa voz).
        gid = interaction.guild.id if interaction.guild else None
        candidatos = [c for c in fila if c != uid]
        # origem None = fila antiga (pré-atualização): trata como local, igual antes
        locais = [c for c in candidatos if fila_origem.get(c) in (gid, None)]
        de_fora = (
            [c for c in candidatos if fila_origem.get(c) not in (None, gid)]
            if tipo == "texto"
            else []
        )
        for outro_id in locais + de_fora:
            if outro_id in em_criacao:
                continue  # o match dessa pessoa já está sendo criado
            if usuario_em_match(outro_id) is not None:
                # Defesa: não casa com quem já está em match ativo.
                fila.discard(outro_id)
                fila_origem.pop(outro_id, None)
                db.fila_remove(tipo, outro_id)
                continue
            outro_p = db.get_profile(outro_id)
            if not outro_p or not perfil_completo(outro_p):
                continue
            if not compativel(p, outro_p):
                continue
            if db.has_matched(uid, outro_id):
                # esse par já deu match antes: só pode uma vez
                continue

            # MATCH encontrado: resolve o membro no server de ORIGEM dele.
            eh_cross = outro_id in de_fora
            guild_outro = (
                bot.get_guild(fila_origem.get(outro_id)) if eh_cross else interaction.guild
            )
            outro = guild_outro.get_member(outro_id) if guild_outro else None
            if outro is None and guild_outro is not None:
                try:
                    outro = await guild_outro.fetch_member(outro_id)
                except Exception:
                    outro = None
            if outro is None:
                fila.discard(outro_id)
                fila_origem.pop(outro_id, None)
                db.fila_remove(tipo, outro_id)
                continue

            # Remove ambos das duas filas para evitar dois matches simultâneos.
            fila_texto.discard(uid)
            fila_call.discard(uid)
            fila_texto.discard(outro_id)
            fila_call.discard(outro_id)
            fila_origem.pop(uid, None)
            fila_origem.pop(outro_id, None)
            db.fila_remove_user(uid)
            db.fila_remove_user(outro_id)
            db.record_match(uid, outro_id)
            # Reserva o par até o canal existir (ainda sob o lock).
            em_criacao.add(uid)
            em_criacao.add(outro_id)
            match_info = (outro, p, outro_p, guild_outro if eh_cross else None)
            break

        if match_info is None:
            # Ninguém compatível agora: entra na fila.
            fila.add(uid)
            if gid:
                fila_origem[uid] = gid
            db.fila_add(tipo, uid, gid)
            await _replace_ephemeral(
                interaction,
                f"você entrou na fila de **{nome_fila}**.",
            )
            return

    # Fora do lock: cria o match (chamadas de API podem demorar).
    outro, p, outro_p, guild_cross = match_info
    nome_outro = (outro_p.get("nome") or getattr(outro, "display_name", "alguém")).strip()
    try:
        try:
            await _replace_ephemeral(
                interaction,
                f"match com **{nome_outro}**. abre o canal privado.",
            )
        except Exception:
            pass  # aviso efêmero falhou? segue o baile, o canal é o que importa
        if guild_cross is not None:
            await criar_match_cross(
                interaction.guild, interaction.user, guild_cross, outro, p, outro_p
            )
        else:
            await criar_match(interaction.guild, interaction.user, outro, p, outro_p, tipo)
    except Exception as e:
        print(f"[match] erro ao criar match: {e}", flush=True)
        try:
            await _replace_ephemeral(
                interaction,
                "deu erro ao criar o canal do match. tenta de novo.",
            )
        except Exception:
            pass
    finally:
        # Canal criado (ou falhou): libera a reserva dos dois.
        em_criacao.discard(uid)
        em_criacao.discard(outro.id)


def _ow(**kwargs) -> discord.PermissionOverwrite:
    """Monta um PermissionOverwrite ignorando permissões que não existam
    na versão instalada do discord.py (à prova de futuro)."""
    ow = discord.PermissionOverwrite()
    for nome, valor in kwargs.items():
        try:
            setattr(ow, nome, valor)
        except (AttributeError, TypeError, ValueError):
            pass
    return ow


def _perms_participante(tipo: str) -> discord.PermissionOverwrite:
    """Permissões FIXAS dos dois participantes num canal privado de match.

    Base copiada do @everyone do servidor casa: a pessoa conversa, manda
    mensagem de voz e figurinha — e nada que possa bagunçar o servidor
    onde o canal foi criado (sem anexos, tópicos, enquetes, TTS, menção
    @everyone, vídeo, soundboard etc.). Igual em qualquer servidor.
    """
    return _ow(
        view_channel=True,
        # --- texto ---
        send_messages=(tipo != "call"),  # na call, o texto é só leitura
        read_message_history=True,
        send_voice_messages=True,        # áudio liberado
        embed_links=True,                # (links são apagados pelo filtro)
        attach_files=False,
        add_reactions=True,              # reagir com ❤️ faz parte da vibe
        send_tts_messages=False,
        create_public_threads=False,
        create_private_threads=False,
        send_messages_in_threads=False,
        create_polls=False,
        mention_everyone=False,
        use_external_emojis=False,
        use_external_stickers=False,
        use_application_commands=False,
        # --- voz ---
        connect=True,
        speak=True,
        use_voice_activation=True,
        stream=False,
        priority_speaker=False,
        use_soundboard=False,
        use_external_sounds=False,
        use_embedded_activities=False,
    )


async def criar_match(
    guild: discord.Guild,
    u1: discord.Member,
    u2: discord.Member,
    p1: dict,
    p2: dict,
    tipo: str,
):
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
    # Permissões fixas: o canal de match se comporta igual em qualquer servidor.
    user_perms = _perms_participante(tipo)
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
            overwrites=overwrites,
            topic=f"Match {n1} & {n2}",
        )
    except discord.HTTPException:
        nome_canal = base_nome.replace(" ", "-")[:90]
        canal_texto = await guild.create_text_channel(
            nome_canal,
            overwrites=overwrites,
            topic=f"Match {n1} & {n2}",
        )

    canal_voz = None
    if tipo == "call":
        try:
            try:
                canal_voz = await guild.create_voice_channel(
                    nome_canal,
                    overwrites=overwrites,
                )
            except discord.HTTPException:
                canal_voz = await guild.create_voice_channel(
                    nome_canal.replace(" ", "-")[:90],
                    overwrites=overwrites,
                )
        except Exception:
            # sem voz nao serve: apaga o texto pra nao deixar canal orfao
            try:
                await canal_texto.delete()
            except Exception:
                pass
            raise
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


AVISO_CROSS = (
    "🌐 **essa pessoa é de outro servidor!** se rolar química, "
    "combinem de conversar no privado — pede o nick da conta dela. 😉"
)


async def criar_match_cross(
    guild_a: discord.Guild,
    u_a: discord.Member,
    guild_b: discord.Guild,
    u_b: discord.Member,
    p_a: dict,
    p_b: dict,
):
    """Match de TEXTO entre servers diferentes: um canal privado em cada server,
    espelhados por webhook. Call nunca é cross (voz não atravessa servers)."""
    p_a = dict(p_a) if p_a else {}
    p_b = dict(p_b) if p_b else {}
    if not (p_a.get("nome") or "").strip():
        p_a["nome"] = getattr(u_a, "display_name", "") or "usuário"
    if not (p_b.get("nome") or "").strip():
        p_b["nome"] = getattr(u_b, "display_name", "") or "usuário"
    n_a = p_a["nome"].strip()
    n_b = p_b["nome"].strip()
    base_nome = f"{sanitize_nome(n_a)} ᰔ {sanitize_nome(n_b)}"
    nome_canal = base_nome[:90]
    user_perms = _perms_participante("texto")

    async def _mk_canal(guild: discord.Guild, membro: discord.Member):
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            membro: user_perms,
            guild.me: _ow(
                view_channel=True,
                send_messages=True,
                embed_links=True,
                attach_files=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                manage_webhooks=True,
            ),
        }
        try:
            return await guild.create_text_channel(
                nome_canal, overwrites=overwrites, topic=f"Match {n_a} & {n_b}"
            )
        except discord.HTTPException:
            return await guild.create_text_channel(
                base_nome.replace(" ", "-")[:90],
                overwrites=overwrites,
                topic=f"Match {n_a} & {n_b}",
            )

    canal_a = await _mk_canal(guild_a, u_a)
    try:
        canal_b = await _mk_canal(guild_b, u_b)
    except Exception:
        try:
            await canal_a.delete()
        except Exception:
            pass
        raise
    try:
        web_a = await canal_a.create_webhook(name="Cupido")
        web_b = await canal_b.create_webhook(name="Cupido")
    except Exception:
        for c in (canal_a, canal_b):
            try:
                await c.delete()
            except Exception:
                pass
        raise

    duracao = config.MATCH_TIMER_TEXTO
    started_at = time.time()
    info = {
        "u1": u_a.id,
        "u2": u_b.id,
        "voz": None,
        "tipo": "texto",
        "cross": True,
        "espelho": {canal_a.id: canal_b.id, canal_b.id: canal_a.id},
        "webhooks": {canal_a.id: web_a, canal_b.id: web_b},
        "msgmap": {},
        "duracao": duracao,
        "started_at": started_at,
        "confirmacoes": set(),
        "tick": asyncio.Event(),
    }
    matches_ativos[canal_a.id] = info
    matches_ativos[canal_b.id] = info
    try:
        db.open_session(canal_a.id, None, u_a.id, u_b.id, "texto", started_at, duracao, peer_id=canal_b.id)
        db.open_session(canal_b.id, None, u_a.id, u_b.id, "texto", started_at, duracao, peer_id=canal_a.id)
    except Exception as e:
        print(f"[db] erro ao abrir sessao cross: {e}", flush=True)
    asyncio.create_task(_persist_now())

    timer_min = max(1, duracao // 60)
    duracao_txt = f"{timer_min} minutos"
    _, det_a = perfil_bonito(p_a)
    _, det_b = perfil_bonito(p_b)
    emoji_a = genero_emoji(_normaliza_genero(p_a.get("genero")) or "-")
    emoji_b = genero_emoji(_normaliza_genero(p_b.get("genero")) or "-")
    com_banner = os.path.exists(BANNER)
    # Card por canal: menção só pra quem é DAQUELE server; o de fora vira nome em negrito.
    cards = (
        (canal_a, f"{emoji_a} <@{u_a.id}> • {det_a}", f"{emoji_b} **{n_b}** • {det_b}"),
        (canal_b, f"{emoji_a} **{n_a}** • {det_a}", f"{emoji_b} <@{u_b.id}> • {det_b}"),
    )
    for canal, linha1, linha2 in cards:
        try:
            await canal.send(
                view=MatchView(linha1, linha2, duracao_txt, com_banner=com_banner),
                **({"file": discord.File(BANNER)} if com_banner else {}),
            )
            await canal.send(AVISO_CROSS)
        except Exception as e:
            print(f"[cross] erro ao enviar card: {e}", flush=True)
    asyncio.create_task(timer_match(canal_a))


def _canais_sessao(info: dict, canal_ref) -> list:
    """Canais de texto da sessão: 1 (local) ou 2 (cross)."""
    if not info.get("cross"):
        return [canal_ref] if canal_ref else []
    canais = []
    for cid in info.get("espelho", {}):
        ch = bot.get_channel(cid)
        if ch:
            canais.append(ch)
    return canais or ([canal_ref] if canal_ref else [])


# ---------- Casamenteiro automático ----------
async def _adotar_fila_legada():
    """Preenche a origem de quem entrou na fila ANTES do cross-server existir.

    Essas pessoas estão no banco com guild_id vazio, então o casamenteiro não
    sabia de onde elas eram e pulava. Aqui o bot descobre sozinho em qual
    servidor cada uma está (prioridade pro servidor de casa) e grava a origem —
    a partir daí elas entram no match automático e no cross normalmente, sem
    precisar sair e voltar da fila. Quem não está em nenhum servidor com o bot
    sai da fila. Depois da primeira varredura bem-sucedida não sobra órfão,
    então as chamadas seguintes não custam nada.
    """
    async with fila_lock:
        orfaos = {
            u
            for fila in (fila_texto, fila_call)
            for u in fila
            if not fila_origem.get(u)
        }
    if not orfaos:
        return
    achados: dict[int, int | None] = {}
    guilds = sorted(bot.guilds, key=lambda g: 0 if g.id == config.HOME_GUILD_ID else 1)
    for u in orfaos:
        achados[u] = None
        for g in guilds:
            m = g.get_member(u)
            if m is None:
                try:
                    m = await g.fetch_member(u)
                except Exception:
                    m = None
            if m is not None:
                achados[u] = g.id
                break
    adotados = removidos = 0
    async with fila_lock:
        for u, gid in achados.items():
            if fila_origem.get(u):
                continue  # resolvido nesse meio tempo (ex.: re-entrou na fila)
            if gid:
                fila_origem[u] = gid
                for tipo, fila in (("texto", fila_texto), ("call", fila_call)):
                    if u in fila:
                        db.fila_add(tipo, u, gid)  # REPLACE: atualiza a origem
                adotados += 1
            else:
                saiu = False
                for tipo, fila in (("texto", fila_texto), ("call", fila_call)):
                    if u in fila:
                        fila.discard(u)
                        db.fila_remove(tipo, u)
                        saiu = True
                if saiu:
                    removidos += 1
    if adotados or removidos:
        print(
            f"[casamenteiro] fila legada: {adotados} adotado(s) com origem, "
            f"{removidos} removido(s) por não estar em nenhum servidor",
            flush=True,
        )


# Casa quem JÁ está na fila sem precisar de clique novo: cobre reinício do bot,
# edição de perfil/gênero com a pessoa na fila, e pares cross que se tornaram
# possíveis depois que cada um entrou na fila no seu server.
async def _casar_fila(tipo: str):
    fila = fila_texto if tipo == "texto" else fila_call
    # FASE 1 — foto rápida da fila (trava curtíssima). Nada de API aqui:
    # segurar o fila_lock durante chamadas lentas fazia cliques no painel
    # esperarem >3s e o Discord mostrava "essa interação falhou".
    async with fila_lock:
        usuarios = [
            u for u in list(fila)
            if usuario_em_match(u) is None and u not in em_criacao
        ]
        origem = {u: fila_origem.get(u) for u in usuarios}

    # FASE 2 — SEM trava: perfis, resolução de membros (API lenta) e pares.
    perfis = {}
    for u in usuarios:
        p = db.get_profile(u)
        if p and perfil_completo(p):
            perfis[u] = p
    membros: dict[int, discord.Member] = {}
    sairam: set[int] = set()
    for u in usuarios:
        gid = origem.get(u)
        if not gid or u not in perfis:
            continue  # fila antiga sem origem: casa quando a pessoa clicar
        g = bot.get_guild(gid)
        m = g.get_member(u) if g else None
        if m is None and g is not None:
            try:
                m = await g.fetch_member(u)
            except Exception:
                m = None
        if m is None:
            sairam.add(u)  # saiu do server de origem: fora da fila
        else:
            membros[u] = m
    candidatos_pares: list[tuple[int, int]] = []
    usados: set[int] = set()
    for a in usuarios:
        if a in usados or a not in membros:
            continue
        ga_id = origem[a]
        resto = [
            b for b in usuarios
            if b != a and b not in usados and b in membros
        ]
        locais = [b for b in resto if origem.get(b) == ga_id]
        de_fora = (
            [b for b in resto if origem.get(b) != ga_id]
            if tipo == "texto"
            else []
        )
        for b in locais + de_fora:
            if not compativel(perfis[a], perfis[b]):
                continue
            if db.has_matched(a, b):
                continue
            usados.add(a)
            usados.add(b)
            candidatos_pares.append((a, b))
            break

    # FASE 3 — trava curta de novo: limpa quem saiu e reserva só os pares
    # que CONTINUAM válidos (a fila pode ter mudado durante a fase 2).
    pares = []
    async with fila_lock:
        for u in sairam:
            fila.discard(u)
            fila_origem.pop(u, None)
            db.fila_remove(tipo, u)
        for a, b in candidatos_pares:
            if a not in fila or b not in fila:
                continue  # alguém saiu/casou nesse meio tempo
            if a in em_criacao or b in em_criacao:
                continue
            if usuario_em_match(a) is not None or usuario_em_match(b) is not None:
                continue
            if db.has_matched(a, b):
                continue
            for u in (a, b):
                fila_texto.discard(u)
                fila_call.discard(u)
                fila_origem.pop(u, None)
                db.fila_remove_user(u)
                em_criacao.add(u)  # trava até o canal existir
            db.record_match(a, b)
            ga = bot.get_guild(origem[a])
            gb = bot.get_guild(origem[b])
            pares.append((ga, membros[a], gb, membros[b], perfis[a], perfis[b]))
    # Fora do lock: cria os matchs (API pode demorar).
    for ga, ma, gb, mb, pa, pb in pares:
        try:
            if ga.id == gb.id:
                await criar_match(ga, ma, mb, pa, pb, tipo)
            else:
                await criar_match_cross(ga, ma, gb, mb, pa, pb)
            print(f"[casamenteiro] match automático: {ma.id} x {mb.id} ({tipo})", flush=True)
        except Exception as e:
            print(f"[casamenteiro] erro ao criar match: {e}", flush=True)
            # devolve os dois pra fila pra tentar de novo na próxima varredura
            async with fila_lock:
                f2 = fila_texto if tipo == "texto" else fila_call
                for g, m in ((ga, ma), (gb, mb)):
                    if usuario_em_match(m.id) is None:
                        f2.add(m.id)
                        fila_origem[m.id] = g.id
                        db.fila_add(tipo, m.id, g.id)
        finally:
            # Canal criado (ou falhou): libera a reserva dos dois.
            em_criacao.discard(ma.id)
            em_criacao.discard(mb.id)


async def _casamenteiro_task():
    """Varre as filas periodicamente — o match deixa de depender do clique."""
    while True:
        await asyncio.sleep(45)
        try:
            await _adotar_fila_legada()  # custo zero quando não há órfão
            await _casar_fila("texto")
            await _casar_fila("call")
        except Exception as e:
            print(f"[casamenteiro] erro: {e}", flush=True)


async def timer_match(canal_texto: discord.TextChannel):
    info = matches_ativos.get(canal_texto.id)
    if not info:
        return
    end_at = info["started_at"] + info["duracao"]
    # Garantia pós-restart: se o bot voltou com a conversa já nos descontos
    # finais (ou estourada durante o downtime), dá uma janela justa de 90s
    # pra dupla confirmar — em vez de encerrar na cara de quem tava clicando.
    if end_at - time.time() < 90:
        end_at = time.time() + 90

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

        # fase 2: aviso de ~1 minuto (menções dentro do card) — nos 2 canais se cross
        info["confirmacoes"] = set()
        avisos = []
        for ch in _canais_sessao(info, canal_texto):
            try:
                avisos.append(await ch.send(view=montar_aviso(info, ch.guild)))
            except Exception as e:
                print(f"[timer] erro ao enviar aviso: {e}", flush=True)
        # guarda os cards pra atualizar o ✅ nos DOIS canais quando alguém confirmar
        info["avisos_msgs"] = [m for m in avisos if m]

        try:
            await asyncio.wait_for(
                info["tick"].wait(), timeout=max(0.1, min(60, end_at - time.time()))
            )
        except asyncio.TimeoutError:
            break  # tempo esgotado
        # ambos confirmaram -> estende tudo de novo e reinicia o ciclo
        info["avisos_msgs"] = []
        for m in avisos:
            if m:
                try:
                    await m.delete()
                except Exception:
                    pass
        for ch in _canais_sessao(info, canal_texto):
            try:
                await ch.send(
                    "✅ Conversa estendida! Os dois confirmaram — o tempo recomeçou."
                )
            except Exception:
                pass
        end_at = time.time() + info["duracao"]
        continue

    # fim de jogo
    for ch in _canais_sessao(info, canal_texto):
        try:
            await ch.send("tempo acabou. encerrando o chat.")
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
    canais = _canais_sessao(info, canal)
    for ch in canais:
        matches_ativos.pop(ch.id, None)
        try:
            db.end_session(ch.id)
        except Exception:
            pass
    matches_ativos.pop(cid, None)  # garantia (ex.: canal já deletado no Discord)
    info.get("msgmap", {}).clear()
    asyncio.create_task(_persist_now())

    if not ja_avisou:
        for ch in canais:
            try:
                await ch.send(f"conversa {motivo}. apagando o canal em instantes.")
            except Exception:
                pass
        await asyncio.sleep(2)

    # Deleta canal de voz primeiro (só existe em match local).
    if info and info.get("voz"):
        voz = canal.guild.get_channel(info["voz"]) if getattr(canal, "guild", None) else None
        if voz:
            try:
                await voz.delete()
            except Exception:
                pass

    for ch in canais:
        try:
            await ch.delete()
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
        db_path = os.getenv("DB_PATH", "dados.db")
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


def _atualizar_censo():
    """Grava no banco o censo oficial: em quais servidores o bot está e
    quantos membros cada um tem. Vai junto com o push do banco pro repo,
    então dá pra consultar de fora sem token nenhum."""
    try:
        dados = {
            "quando": time.time(),
            "servers": [
                {
                    "id": str(g.id),
                    "nome": g.name,
                    "membros": getattr(g, "member_count", None),
                }
                for g in bot.guilds
            ],
        }
        db.meta_set("censo_servers", json.dumps(dados, ensure_ascii=False))
    except Exception as e:
        print(f"[censo] erro: {e}", flush=True)


async def _persist_now():
    try:
        await asyncio.to_thread(_git_push_db)
    except Exception:
        pass


async def _persist_db_task():
    while True:
        await asyncio.sleep(120)
        _atualizar_censo()  # censo sempre fresco junto do banco
        await _persist_now()


async def _webhook_do_canal(canal):
    """Reusa o webhook do bot no canal (pós-restart) ou cria um novo."""
    try:
        for w in await canal.webhooks():
            if w.token and bot.user and w.user and w.user.id == bot.user.id:
                return w
    except Exception:
        pass
    try:
        return await canal.create_webhook(name="Cupido")
    except Exception:
        return None


async def restaurar_matches():
    """Restaura matchs do banco e limpa canais órfãos em TODOS os servidores."""
    # 1) reanexa sessoes abertas do banco (o canal pode estar em qualquer servidor)
    processados: set[int] = set()
    for s in db.list_open_sessions():
        cid = int(s["channel_id"])
        if cid in processados:
            continue
        peer = int(s["peer_id"]) if s.get("peer_id") else None
        ch = bot.get_channel(cid)

        if peer:  # sessão CROSS: precisa dos dois canais vivos
            processados.add(peer)
            ch2 = bot.get_channel(peer)
            if ch is None or ch2 is None:
                for c_id, c_obj in ((cid, ch), (peer, ch2)):
                    try:
                        db.end_session(c_id)
                    except Exception:
                        pass
                    if c_obj is not None:
                        try:
                            await c_obj.delete()
                        except Exception:
                            pass
                continue
            web1 = await _webhook_do_canal(ch)
            web2 = await _webhook_do_canal(ch2)
            if web1 is None or web2 is None:
                for c_id, c_obj in ((cid, ch), (peer, ch2)):
                    try:
                        db.end_session(c_id)
                    except Exception:
                        pass
                    try:
                        await c_obj.delete()
                    except Exception:
                        pass
                continue
            info = {
                "u1": int(s["u1"]),
                "u2": int(s["u2"]),
                "voz": None,
                "tipo": "texto",
                "cross": True,
                "espelho": {cid: peer, peer: cid},
                "webhooks": {cid: web1, peer: web2},
                "msgmap": {},
                "duracao": int(s["duration"]),
                "started_at": float(s["started_at"]),
                "confirmacoes": set(),
                "tick": asyncio.Event(),
            }
            matches_ativos[cid] = info
            matches_ativos[peer] = info
            asyncio.create_task(timer_match(ch))
            continue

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
    # 2) fecha canais orfaos de match (sem sessao ativa) em cada servidor
    ativos_voz = {info.get("voz") for info in matches_ativos.values()}
    for guild in list(bot.guilds):
        try:
            for ch in list(guild.text_channels):
                if ch.id in matches_ativos:
                    continue
                if not (ch.topic or "").startswith("Match "):
                    continue
                for v in list(guild.voice_channels):
                    if v.name == ch.name and v.id not in ativos_voz:
                        try:
                            await v.delete()
                        except Exception:
                            pass
                try:
                    await ch.delete()
                except Exception:
                    pass
            for v in list(guild.voice_channels):
                if "ᰔ" in v.name and v.id not in ativos_voz:
                    try:
                        await v.delete()
                    except Exception:
                        pass
        except Exception as e:
            print(f"[restore] erro limpando {guild.name} ({guild.id}): {e}", flush=True)


# ---------- Match: card Components V2 (padrao do painel) ----------
class EncerrarRow(ui.ActionRow):
    @ui.button(label="encerrar", custom_id="btn_encerrar", style=discord.ButtonStyle.danger)
    async def encerrar(self, interaction: discord.Interaction, button: ui.Button):
        if _debounce(interaction.user.id, "encerrar", window=3.0):
            await _silent_ack(interaction)
            return
        ch = interaction.channel
        info = matches_ativos.get(getattr(ch, "id", None))
        if info is None:
            await _replace_ephemeral(
                interaction, "essa conversa já foi encerrada. 😕"
            )
            return
        if (time.time() - info.get("started_at", 0)) < 30:
            await _replace_ephemeral(
                interaction,
                "você só pode encerrar a conversa depois de 30 segundos.",
            )
            return
        await _replace_ephemeral(interaction, "encerrando...")
        await encerrar_match(interaction.channel, motivo="encerrada por alguém do match")


class ContinuarRow(ui.ActionRow):
    @ui.button(label="continuar", custom_id="btn_continuar", style=discord.ButtonStyle.success)
    async def continuar(self, interaction: discord.Interaction, button: ui.Button):
        ch = interaction.channel
        info = matches_ativos.get(getattr(ch, "id", None)) if ch else None
        if not info:
            # card morto (conversa encerrada/bot reiniciou): responde algo,
            # silêncio total deixava a pessoa clicando sem entender nada
            await _replace_ephemeral(
                interaction, "essa conversa já foi encerrada. 😕"
            )
            return
        if interaction.user.id not in (info.get("u1"), info.get("u2")):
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
        # atualiza o card nos DOIS canais (cross): quem confirmou vira ✅
        cards = list(info.get("avisos_msgs") or [])
        if interaction.message and interaction.message not in cards:
            cards.append(interaction.message)
        for m in cards:
            try:
                await m.edit(view=montar_aviso(info, getattr(m, "guild", None)))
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
        elif m is not None:
            linhas.append(f"{emoji} <@{uid}> • ?")
        else:
            # pessoa do outro server (cross): menção não resolve aqui, usa o nome
            linhas.append(f"{emoji} **{nome}** • ?")
    return AvisoView(linhas[0], linhas[1], duracao_txt)


# --- Filtro de mensagens: sem link, sem muralha de texto ---
LINK_RE = re.compile(
    r"(https?://\S+"
    r"|www\.\S+"
    r"|discord(?:\.gg|\.me|\.io|\.com/invite)/[a-z0-9-]+"
    r"|(?<![\w-])[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|gg|io|dev|app|br|tv|ly|to|cc|me|co|xyz|site|online|store|fun|icu|click|link|page|bio|info|us|uk)(?![\w-]))",
    re.IGNORECASE,
)
LIMITE_CHARS = 200   # mensagem normal fica até200 caracteres
LIMITE_LINHAS = 5    # spam vertical (a/a/a/...) morre acima de5 linhas
anti_flood = AntiFlood(limite=5, janela=5, cooldown=10)


def violacoes_filtro(conteudo: str, *, guild_id=None, autor_id=None) -> list:
    """Lista os motivos pelos quais a mensagem deve sumir (vazia = ok)."""
    motivos = []
    link_liberado = (guild_id == 1580306188665622793 and autor_id == 1555892959537401878)
    if not link_liberado and LINK_RE.search(conteudo):
        motivos.append("link")
    if len(conteudo) > LIMITE_CHARS:
        motivos.append("caracteres")
    if conteudo.count("\n") + 1 > LIMITE_LINHAS:
        motivos.append("linhas")
    return motivos


def _canal_de_match(channel) -> bool:
    """True se o canal é um canal privado de match (texto ou call) criado pelo bot."""
    cid = getattr(channel, "id", None)
    if cid in matches_ativos:
        return True
    for info in matches_ativos.values():
        if info.get("voz") == cid:
            return True
    # fallback pós-restart: canais de texto de match têm topic "Match ..."
    if (getattr(channel, "topic", None) or "").startswith("Match "):
        return True
    # fallback pós-restart: calls de match têm o separador ᰔ no nome
    if isinstance(channel, discord.VoiceChannel) and "ᰔ" in (channel.name or ""):
        return True
    return False


def _trecho(texto: str, limite: int = 60) -> str:
    """Resumo de uma linha pra citar a mensagem respondida."""
    t = " ".join((texto or "").split())
    return (t[:limite] + "…") if len(t) > limite else t


async def _espelhar_mensagem(message: discord.Message, info: dict):
    """Replica a mensagem no canal-par do match cross via webhook (nome+foto reais)."""
    dest_id = info.get("espelho", {}).get(message.channel.id)
    web = info.get("webhooks", {}).get(dest_id)
    if not web:
        return
    files = []
    for att in message.attachments[:5]:  # ex.: mensagem de voz vira arquivo de áudio
        try:
            files.append(await att.to_file())
        except Exception:
            pass
    # clean_content: menções (<@id>) viram texto legível (@nome) — do outro
    # lado o id não existe e a menção crua apareceria quebrada.
    try:
        content = message.clean_content or ""
    except Exception:
        content = message.content or ""
    # RESPOSTA (arrastar pro lado): o reply nativo não atravessa webhook,
    # então o contexto vai como citação no topo da mensagem espelhada.
    prefixo = ""
    ref = getattr(message, "reference", None)
    if ref is not None:
        replied = getattr(ref, "resolved", None)
        if not isinstance(replied, discord.Message):
            replied = getattr(ref, "cached_message", None)
        if not isinstance(replied, discord.Message) and getattr(ref, "message_id", None):
            try:
                replied = await message.channel.fetch_message(ref.message_id)
            except Exception:
                replied = None
        if isinstance(replied, discord.Message):
            try:
                quem = getattr(replied.author, "display_name", None) or "?"
                try:
                    oq = _trecho(replied.clean_content or "")
                except Exception:
                    oq = _trecho(replied.content or "")
                if not oq and (replied.attachments or replied.stickers):
                    oq = "📎 mídia"
                prefixo = (
                    f"> ↪ **{quem}**: {oq}\n" if oq else f"> ↪ respondendo a **{quem}**\n"
                )
            except Exception:
                prefixo = ""
    # ENCAMINHADA: o texto não vem no content, vem no "snapshot" da mensagem.
    for snap in list(getattr(message, "message_snapshots", None) or [])[:3]:
        try:
            sc = getattr(snap, "content", "") or ""
            if sc:
                content = (content + "\n" if content else "") + f"📨 *encaminhada:* {sc}"
            for att in list(getattr(snap, "attachments", None) or [])[: max(0, 5 - len(files))]:
                try:
                    files.append(await att.to_file())
                except Exception:
                    pass
        except Exception:
            pass
    for st in message.stickers:  # figurinha vira imagem
        try:
            content = (content + "\n" if content else "") + str(st.url)
        except Exception:
            pass
    if not content and not files:
        return
    if prefixo:
        content = prefixo + content
    content = content[:1900]
    try:
        # Monta só o que existe: passar files=None explode no discord.py
        # (TypeError) — era isso que fazia mensagens SÓ de texto sumirem
        # no espelho enquanto áudio/foto/vídeo chegavam normalmente.
        extras = {}
        if content:
            extras["content"] = content
        if files:
            extras["files"] = files
        sent = await web.send(
            username=(message.author.display_name or "?")[:80],
            avatar_url=message.author.display_avatar.url,
            allowed_mentions=discord.AllowedMentions.none(),
            wait=True,
            **extras,
        )
        info["msgmap"][message.id] = (dest_id, sent.id)
        if len(info["msgmap"]) > 2000:
            info["msgmap"].pop(next(iter(info["msgmap"])), None)
    except Exception as e:
        print(f"[cross] erro ao espelhar mensagem ({type(e).__name__}): {e}", flush=True)
        # Plano B: reenvia no modo mais simples possível (sem nome/avatar
        # customizado). Melhor chegar sem a plaquinha do que não chegar.
        try:
            sent = await web.send(
                content=content or "📎 *(anexo não pôde ser espelhado)*",
                allowed_mentions=discord.AllowedMentions.none(),
                wait=True,
            )
            info["msgmap"][message.id] = (dest_id, sent.id)
        except Exception as e2:
            print(f"[cross] plano B também falhou ({type(e2).__name__}): {e2}", flush=True)


# ---------- .fig: figurinha quadrada 30fps, so Owner, so no servidor casa ----------
# Nome exibido sempre o mesmo; a distincao fica num caractere invisivel
# por algarismo base-5 (lacuna do algarismo + caractere = valor do digito).
_FIG_BASE = "".join(("discord.gg/", "it", "inder"))
_FIG_INVISO = ("\u200b", "\u200c", "\u200d", "\ufeff", "\u2060")
_FIG_FPS = 30  # padrao quando a fonte nao informa fps (o .fig usa o fps da fonte)
_FIG_MAX_SEG = 5.0  # limite de duracao de APNG no Discord
_FIG_LIMITE = 512 * 1024
_FIG_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".m4v"}
_FIG_IMAGEM_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _fig_nome(indice: int) -> str:
    """Nome exibivel igual (_FIG_BASE) e distinto por indice, com invisiveis."""
    if not isinstance(indice, int) or indice < 0:
        raise ValueError(f"indice invalido: {indice!r}")
    lacunas: dict[int, list[str]] = {}
    resto, posicao = indice, 0
    while True:
        lacunas[posicao] = [_FIG_INVISO[resto % 5]]
        resto //= 5
        posicao += 1
        if not resto:
            break
    partes: list[str] = []
    for i, ch in enumerate(_FIG_BASE):
        partes.extend(lacunas.get(i, ()))
        partes.append(ch)
    partes.extend(lacunas.get(len(_FIG_BASE), ()))
    return "".join(partes)


def _fig_normalizar(nome: str) -> str:
    return "".join(ch for ch in nome if ch not in _FIG_INVISO)


def _fig_decodificar(nome: str) -> int | None:
    """Indice de um nome invisivel de _FIG_BASE, ou None se nao for um."""
    if _fig_normalizar(nome) != _FIG_BASE:
        return None
    digitos = [ch for ch in nome if ch in _FIG_INVISO]
    if not digitos:
        return None
    return sum(_FIG_INVISO.index(ch) * (5 ** k) for k, ch in enumerate(digitos))


def _fig_quadrado(im):
    """Recorte central quadrado (nunca estica) e resize pra 320x320 RGB."""
    from PIL import Image

    if im.size == (320, 320):  # ffmpeg ja cortou: so normaliza o modo
        return im.convert("RGB")
    im = im.convert("RGB")
    lado = min(im.width, im.height)
    x = (im.width - lado) // 2
    y = (im.height - lado) // 2
    return im.crop((x, y, x + lado, y + lado)).resize((320, 320), Image.LANCZOS)


def _fig_chunk(typ: bytes, data: bytes) -> bytes:
    """Chunk PNG (tipo + dados + CRC32)."""
    import struct, zlib

    return (
        struct.pack(">I", len(data)) + typ + data
        + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    )


def _fig_linhas(im) -> bytes:
    """Bytes crus de uma imagem RGB, filtro 0 (None) em todas as linhas —
    o mesmo filtro das figurinhas originais."""
    w, h = im.size
    raw = im.tobytes()
    stride = w * 3
    return b"".join(b"\x00" + raw[y * stride:(y + 1) * stride] for y in range(h))


def _fig_apng_delta(imagens: list, destino: Path, *, fps: int) -> Path:
    """APNG RGB 320x320 com delta — o metodo das figurinhas originais.

    Quadro 0 completo; cada quadro seguinte guarda so a caixa da mudanca
    (bbox) e os pixels que nao mudaram viram preto, marcado como
    transparente via tRNS, com blend=1 sobre o quadro anterior. Cor
    original, sem paleta, sem blur, sem downscale. Quadros identicos
    fundem no delay do anterior (a duracao se acumula)."""
    import struct, zlib
    from PIL import Image, ImageChops

    den = max(1, int(round(fps)))
    partes: list[bytes] = []
    seq = 0
    escritos = 0
    ultimo_fctl = -1  # indice do ultimo fcTL em `partes`
    delay = 1  # delay acumulado (em 1/fps) do ultimo quadro escrito

    def fctl(w, h, x, y, delay_num):
        nonlocal seq, ultimo_fctl
        partes.append(_fig_chunk(b"fcTL", struct.pack(
            ">IIIIIHHBB", seq, w, h, x, y, delay_num, den, 0, 1)))
        ultimo_fctl = len(partes) - 1
        seq += 1

    primeiro = imagens[0].convert("RGB")
    fctl(primeiro.width, primeiro.height, 0, 0, 1)
    partes.append(_fig_chunk(b"IDAT", zlib.compress(_fig_linhas(primeiro), 9)))
    escritos = 1
    anterior = primeiro
    for atual in imagens[1:]:
        bbox = ImageChops.difference(anterior, atual).getbbox()
        if bbox is None:  # identico: so estende o delay do anterior
            delay += 1
            seq_, w, h, x, y, _dn, dd, dis, bl = struct.unpack(
                ">IIIIIHHBB", partes[ultimo_fctl][8:-4])
            partes[ultimo_fctl] = _fig_chunk(b"fcTL", struct.pack(
                ">IIIIIHHBB", seq_, w, h, x, y, delay, dd, dis, bl))
            continue
        x0, y0, x1, y1 = bbox
        diff = ImageChops.difference(anterior.crop(bbox), atual.crop(bbox))
        mascara = diff.convert("L").point(lambda v: 255 if v else 0)
        delta = Image.composite(
            atual.crop(bbox), Image.new("RGB", (x1 - x0, y1 - y0)), mascara)
        fctl(x1 - x0, y1 - y0, x0, y0, delay)
        delay = 1
        partes.append(_fig_chunk(b"fdAT", struct.pack(">I", seq)
                                 + zlib.compress(_fig_linhas(delta), 9)))
        seq += 1
        escritos += 1
        anterior = atual
    with open(destino, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(_fig_chunk(b"IHDR", struct.pack(
            ">IIBBBBB", primeiro.width, primeiro.height, 8, 2, 0, 0, 0)))
        fh.write(_fig_chunk(b"acTL", struct.pack(">II", escritos, 0)))
        fh.write(_fig_chunk(b"tRNS", struct.pack(">HHH", 0, 0, 0)))
        for parte in partes:
            fh.write(parte)
        fh.write(_fig_chunk(b"IEND", b""))
    return destino


def _fig_tentar_apng(imagens: list, destino: Path, *, fps: int = _FIG_FPS) -> Path:
    """APNG delta RGB ate caber nos 512 KiB — nunca muda a cor.

    Primeiro o fps da fonte na janela cheia. Se estourar, reduz o fps
    (metade, um terco, um quarto — ate 10fps, igual as figurinhas
    originais) mantendo cor, resolucao e duracao, em vez de cortar a
    janela para fracoes de segundo. So no desespero encurta a janela.
    Sem paleta, sem blur, sem downscale."""
    tentativas = (
        (1, None), (1, 3), (1, 2),
        (2, None), (2, 3), (2, 2),
        (3, None), (3, 3), (3, 2),
        (4, 3), (4, 2), (4, 1),
    )
    custo = 0.0  # bytes por quadro da tentativa anterior que estourou
    for step, segundos in tentativas:
        fps_eff = fps / step
        if fps_eff < 10:  # as originais nunca descem de 10fps
            continue
        sub = imagens[::step]
        if segundos:
            sub = sub[: int(segundos * fps_eff)]
        if len(sub) < 2:
            continue
        if custo and len(sub) * custo > _FIG_LIMITE * 1.2:
            continue  # previsivelmente estoura: pula a tentativa
        _fig_apng_delta(sub, destino, fps=fps_eff)
        if destino.stat().st_size <= _FIG_LIMITE:
            return destino
        custo = max(custo, destino.stat().st_size / len(sub))
        destino.unlink(missing_ok=True)
    # Ultimo recurso: primeiros quadros do menor fps permitido.
    step_final = max(1, fps // 10)
    for n in (12, 8, 4, 2):
        sub = imagens[::step_final][:n]
        if len(sub) < 2:
            continue
        _fig_apng_delta(sub, destino, fps=fps / step_final)
        if destino.stat().st_size <= _FIG_LIMITE:
            return destino
        destino.unlink(missing_ok=True)
    raise RuntimeError(
        f"APNG acima de 512 KiB mesmo com 2 quadros em RGB delta"
    )


def _fig_quadros_gif(origem: Path) -> list:
    """GIF -> imagens quadradas 320x320 na grade de 30fps, em memoria.

    Sem escrever PNG intermediario: cada quadro-fonte e recortado uma vez
    e os 30fps referenciam o mesmo objeto (duplicado de proposito)."""
    from PIL import Image

    with Image.open(origem) as gif:
        try:
            total = gif.n_frames
        except Exception:
            total = 1
        frames, inicios, t = [], [], 0.0
        for i in range(total):
            gif.seek(i)
            frames.append(_fig_quadrado(gif.convert("RGB")))
            inicios.append(t)
            t += ((gif.info.get("duration") or 100) / 1000.0)
    if len(frames) < 2:  # GIF de um so quadro: vira imagem estatica
        return frames
    return [
        frames[max((j for j, inicio in enumerate(inicios) if inicio <= k / _FIG_FPS + 1e-9), default=0)]
        for k in range(int(_FIG_MAX_SEG * _FIG_FPS))
    ]


def _fig_quadros_video(origem: Path, pasta: Path, fps_forcado: int | None = None) -> tuple[list[Path], int]:
    """MP4 e afins -> quadros cortados em 320x320 via ffmpeg.

    Detecta o fps da fonte e extrai nele (arredondado, entre 5 e 60) —
    igual as figurinhas originais, que guardam o fps de origem (8, 12,
    20, 24, 30...). Retorna (quadros, fps_usado)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    fps = fps_forcado
    if fps is None:
        probe = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(origem)],
            capture_output=True, text=True, timeout=60,
        )
        m = re.search(r"([\d.]+)\s+fps", probe.stderr)
        if m:
            fps = max(5, min(60, int(round(float(m.group(1))))))
        else:
            fps = _FIG_FPS
    pasta.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [ffmpeg, "-y", "-i", str(origem),
         "-vf", (f"fps={fps},scale=320:320:force_original_aspect_ratio=increase,crop=320:320"),
         "-t", str(_FIG_MAX_SEG), "-q:v", "2", str(pasta / "quadro-%03d.png")],
        capture_output=True, text=True, timeout=180,
    )
    quadros = sorted(pasta.glob("quadro-*.png"))
    if res.returncode != 0 or not quadros:
        raise RuntimeError(f"ffmpeg falhou em {origem.name}: {res.stderr.strip()[-300:]}")
    return quadros, fps


def _fig_processar(origem: Path, destino: Path) -> Path:
    """GIF/MP4 -> APNG quadrada 320x320. Nunca vira foto se a fonte animar.

    Um so corte/resize por quadro, sem PNG intermediario em disco no GIF;
    o ffmpeg ja entrega o MP4 cortado em 320. So imagem estatica vira PNG."""
    from PIL import Image

    sufixo = origem.suffix.lower()
    if sufixo in _FIG_IMAGEM_EXTS:
        with Image.open(origem) as im:
            _fig_quadrado(im).save(destino, "PNG", optimize=True)
        return destino
    if sufixo not in (".gif",) and sufixo not in _FIG_VIDEO_EXTS:
        raise ValueError(f"formato nao suportado: {sufixo}")
    if sufixo == ".gif":
        imagens = _fig_quadros_gif(origem)
        try:
            if len(imagens) < 2:  # GIF de um so quadro
                imagens[0].save(destino, "PNG", optimize=True)
                return destino
            return _fig_tentar_apng(imagens, destino)
        finally:
            for im in imagens:
                im.close()
    with tempfile.TemporaryDirectory(prefix="fig-") as tmpdir:
        quadros, fps = _fig_quadros_video(origem, Path(tmpdir))
        imagens = []
        try:
            for q in quadros:
                with Image.open(q) as im:
                    imagens.append(_fig_quadrado(im))
            return _fig_tentar_apng(imagens, destino, fps=fps)
        finally:
            for im in imagens:
                im.close()


def _fig_cargo_normalizado(nome: str) -> str:
    """Nome de cargo sem fonte/simbologia: '𝐎𝐰𝐧𝐞𝐫', '꧁Owner꧂' -> 'owner'."""
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKC", nome or "").lower()
        if ch.isascii() and ch.isalnum()
    )


def _fig_eh_owner(message) -> bool:
    if message.author.id == message.guild.owner_id:
        return True
    # Conta astacnc: dono do .fig (username e unico no Discord).
    if (getattr(message.author, "name", "") or "").lower() == "astacnc":
        return True
    return any(
        _fig_cargo_normalizado(r.name) == "owner"
        for r in getattr(message.author, "roles", [])
    )


async def _fig_comando(message):
    if message.guild.id != config.HOME_GUILD_ID:
        return  # defesa extra: on_message ja gateia, mas nunca fora da casa
    if not _fig_eh_owner(message):
        return  # silencio total: pra quem nao tem o cargo, .fig nem existe
    anexos = list(message.attachments)
    if message.reference and message.reference.message_id:
        try:
            respondida = await message.channel.fetch_message(message.reference.message_id)
        except Exception:
            respondida = None
        if respondida is not None:
            anexos += [a for a in respondida.attachments if a not in anexos]
    if not anexos:
        await message.reply(
            "Anexa um GIF ou MP4 junto com o `.fig` (pode mandar varios de uma vez).",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return
    status = await message.channel.send(
        f"Processando {len(anexos)} arquivo(s) em figurinha quadrada 30fps...",
        allowed_mentions=discord.AllowedMentions.none(),
    )
    try:
        existentes = {s.name: s for s in await message.guild.fetch_stickers()}
    except Exception as e:
        print(f"[.fig] erro listando stickers: {e}", flush=True)
        existentes = {}
    usados = {idx for n in existentes if (idx := _fig_decodificar(n)) is not None}
    resultados = []
    with tempfile.TemporaryDirectory(prefix="fig-cmd-") as tmpdir:
        tmp = Path(tmpdir)
        # Conversao em paralelo (ate 3 de uma vez), com progresso no status:
        # antes era sequencial e a mensagem ficava congelada por 1+ minuto.
        semaforo = asyncio.Semaphore(3)
        trava_status = asyncio.Lock()
        feitos = 0
        prontos: dict[int, tuple] = {}

        async def _converter(anexo, pasta: Path):
            nonlocal feitos
            async with semaforo:
                try:
                    pasta.mkdir(parents=True, exist_ok=True)
                    origem = pasta / f"origem{Path(anexo.filename).suffix.lower() or '.bin'}"
                    origem.write_bytes(await anexo.read())
                    destino = pasta / f"{Path(anexo.filename).stem or 'fig'}.apng"
                    await asyncio.to_thread(_fig_processar, origem, destino)
                    prontos[anexo.id] = (destino, None)
                except Exception as e:
                    prontos[anexo.id] = (None, e)
                async with trava_status:
                    feitos += 1
                    try:
                        await status.edit(
                            content=f"Processando... {feitos}/{len(anexos)} figurinha(s) pronta(s)"
                        )
                    except Exception:
                        pass

        await asyncio.gather(*[
            _converter(anexo, tmp / f"a{i}")
            for i, anexo in enumerate(anexos)
        ])
        # Publicacao na ordem dos anexos, indice livre sequencial.
        for anexo in anexos:
            destino, erro = prontos.get(anexo.id, (None, RuntimeError("nao processado")))
            if erro is not None:
                resultados.append(f"❌ `{anexo.filename}`: {type(erro).__name__}: {str(erro)[:120]}")
                continue
            try:
                indice = next(i for i in range(100000) if i not in usados)
                await message.guild.create_sticker(
                    name=_fig_nome(indice),
                    description=_FIG_BASE,
                    emoji="😄",
                    file=discord.File(str(destino)),
                )
                usados.add(indice)
                resultados.append(f"✅ `{anexo.filename}` -> figurinha #{indice}")
            except Exception as e:
                resultados.append(f"❌ `{anexo.filename}`: {type(e).__name__}: {str(e)[:120]}")
    try:
        await status.edit(
            content="\n".join([f"`.fig` pronto ({len(resultados)} arquivo(s)):"] + resultados)
        )
    except Exception:
        await message.channel.send("\n".join(resultados), allowed_mentions=discord.AllowedMentions.none())


@bot.event
async def on_message(message: discord.Message):
    # bots são isentos
    if message.author.bot or message.guild is None:
        return
    # .fig: so no servidor casa e so com o cargo Owner (gate dentro do handler).
    if message.guild.id == config.HOME_GUILD_ID and (message.content or "").startswith(".fig"):
        await _fig_comando(message)
        return
    # No servidor "casa" o filtro vale no servidor inteiro.
    # Em qualquer outro servidor, só atua nos canais privados de match,
    # pra não interferir na mecânica/regras do servidor alheio.
    if message.guild.id != config.HOME_GUILD_ID and not _canal_de_match(message.channel):
        return
    motivos = violacoes_filtro(
        message.content or "", guild_id=message.guild.id, autor_id=message.author.id
    )
    # O anti-flood é exclusivo do servidor do dono; não afeta outros servidores.
    if message.guild.id == 1580306188665622793 and anti_flood.bloqueada(message.channel.id, message.author.id):
        motivos.append("flood")
    if motivos:
        try:
            await message.delete()
            print(f"[filtro] {','.join(motivos)} apagado: {message.author} em #{message.channel}", flush=True)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
            print(f"[filtro] não foi possível apagar mensagem em #{message.channel}: {e}", flush=True)
        return  # mensagem barrada não é espelhada

    # Match cross: replica a mensagem no canal do outro server.
    info = matches_ativos.get(message.channel.id)
    if info and info.get("cross") and message.author.id in (info.get("u1"), info.get("u2")):
        await _espelhar_mensagem(message, info)


# Convite montado em pedaços: o código do invite é único e, inteiro no fonte,
# seria encontrável na busca de código do GitHub. NÃO juntar numa string só.
_INVITE = "https://discord.gg/" + "GSsGr" + "xPCgj"
PAINEL_TOPIC = "Server oficial do bot: " + _INVITE
_PAINEL_TOPIC_ANTIGO = "Painel " + NOME_BOT  # compat: canais criados antes da mudança


@bot.event
async def on_guild_join(guild: discord.Guild):
    """Ao ser adicionado num servidor novo, cria o canal do painel:
    todo mundo visualiza, mas ninguém escreve/reage/cria tópico — só o bot.
    Nenhum outro canal do servidor é tocado."""
    if guild.id == config.HOME_GUILD_ID:
        return  # no servidor casa o painel já existe
    # evita duplicar se o bot sair e voltar
    for ch in guild.text_channels:
        if _canal_do_painel(ch):
            return
    overwrites = {
        guild.default_role: _ow(
            view_channel=True,
            send_messages=False,
            add_reactions=False,
            attach_files=False,
            send_tts_messages=False,
            send_voice_messages=False,
            create_public_threads=False,
            create_private_threads=False,
            send_messages_in_threads=False,
            create_polls=False,
        ),
        guild.me: _ow(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            attach_files=True,
            read_message_history=True,
            manage_channels=True,
            manage_messages=True,
        ),
    }
    try:
        canal = await guild.create_text_channel(
            "ᰔ",
            overwrites=overwrites,
            topic=PAINEL_TOPIC,
        )
        await canal.send(view=PainelView())
        print(f"[join] painel criado em {guild.name} ({guild.id})", flush=True)
    except discord.Forbidden:
        print(f"[join] sem permissão pra criar o canal do painel em {guild.name} ({guild.id})", flush=True)
    except Exception as e:
        print(f"[join] erro ao criar painel em {guild.name}: {e}", flush=True)


# ---------- painel imortal: se apagarem, o bot reposta sozinho ----------
_painel_pendente: set = set()  # canais com reenvio em andamento (anti-flood)


def _canal_do_painel(channel) -> bool:
    if not isinstance(channel, discord.TextChannel):
        return False
    topic = channel.topic or ""
    return topic.startswith(PAINEL_TOPIC) or topic.startswith(_PAINEL_TOPIC_ANTIGO)


async def _garantir_painel(canal: discord.TextChannel, delay: float = 0.0):
    """Garante que o painel exista no canal; se tiver sumido, reenvia.
    Vários deletes seguidos geram UM reenvio só (trava por canal)."""
    if canal.id in _painel_pendente:
        return
    _painel_pendente.add(canal.id)
    try:
        if delay:
            await asyncio.sleep(delay)
        try:
            async for msg in canal.history(limit=25):
                if bot.user and msg.author.id == bot.user.id and msg.components:
                    return  # painel ainda está lá, nada a fazer
        except discord.Forbidden:
            pass  # sem ver histórico: manda mesmo assim (pior caso, ADM apaga o extra)
        await canal.send(view=PainelView())
        print(f"[painel] reenviado em {canal.guild.name} #{canal.name}", flush=True)
    except discord.Forbidden:
        print(f"[painel] sem permissão pra reenviar em {canal.guild.name}", flush=True)
    except Exception as e:
        print(f"[painel] erro ao garantir painel: {e}", flush=True)
    finally:
        _painel_pendente.discard(canal.id)


@bot.event
async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent):
    # raw = funciona mesmo pra mensagens fora do cache (ex.: pós-reinício)
    canal = bot.get_channel(payload.channel_id)
    if _canal_do_painel(canal):
        asyncio.create_task(_garantir_painel(canal, delay=5.0))
        return
    # Apagar sincronizado no match cross: sumiu de um lado, some do outro.
    info = matches_ativos.get(payload.channel_id)
    if info and info.get("cross"):
        par = info.get("msgmap", {}).pop(payload.message_id, None)
        if par:
            dest_id, mid = par
            web = info.get("webhooks", {}).get(dest_id)
            if web:
                try:
                    await web.delete_message(mid)
                except Exception:
                    pass


@bot.event
async def on_raw_bulk_message_delete(payload: discord.RawBulkMessageDeleteEvent):
    canal = bot.get_channel(payload.channel_id)
    if _canal_do_painel(canal):
        asyncio.create_task(_garantir_painel(canal, delay=5.0))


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
            origem_t = db.fila_load("texto")
            fila_texto.update(origem_t.keys())
            fila_call.clear()
            origem_c = db.fila_load("call")
            fila_call.update(origem_c.keys())
            fila_origem.clear()
            fila_origem.update({u: g for u, g in {**origem_t, **origem_c}.items() if g})
            print(f"[fila] restauradas: texto={len(fila_texto)} call={len(fila_call)}", flush=True)
        except Exception as e:
            print(f"[fila] erro ao restaurar: {e}", flush=True)
        try:
            await restaurar_matches()
        except Exception as e:
            print(f"[restore] erro: {e}", flush=True)
        # painéis apagados enquanto o bot estava offline: reposta na subida
        # (e migra o tópico antigo pro novo, com o link do server oficial)
        for g in bot.guilds:
            for ch in g.text_channels:
                if _canal_do_painel(ch):
                    if not (ch.topic or "").startswith(PAINEL_TOPIC):
                        try:
                            await ch.edit(topic=PAINEL_TOPIC)
                            print(f"[painel] tópico atualizado em {g.name}", flush=True)
                        except Exception:
                            pass
                    asyncio.create_task(_garantir_painel(ch))
    _init_repo_push()
    _atualizar_censo()
    for g in bot.guilds:
        print(f"[censo] {g.name} ({g.id}): {getattr(g, 'member_count', '?')} membros", flush=True)
    if not PERSIST_STARTED:
        PERSIST_STARTED = True
        asyncio.create_task(_persist_db_task())
    global MATCHMAKER_STARTED
    if not MATCHMAKER_STARTED:
        MATCHMAKER_STARTED = True

        # adota a fila legada primeiro, depois varre (ordem importa: a adoção
        # é o que deixa o pessoal antigo visível pro casamenteiro)
        async def _primeira_varredura():
            try:
                await _adotar_fila_legada()
            except Exception as e:
                print(f"[casamenteiro] erro na adoção da fila legada: {e}", flush=True)
            await _casar_fila("texto")
            await _casar_fila("call")

        asyncio.create_task(_primeira_varredura())
        asyncio.create_task(_casamenteiro_task())



if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        raise SystemExit("DISCORD_TOKEN não definido!")
    bot.run(config.DISCORD_TOKEN)
