"""Розсилка готових документів SPILKA у групи Strike (кімнати «Засідання» підрозділів) і сповіщення модулів dcentralized (VNESOK)
в особисті повідомлення — усе від одного бота Strike."""
from __future__ import annotations

import html
import logging
import re
import time
import uuid

from .db import DB
from .matrix import MatrixError, Synapse

log = logging.getLogger("strike.broadcast")


class Broadcaster:
    def __init__(self, settings, db: DB, mx: Synapse):
        self.s = settings
        self.db = db
        self.mx = mx

    def targets(self) -> list[dict]:
        rows = self.db.q("SELECT unit_id, kind, name, short, meeting_id FROM units WHERE active=1 ORDER BY kind, name")
        out = []
        for r in rows:
            room = r["meeting_id"]                    # кімнат «Чат» більше немає — усе в «Засідання»
            if room:
                out.append({"unit_id": r["unit_id"], "kind": r["kind"], "name": r["name"], "short": r["short"],
                            "room_id": room})
        return out

    async def send(self, meta: dict, files: list[tuple[str, bytes, str]]) -> dict:
        wanted = meta.get("units")
        targets = self.targets()
        if wanted and wanted != "all":
            ids = {str(u) for u in wanted}
            unknown = ids - {t["unit_id"] for t in targets}
            targets = [t for t in targets if t["unit_id"] in ids]
        else:
            unknown = set()
        if not targets:
            raise ValueError("Немає жодної групи Strike для розсилки (перевірте синхронізацію з SPILKA)")
        if not files:
            raise ValueError("Немає файлу документа")
        title = str(meta.get("title") or "Документ")[:300]
        label = title + (f" № {meta['number']}" if meta.get("number") else "") \
            + (f" від {meta['doc_date']}" if meta.get("doc_date") else "")
        summary = str(meta.get("summary") or "").strip()[:600]
        note = str(meta.get("note") or "").strip()[:2000]
        actor = (meta.get("actor") or {}).get("name") or (meta.get("actor") or {}).get("email") or ""
        mention = bool(meta.get("mention_all", True))
        body = ("@room " if mention else "") + f"📄 {label}" + (f" — {summary}" if summary else "") \
            + (f"\n{note}" if note else "") + (f"\nРозіслав: {actor} (SPILKA)" if actor else "")
        formatted = ("@room " if mention else "") + f"📄 <b>{html.escape(label)}</b>" \
            + (f" — {html.escape(summary)}" if summary else "") \
            + (f"<br>{html.escape(note).replace(chr(10), '<br>')}" if note else "") \
            + (f"<br><i>Розіслав: {html.escape(actor)} (SPILKA)</i>" if actor else "")
        text = {"msgtype": "m.text", "body": body, "format": "org.matrix.custom.html", "formatted_body": formatted,
                "m.mentions": {"room": True} if mention else {}}
        uploads = []
        for name, data, mime in files:
            fname = re.sub(r"[\\/:*?\"<>|]+", "_", name)[:120] or "document.pdf"
            uri = await self.mx.upload_bytes(data, mime or "application/octet-stream", fname)
            uploads.append({"msgtype": "m.file", "body": fname, "filename": fname, "url": uri,
                            "info": {"mimetype": mime or "application/octet-stream", "size": len(data)}})
        results = []
        for t in targets:
            try:
                ev = await self.mx.send(t["room_id"], text)
                for c in uploads:
                    await self.mx.send(t["room_id"], c)
                results.append({**t, "ok": True, "event_id": ev,
                                "link": f"{self.s.public_url.rstrip('/')}/#/room/{t['room_id']}/{ev}"})
            except MatrixError as e:
                log.warning("Розсилка в %s: %s", t["unit_id"], e)
                results.append({**t, "ok": False, "error": e.message or str(e)})
        bid = uuid.uuid4().hex[:12]
        self.db.upsert("broadcasts", "id", {"id": bid, "doc_id": meta.get("doc_id"), "title": label,
                                            "actor": actor, "results": results, "created_at": time.time()})
        self.db.log(actor or "spilka", "broadcast", {"id": bid, "doc": meta.get("doc_id"),
                                                      "ok": sum(r["ok"] for r in results), "total": len(results)})
        return {"id": bid, "sent": sum(r["ok"] for r in results), "total": len(results), "results": results,
                "unknown_units": sorted(unknown)}


class Notifier:
    """Сповіщення інших модулів (VNESOK) — від того самого бота Strike, у ту саму службову розмову, де документи на
    підпис і записи засідань. Адресати — e-mail посадових осіб (переживає зміну особи на посаді) або Matrix ID."""

    def __init__(self, settings, db: DB, mx: Synapse):
        self.s = settings
        self.db = db
        self.mx = mx

    def resolve(self, targets: list[str]) -> tuple[dict[str, str], list[str]]:
        found: dict[str, str] = {}
        unknown: list[str] = []
        for t in targets or []:
            t = str(t).strip()
            if not t:
                continue
            col = "user_id" if t.startswith("@") else "email"
            row = self.db.one(f"SELECT user_id FROM accounts WHERE {col}=? AND active=1",
                              (t if col == "user_id" else t.lower(),))
            if row:
                found.setdefault(row["user_id"], t)
            else:
                unknown.append(t)
        return found, unknown

    async def send(self, label: str, meta: dict, files: list[tuple[str, bytes, str]]) -> dict:
        users, unknown = self.resolve(meta.get("to") or [])
        if not users:
            raise LookupError("Жоден адресат не має активного акаунта Strike: " + ", ".join(unknown or ["(порожньо)"]))
        text = str(meta.get("text") or "").strip()[:20000]
        rich = str(meta.get("html") or "").strip()[:40000] or html.escape(text).replace("\n", "<br>")
        content = {"msgtype": "m.text", "body": f"{label}\n{text}" if label else text,
                   "format": "org.matrix.custom.html",
                   "formatted_body": (f"<b>{html.escape(label)}</b><br>" if label else "") + rich}
        uploads = []
        for name, data, mime in files:
            fname = re.sub(r"[\\/:*?\"<>|]+", "_", name)[:120] or "file"
            uri = await self.mx.upload_bytes(data, mime or "application/octet-stream", fname)
            uploads.append({"msgtype": "m.file", "body": fname, "filename": fname, "url": uri,
                            "info": {"mimetype": mime or "application/octet-stream", "size": len(data)}})
        sent = []
        for uid, target in users.items():
            room = await self.mx.ensure_dm(uid, self.db)
            ev = await self.mx.send(room, content)
            for c in uploads:
                await self.mx.send(room, c)
            sent.append({"to": target, "user_id": uid, "room_id": room, "event_id": ev})
        self.db.log(label or "notify", "notify", {"ref": meta.get("ref"), "to": [x["user_id"] for x in sent],
                                                  "unknown": unknown, "files": len(uploads)})
        return {"sent": sent, "unknown": unknown}
