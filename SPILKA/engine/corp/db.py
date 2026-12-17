"""SQLite-сховище рушія SPILKA: документи за бланками, додатки, підписи, реєстрація,
версії Інструкції, аудит, кеш ШІ, реєстр членів (зашифрований), імпорт архіву."""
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
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blank_no INTEGER NOT NULL,           -- номер бланка (додатка до Інструкції); 44/45 — Кошторис/Звіт VNESOK
    kind TEXT NOT NULL DEFAULT 'form',   -- form | zvit | kosht
    title TEXT,                          -- заголовок до тексту («Про …») або коротка назва
    unit TEXT,                           -- структурний підрозділ (код за п. 9.7)
    status TEXT NOT NULL DEFAULT 'draft',-- draft|ready|signing|partially_signed|signed|archived|void
    vals TEXT NOT NULL DEFAULT '{}',     -- значення полів
    doc_date TEXT, reg_number TEXT, reg_date TEXT, journal TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    parent_id INTEGER,                   -- документ, до якого цей є додатком
    paperless_id INTEGER,                -- документ в архіві Paperless-ngx
    checks TEXT, ai_review TEXT,
    created_at TEXT, updated_at TEXT, created_by TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS docs_status ON docs(status);
CREATE TABLE IF NOT EXISTS doc_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    role TEXT NOT NULL,                  -- generated|package|signature|signed|manual
    fmt TEXT NOT NULL, path TEXT NOT NULL, filename TEXT, sha256 TEXT, kupyna TEXT, pages INTEGER,
    created_at TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    copies INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,                -- file | doc
    orig_path TEXT, orig_name TEXT,      -- завантажений файл
    linked_doc_id INTEGER,               -- документ SPILKA, що є додатком
    pdf_path TEXT, pages INTEGER,
    stapled INTEGER NOT NULL DEFAULT 0,  -- зброшуровано: кількість аркушів не зазначається (п. 10.5)
    created_at TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS signatures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,
    role TEXT NOT NULL, position TEXT, name TEXT, email TEXT,
    method TEXT NOT NULL DEFAULT 'email',-- email | monokep | paper
    status TEXT NOT NULL DEFAULT 'pending', -- pending|sent|signed|rejected|canceled
    token TEXT, token_expires TEXT,
    request_id TEXT, deeplink TEXT,
    signature_path TEXT, signature_name TEXT,
    comment TEXT,
    sent_at TEXT, reminded_at TEXT, signed_at TEXT, created_at TEXT, updated_at TEXT, raw TEXT
);
CREATE INDEX IF NOT EXISTS signatures_token ON signatures(token);
CREATE TABLE IF NOT EXISTS registry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    journal TEXT NOT NULL,               -- ключ журналу (послідовності номерів)
    scope TEXT NOT NULL,                 -- рік «2026» або навчальний рік «2026-2027»
    seq INTEGER NOT NULL,
    reg_number TEXT NOT NULL,
    reg_date TEXT NOT NULL,
    direction TEXT NOT NULL,             -- int | out | in | appeal
    doc_id INTEGER, paperless_id INTEGER,
    kind TEXT, summary TEXT, correspondent TEXT, case_index TEXT, executor TEXT, deadline TEXT,
    extra TEXT, created_at TEXT, created_by TEXT, canceled INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS registry_seq ON registry(journal, scope, seq);
