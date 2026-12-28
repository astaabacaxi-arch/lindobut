import base64
import os


def _segredo(nome: str) -> str:
    valor = os.getenv(nome, "").strip()
    if valor:
        return valor
    bruto = _BLOB.get(nome, "")
    if not bruto:
        return ""
    return bytes(b ^ 0xA5 for b in base64.b64decode(bruto)).decode()


def _int_segredo(nome: str) -> int:
    try:
        return int(_segredo(nome) or 0)
    except ValueError:
        return 0


_BLOB = {
    "HOME_GUILD_ID": "lJCdlZaVk5SdnZOTkJOXl5Kclg==",
    "LINK_LIBERADO_USER_ID": "lJCQkJ2cl5yQnJCWkpGVlJ2SnQ==",
    "FIG_OWNER_ROLE_ID": "lJCdlZaUkZSTnJeckpOVlZOUlg==",
    "BOT_NOME": "zPHMy8HA1w==",
    "SERVER_INVITE_URL": "zdHR1dafiorBzNbGytfBi8LCiuL21uLX3fXmws8=",
    "FIG_STICKER_NOME": "wczWxsrXwYvCworM8czLwcDX",
    "DB_CRYPTO_KEY": "/87W/cLpzvX93/bt4Oyc9oj/yeL05siXkpbDnMLk19+X0taUlZTX+sr9kZg=",
}

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = os.getenv("GUILD_ID", "")
# Servidor principal: o filtro de moderação vale para todos os canais.
HOME_GUILD_ID = 1580306188665622793
BOT_NOME = _segredo("BOT_NOME") or "bot"
SERVER_INVITE_URL = _segredo("SERVER_INVITE_URL")
LINK_LIBERADO_USER_ID = _int_segredo("LINK_LIBERADO_USER_ID")
ACCENT_COLOR = 0xFFA9E0
ACCENT_COLOR_2 = 0xFF2D55
MATCH_TIMER_TEXTO = int(os.getenv("MATCH_TIMER_TEXTO", "1500"))
MATCH_TIMER_CALL = int(os.getenv("MATCH_TIMER_CALL", "3600"))
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "30"))
DB_PATH = os.getenv("DB_PATH", "dados.db")
DB_CRYPTO_KEY = _segredo("DB_CRYPTO_KEY")

FIG_OWNER_ROLE_NAME = os.getenv("FIG_OWNER_ROLE_NAME", "owner")
_raw_fig_role_id = _segredo("FIG_OWNER_ROLE_ID")
try:
    FIG_OWNER_ROLE_ID = int(_raw_fig_role_id) if _raw_fig_role_id else None
except ValueError:
    FIG_OWNER_ROLE_ID = None

# Cargo de boost: permite mandar link sem ser apagado, EXCETO link de
# servidor Discord (discord.gg/xxx etc.), que continua sendo bloqueado.
BOOST_ROLE_NAME = os.getenv("BOOST_ROLE_NAME", "✦")
# Painel de boost: canal privado, só acessível por quem tem o cargo de boost.
BOOST_PANEL_CHANNEL_NAME = os.getenv("BOOST_PANEL_CHANNEL_NAME", "boost")
BOOST_PANEL_TOPIC = os.getenv("BOOST_PANEL_TOPIC", "Painel de Boost")
# Mensagem exibida pra quem tentar usar o painel sem impulsionar o servidor.
# Sem emoji, como pedido.
BOOST_PANEL_AVISO = os.getenv(
    "BOOST_PANEL_AVISO",
    "Este painel é exclusivo para quem impulsionou o servidor. "
    "Dê um boost no servidor para desbloquear todos os benefícios.",
)
FIG_STICKER_NOME = _segredo("FIG_STICKER_NOME") or "figurinha"
FIG_STICKER_EMOJI = os.getenv("FIG_STICKER_EMOJI", "⭐")
FIG_MAX_SEGUNDOS = int(os.getenv("FIG_MAX_SEGUNDOS", "10"))
FIG_MAX_ENTRADA_BYTES = int(os.getenv("FIG_MAX_ENTRADA_MB", "50")) * 1024 * 1024
FIG_MAX_STICKER_BYTES = int(os.getenv("FIG_MAX_STICKER_BYTES", str(512 * 1024)))
