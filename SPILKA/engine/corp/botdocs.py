"""Підписані заяви з Телеграм-бота profBOT → архів Paperless-ngx і запис реєстру членів.

Бот надсилає файл каналом link v1 (op document_add) лише після рішення профбюро («Прийняти»). Файл одразу
записується в чергу (таблиця bot_docs) — відповідь боту не чекає на обробку Paperless. Далі фоновий потік:

* PDF, зображення, DOCX/ODT → Paperless-ngx: тип документа за бланком Інструкції (№ 33, 36, 37, 38), теги
  «Членство», «profBOT», «Обмежений доступ» (персональні дані — бачить лише Голова); документ прив'язується
  до запису реєстру (members.docs);
* підписи й контейнери КЕП (.p7s, .asice, .zip тощо), які Paperless не обробляє, — у теку import/profbot/<uid>/
  як «файл підпису» запису реєстру (завантажує Голова на картці члена, як файли імпорту архіву).

Повтор — кожні 10 хв (планувальник), поки Paperless недоступний; локальна копія видаляється після успіху.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from pathlib import Path

from . import config, db, members, paperless

log = logging.getLogger("corp.botdocs")
_lock = threading.Lock()

KINDS = {
    "zayava_vstup": ("Заява на вступ до Профспілки", "Заява на вступ"),
    "zayava_vyhid": ("Заява на вихід із Профспілки", "Заява на вихід"),
    "zayava_stypendia": ("Заява про відрахування зі стипендії членських профспілкових внесків",
                         "Заява про відрахування зі стипендії"),
    "zayava_vidmina_stypendia": ("Заява про припинення відрахування зі стипендії членських внесків",
                                 "Заява про припинення відрахування зі стипендії"),
}
PAPERLESS_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".gif", ".docx", ".doc", ".odt"}
TAGS = ["Членство", "profBOT", paperless.RESTRICTED_TAG]
MAX_SIZE = 25 * 1024 * 1024

class DocError(ValueError):
    pass


def _inbox() -> Path:
    d = config.settings.data_dir / "bot_inbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(name: str) -> str:
    name = Path(name or "file").name
    name = re.sub(r"[^\w.\- ]+", "_", name, flags=re.U).strip(" .") or "file"
    return name[:120]


def add(uid: str, kind: str, filename: str, mime: str, content: bytes, sha256: str, meta: dict | None, actor: str) -> dict:
    if kind not in KINDS:
        raise DocError("Невідомий вид заяви")
    mid = members.by_uid(uid)
    if not mid:
        raise DocError("Запис реєстру не знайдено")
    if not content or len(content) > MAX_SIZE:
        raise DocError("Порожній або завеликий файл")
    if hashlib.sha256(content).hexdigest() != (sha256 or ""):
        raise DocError("Файл пошкоджено під час передачі (sha256)")
    dup = db.q1("SELECT id, status FROM bot_docs WHERE member_id=? AND sha256=? AND kind=?", mid, sha256, kind)
    if dup:
        return {"document_id": f"bot:{dup['id']}", "status": dup["status"], "duplicate": True}
    name = _safe(filename)
    now = db.now_iso()
    did = db.ex("INSERT INTO bot_docs(member_id,kind,title,filename,mime,sha256,meta,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)", mid, kind, KINDS[kind][0], name, mime or "", sha256,
                json.dumps(meta or {}, ensure_ascii=False), "queued", now, now)
    path = _inbox() / f"{did}_{name}"
    path.write_bytes(content)
    db.ex("UPDATE bot_docs SET path=? WHERE id=?", str(path), did)
    members.event(mid, actor, "bot_document", {"kind": KINDS[kind][1], "file": name, "queue": did})
    threading.Thread(target=process_pending, daemon=True).start()
    return {"document_id": f"bot:{did}", "status": "queued"}


def _extra(row: dict, r: dict) -> None:
    """Файл, який Paperless не обробляє (підпис / контейнер КЕП) → import/profbot/<uid>/ і запис реєстру."""
    rel = f"{r['uid']}/{row['id']}_{row['filename']}"
    dst = config.settings.files_dir / "import" / "profbot" / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(Path(row["path"]).read_bytes())
    docs = json.loads(r.get("docs") or "[]")
    if not any(d.get("batch") == "profbot" and d.get("file") == rel for d in docs):
        docs.append({"id": None, "batch": "profbot", "file": rel, "kind": KINDS[row["kind"]][1] + " (файл підпису)",
                     "title": row["filename"], "restricted": True})
        db.ex("UPDATE members SET docs=?, updated_at=? WHERE id=?", json.dumps(docs, ensure_ascii=False), db.now_iso(), r["id"])


def _one(row: dict) -> None:
    r = members._row(row["member_id"])
    path = Path(row["path"] or "")
    if not path.is_file():
        db.ex("UPDATE bot_docs SET status='error', error=?, updated_at=? WHERE id=?", "Файл зникнув із черги", db.now_iso(), row["id"])
        return
    if path.suffix.lower() not in PAPERLESS_EXT:
        _extra(row, r)
        _done(row, None)
        return
    if not paperless.configured():
        return                                   # Paperless ще не видав токен — спробуємо пізніше
    task_id = row.get("task_id") if row["status"] == "waiting" else None
    if not task_id:
        meta = json.loads(row.get("meta") or "{}")
        title = f"{KINDS[row['kind']][0]} — {r.get('faculty') or ''} {r.get('grp') or ''}".strip(" —")
        task_id = paperless.post_document(path.read_bytes(), row["filename"], title=title, created=db.now_iso()[:10],
                                          tags=TAGS + ([f"Профбюро {r['faculty']}"] if r.get("faculty") in members.FACULTIES else []),
                                          doc_type=KINDS[row["kind"]][0], mime=row.get("mime") or None)
        db.ex("UPDATE bot_docs SET status='waiting', task_id=?, attempts=attempts+1, updated_at=? WHERE id=?",
              task_id, db.now_iso(), row["id"])
        if meta.get("decided_by"):
            log.info("profBOT: заява %s (рішення: %s) надіслана в Paperless", row["id"], meta["decided_by"])
    try:
        pid = paperless.wait_task(task_id, 120)
    except paperless.Duplicate as e:
        pid = e.doc_id
    if not pid:
        return                                   # ще обробляється — наступного разу
    members.link_document(row["member_id"], pid, KINDS[row["kind"]][1], row["filename"], True)
    _done(row, pid)


def _done(row: dict, pid: int | None) -> None:
    db.ex("UPDATE bot_docs SET status='done', paperless_id=?, error=NULL, path=NULL, updated_at=? WHERE id=?",
          pid, db.now_iso(), row["id"])
    try:
        Path(row["path"]).unlink(missing_ok=True)    # копія в черзі більше не потрібна
    except OSError:
        pass


def process_pending() -> dict:
    if not _lock.acquire(blocking=False):
        return {"busy": True}
    done = err = 0
    try:
        for row in [dict(x) for x in db.q("SELECT * FROM bot_docs WHERE status IN ('queued','waiting','error') "
                                          "AND attempts < 50 ORDER BY id LIMIT 50")]:
            try:
                _one(row)
                done += 1
            except Exception as e:  # noqa: BLE001
                err += 1
                db.ex("UPDATE bot_docs SET status='error', error=?, attempts=attempts+1, updated_at=? WHERE id=?",
                      str(e)[:500], db.now_iso(), row["id"])
                log.warning("profBOT: заява %s: %s", row["id"], e)
    finally:
        _lock.release()
    return {"processed": done, "errors": err}


def status() -> dict:
    rows = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM bot_docs GROUP BY status")}
    last_err = db.q1("SELECT error, updated_at FROM bot_docs WHERE status='error' ORDER BY id DESC LIMIT 1")
    return {"counts": rows, "last_error": dict(last_err) if last_err else None}
