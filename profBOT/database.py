# database.py
# ==========================================
# ЛОКАЛЬНА БАЗА БОТА (SQLite у <DATA_DIR>/profbot.db)
# Джерело істини для членства — реєстр SPILKA. Тут лише те, що потрібно
# самому ботові: зв'язок Telegram ↔ запис реєстру, заявки на розгляді,
# підписки monobank, журнал списань, кеш текстів ШІ і file_id картинок,
# черга відкладених операцій до SPILKA/VNESOK.
# ПІБ, телефон, e-mail зберігаються зашифрованими (secure.FieldCipher).
# ==========================================

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import config
from secure import FieldCipher

log = logging.getLogger("profbot.db")

DB_PATH: Path = config.DATA_DIR / "profbot.db"
_cipher: FieldCipher | None = None

MEMBER_STATUSES = ("member", "legacy")   # кому доступне меню члена


def cipher() -> FieldCipher:
    global _cipher
    if _cipher is None:
        _cipher = FieldCipher.from_env_or_file(config.env("BOT_DATA_KEY"), config.DATA_DIR / "keys" / "data.key")
    return _cipher


@contextmanager
def _conn():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def now() -> int:
    return int(time.time())


SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    user_id TEXT PRIMARY KEY,
    member_id TEXT,
    status TEXT NOT NULL DEFAULT 'applied',
    fio_enc TEXT, phone_enc TEXT, email_enc TEXT,
    faculty TEXT, grp TEXT, form_type TEXT, study_type TEXT,
    stipend_deduction INTEGER DEFAULT 0,
    created_at INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- join | exit
    files_json TEXT NOT NULL,           -- [{"file_id","kind","is_photo","name","mime"}]
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | returned
    decided_by TEXT, created_at INTEGER, decided_at INTEGER,
    spilka_id INTEGER, spilka_status TEXT     -- заява, яку перевіряє й веде SPILKA (REGISTRY_BACKEND=spilka)
);
CREATE TABLE IF NOT EXISTS commission_apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL, commission_key TEXT, commission_name TEXT,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    decided_by TEXT, created_at INTEGER, decided_at INTEGER
);
CREATE TABLE IF NOT EXISTS aid_apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_by TEXT, created_at INTEGER, decided_at INTEGER
);
CREATE TABLE IF NOT EXISTS subscriptions (
    sub_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | active | cancelled | expired
    page_url TEXT, hook_hash TEXT,
    created_at INTEGER, expires_at INTEGER, activated_at INTEGER, ended_at INTEGER,
    next_charge_date TEXT, last_sync INTEGER
);
CREATE TABLE IF NOT EXISTS dues_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL, sub_id TEXT,
    amount_kop INTEGER NOT NULL, status TEXT NOT NULL,   -- success | failed
    charged_at TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'mono',
    created_at INTEGER,
    UNIQUE(sub_id, charged_at, amount_kop, status)
);
CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY, facts_hash TEXT, text TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS media_cache (
    sha256 TEXT PRIMARY KEY, file_id TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    op TEXT NOT NULL, payload TEXT NOT NULL,
    attempts INTEGER DEFAULT 0, next_try INTEGER DEFAULT 0,
    last_error TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS faculty_groups (       -- чати ППОС: групи факультетів і загальний чат (faculty='*')
    faculty TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, title TEXT, set_by TEXT, set_at INTEGER
);
CREATE TABLE IF NOT EXISTS group_invites (        -- персональні посилання-заявки в чати ППОС
    link TEXT PRIMARY KEY,
    user_id TEXT NOT NULL, faculty TEXT, chat_id INTEGER,
    created_at INTEGER, expires_at INTEGER,
    used_by TEXT, used_at INTEGER, revoked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chat_msgs (             -- номери повідомлень в особистих чатах (без тексту), screens.py
    chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
    kind TEXT NOT NULL,                            -- welcome | msg (відповідь у розділі) | user | notice (сповіщення)
    screen INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS bot_chats (             -- групи, у яких є бот: звіт для SPILKA, де їх призначають (chats.py)
    chat_id INTEGER PRIMARY KEY, title TEXT, type TEXT, status TEXT, can_invite INTEGER DEFAULT 0, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS chat_screens (          -- поточний екран чату й повідомлення з нижньою панеллю
    chat_id INTEGER PRIMARY KEY, screen INTEGER NOT NULL DEFAULT 0, anchor INTEGER, anchor_sig TEXT
);
"""


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _conn() as con:
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(applications)")}
        for col, typ in (("spilka_id", "INTEGER"), ("spilka_status", "TEXT")):
            if col not in cols:             # база, створена до 28.11.2026
                con.execute(f"ALTER TABLE applications ADD COLUMN {col} {typ}")
    cipher()
    legacy = config.env("LEGACY_STUDENTS_DB")
    if legacy:
        import_legacy_students(Path(legacy))


# ------------------------------------------
# Студенти
# ------------------------------------------

def add_student(user_id, fio, group, phone, email, faculty, form_type, study_type,
                status: str = "applied", member_id: str | None = None, stipend_deduction: bool = False) -> bool:
    c = cipher()
    try:
        with _conn() as con:
            con.execute("""
                INSERT INTO students (user_id, member_id, status, fio_enc, phone_enc, email_enc,
                                      faculty, grp, form_type, study_type, stipend_deduction, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    member_id=COALESCE(excluded.member_id, students.member_id), status=excluded.status,
                    fio_enc=excluded.fio_enc, phone_enc=excluded.phone_enc, email_enc=excluded.email_enc,
                    faculty=excluded.faculty, grp=excluded.grp, form_type=excluded.form_type,
                    study_type=excluded.study_type, stipend_deduction=excluded.stipend_deduction,
                    updated_at=excluded.updated_at
            """, (str(user_id), member_id, status, c.encrypt(fio), c.encrypt(phone), c.encrypt(email),
                  faculty, group, form_type, study_type, int(stipend_deduction), now(), now()))
        return True
    except Exception as e:
        log.error("Помилка БД: %s", e)
        return False


def get_student(user_id) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM students WHERE user_id = ?", (str(user_id),)).fetchone()
    if not row:
        return None
    c = cipher()
    return {
        "user_id": row["user_id"],
        "member_id": row["member_id"],
        "status": row["status"],
        "fio": c.decrypt(row["fio_enc"]),
        "phone": c.decrypt(row["phone_enc"]),
        "email": c.decrypt(row["email_enc"]),
        "faculty": row["faculty"],
        "group": row["grp"],
        "form": row["form_type"],
        "study_type": row["study_type"],
        "stipend_deduction": bool(row["stipend_deduction"]),
    }


def get_student_data(user_id) -> dict | None:
    """Сумісність зі старими модулями: ПІБ, телефон, факультет."""
    s = get_student(user_id)
    if not s:
        return None
    return {"fio": s["fio"], "phone": s["phone"], "faculty": s["faculty"]}


def is_member(user_id) -> bool:
    s = get_student(user_id)
    return bool(s and s["status"] in MEMBER_STATUSES)


def set_student_status(user_id, status: str, member_id: str | None = None) -> None:
    with _conn() as con:
        if member_id:
            con.execute("UPDATE students SET status=?, member_id=?, updated_at=? WHERE user_id=?",
                        (status, member_id, now(), str(user_id)))
        else:
            con.execute("UPDATE students SET status=?, updated_at=? WHERE user_id=?", (status, now(), str(user_id)))


def delete_student(user_id) -> bool:
    try:
        with _conn() as con:
            con.execute("DELETE FROM students WHERE user_id = ?", (str(user_id),))
        return True
    except Exception as e:
        log.error("Помилка БД при видаленні: %s", e)
        return False


def get_all_student_ids() -> list[str]:
    """Для розсилки: усі, хто є членом (включно зі старими записами)."""
    with _conn() as con:
        rows = con.execute("SELECT user_id FROM students WHERE status IN ('member','legacy')").fetchall()
    return [r["user_id"] for r in rows]


def students_with_status(status: str) -> list[str]:
    with _conn() as con:
        return [r["user_id"] for r in con.execute("SELECT user_id FROM students WHERE status=?", (status,))]


def import_legacy_students(path: Path) -> int:
    """Одноразовий перенос зі старої oneu_students.db (незашифрованої).
    Записи отримують статус legacy, а черга зіставить їх із реєстром SPILKA."""
    if get_kv("legacy_imported") or not path.exists():
        return 0
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = src.execute("SELECT user_id, fio, educational_group, phone, email, faculty, form_type, study_type "
                           "FROM students").fetchall()
    finally:
        src.close()
    count = 0
    for r in rows:
        if get_student(r[0]):
            continue
        add_student(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], status="legacy")
        enqueue("match_legacy", {"user_id": r[0]})
        count += 1
    set_kv("legacy_imported", str(now()))
    log.warning("Перенесено зі старої бази: %s записів (статус legacy)", count)
    return count


# ------------------------------------------
# Заявки на вступ / вихід
# ------------------------------------------

def create_application(user_id, kind: str, files: list[dict]) -> int:
    with _conn() as con:
        cur = con.execute("INSERT INTO applications (user_id, kind, files_json, created_at) VALUES (?,?,?,?)",
                          (str(user_id), kind, json.dumps(files, ensure_ascii=False), now()))
        return cur.lastrowid


def get_application(app_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["files"] = json.loads(d.pop("files_json"))
    return d


SPILKA_FINAL = ("approved", "rejected", "needs_fix", "superseded", "error")


def set_application_spilka(app_id: int, spilka_id: int | None, spilka_status: str) -> None:
    with _conn() as con:
        con.execute("UPDATE applications SET spilka_id=COALESCE(?, spilka_id), spilka_status=? WHERE id=?",
                    (spilka_id, spilka_status, app_id))


def spilka_applications_open() -> list[dict]:
    """Заяви, стан яких бот ще має дізнатися в SPILKA (перевірка, реєстрація, розгляд)."""
    with _conn() as con:
        rows = con.execute(f"SELECT * FROM applications WHERE spilka_id IS NOT NULL AND (spilka_status IS NULL OR "
                           f"spilka_status NOT IN ({','.join('?' * len(SPILKA_FINAL))}))", SPILKA_FINAL).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["files"] = json.loads(d.pop("files_json"))
        out.append(d)
    return out


def join_application_open(user_id) -> bool:
    """Чи є надіслана й ще не вирішена заява на вступ: на розгляді в адмін-чаті або в SPILKA (перевірка, реєстрація,
    розгляд). Ні — анкету заповнено, а підписану заяву ще не надіслано (або її повернули на доопрацювання)."""
    final = ",".join("?" * len(SPILKA_FINAL))
    with _conn() as con:
        row = con.execute(
            "SELECT 1 FROM applications WHERE user_id=? AND kind='join' AND ("
            "(spilka_id IS NULL AND status='pending') OR "
            f"(spilka_id IS NOT NULL AND (spilka_status IS NULL OR spilka_status NOT IN ({final}))))",
            (str(user_id), *SPILKA_FINAL)).fetchone()
    return row is not None


def decide_application(app_id: int, status: str, decided_by: str) -> bool:
    """Атомарно: рішення приймається лише один раз (повторне натискання кнопки — False)."""
    with _conn() as con:
        cur = con.execute("UPDATE applications SET status=?, decided_by=?, decided_at=? "
                          "WHERE id=? AND status='pending'", (status, decided_by, now(), app_id))
        return cur.rowcount == 1


# ------------------------------------------
# Заявки до комісій і на матеріальну допомогу
# ------------------------------------------

def add_commission_app(user_id, key, name) -> int:
    with _conn() as con:
        return con.execute("INSERT INTO commission_apps (user_id, commission_key, commission_name, created_at) "
                           "VALUES (?,?,?,?)", (str(user_id), key, name, now())).lastrowid


def get_commission_app(app_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM commission_apps WHERE id=?", (app_id,)).fetchone()
    return dict(row) if row else None


def decide_commission_app(app_id: int, status: str, decided_by: str) -> bool:
    with _conn() as con:
        cur = con.execute("UPDATE commission_apps SET status=?, decided_by=?, decided_at=? "
                          "WHERE id=? AND status='pending'", (status, decided_by, now(), app_id))
        return cur.rowcount == 1


def commission_pending(user_id, key) -> bool:
    with _conn() as con:
        return con.execute("SELECT 1 FROM commission_apps WHERE user_id=? AND commission_key=? AND status='pending'",
                           (str(user_id), key)).fetchone() is not None


def commission_active_count(user_id) -> int:
    with _conn() as con:
        return con.execute("SELECT COUNT(DISTINCT commission_key) FROM commission_apps "
                           "WHERE user_id=? AND status IN ('pending','approved')", (str(user_id),)).fetchone()[0]


def commission_last_rejection(user_id) -> int | None:
    with _conn() as con:
        row = con.execute("SELECT MAX(decided_at) FROM commission_apps WHERE user_id=? AND status='rejected'",
                          (str(user_id),)).fetchone()
    return row[0] if row and row[0] else None


def add_aid_app(user_id) -> int:
    with _conn() as con:
        return con.execute("INSERT INTO aid_apps (user_id, created_at) VALUES (?,?)", (str(user_id), now())).lastrowid


def aid_pending(user_id) -> bool:
    with _conn() as con:
        return con.execute("SELECT 1 FROM aid_apps WHERE user_id=? AND status='pending'",
                           (str(user_id),)).fetchone() is not None


def get_aid_app(app_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM aid_apps WHERE id=?", (app_id,)).fetchone()
    return dict(row) if row else None


def decide_aid_app(app_id: int, status: str, decided_by: str) -> bool:
    with _conn() as con:
        cur = con.execute("UPDATE aid_apps SET status=?, decided_by=?, decided_at=? WHERE id=? AND status='pending'",
                          (status, decided_by, now(), app_id))
        return cur.rowcount == 1


# ------------------------------------------
# Підписки monobank і журнал списань
# ------------------------------------------

def add_subscription(sub_id, user_id, page_url, hook_hash, expires_at) -> None:
    with _conn() as con:
        con.execute("INSERT INTO subscriptions (sub_id, user_id, page_url, hook_hash, created_at, expires_at) "
                    "VALUES (?,?,?,?,?,?)", (sub_id, str(user_id), page_url, hook_hash, now(), expires_at))


def current_subscription(user_id) -> dict | None:
    """Остання підписка, що ще діє або очікує оплати."""
    with _conn() as con:
        row = con.execute("SELECT * FROM subscriptions WHERE user_id=? AND status IN ('pending','active') "
                          "ORDER BY created_at DESC LIMIT 1", (str(user_id),)).fetchone()
    return dict(row) if row else None


def subscriptions_to_sync() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM subscriptions WHERE status IN ('pending','active')")]


def subscription_by_hook(hook_hash: str) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM subscriptions WHERE hook_hash=?", (hook_hash,)).fetchone()
    return dict(row) if row else None


def update_subscription(sub_id, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with _conn() as con:
        con.execute(f"UPDATE subscriptions SET {cols} WHERE sub_id=?", (*fields.values(), sub_id))


def add_charge(user_id, sub_id, amount_kop: int, status: str, charged_at: str, source: str = "mono") -> bool:
    """True, якщо запис новий (а не повтор)."""
    with _conn() as con:
        cur = con.execute("INSERT OR IGNORE INTO dues_ledger (user_id, sub_id, amount_kop, status, charged_at, "
                          "source, created_at) VALUES (?,?,?,?,?,?,?)",
                          (str(user_id), sub_id, amount_kop, status, charged_at, source, now()))
        return cur.rowcount == 1


def charges(user_id) -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM dues_ledger WHERE user_id=? ORDER BY charged_at",
                                             (str(user_id),))]


# ------------------------------------------
# Кеші
# ------------------------------------------

def facts_hash(facts) -> str:
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def ai_cache_get(key: str, fhash: str) -> str | None:
    with _conn() as con:
        row = con.execute("SELECT text FROM ai_cache WHERE key=? AND facts_hash=?", (key, fhash)).fetchone()
    return row["text"] if row else None


def ai_cache_put(key: str, fhash: str, text: str) -> None:
    with _conn() as con:
        con.execute("INSERT OR REPLACE INTO ai_cache (key, facts_hash, text, created_at) VALUES (?,?,?,?)",
                    (key, fhash, text, now()))


def media_file_id(sha: str) -> str | None:
    with _conn() as con:
        row = con.execute("SELECT file_id FROM media_cache WHERE sha256=?", (sha,)).fetchone()
    return row["file_id"] if row else None


def media_put(sha: str, file_id: str) -> None:
    with _conn() as con:
        con.execute("INSERT OR REPLACE INTO media_cache (sha256, file_id, created_at) VALUES (?,?,?)",
                    (sha, file_id, now()))


def get_kv(k: str) -> str | None:
    with _conn() as con:
        row = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return row["v"] if row else None


def set_kv(k: str, v: str) -> None:
    with _conn() as con:
        con.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?,?)", (k, v))


# ------------------------------------------
# Групи факультетів і персональні посилання в них
# ------------------------------------------

# ------------------------------------------
# Групи, у яких є бот (chats.py → SPILKA «Телеграм-бот → Чати бота»)
# ------------------------------------------

def remember_chat(chat_id: int, title: str, type_: str, status: str, can_invite: bool) -> None:
    with _conn() as con:
        con.execute("INSERT INTO bot_chats (chat_id, title, type, status, can_invite, updated_at) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(chat_id) DO UPDATE SET title=COALESCE(NULLIF(excluded.title,''), bot_chats.title), "
                    "type=excluded.type, status=excluded.status, can_invite=excluded.can_invite, updated_at=excluded.updated_at",
                    (int(chat_id), title or "", type_ or "", status or "", int(bool(can_invite)), now()))


def set_chat_status(chat_id: int, status: str) -> None:
    with _conn() as con:
        con.execute("UPDATE bot_chats SET status=?, updated_at=? WHERE chat_id=?", (status, now(), int(chat_id)))


def bot_chats() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM bot_chats ORDER BY title")]


def set_faculty_group(faculty: str, chat_id: int, title: str, set_by: str) -> None:
    with _conn() as con:
        con.execute("INSERT OR REPLACE INTO faculty_groups (faculty, chat_id, title, set_by, set_at) VALUES (?,?,?,?,?)",
                    (faculty, int(chat_id), title, set_by, now()))


def faculty_group(faculty: str) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM faculty_groups WHERE faculty=?", (faculty,)).fetchone()
    return dict(row) if row else None


def faculty_groups() -> dict[str, dict]:
    with _conn() as con:
        return {r["faculty"]: dict(r) for r in con.execute("SELECT * FROM faculty_groups")}


def faculties_for_chat(chat_id: int) -> list[str]:
    with _conn() as con:
        return [r[0] for r in con.execute("SELECT faculty FROM faculty_groups WHERE chat_id=? ORDER BY faculty",
                                          (int(chat_id),))]


def update_group_title(chat_id: int, title: str) -> None:
    with _conn() as con:
        con.execute("UPDATE faculty_groups SET title=? WHERE chat_id=?", (title, int(chat_id)))


def add_group_invite(link: str, user_id, faculty: str, chat_id: int, expires_at: int) -> None:
    with _conn() as con:
        con.execute("INSERT OR REPLACE INTO group_invites (link, user_id, faculty, chat_id, created_at, expires_at) "
                    "VALUES (?,?,?,?,?,?)", (link, str(user_id), faculty, int(chat_id), now(), int(expires_at)))


def group_invite(link: str) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM group_invites WHERE link=?", (link,)).fetchone()
    return dict(row) if row else None


def last_group_invite(user_id) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM group_invites WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                          (str(user_id),)).fetchone()
    return dict(row) if row else None


def active_group_invites(user_id) -> list[dict]:
    """Посилання члена, якими ще ніхто не скористався й які не відкликано (термін може вже минути)."""
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM group_invites WHERE user_id=? AND used_by IS NULL AND revoked=0", (str(user_id),))]


def active_invite(user_id, chat_id) -> dict | None:
    """Чинне персональне посилання члена в цей чат: не використане, не відкликане, строк не минув."""
    with _conn() as con:
        row = con.execute("SELECT * FROM group_invites WHERE user_id=? AND chat_id=? AND used_by IS NULL AND revoked=0 "
                          "AND expires_at>? ORDER BY created_at DESC LIMIT 1", (str(user_id), int(chat_id), now())).fetchone()
    return dict(row) if row else None


def open_invites() -> list[dict]:
    """Усі чинні посилання — для повторної перевірки заявок (бот міг не отримати оновлення, поки не працював)."""
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM group_invites WHERE used_by IS NULL AND revoked=0 AND expires_at>?", (now(),))]


def mark_invite_used(link: str, used_by) -> None:
    with _conn() as con:
        con.execute("UPDATE group_invites SET used_by=?, used_at=? WHERE link=? AND used_by IS NULL",
                    (str(used_by), now(), link))


def mark_invite_revoked(link: str) -> None:
    with _conn() as con:
        con.execute("UPDATE group_invites SET revoked=1 WHERE link=?", (link,))


# ------------------------------------------
# Черга відкладених операцій (якщо SPILKA/VNESOK тимчасово недоступні)
# ------------------------------------------

def enqueue(op: str, payload: dict) -> int:
    with _conn() as con:
        return con.execute("INSERT INTO outbox (op, payload, created_at) VALUES (?,?,?)",
                           (op, json.dumps(payload, ensure_ascii=False), now())).lastrowid


def outbox_due(limit: int = 20) -> list[dict]:
    with _conn() as con:
        rows = con.execute("SELECT * FROM outbox WHERE next_try <= ? ORDER BY id LIMIT ?", (now(), limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        out.append(d)
    return out


def outbox_done(item_id: int) -> None:
    with _conn() as con:
        con.execute("DELETE FROM outbox WHERE id=?", (item_id,))


def outbox_fail(item_id: int, error: str, attempts: int) -> None:
    delay = min(6 * 3600, 60 * (2 ** min(attempts, 8)))   # 2 хв … 6 год
    with _conn() as con:
        con.execute("UPDATE outbox SET attempts=?, last_error=?, next_try=? WHERE id=?",
                    (attempts, error[:500], now() + delay, item_id))


def outbox_size() -> int:
    with _conn() as con:
        return con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
