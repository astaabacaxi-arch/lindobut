import os

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = os.getenv("GUILD_ID", "")
ACCENT_COLOR = 0xFFA9E0
ACCENT_COLOR_2 = 0xFF2D55
MATCH_TIMER_SECONDS = int(os.getenv("MATCH_TIMER_SECONDS", "600"))
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "30"))
DB_PATH = os.getenv("DB_PATH", "tinder.db")
