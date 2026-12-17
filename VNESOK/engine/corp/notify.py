r"""Сповіщення в Strike (робочий простір ППОС ОНЕУ на Matrix/Element, тека D:\dcentralized\Strike).

Повідомлення спершу записуються в чергу ``notify_outbox`` і надсилаються планувальником (кожні 15 хв) або одразу,
якщо Strike підключено. Окремого бота VNESOK немає: сповіщення надсилає бот **Strike** у свою службову розмову з
адресатом (там само, де документи на підпис і записи засідань) з підписом «VNESOK · фінанси». VNESOK звертається до
``POST {STRIKE_URL}/strike/api/notify`` (мережа Docker dcentralized-link) з підписом HMAC-SHA256 секретом модуля
``STRIKE_NOTIFY_SECRET`` (``.\strike.ps1 notify-secret vnesok``), який дає право лише на сповіщення.
Адресати — ``STRIKE_NOTIFY_TO``: e-mail посадових осіб (за замовчуванням comitee@ і finance@), тож після зміни особи
на посаді повідомлення отримує нова особа. Поки Strike не підключено, нічого не губиться: черга чекає.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import mimetypes
import secrets
import threading
import time
from pathlib import Path

import httpx

from . import config, db

log = logging.getLogger("corp.notify")

CHANNELS = ("strike",)
NOTIFY_PATH = "/strike/api/notify"
_flush_lock = threading.Lock()


def strike_configured() -> bool:
    s = config.settings
    return bool(s.strike_url and s.strike_secret and s.strike_notify_to)


def _headers(method: str, path: str, body: bytes) -> dict[str, str]:
    """Підпис запиту до Strike: hex(HMAC-SHA256(секрет, "<ts>.<nonce>.<METHOD>.<path>." + тіло))."""
    ts, nonce = int(time.time()), secrets.token_hex(8)
    msg = f"{ts}.{nonce}.{method}.{path}.".encode() + body
    sig = hmac.new(config.settings.strike_secret.encode(), msg, hashlib.sha256).hexdigest()
    return {"X-Strike-Timestamp": str(ts), "X-Strike-Nonce": nonce, "X-Strike-Signature": sig}


def enqueue(channel: str, text: str, html: str | None = None, files: list[dict] | None = None, ref: str | None = None,
            to: list[str] | None = None) -> int:
    """to — e-mail адресатів у Strike; без нього — STRIKE_NOTIFY_TO (Голова й Головний бухгалтер)."""
    rcpt = sorted({(e or "").strip().lower() for e in (to or []) if e and "@" in e})
    return db.ex("INSERT INTO notify_outbox(channel, ref, text, html, files, status, attempts, created_at, recipients) "
                 "VALUES(?,?,?,?,?,?,?,?,?)", channel, ref, text, html, json.dumps(files or [], ensure_ascii=False),
                 "pending", 0, db.now_iso(), json.dumps(rcpt) if rcpt else None)


def flush_bg() -> None:
    """Надіслати чергу у фоні (запит користувача не чекає на Strike); не вдалося — повторить планувальник."""
    def run():
        try:
            flush()
        except Exception as e:  # noqa: BLE001
            log.warning("Strike: %s", e)
    threading.Thread(target=run, daemon=True).start()


def _strike_send(c: httpx.Client, text: str, html: str | None, files: list[dict], ref: str | None,
                 to: list[str] | None = None) -> dict:
    s = config.settings
    meta = {"source": "vnesok", "to": to or s.strike_notify_to, "text": text, "html": html or "", "ref": ref or ""}
    parts = {}
    for i, f in enumerate(files):
        p = Path(f["path"])
        if not p.exists():
            continue
        data = p.read_bytes()
        mime = f.get("mime") or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        parts[f"file{i}"] = (f.get("name") or p.name, data, mime)
    meta["files"] = {k: {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for k, (n, b, _m) in parts.items()}
    mb = json.dumps(meta, ensure_ascii=False).encode()
    r = c.post(s.strike_url + NOTIFY_PATH, files={"meta": ("meta.json", mb, "application/json"), **parts},
               headers=_headers("POST", NOTIFY_PATH, mb))
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.text[:200]
        except ValueError:
            detail = r.text[:200]
        raise RuntimeError(f"Strike {r.status_code}: {detail}")
    res = r.json()
    if res.get("unknown"):
        log.warning("Strike: немає акаунта для %s", ", ".join(res["unknown"]))
    return res


def flush(client: httpx.Client | None = None, limit: int = 20) -> dict:
    """Надсилає чергу. Повертає {"sent": n, "failed": n, "pending": n}."""
    if not _flush_lock.acquire(blocking=False):          # уже надсилається в іншому потоці
        return {"sent": 0, "failed": 0, "pending": db.q1("SELECT COUNT(*) n FROM notify_outbox WHERE status='pending'")["n"]}
    try:
        return _flush(client, limit)
    finally:
        _flush_lock.release()


def _flush(client: httpx.Client | None, limit: int) -> dict:
    pend = db.q("SELECT * FROM notify_outbox WHERE status='pending' AND channel='strike' ORDER BY id LIMIT ?", limit)
    sent = failed = 0
    if pend and strike_configured():
        own = client is None
        c = client or httpx.Client(timeout=60)
        try:
            for r in pend:
                try:
                    _strike_send(c, r["text"], r["html"], json.loads(r["files"] or "[]"), r["ref"],
                                 json.loads(r["recipients"]) if r["recipients"] else None)
                    db.ex("UPDATE notify_outbox SET status='sent', sent_at=?, attempts=attempts+1, last_error=NULL WHERE id=?", db.now_iso(), r["id"])
                    sent += 1
                except Exception as e:  # noqa: BLE001
                    err = f"{e.__class__.__name__}: {str(e)[:200]}"
                    att = r["attempts"] + 1
                    db.ex("UPDATE notify_outbox SET attempts=?, last_error=?, status=? WHERE id=?", att, err,
                          "failed" if att >= 10 else "pending", r["id"])
                    failed += 1
                    log.warning("Strike: %s", err)
        finally:
            if own:
                c.close()
    left = db.q1("SELECT COUNT(*) n FROM notify_outbox WHERE status='pending'")["n"]
    return {"sent": sent, "failed": failed, "pending": left}


def status() -> dict:
    s = config.settings
    cnt = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM notify_outbox GROUP BY status")}
    last = db.q1("SELECT last_error FROM notify_outbox WHERE last_error IS NOT NULL ORDER BY id DESC LIMIT 1")
    return {"strike_configured": strike_configured(), "url": s.strike_url or None,
            "room": ("особисті повідомлення бота Strike: " + ", ".join(s.strike_notify_to)) if s.strike_notify_to else None,
            "pending": cnt.get("pending", 0), "sent": cnt.get("sent", 0), "failed": cnt.get("failed", 0),
            "last_error": last["last_error"] if last else None}


def retry_failed() -> int:
    return db.ex_count("UPDATE notify_outbox SET status='pending', attempts=0 WHERE status='failed'")
