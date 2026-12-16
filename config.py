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