CREATE TABLE IF NOT EXISTS registry_history (      -- журнали реєстрації: хто, коли й що змінив (journals.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT, registry_id INTEGER NOT NULL, ts TEXT, actor TEXT, action TEXT, changes TEXT
);
CREATE INDEX IF NOT EXISTS registry_history_rid ON registry_history(registry_id);
CREATE TABLE IF NOT EXISTS instruction_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT, file_name TEXT, file_path TEXT, sha256 TEXT, data_path TEXT,
    pages INTEGER, uploaded_at TEXT, uploaded_by TEXT, active INTEGER NOT NULL DEFAULT 0, paperless_id INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS incoming (
    paperless_id INTEGER PRIMARY KEY,
    status TEXT, result TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS strike_outbox (      -- сповіщення від бота Strike (замість листів); черга на випадок недоступності
    id INTEGER PRIMARY KEY AUTOINCREMENT, recipients TEXT NOT NULL, text TEXT NOT NULL, html TEXT, ref TEXT,
    status TEXT NOT NULL DEFAULT 'pending',      -- pending | sent | failed
    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, result TEXT, created_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, action TEXT, object TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS ai_cache (key TEXT PRIMARY KEY, created_at TEXT, provider TEXT, content TEXT);
CREATE TABLE IF NOT EXISTS edr_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, data TEXT, changed INTEGER);
-- Реєстр членів Профспілки (п. 18.6, 21.3.6 Інструкції): персональні дані — лише зашифровані (corp/crypto.py),
-- пошук — за «сліпими» індексами *_idx; факультет, група, статус і дати — відкриті (фільтри, статистика)
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE,            -- випадковий ідентифікатор запису (входить до AAD шифрування)
    faculty TEXT, grp TEXT, funding TEXT, study_form TEXT,
    status TEXT NOT NULL DEFAULT 'member', -- applied | member | rejected | left
    applied_at TEXT, decided_at TEXT, confirmed_by TEXT,
    name_enc TEXT, name_idx TEXT, tg_enc TEXT, tg_idx TEXT, phone_enc TEXT, phone_idx TEXT,
    email_enc TEXT, email_idx TEXT, links_enc TEXT, note_enc TEXT,
    docs TEXT NOT NULL DEFAULT '[]',     -- документи архіву Paperless-ngx: [{id, kind, title, restricted}]
    source TEXT, created_at TEXT, updated_at TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS members_tg ON members(tg_idx);
CREATE INDEX IF NOT EXISTS members_name ON members(name_idx);
CREATE INDEX IF NOT EXISTS members_email ON members(email_idx);
CREATE TABLE IF NOT EXISTS member_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER, ts TEXT, actor TEXT, action TEXT, details TEXT
);
CREATE INDEX IF NOT EXISTS member_events_m ON member_events(member_id);
-- Імпорт архіву з теки import/<пакет>/manifest.json (corp/importer.py)
CREATE TABLE IF NOT EXISTS import_items (
    batch TEXT NOT NULL, key TEXT NOT NULL, sha256 TEXT, file TEXT, status TEXT NOT NULL DEFAULT 'new',
    paperless_id INTEGER, task_id TEXT, state TEXT, error TEXT, attempts INTEGER NOT NULL DEFAULT 0, updated_at TEXT,
    PRIMARY KEY (batch, key)
);
-- Підписані заяви з Телеграм-бота profBOT → Paperless-ngx / реєстр членів (corp/botdocs.py)
CREATE TABLE IF NOT EXISTS bot_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL, kind TEXT NOT NULL, title TEXT,
    filename TEXT NOT NULL, mime TEXT, sha256 TEXT NOT NULL, path TEXT, meta TEXT,
    status TEXT NOT NULL DEFAULT 'queued',      -- queued | waiting | done | error
    task_id TEXT, paperless_id INTEGER, error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS applications (        -- заяви на вступ із profBOT: перевірка → реєстрація → Strike → протокол
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_uid TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'join',
    status TEXT NOT NULL DEFAULT 'checking',    -- див. applications.STATUSES
    unit TEXT, faculty TEXT, doc_id INTEGER, check_json TEXT, allow_unsigned INTEGER NOT NULL DEFAULT 0,
    posted_unit TEXT, posted_at TEXT, post_error TEXT, protocol_doc_id INTEGER, protocol_question TEXT,
    tg_posted_at TEXT, tg_chat TEXT,             -- екстрений режим: заяву надіслано в Telegram-групу розгляду
    decision TEXT, decided_at TEXT, decided_by TEXT, attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS applications_member ON applications(member_uid);
CREATE TABLE IF NOT EXISTS application_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT, app_id INTEGER NOT NULL, kind TEXT NOT NULL, filename TEXT NOT NULL,
    mime TEXT, sha256 TEXT NOT NULL, path TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS right_grants (       -- динамічні права (corp/rights.py): передача й надання
    id INTEGER PRIMARY KEY AUTOINCREMENT, right_key TEXT NOT NULL, mode TEXT NOT NULL, holder TEXT NOT NULL,
    holder_name TEXT, from_holder TEXT, until TEXT, note TEXT,
    created_by TEXT, created_at TEXT, revoked_by TEXT, revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS right_grants_key ON right_grants(right_key);
CREATE TABLE IF NOT EXISTS issued_blanks (      -- геші заяв, які видав profBOT (сам PDF не зберігається)
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_uid TEXT NOT NULL, kind TEXT, sha256 TEXT NOT NULL, kupyna TEXT,
    size INTEGER, created_at TEXT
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
        _migrate_titles(conn)
        _migrate_bureau_emails(conn)
        _migrate_note_columns(conn)
        _migrate_brand(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(issued_blanks)")}
        if "size" not in cols:          # база до 01.12.2026
            conn.execute("ALTER TABLE issued_blanks ADD COLUMN size INTEGER")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(applications)")}
        for col in ("tg_posted_at", "tg_chat"):          # екстрений режим: розгляд заяв у Telegram-групі (02.12.2026)
            if col not in cols:
                conn.execute(f"ALTER TABLE applications ADD COLUMN {col} TEXT")
        _conn = conn
        return conn


# ------------------------------------------------------------------ перейменування посад (20.11.2026)
# «Директор» → «Голова», «Фінансовий директор» → «Головний бухгалтер» у збережених налаштуваннях
# і в шаблонах, завантажених користувачем. Документи, реєстр і підписи не змінюються.
_TITLES_FLAG = "migration_titles_2026_11_20"
_TITLES_KV = ("people", "people_removed", "units_patch", "nomenclature", "mailboxes", "mailboxes_patch", "org_manual",
              "main_doc_kinds")
_TITLES_KV_KEYS = ("paperless_taxonomy",)   # кеш «назва → id»: перейменовуються й ключі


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


# ------------------------------------------------------------------ адреси профбюро (25.11.2026)
# Домену oneu-prof.org не існує: скриньки профбюро ФЕУП, ФФБС, ФМОІТ — на pposoneu.org.
# Змінюються налаштування (kv) і ще не завершені запити на підпис; підписані документи й журнал — ні.
_EMAILS_FLAG = "migration_bureau_emails_2026_11_25"
BUREAU_EMAILS = {"feup.bureu@oneu-prof.org": "feup.bureu@pposoneu.org",
                 "fbd.bureu@oneu-prof.org": "fbd.bureu@pposoneu.org",
                 "fmoit.bureu@oneu-prof.org": "fmoit.bureu@pposoneu.org"}


def _migrate_bureau_emails(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (_EMAILS_FLAG,)).fetchone():
        return
    for r in conn.execute("SELECT key, value FROM kv WHERE value LIKE '%@oneu-prof.org%'").fetchall():
        new = r["value"]
        for old, cur in BUREAU_EMAILS.items():
            new = new.replace(old, cur)
        if new != r["value"]:
            conn.execute("UPDATE kv SET value=? WHERE key=?", (new, r["key"]))
    for old, cur in BUREAU_EMAILS.items():
        conn.execute("UPDATE signatures SET email=? WHERE lower(email)=? AND status IN ('pending','sent')", (cur, old))
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES(?,?,?)", (_EMAILS_FLAG, '"done"', now_iso()))


# ------------------------------------------------------------------ стовпці «Примітка» (26.11.2026)
# Стовпець «Примітка» більше не друкується; у Номенклатурі справ (бланк 7) це зсуває номери полів клітинок.
_NOTE_COLS_FLAG = "migration_note_columns_2026_11_26"
_NOTE_COLS_MAP = {"7": {"f6": "f5", "f8": "f6", "f10": "f7", "f12": "f8", "f13": "f9", "f14": "f10", "f15": "f11",
                        "f17": "f12", "f18": "f13", "f19": "f14", "f20": "f15", "f22": "f16", "f23": "f17", "f24": "f18",
                        "f25": "f19", "f27": "f20", "f28": "f21", "f29": "f22", "f30": "f23", "f32": "f24", "f33": "f25",
                        "f34": "f26", "f35": "f27", "f36": "f28", "f37": "f29", "f38": "f30", "f39": "f31", "f40": "f32"}}
_NOTE_COLS_DROP = {"7": {"f5", "f7", "f9", "f11", "f16", "f21", "f26", "f31"}, "18": {"f3"}}


def _migrate_note_columns(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM kv WHERE key=?", (_NOTE_COLS_FLAG,)).fetchone():
        return
    for no in set(_NOTE_COLS_MAP) | set(_NOTE_COLS_DROP):
        mp, drop = _NOTE_COLS_MAP.get(no, {}), _NOTE_COLS_DROP.get(no, set())
        for r in conn.execute("SELECT id, vals FROM docs WHERE blank_no=?", (no,)).fetchall():
            try:
                vals = json.loads(r["vals"] or "{}")
            except ValueError:
                continue
            new = {mp.get(k, k): v for k, v in vals.items() if k not in drop}
            if new != vals:
                conn.execute("UPDATE docs SET vals=? WHERE id=?", (json.dumps(new, ensure_ascii=False), r["id"]))
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES(?,?,?)", (_NOTE_COLS_FLAG, '"done"', now_iso()))


# ------------------------------------------------------------------ нові назви модулів (26.11.2026)
# Модуль діловодства тепер SPILKA, фінансовий — VNESOK. Файли й ключі, збережені під старими назвами,
# переймаються один раз (той самий вміст — ті самі закріплені ключі каналів і та сама база).
_LEGACY_FILES = [("profdoc.db", "spilka.db"), ("profdoc.db-wal", "spilka.db-wal"), ("profdoc.db-shm", "spilka.db-shm"),
                 ("keys/link_profpay.key", "keys/link_vnesok.key")]
_LEGACY_KV = {"profpay_link_client_pub": "vnesok_link_client_pub", "profpay_link_last": "vnesok_link_last"}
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
    for old, new in _LEGACY_KV.items():
        if not conn.execute("SELECT 1 FROM kv WHERE key=?", (new,)).fetchone():
            conn.execute("UPDATE kv SET key=? WHERE key=?", (new, old))
        conn.execute("DELETE FROM kv WHERE key=?", (old,))
    # кеш таксономії Paperless збудується заново (тег і поле перейменовуються в paperless.taxonomy())
    conn.execute("DELETE FROM kv WHERE key='paperless_taxonomy'")
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES(?,?,?)", (_BRAND_FLAG, '"done"', now_iso()))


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
        conn.execute("BEGIN IMMEDIATE")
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


def jload(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except (TypeError, json.JSONDecodeError):
        return default
