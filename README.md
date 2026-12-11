# iTinder Bot

Discord matching bot with a persistent SQLite profile store, text/call queues, mutual age and target-gender filters, private match channels, and a standard Discord embed for match announcements.

## Run

Use a host intended for continuously running applications (for example, a VPS or a dedicated bot-hosting service). GitHub Actions in this repository is only for short source validation and does not host the bot.

Set `DISCORD_TOKEN` in the host's secret/environment settings, then run:

```sh
python -m pip install -r requirements.txt
python bot.py
```

Optional settings: `GUILD_ID`, `MATCH_TIMER_SECONDS` (default 600), `COOLDOWN_SECONDS` (default 30), and `DB_PATH` (default `tinder.db`).

The profile form keeps the user's gender and replaces sexuality with a required multi-select for who they seek. Matches require reciprocal target-gender acceptance and mutually compatible age ranges.
