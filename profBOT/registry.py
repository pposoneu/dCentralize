# registry.py
# ==========================================
# РЕЄСТР ЧЛЕНІВ, ДОКУМЕНТИ, КОМІСІЇ Й КЛУБИ, ЗАЯВИ (PDF)
#   SpilkaRegistry — бойовий: рушій SPILKA (docs-engine) каналом dcentralized link v1 (botapi.py)
#   LocalRegistry   — тестовий: імітує SPILKA у локальних файлах бота,
#                     щоб тестовий бот нічого не писав у справжній реєстр.
# Заяви: SPILKA формує PDF за офіційним бланком (op blank_pdf); якщо він недоступний — blank_pdf.py
# малює той самий бланк локально (знімок у blanks/), адресат — Голова з останньої відповіді SPILKA.
# Канал — dcentralized link v1 (botapi.py); серверна частина — SPILKA engine/corp/bot_link.py
# ==========================================

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import sqlite3
import time
import uuid
from pathlib import Path

import blank_pdf
import config
from botapi import BotApiClient, BotApiError
from secure import FieldCipher, normalize_phone

log = logging.getLogger("profbot.registry")

STATUSES = ("applied", "member", "rejected", "left")
CONTENT_TTL_S = 60


class RegistryError(Exception):
    pass


class _ContentCache:
    def __init__(self):
        self._data: dict[str, tuple[float, list]] = {}

    def get(self, kind):
        hit = self._data.get(kind)
        if hit and time.time() - hit[0] < CONTENT_TTL_S:
            return hit[1]
        return None

    def put(self, kind, items):
        self._data[kind] = (time.time(), items)


def _student_fields(student: dict) -> dict:
    return {k: str(student.get(k) or "") for k in ("fio", "group", "faculty", "phone", "email")}


def _org_cache_path() -> Path:
    return config.DATA_DIR / "org_cache.json"


def _org_cache() -> dict:
    try:
        return json.loads(_org_cache_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _org_cache_save(director: str, director_dat: str) -> None:
    if not director_dat or _org_cache().get("director_dat") == director_dat:
        return
    p = _org_cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"director": director, "director_dat": director_dat}, ensure_ascii=False), encoding="utf-8")


async def _local_blank(kind: str, student: dict, director_dat: str, from_date=None) -> tuple[bytes, str]:
    try:
        return await asyncio.to_thread(blank_pdf.render, kind, _student_fields(student), director_dat=director_dat,
                                       from_date=from_date)
    except blank_pdf.BlankError as e:
        raise RegistryError(str(e)) from e


# ------------------------------------------
# Бойовий: SPILKA
# ------------------------------------------

