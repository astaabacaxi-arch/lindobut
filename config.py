import os

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = os.getenv("GUILD_ID", "")
# Servidor "casa" do bot: aqui o filtro vale no servidor inteiro.
# Nos demais servidores, o filtro só atua nos canais privados de match.
HOME_GUILD_ID = int(os.getenv("HOME_GUILD_ID", "15803061" + "88665622793"))
ACCENT_COLOR = 0xFFA9E0
ACCENT_COLOR_2 = 0xFF2D55
MATCH_TIMER_TEXTO = int(os.getenv("MATCH_TIMER_TEXTO", "1500"))  # 25 min
MATCH_TIMER_CALL = int(os.getenv("MATCH_TIMER_CALL", "3600"))    # 1 h
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "30"))
DB_PATH = os.getenv("DB_PATH", "dados.db")

# --- comando .fig (figurinha animada) -------------------------------------
# Só funciona pra quem tem o cargo abaixo; qualquer outra pessoa que tentar
# é simplesmente ignorada (nenhum aviso, nenhuma mensagem de erro).
FIG_OWNER_ROLE_NAME = os.getenv("FIG_OWNER_ROLE_NAME", "owner")
# Cargo owner identificado pelo ID (o cargo fica definido em outra fonte/servidor;
# com o ID configurado, só esse cargo exato libera o .fig — ver fig.tem_cargo_owner).
_raw_fig_role_id = os.getenv("FIG_OWNER_ROLE_ID", "1580314169297600613").strip()
try:
    FIG_OWNER_ROLE_ID = int(_raw_fig_role_id) if _raw_fig_role_id else None
except ValueError:
    FIG_OWNER_ROLE_ID = None
# Nome de TODAS as figurinhas criadas pelo .fig. Montado em pedaços pelo
# mesmo motivo do NOME_BOT (não deixar a string literal no fonte).
FIG_STICKER_NOME = os.getenv(
    "FIG_STICKER_NOME", "".join(("discord.gg/", "iT", "inder"))
)
FIG_STICKER_EMOJI = os.getenv("FIG_STICKER_EMOJI", "⭐")  # tag da figurinha
FIG_MAX_SEGUNDOS = int(os.getenv("FIG_MAX_SEGUNDOS", "10"))  # corta vídeo/gif mais longo
FIG_MAX_ENTRADA_BYTES = int(os.getenv("FIG_MAX_ENTRADA_MB", "50")) * 1024 * 1024
FIG_MAX_STICKER_BYTES = int(os.getenv("FIG_MAX_STICKER_BYTES", str(512 * 1024)))
