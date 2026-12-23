from __future__ import annotations

import os
import time
import sqlite3
from pathlib import Path
from typing import Any

import config

PROFILE_FIELDS = {"nome", "idade", "idade_min", "idade_max", "genero", "procurando"}


def _db_path() -> str:
    return os.getenv("DB_PATH", getattr(config, "DB_PATH", "dados.db"))


def _fernet():
    from cryptography.fernet import Fernet
    return Fernet(config.DB_CRYPTO_KEY.encode())


def criptografar_bytes(dados: bytes) -> bytes:
    return _fernet().encrypt(dados)


def descriptografar_bytes(dados: bytes) -> bytes:
    return _fernet().decrypt(dados)


def caminho_enc(path=None) -> str:
    p = str(path if path is not None else _db_path())
    return p[:-3] + ".enc" if p.endswith(".db") else p + ".enc"


def preparar_banco() -> None:
    path = _db_path()
    if path == ":memory:" or not getattr(config, "DB_CRYPTO_KEY", ""):
        return
    enc = Path(caminho_enc(path))
    if not enc.exists():
        return
    try:
        plain = descriptografar_bytes(enc.read_bytes())
    except Exception:
        return
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(plain)


def _connect() -> sqlite3.Connection:
    path = _db_path()
    if path != ":memory:":
        Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    preparar_banco()
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS profiles (
                user_id TEXT PRIMARY KEY,
                nome TEXT,
                idade INTEGER,
                idade_min INTEGER,
                idade_max INTEGER,
                genero TEXT,
                procurando TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS matched_pairs (
                user_low TEXT NOT NULL,
                user_high TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_low, user_high)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS fila (
                tipo TEXT NOT NULL,
                user_id TEXT NOT NULL,
                PRIMARY KEY (tipo, user_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS match_sessions (
                channel_id TEXT PRIMARY KEY,
                voice_id TEXT,
                u1 TEXT NOT NULL,
                u2 TEXT NOT NULL,
                tipo TEXT NOT NULL,
                started_at REAL NOT NULL,
                duration INTEGER NOT NULL,
                ended INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        for stmt in (
            "ALTER TABLE fila ADD COLUMN guild_id TEXT",
            "ALTER TABLE match_sessions ADD COLUMN peer_id TEXT",
        ):
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass


def meta_set(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value)
        )


def meta_get(key: str) -> str | None:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None


def get_profile(user_id: int | str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (str(user_id),)).fetchone()
        return dict(row) if row else None


def save_profile(user_id: int | str, **fields: Any) -> None:
    values = {key: value for key, value in fields.items() if key in PROFILE_FIELDS}
    if not values:
        return
    uid = str(user_id)
    with _connect() as conn:
        existing = conn.execute("SELECT 1 FROM profiles WHERE user_id = ?", (uid,)).fetchone()
        if existing:
            assignments = ", ".join(f"{key} = ?" for key in values)
            conn.execute(
                f"UPDATE profiles SET {assignments} WHERE user_id = ?",
                (*values.values(), uid),
            )
        else:
            columns = ["user_id", *values.keys()]
            placeholders = ", ".join("?" for _ in columns)
            conn.execute(
                f"INSERT INTO profiles ({', '.join(columns)}) VALUES ({placeholders})",
                (uid, *values.values()),
            )


def _pair(user_a: int | str, user_b: int | str) -> tuple[str, str]:
    a, b = sorted((str(user_a), str(user_b)))
    return a, b


def record_match(user_a: int | str, user_b: int | str) -> None:
    a, b = _pair(user_a, user_b)
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO matched_pairs (user_low, user_high) VALUES (?, ?)",
            (a, b),
        )


def has_matched(user_a: int | str, user_b: int | str) -> bool:
    a, b = _pair(user_a, user_b)
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM matched_pairs WHERE user_low = ? AND user_high = ?",
            (a, b),
        ).fetchone()
        return row is not None


def fila_add(tipo: str, user_id: int | str, guild_id: int | str | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO fila (tipo, user_id, guild_id) VALUES (?, ?, ?)",
            (tipo, str(user_id), str(guild_id) if guild_id else None),
        )


def fila_remove(tipo: str, user_id: int | str) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM fila WHERE tipo = ? AND user_id = ?",
            (tipo, str(user_id)),
        )


def fila_remove_user(user_id: int | str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM fila WHERE user_id = ?", (str(user_id),))


def fila_load(tipo: str) -> dict[int, int | None]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT user_id, guild_id FROM fila WHERE tipo = ?", (tipo,)
        ).fetchall()
        return {int(r[0]): (int(r[1]) if r[1] else None) for r in rows}


def open_session(channel_id, voice_id, u1, u2, tipo, started_at, duration, peer_id=None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO match_sessions "
            "(channel_id, voice_id, u1, u2, tipo, started_at, duration, ended, peer_id) "
            "VALUES (?,?,?,?,?,?,?,0,?)",
            (
                str(channel_id),
                str(voice_id) if voice_id else None,
                str(u1),
                str(u2),
                tipo,
                float(started_at),
                int(duration),
                str(peer_id) if peer_id else None,
            ),
        )


def end_session(channel_id) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE match_sessions SET ended=1 WHERE channel_id=?",
            (str(channel_id),),
        )


def list_open_sessions() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM match_sessions WHERE ended=0").fetchall()
        return [dict(r) for r in rows]


def cleanup_sessions(days: int = 7) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM match_sessions WHERE ended=1 AND started_at < ?",
            (time.time() - days * 86400,),
        )