class SpilkaRegistry:
    name = "SPILKA"
    reviews = True      # заяви на вступ перевіряє й веде SPILKA (ШІ-агент → профком у Strike → протокол)

    def __init__(self):
        self.api = BotApiClient(config.SPILKA_BOT_URL, config.PROFBOT_SECRET, channel="profbot->spilka",
                                keys_dir=config.DATA_DIR / "keys", name="spilka", pinned_pub=config.SPILKA_BOT_PUBKEY)
        self._cache = _ContentCache()

    async def _call(self, op, **params):
        try:
            return await self.api.call(op, **params)
        except BotApiError as e:
            raise RegistryError(str(e)) from e
        except Exception as e:   # мережа, таймаут
            raise RegistryError(f"SPILKA недоступний: {e.__class__.__name__}") from e

    async def find_member(self, **query) -> dict | None:
        res = await self._call("find", **{k: v for k, v in query.items() if v})
        return res.get("member") if res.get("found") else None

    async def upsert_member(self, data: dict) -> dict:
        return await self._call("upsert", **{k: v for k, v in data.items() if v not in (None, "")})

    async def set_status(self, member_id: str, status: str, actor: str, note: str = "") -> None:
        await self._call("status", member_id=member_id, status=status, actor=actor, note=note)

    async def bind_tg(self, member_id: str, tg_id: str, actor: str) -> None:
        await self._call("bind_tg", member_id=member_id, tg_id=str(tg_id), actor=actor)

    async def add_document(self, member_id: str, kind: str, title: str, filename: str, mime: str,
                           content: bytes, meta: dict) -> dict:
        return await self._call("document_add", member_id=member_id, kind=kind, filename=filename, mime=mime,
                                sha256=hashlib.sha256(content).hexdigest(),
                                content_b64=base64.b64encode(content).decode(), meta=meta,
                                actor=str(meta.get("decided_by") or "profBOT"))

    async def content(self, kind: str) -> list[dict]:
        cached = self._cache.get(kind)
        if cached is not None:
            return cached
        res = await self._call("content_list", kind=kind)
        items = sorted(res.get("items", []), key=lambda i: (i.get("order") or 0, i.get("name", "")))
        self._cache.put(kind, items)
        return items

    async def media(self, image_id: str) -> tuple[bytes, str]:
        res = await self._call("content_media", id=image_id)
        data = base64.b64decode(res["content_b64"])
        if res.get("sha256") and hashlib.sha256(data).hexdigest() != res["sha256"]:
            raise RegistryError("картинка пошкоджена (sha256 не збігається)")
        return data, res.get("mime", "image/jpeg")

    async def blank_pdf(self, kind: str, student: dict, from_date=None) -> tuple[bytes, str]:
        """Заява за офіційним бланком SPILKA → (PDF, ім'я файлу). SPILKA недоступний — той самий бланк локально."""
        params = {k: v for k, v in _student_fields(student).items() if v}
        if student.get("member_id"):        # SPILKA зберігає геш виданого PDF — упізнає підпис окремим файлом
            params["member_id"] = student["member_id"]
        if from_date:
            params["from_date"] = from_date.isoformat()
        try:
            res = await self._call("blank_pdf", kind=kind, **params)
            pdf = base64.b64decode(res["content_b64"])
            if res.get("sha256") and hashlib.sha256(pdf).hexdigest() != res["sha256"]:
                raise RegistryError("PDF пошкоджено (sha256 не збігається)")
            _org_cache_save(res.get("director") or "", res.get("director_dat") or "")
            return pdf, res.get("filename") or "Заява.pdf"
        except (RegistryError, KeyError, ValueError) as e:
            log.warning("SPILKA не сформував заяву %s (%s) — формую за знімком бланка", kind, e)
            return await _local_blank(kind, student, _org_cache().get("director_dat", ""), from_date)

    async def submit_application(self, member_id: str, tg_id: str, files: list[dict], allow_unsigned: bool = False) -> dict:
        """Підписана заява на вступ → SPILKA: перевірка КЕП і ПІБ ШІ-агентом, реєстрація, профком у Strike.
        files: [{kind, filename, mime, content}]. Відповідь одразу: {application_id, status}."""
        return await self._call("application_submit", member_id=member_id, tg_id=str(tg_id), allow_unsigned=bool(allow_unsigned),
                                actor="profBOT", files=[{"kind": f["kind"], "filename": f["filename"], "mime": f.get("mime") or "",
                                                         "sha256": hashlib.sha256(f["content"]).hexdigest(),
                                                         "content_b64": base64.b64encode(f["content"]).decode()}
                                                        for f in files])

    async def application_status(self, application_id: int, member_id: str) -> dict:
        return await self._call("application_status", application_id=int(application_id), member_id=member_id)

    async def rights(self) -> dict:
        """Динамічні права бота з SPILKA: {"rights": {"profbot.broadcast": {"tg": [...]}, ...}, "head": e-mail}."""
        return await self._call("rights")

    async def chats_report(self, chats: list[dict]) -> dict:
        """Групи, у яких є бот, → SPILKA («Налаштування ППОС → Телеграм-бот → Чати бота»)."""
        return await self._call("chats_report", chats=chats, actor="profBOT")

    async def chats_config(self) -> dict:
        """Службові чати, призначені в SPILKA: {"roles": {"admin": id, …}, "faculty": {"ФМЕ": id, …}, "rev", "set_by", "set_at"}."""
        return await self._call("chats_config")

    # екстрений режим SPILKA: заяви на вступ розглядає Telegram-група (як до Strike), а не профком у Strike
    async def review_queue(self, limit: int = 2) -> dict:
        """{channel: strike|telegram, items: [зареєстровані заяви з файлами для Telegram-групи]}."""
        res = await self._call("application_review_queue", limit=int(limit))
        for it in res.get("items", []):
            for f in it.get("files", []):
                data = base64.b64decode(f.pop("content_b64", "") or "")
                if hashlib.sha256(data).hexdigest() != f.get("sha256"):
                    raise RegistryError("SPILKA: контрольна сума файлу заяви не збігається")
                f["content"] = data
        return res

    async def review_posted(self, application_id: int, chat: int | str) -> dict:
        return await self._call("application_review_posted", application_id=int(application_id), chat=str(chat))

    async def review_decide(self, application_id: int, decision: str, actor: str, comment: str = "") -> dict:
        """Рішення з Telegram-групи: approved («✅ Прийняти») або returned («❌ Повернути на доопрацювання»)."""
        return await self._call("application_review_decide", application_id=int(application_id), decision=decision,
                                actor=actor, comment=comment)

    async def kep_check(self, filename: str, content: bytes) -> dict:
        """Чи підписаний файл у форматі PAdES-B-LTA (перевіряє SPILKA): {ok, signed, unsigned, level, format, problem}."""
        return await self._call("kep_check", filename=filename, content_b64=base64.b64encode(content).decode())

    async def main_document(self, key: str, have: str | None = None) -> dict | None:
        """Чинна редакція основного документа з SPILKA: {sha256, filename, edition, content|unchanged}."""
        res = await self._call("maindoc_pdf", key=key, **({"have": have} if have else {}))
        if not res.get("unchanged"):
            data = base64.b64decode(res["content_b64"])
            if hashlib.sha256(data).hexdigest() != res.get("sha256"):
                raise RegistryError("PDF пошкоджено (sha256 не збігається)")
            res["content"] = data
            res.pop("content_b64", None)
        return res


