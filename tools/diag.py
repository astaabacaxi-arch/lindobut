"""Diagnóstico SOMENTE LEITURA: servers do bot, permissões, canais e 2FA.
Roda no GitHub Actions (que tem acesso à API do Discord). Não altera nada.
"""
import json
import os
import urllib.request

TOKEN = os.environ["DISCORD_TOKEN"]
API = "https://discord.com/api/v10"

P = {
    "ADMINISTRATOR": 1 << 3,
    "VIEW_CHANNEL": 1 << 10,
    "MANAGE_CHANNELS": 1 << 4,
    "MANAGE_ROLES": 1 << 28,
    "MANAGE_MESSAGES": 1 << 13,
    "SEND_MESSAGES": 1 << 11,
    "EMBED_LINKS": 1 << 14,
    "ATTACH_FILES": 1 << 15,
    "READ_MESSAGE_HISTORY": 1 << 16,
    "ADD_REACTIONS": 1 << 6,
    "MENTION_EVERYONE": 1 << 17,
    "USE_EXTERNAL_EMOJIS": 1 << 18,
    "USE_EXTERNAL_STICKERS": 1 << 37,
    "SEND_TTS_MESSAGES": 1 << 12,
    "CREATE_PUBLIC_THREADS": 1 << 35,
    "CREATE_PRIVATE_THREADS": 1 << 36,
    "SEND_MESSAGES_IN_THREADS": 1 << 38,
    "USE_APPLICATION_COMMANDS": 1 << 31,
    "CONNECT": 1 << 20,
    "SPEAK": 1 << 21,
    "STREAM": 1 << 9,
    "MOVE_MEMBERS": 1 << 24,
    "USE_VAD": 1 << 25,
    "PRIORITY_SPEAKER": 1 << 8,
    "USE_EMBEDDED_ACTIVITIES": 1 << 39,
    "USE_SOUNDBOARD": 1 << 42,
    "USE_EXTERNAL_SOUNDS": 1 << 45,
    "SEND_VOICE_MESSAGES": 1 << 46,
    "SEND_POLLS": 1 << 49,
}

ESSENCIAIS = [
    "VIEW_CHANNEL", "MANAGE_CHANNELS", "MANAGE_ROLES", "MANAGE_MESSAGES",
    "SEND_MESSAGES", "EMBED_LINKS", "ATTACH_FILES", "READ_MESSAGE_HISTORY",
    "ADD_REACTIONS", "SEND_VOICE_MESSAGES", "CONNECT", "SPEAK", "MOVE_MEMBERS",
]


def get(path):
    req = urllib.request.Request(
        API + path,
        headers={"Authorization": "Bot " + TOKEN, "User-Agent": "CupidoDiag/1.1"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def nomes(bits: int) -> list:
    return [n for n, b in P.items() if bits & b]


def main():
    me = get("/users/@me")
    print(f"BOT: {me.get('username')} (id {me.get('id')})")
    print(f"2FA DO DONO DO BOT (mfa_enabled): {'SIM' if me.get('mfa_enabled') else 'NAO ❌'}")
    guilds = get("/users/@me/guilds")
    print(f"SERVIDORES: {len(guilds)}")
    for g in guilds:
        gid = g["id"]
        perms = int(g.get("permissions", 0))
        admin = bool(perms & P["ADMINISTRATOR"])
        print("\n" + "=" * 60)
        print(f"SERVER: {g.get('name')} (id {gid})")
        print(f"  admin: {'SIM' if admin else 'NAO'}")
        if not admin:
            faltando = [n for n in ESSENCIAIS if not perms & P[n]]
            print(f"  permissões essenciais faltando: {faltando or 'nenhuma'}")
        try:
            detalhe = get(f"/guilds/{gid}")
            mfa = detalhe.get("mfa_level", 0)
            print(f"  exige 2FA pra moderação (mfa_level): {'SIM ⚠️' if mfa == 1 else 'não'}")
        except Exception as e:
            print(f"  [erro ao obter detalhes do guild: {e}]")
        try:
            channels = get(f"/guilds/{gid}/channels")
        except Exception as e:
            print(f"  [erro ao listar canais: {e}]")
            continue
        roles = {}
        try:
            roles = {r["id"]: r for r in get(f"/guilds/{gid}/roles")}
        except Exception:
            pass
        tem_painel = False
        for ch in channels:
            nome = ch.get("name") or ""
            topic = ch.get("topic") or ""
            interesse = (
                "ᰔ" in nome
                or topic.startswith("Painel iTinder")
                or topic.startswith("Server oficial do bot")
                or topic.startswith("Match ")
            )
            if not interesse:
                continue
            tem_painel = True
            tipo = {0: "texto", 2: "voz"}.get(ch.get("type"), str(ch.get("type")))
            print(f"\n  CANAL: #{nome} ({tipo}, id {ch['id']})")
            if topic:
                print(f"    topic: {topic[:80]}")
            for ow in ch.get("permission_overwrites", []):
                alvo = "@everyone" if ow["id"] == gid else (
                    f"cargo {roles.get(ow['id'], {}).get('name', ow['id'])}" if ow.get("type") == 0 else f"membro {ow['id']}"
                )
                allow = sorted(nomes(int(ow.get("allow", 0))))
                deny = sorted(nomes(int(ow.get("deny", 0))))
                print(f"    {alvo}:")
                if allow:
                    print(f"      PERMITE: {allow}")
                if deny:
                    print(f"      NEGA:    {deny}")
        if not tem_painel:
            print("  ⚠️ CANAL ᰔ NÃO EXISTE NESSE SERVER (criação falhou ou bot entrou com código antigo)")


if __name__ == "__main__":
    main()
