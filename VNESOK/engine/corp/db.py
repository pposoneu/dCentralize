"""SQLite-сховище рушія: стейджинг операцій, відповідність із Firefly III,
документи звітності, підписи, аудит, кеш ШІ та знімки ЄДР."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS staging (
    ext_id TEXT PRIMARY KEY,          -- oschad:<uetr> | mono:<id>
    source TEXT NOT NULL,             -- oschad | mono
    account_key TEXT NOT NULL,        -- oschad | oschad_prev | mono
    ts TEXT NOT NULL,                 -- ISO datetime (Київ)
    amount REAL NOT NULL,             -- зі знаком: + надходження, - списання
    description TEXT,
    counterparty TEXT,
    counterparty_code TEXT,
    counterparty_iban TEXT,
    mcc INTEGER,
    category TEXT,                    -- автоматична категорія
    kind TEXT NOT NULL,               -- deposit | withdrawal | transfer
    transfer_to TEXT,                 -- account_key для переказів
    flags TEXT,                       -- JSON-список приміток для перевірки
    raw TEXT,                         -- вихідний запис JSON
    ff_journal_id TEXT,               -- id групи транзакцій у Firefly III
    pushed_at TEXT,
    linked_to TEXT                    -- ext_id запису, з яким зведено (дзеркальний переказ)
);
CREATE INDEX IF NOT EXISTS staging_ts ON staging(ts);
CREATE TABLE IF NOT EXISTS mirror (
    ff_id TEXT PRIMARY KEY,           -- journal id у Firefly
    group_id TEXT,
    date TEXT NOT NULL,
    type TEXT NOT NULL,               -- deposit|withdrawal|transfer|opening balance|reconciliation
    amount REAL NOT NULL,             -- абсолютна сума
    source_name TEXT,
    destination_name TEXT,
    source_id TEXT,
    destination_id TEXT,
    category TEXT,
    description TEXT,
    external_id TEXT,
    tags TEXT,
    source_type TEXT,                 -- тип рахунку у Firefly: Asset account | Initial balance account | ...
    destination_type TEXT
);
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,               -- mono | oschad | mirror | edr
    trigger TEXT,                     -- schedule | manual | startup
    started_at TEXT, finished_at TEXT,
    status TEXT, message TEXT,
    stats TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,               -- zvit | kosht
    half INTEGER NOT NULL,            -- 1 | 2
    year INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,             -- draft|generated|signing|partially_signed|signed|archived|void
    data TEXT NOT NULL,               -- JSON моделі документа
    overrides TEXT NOT NULL DEFAULT '{}',
    created_at TEXT, updated_at TEXT,
    created_by TEXT, updated_by TEXT,
    legacy INTEGER NOT NULL DEFAULT 0 -- 1 = завантажений архівний документ
);
CREATE TABLE IF NOT EXISTS doc_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    fmt TEXT NOT NULL,                -- xlsx|xls|docx|pdf|p7s|asice|other
    role TEXT NOT NULL DEFAULT 'generated', -- generated|manual|signed|signature|legacy
    path TEXT NOT NULL,
    filename TEXT,
    sha256 TEXT,
    kupyna TEXT,
    created_at TEXT,
    created_by TEXT
);
CREATE TABLE IF NOT EXISTS signatures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    role TEXT NOT NULL,               -- director | finance_director
    method TEXT NOT NULL,             -- monokep | manual
    status TEXT NOT NULL,             -- pending | signed | canceled | expired | rejected
    request_id TEXT,
    deeplink TEXT,
    signer_name TEXT, signer_tin TEXT, cert_serial TEXT,
    signature_path TEXT,
    signed_at TEXT, created_at TEXT, updated_at TEXT,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, actor TEXT, action TEXT, object TEXT, details TEXT
);
CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY, created_at TEXT, provider TEXT, content TEXT
);
CREATE TABLE IF NOT EXISTS inventory_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ord INTEGER NOT NULL DEFAULT 0,
    code TEXT,                        -- субрахунок (напр. 104, 112) — необов'язково
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,
    received TEXT,                    -- дата надходження (ISO)
    name TEXT NOT NULL,
    unit TEXT,
    qty REAL,
    price REAL,
    nomenclature TEXT,
    location TEXT,                    -- місце зберігання, відповідальна особа
    writeoff_date TEXT,
    writeoff_basis TEXT,
    note TEXT,
    source TEXT,                      -- import | manual | bank:<ext_id>
    created_at TEXT, updated_at TEXT, created_by TEXT, updated_by TEXT,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS inventory_items_group ON inventory_items(group_id, ord);
CREATE TABLE IF NOT EXISTS inventory_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER, ts TEXT, actor TEXT, action TEXT, changes TEXT
);
-- ---------------------------------------------------------------- ризик-аналітика
CREATE TABLE IF NOT EXISTS bureaus (            -- профбюро факультетів (перша лінія ризик-менеджменту)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    note TEXT
);
CREATE TABLE IF NOT EXISTS members (            -- реєстр членів (з імпорту реєстру або вручну)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ext_id TEXT,
    full_name TEXT,
    bureau_id INTEGER,
    course INTEGER,                   -- 1–4 бакалаврат, 5–6 магістратура
    level TEXT,
    grp TEXT,
    joined_on TEXT,
    left_on TEXT,
    leave_reason TEXT,                -- voluntary | graduation | other
    position TEXT,
    source TEXT NOT NULL DEFAULT 'import',
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS members_bureau ON members(bureau_id);
CREATE INDEX IF NOT EXISTS members_ext ON members(ext_id);
CREATE TABLE IF NOT EXISTS dues_charges (       -- списання підписки monobank на внески (від profBOT, corp/bot_link.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_ext TEXT NOT NULL,         -- «spilka:<uid>» — як members.ext_id
    sub_id TEXT NOT NULL,
    amount REAL NOT NULL,             -- грн
    status TEXT NOT NULL,             -- success | failed
    charged_at TEXT NOT NULL,
    purpose TEXT,
    created_at TEXT,
    UNIQUE (sub_id, charged_at, status)
);
CREATE INDEX IF NOT EXISTS dues_charges_m ON dues_charges(member_ext);
CREATE TABLE IF NOT EXISTS dues_assign (        -- ручне призначення платежу члену (member_id=0 — «не внесок члена»)
    ext_id TEXT PRIMARY KEY,
    member_id INTEGER,
    updated_at TEXT,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS expel_cases (        -- справи про виключення за несплату членських внесків
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER,
    ext_id TEXT,
    name_enc TEXT,                    -- ПІБ на момент відкриття справи (AES-256-GCM)
    bureau_id INTEGER,
    status TEXT NOT NULL,             -- held | sent | paid | excluded | cancelled
    debt_months INTEGER,
    debt_amount REAL,
    debt_list TEXT,                   -- JSON ["2026-09", …]
    as_of TEXT,
    files TEXT,                       -- JSON [{"fmt","path","name"}]
    ai TEXT,                          -- хто склав обґрунтування: модель локального ШІ або «шаблон»
    sent_at TEXT,
    sent_to TEXT,
    note TEXT,
    created_at TEXT, updated_at TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS expel_member ON expel_cases(member_id, status);
CREATE TABLE IF NOT EXISTS notify_outbox (      -- черга повідомлень у Strike (Matrix) та інші канали
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,            -- strike
    ref TEXT,
    text TEXT NOT NULL,
    html TEXT,
    files TEXT,                       -- JSON [{"path","name","mime"}]
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | sent | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS membership_moves (   -- рух членства за квартал (ручне внесення / уточнення)
    bureau_id INTEGER NOT NULL,
    quarter TEXT NOT NULL,
    start_count INTEGER,
    joined INTEGER,
    left_voluntary INTEGER,
    left_graduation INTEGER,
    left_other INTEGER,
    courses TEXT,                     -- JSON {"1": n, …, "6": n} на початок кварталу
    updated_at TEXT,
    updated_by TEXT,
    PRIMARY KEY (bureau_id, quarter)
);
CREATE TABLE IF NOT EXISTS positions (          -- обов'язкові посади профбюро
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    critical INTEGER NOT NULL DEFAULT 0,
    ord INTEGER NOT NULL DEFAULT 0,
    aliases TEXT
);
CREATE TABLE IF NOT EXISTS staff (              -- хто обіймає посаду в профбюро, резерв
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bureau_id INTEGER NOT NULL,
    position_id INTEGER NOT NULL,
    holder TEXT,
    course INTEGER,
    reserve TEXT,
    member_id INTEGER,
    source TEXT NOT NULL DEFAULT 'manual',
    updated_at TEXT,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS risks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    kind TEXT NOT NULL,               -- auto | manual
    auto_key TEXT UNIQUE,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    bureau_id INTEGER,                -- носій ризику (NULL — ППОС загалом)
    owner TEXT,
    probability INTEGER,
    impact INTEGER,
    financial REAL,
    calc TEXT,                        -- JSON: показники й формула автоматичного ризику
    response TEXT,                    -- reduce | avoid | transfer | accept
    measures TEXT,
    due TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    residual_p INTEGER,
    residual_i INTEGER,
    created_at TEXT, updated_at TEXT,
    created_by TEXT, updated_by TEXT,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS risk_snapshots (
    risk_id INTEGER NOT NULL,
    quarter TEXT NOT NULL,
    probability INTEGER, impact INTEGER, score INTEGER, financial REAL,
    residual_p INTEGER, residual_i INTEGER,
    ts TEXT,
    PRIMARY KEY (risk_id, quarter)
);
CREATE TABLE IF NOT EXISTS risk_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    risk_id INTEGER NOT NULL,
    ts TEXT NOT NULL,
    actor TEXT,
    action TEXT,
    changes TEXT
);
CREATE TABLE IF NOT EXISTS compliance_items (   -- зобов'язання: законодавчі й внутрішні строки
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    title TEXT NOT NULL,
    basis TEXT,
    authority TEXT,                   -- ДПС | Держстат | ППОС | Профбюро | інше
    group_key TEXT NOT NULL,          -- tax | standards | internal | bureau
    recurrence TEXT NOT NULL,         -- annual | quarterly | monthly | halfyear | once
    rule TEXT,                        -- JSON правила строку
    fine REAL,
    severity INTEGER NOT NULL DEFAULT 3,
    responsible TEXT,
    condition TEXT,
    auto TEXT,                        -- автоматичне визначення статусу (zvit|kosht|compliance|bcp|payments)
    builtin INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    ord INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS compliance_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    bureau_id INTEGER NOT NULL DEFAULT 0,
    period TEXT NOT NULL,
    due TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | filed | na
    filed_on TEXT,
    fined INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    updated_at TEXT,
    updated_by TEXT,
    UNIQUE (item_id, bureau_id, period)
);
CREATE TABLE IF NOT EXISTS edr_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, source TEXT, data TEXT, changed INTEGER
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is not None and path is None:
            return _conn
        p = path or config.settings.db_path
        p.parent.mkdir(parents=True, exist_ok=True)
        if path is None:
            _adopt_legacy_files(p.parent)
        conn = sqlite3.connect(str(p), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        _migrate(conn)
        _migrate_titles(conn)
        _migrate_brand(conn)
        from . import vault
        vault.migrate(conn)               # ПІБ членів — лише в зашифрованому вигляді
        _conn = conn
        return conn


# колонки, додані після першого випуску: (таблиця, колонка, тип)
_ADDED_COLUMNS = (("mirror", "source_type", "TEXT"), ("mirror", "destination_type", "TEXT"),
                  # реєстр членів із SPILKA і облік внесків (23.11.2026)
                  ("members", "status", "TEXT"), ("members", "pay_method", "TEXT"), ("members", "pay_note", "TEXT"),
                  ("members", "pay_hint", "TEXT"),
                  # сповіщення Strike конкретним особам (листи на підпис, ЄДР) — замість пошти (25.11.2026)
                  ("notify_outbox", "recipients", "TEXT"))


# ------------------------------------------------------------------ нові назви модулів (26.11.2026)
# Модуль діловодства тепер SPILKA, фінансовий — VNESOK. Ключ каналу, стан синхронізації й ідентифікатори членів,
# збережені під старою назвою, переймаються один раз (ПІБ перешифровується: ідентифікатор входить до AAD).
_LEGACY_FILES = [("keys/link_profdoc.key", "keys/link_spilka.key")]
_LEGACY_KV = {"profdoc_link_server_pub": "spilka_link_server_pub", "profdoc_sync": "spilka_sync"}
_LEGACY_PREFIX, _PREFIX = "profdoc", "spilka"
_BRAND_FLAG = "migration_brand_2026_11_26"


def _adopt_legacy_files(data_dir: Path) -> None:
    for old, new in _LEGACY_FILES:
        src, dst = data_dir / old, data_dir / new
        if src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)


def _migrate_brand(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (_BRAND_FLAG,)).fetchone():
        return
    from . import vault
    for old, new in _LEGACY_KV.items():
        if not conn.execute("SELECT 1 FROM kv WHERE key=?", (new,)).fetchone():
            conn.execute("UPDATE kv SET key=? WHERE key=?", (new, old))
        conn.execute("DELETE FROM kv WHERE key=?", (old,))
    like = _LEGACY_PREFIX + ":%"
    for r in conn.execute("SELECT id, ext_id, full_name FROM members WHERE ext_id LIKE ?", (like,)).fetchall():
        ext = _PREFIX + r["ext_id"][len(_LEGACY_PREFIX):]
        name = r["full_name"]
        if vault.is_enc(name):
            plain = vault.dec(name, vault.member_aad(r["ext_id"]))
            name = vault.enc(plain, vault.member_aad(ext)) if plain is not None else None
        conn.execute("UPDATE members SET ext_id=?, full_name=? WHERE id=?", (ext, name, r["id"]))
    conn.execute("UPDATE members SET source=? WHERE source=?", (_PREFIX, _LEGACY_PREFIX))
    conn.execute("UPDATE dues_charges SET member_ext=? || substr(member_ext, ?) WHERE member_ext LIKE ?",
                 (_PREFIX, len(_LEGACY_PREFIX) + 1, like))
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES(?,?,?)", (_BRAND_FLAG, '"done"', now_iso()))


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, ctype in _ADDED_COLUMNS:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ctype}")
    # записи черги сповіщень, створені до перейменування Riot → Strike, переходять на канал strike
    conn.execute("UPDATE notify_outbox SET channel='strike' WHERE channel='riot'")


# ------------------------------------------------------------------ перейменування посад (20.11.2026)
# «Директор» → «Голова», «Фінансовий директор» → «Головний бухгалтер» у збережених налаштуваннях
# і в шаблонах, завантажених користувачем. Документи, реєстр і підписи не змінюються.
_TITLES_FLAG = "migration_titles_2026_11_20"
_TITLES_KV = ("org_manual", "finance_director", "risk_settings", "categorization_rules", "dues_distribution")
_TITLES_KV_KEYS: tuple = ()
_TITLES_COLUMNS = {"risks": ("title", "description", "owner", "measures"),
                   "compliance_items": ("title", "basis", "responsible", "condition"),
                   "positions": ("title",)}


def _migrate_titles(conn: sqlite3.Connection) -> None:
    from . import titles
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (_TITLES_FLAG,)).fetchone():
        return
    for key in _TITLES_KV + _TITLES_KV_KEYS:
        row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row and row["value"]:
            new = titles.rename_stored(row["value"], keys=key in _TITLES_KV_KEYS)
            if new != row["value"]:
                conn.execute("UPDATE kv SET value=? WHERE key=?", (new, key))
    for table, cols in _TITLES_COLUMNS.items():
        for r in conn.execute(f"SELECT id, {', '.join(cols)} FROM {table}").fetchall():
            upd = {c: titles.rename_stored(r[c]) for c in cols if r[c]}
            upd = {c: v for c, v in upd.items() if v != r[c]}
            if upd:
                conn.execute(f"UPDATE {table} SET {', '.join(c + '=?' for c in upd)} WHERE id=?", (*upd.values(), r["id"]))
    tdir = config.settings.data_dir / "templates"
    if tdir.exists():
        for p in tdir.rglob("*.docx"):
            try:
                data = p.read_bytes()
                new = titles.rename_docx_bytes(data)
                if new != data:
                    p.with_name(p.name + ".до-20261120").write_bytes(data)
                    p.write_bytes(new)
            except Exception:  # noqa: BLE001 — пошкоджений шаблон не має зупиняти запуск
                pass
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES(?,?,?)", (_TITLES_FLAG, '"done"', now_iso()))


def reset_connection() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = None


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = connect()
    with _lock:
        conn.execute("BEGIN")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def q(sql: str, *args: Any) -> list[sqlite3.Row]:
    with _lock:
        return connect().execute(sql, args).fetchall()


def q1(sql: str, *args: Any) -> sqlite3.Row | None:
    with _lock:
        return connect().execute(sql, args).fetchone()


def ex(sql: str, *args: Any) -> int:
    with _lock:
        cur = connect().execute(sql, args)
        return cur.lastrowid or cur.rowcount


def ex_count(sql: str, *args: Any) -> int:
    """UPDATE/DELETE: кількість змінених рядків (ex() для них повертає lastrowid з'єднання)."""
    with _lock:
        return connect().execute(sql, args).rowcount


def kv_get(key: str, default: Any = None) -> Any:
    row = q1("SELECT value FROM kv WHERE key=?", key)
    if row is None or row["value"] is None:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return row["value"]


def kv_set(key: str, value: Any) -> None:
    ex("INSERT INTO kv(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
       key, json.dumps(value, ensure_ascii=False), now_iso())


def audit(actor: str, action: str, obj: str = "", details: Any = None) -> None:
    ex("INSERT INTO audit(ts,actor,action,object,details) VALUES(?,?,?,?,?)",
       now_iso(), actor or "system", action, obj, json.dumps(details, ensure_ascii=False) if details is not None else None)


def row_dict(r: sqlite3.Row | None) -> dict | None:
    return dict(r) if r is not None else None