# ------------------------------------------
# Тестовий: імітація SPILKA у теці даних бота
# ------------------------------------------

class LocalRegistry:
    reviews = False     # тестовий режим: заяву розглядає профбюро кнопками в Telegram-групі
    """Поводиться як SPILKA за контрактом, але зберігає все локально:
    <DATA_DIR>/local_spilka.db і <DATA_DIR>/local_spilka/docs/.
    Комісії й клуби — з test_data/content.json (редагуйте файл — бот підхопить за хвилину)."""

    name = "локальна імітація SPILKA"

    def __init__(self, data_dir: Path | None = None, content_file: Path | None = None):
        base = data_dir or config.DATA_DIR
        self.dir = base / "local_spilka"
        self.db = base / "local_spilka.db"
        for new, old in ((self.dir, base / "local_profdoc"), (self.db, base / "local_profdoc.db")):
            if old.exists() and not new.exists():       # назви до перейменування модулів (26.11.2026)
                old.rename(new)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.content_file = content_file or (config.BASE_DIR / "test_data" / "content.json")
        self.cipher = FieldCipher.from_env_or_file("", self.dir / "registry.key")
        self._cache = _ContentCache()
        with self._conn() as con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS members (
                member_id TEXT PRIMARY KEY, status TEXT, faculty TEXT, grp TEXT, form TEXT, study_type TEXT,
                fio_enc TEXT, phone_enc TEXT, email_enc TEXT, tg_enc TEXT,
                tg_idx TEXT, phone_idx TEXT, name_idx TEXT, group_idx TEXT,
                note TEXT, source TEXT, created_at INTEGER, updated_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY, member_id TEXT, kind TEXT, title TEXT, path TEXT,
                sha256 TEXT, meta TEXT, created_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS journal (ts INTEGER, member_id TEXT, action TEXT, actor TEXT, note TEXT);
            """)

    def _conn(self):
        con = sqlite3.connect(self.db, timeout=30)
        con.row_factory = sqlite3.Row
        return _Closing(con)

    def _public(self, row, with_contacts: bool) -> dict:
        c = self.cipher
        out = {"member_id": row["member_id"], "status": row["status"], "faculty": row["faculty"],
               "group": row["grp"], "form": row["form"], "study_type": row["study_type"],
               "tg_bound": bool(row["tg_idx"])}
        if with_contacts:
            out.update(fio=c.decrypt(row["fio_enc"]), phone=c.decrypt(row["phone_enc"]),
                       email=c.decrypt(row["email_enc"]))
        return out

    async def find_member(self, tg_id=None, phone=None, name=None, faculty=None, group=None) -> dict | None:
        c = self.cipher
        with self._conn() as con:
            if tg_id:
                row = con.execute("SELECT * FROM members WHERE tg_idx=?", (c.blind_index("tg", str(tg_id)),)).fetchone()
                if row:
                    return {**self._public(row, True), "match": "tg"}
            if phone:
                row = con.execute("SELECT * FROM members WHERE phone_idx=? ORDER BY updated_at DESC",
                                  (c.blind_index("phone", phone),)).fetchone()
                if row:
                    return {**self._public(row, True), "match": "phone"}
            if name and faculty:
                rows = con.execute("SELECT * FROM members WHERE name_idx=? AND faculty=?",
                                   (c.blind_index("name", name), faculty)).fetchall()
                if group:
                    gi = c.blind_index("group", group)
                    rows = [r for r in rows if r["group_idx"] == gi] or rows
                if len(rows) == 1:
                    return {**self._public(rows[0], False), "match": "name"}
        return None

    async def upsert_member(self, data: dict) -> dict:
        c = self.cipher
        member_id = data.get("member_id") or ("m-" + uuid.uuid4().hex[:12])
        status = data.get("status", "applied")
        if status not in STATUSES:
            raise RegistryError(f"невідомий статус {status}")
        ts = int(time.time())
        with self._conn() as con:
            con.execute("""
            INSERT INTO members (member_id, status, faculty, grp, form, study_type, fio_enc, phone_enc, email_enc,
                                 tg_enc, tg_idx, phone_idx, name_idx, group_idx, source, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(member_id) DO UPDATE SET status=excluded.status, faculty=excluded.faculty, grp=excluded.grp,
                form=excluded.form, study_type=excluded.study_type, fio_enc=excluded.fio_enc,
                phone_enc=excluded.phone_enc, email_enc=excluded.email_enc, tg_enc=excluded.tg_enc,
                tg_idx=excluded.tg_idx, phone_idx=excluded.phone_idx, name_idx=excluded.name_idx,
                group_idx=excluded.group_idx, updated_at=excluded.updated_at
            """, (member_id, status, data.get("faculty"), data.get("group"), data.get("form"),
                  data.get("study_type"), c.encrypt(data.get("fio")), c.encrypt(normalize_phone(data.get("phone", ""))),
                  c.encrypt(data.get("email")), c.encrypt(str(data.get("tg_id", ""))),
                  c.blind_index("tg", str(data.get("tg_id", ""))) if data.get("tg_id") else "",
                  c.blind_index("phone", data.get("phone", "")), c.blind_index("name", data.get("fio", "")),
                  c.blind_index("group", data.get("group", "")), data.get("source", "profBOT"), ts, ts))
            con.execute("INSERT INTO journal VALUES (?,?,?,?,?)", (ts, member_id, f"upsert:{status}", "profBOT", ""))
        return {"member_id": member_id, "status": status}

    async def set_status(self, member_id, status, actor, note="") -> None:
        if status not in STATUSES:
            raise RegistryError(f"невідомий статус {status}")
        with self._conn() as con:
            cur = con.execute("UPDATE members SET status=?, note=?, updated_at=? WHERE member_id=?",
                              (status, note, int(time.time()), member_id))
            if cur.rowcount != 1:
                raise RegistryError(f"запис {member_id} не знайдено")
            con.execute("INSERT INTO journal VALUES (?,?,?,?,?)", (int(time.time()), member_id, f"status:{status}",
                                                                   actor, note))

    async def bind_tg(self, member_id, tg_id, actor) -> None:
        c = self.cipher
        with self._conn() as con:
            cur = con.execute("UPDATE members SET tg_enc=?, tg_idx=?, updated_at=? WHERE member_id=?",
                              (c.encrypt(str(tg_id)), c.blind_index("tg", str(tg_id)), int(time.time()), member_id))
            if cur.rowcount != 1:
                raise RegistryError(f"запис {member_id} не знайдено")
            con.execute("INSERT INTO journal VALUES (?,?,?,?,?)", (int(time.time()), member_id, "bind_tg", actor, ""))

    async def add_document(self, member_id, kind, title, filename, mime, content: bytes, meta) -> dict:
        doc_id = "d-" + uuid.uuid4().hex[:12]
        folder = self.dir / "docs" / member_id
        folder.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(ch for ch in filename if ch.isalnum() or ch in "._-") or "file"
        path = folder / f"{doc_id}_{safe_name}"
        path.write_bytes(content)
        with self._conn() as con:
            con.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?)",
                        (doc_id, member_id, kind, title, str(path), hashlib.sha256(content).hexdigest(),
                         json.dumps(meta, ensure_ascii=False), int(time.time())))
        return {"document_id": doc_id}

    async def content(self, kind: str) -> list[dict]:
        cached = self._cache.get(kind)
        if cached is not None:
            return cached
        try:
            data = json.loads(self.content_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        items = []
        for item in data.get(kind, []):
            item = dict(item)
            img = item.pop("image_file", None)
            if img:
                p = self.content_file.parent / img
                if p.exists():
                    item["image"] = {"id": img, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                                     "mime": "image/png" if img.lower().endswith(".png") else "image/jpeg"}
            items.append(item)
        items.sort(key=lambda i: (i.get("order") or 0, i.get("name", "")))
        self._cache.put(kind, items)
        return items

    async def media(self, image_id: str) -> tuple[bytes, str]:
        p = (self.content_file.parent / image_id).resolve()
        if self.content_file.parent.resolve() not in p.parents:
            raise RegistryError("недозволений шлях")
        return p.read_bytes(), "image/png" if p.suffix.lower() == ".png" else "image/jpeg"

    def _org(self) -> dict:
        try:
            return json.loads(self.content_file.read_text(encoding="utf-8")).get("org") or {}
        except (FileNotFoundError, ValueError):
            return {}

    async def blank_pdf(self, kind: str, student: dict, from_date=None) -> tuple[bytes, str]:
        """Тестовий режим: той самий бланк (blanks/), Голова — з test_data/content.json → "org"."""
        return await _local_blank(kind, student, self._org().get("director_dat", ""), from_date)

    async def main_document(self, key: str, have: str | None = None) -> dict | None:
        return None          # тестовий режим: документи з теки documents/ (PDF)

    async def review_queue(self, limit: int = 2) -> dict:
        return {"channel": "telegram", "items": []}   # тестовий режим: заяви й так розглядає Telegram-група

    async def review_posted(self, application_id: int, chat: int | str) -> dict:
        return {}

    async def review_decide(self, application_id: int, decision: str, actor: str, comment: str = "") -> dict:
        raise RegistryError("Тестовий режим: рішення ухвалюється кнопками app_ok / app_no")

    async def kep_check(self, filename: str, content: bytes) -> dict:
        """Тестовий режим: без розбору підпису — відхиляються лише окремі файли підпису й контейнери."""
        detached = Path(filename or "").suffix.lower() in (".p7s", ".p7m", ".sig", ".asice", ".asics", ".zip")
        return {"ok": not detached, "signed": detached, "unsigned": not detached, "level": None, "format": "",
                "problem": "окремий файл підпису — для архіву потрібен підписаний PDF у форматі PAdES-B-LTA"
                if detached else ""}


class _Closing:
    def __init__(self, con):
        self.con = con

    def __enter__(self):
        return self.con

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.con.commit()
        self.con.close()


_registry = None


def registry():
    global _registry
    if _registry is None:
        _registry = SpilkaRegistry() if config.REGISTRY_BACKEND == "spilka" else LocalRegistry()
    return _registry
