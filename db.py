"""SQLite storage for profiles and pair history."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import config

PROFILE_FIELDS = {"nome", "idade", "idade_min", "idade_max", "genero", "sexualidade", "procurando"}


def _connect() -> sqlite3.Connection:
    path = os.getenv("DB_PATH", getattr(config, "DB_PATH", "tinder.db"))
    if path != ":memory:":
        Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS profiles (
                user_id TEXT PRIMARY KEY,
                nome TEXT,
                idade INTEGER,
                idade_min INTEGER,
                idade_max INTEGER,
                genero TEXT,
                sexualidade TEXT,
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


def has_matched(user_a: int | str, user_b: int | str) -> bool:
    a, b = _pair(user_a, user_b)
    with _connect() as conn:
        return conn.execute(
            "SELECT 1 FROM matched_pairs WHERE user_low = ? AND user_high = ?",
            (a, b),
        ).fetchone() is not None


def record_match(user_a: int | str, user_b: int | str) -> None:
    a, b = _pair(user_a, user_b)
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO matched_pairs (user_low, user_high) VALUES (?, ?)",
            (a, b),
        )
