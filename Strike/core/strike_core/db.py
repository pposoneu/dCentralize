"""Стан strike-core у SQLite: акаунти, підрозділи, засідання, запити на підпис, розсилки, черга доставки в SPILKA, журнал."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    email TEXT PRIMARY KEY,
    user_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    positions TEXT NOT NULL DEFAULT '[]',
    status_hash TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    password_set_at REAL
);
CREATE TABLE IF NOT EXISTS units (
    unit_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    short TEXT NOT NULL DEFAULT '',
    space_id TEXT,
    chat_id TEXT,
    meeting_id TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    deleted_at REAL
);
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL,
    room_id TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    date TEXT NOT NULL DEFAULT '',
    time TEXT NOT NULL DEFAULT '',
    place TEXT NOT NULL DEFAULT '',
    agenda TEXT NOT NULL DEFAULT '[]',
    convened_by TEXT,
    announced_at REAL,
    started_by TEXT,
    started_at REAL,
    ended_at REAL,
    egress_id TEXT,
    lk_room TEXT,
    attendance TEXT NOT NULL DEFAULT '{}',
    recording_path TEXT,
    audio_path TEXT,
    transcript TEXT,
    spilka_ref TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS meetings_room ON meetings(room_id, status);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at REAL NOT NULL,
    last_error TEXT,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sign_requests (
    id TEXT PRIMARY KEY,                -- «<doc_id>:<sig_id>» з SPILKA
    doc_id INTEGER NOT NULL,
    sig_id INTEGER NOT NULL,
    email TEXT NOT NULL,
    user_id TEXT NOT NULL,
    room_id TEXT NOT NULL,
    event_id TEXT,                      -- повідомлення із запитом
    file_event_id TEXT,                 -- PDF документа
    title TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL DEFAULT '',
    doc_date TEXT NOT NULL DEFAULT '',
    position TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    pdf_sha256 TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,               -- pending|delivering|signed|paper|rejected|closed
    result TEXT,
    reply_file TEXT,                    -- файл підпису, що чекає на доставку в SPILKA
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sign_requests_room ON sign_requests(room_id, status);
CREATE TABLE IF NOT EXISTS seen_events (event_id TEXT PRIMARY KEY, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS broadcasts (
    id TEXT PRIMARY KEY,
    doc_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    results TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""

JSON_FIELDS = {"positions", "agenda", "attendance", "results"}


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        with self._lock:
            self._rename_legacy_columns()
            self._conn.executescript(SCHEMA)

    # Нові назви модулів (26.11.2026): посилання на протокол у модулі діловодства тепер spilka_ref
    _LEGACY_COLUMNS = (("meetings", "profdoc_ref", "spilka_ref"),)

    def _rename_legacy_columns(self) -> None:
        for table, old, new in self._LEGACY_COLUMNS:
            cols = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if old in cols and new not in cols:
                self._conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")

    # --- загальне ---
    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._decode(dict(r)) for r in rows]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, args)
            return cur.lastrowid or cur.rowcount

    @staticmethod
    def _decode(row: dict) -> dict:
        for k in JSON_FIELDS & row.keys():
            try:
                row[k] = json.loads(row[k]) if row[k] else ([] if k != "attendance" else {})
            except (TypeError, ValueError):
                pass
        return row

    def upsert(self, table: str, key: str, values: dict[str, Any]) -> None:
        values = {k: (json.dumps(v, ensure_ascii=False) if k in JSON_FIELDS and not isinstance(v, str) else v)
                  for k, v in values.items()}
        cols = list(values)
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != key)
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT({key}) DO UPDATE SET {updates}"
        self.x(sql, tuple(values[c] for c in cols))

    def update(self, table: str, key: str, key_value: Any, values: dict[str, Any]) -> None:
        values = {k: (json.dumps(v, ensure_ascii=False) if k in JSON_FIELDS and not isinstance(v, str) else v)
                  for k, v in values.items()}
        sets = ",".join(f"{c}=?" for c in values)
        self.x(f"UPDATE {table} SET {sets} WHERE {key}=?", (*values.values(), key_value))

    def get_kv(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        self.x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def log(self, actor: str, action: str, detail: Any = "") -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        self.x("INSERT INTO journal(ts,actor,action,detail) VALUES(?,?,?,?)", (time.time(), actor, action, detail))
