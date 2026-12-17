"""Підписання документів SPILKA в особистих повідомленнях Strike.

SPILKA надсилає документ на підпис → бот Strike пише посадовій особі в особисті повідомлення (текст + PDF).
Посадова особа відповідає підписаним PDF у форматі PAdES-B-LTA (е-підпис для архівного зберігання) → Strike
передає файл у SPILKA, де підпис перевіряється (рівень B-LTA, той самий PDF, КЕП тієї самої особи), реєструється
й зберігається (а коли підписали всі — документ іде в архів). Також можна написати «власноруч»
(підписано на папері) або «повернути: …» (повернути із зауваженнями).

Бот читає лише службові розмови, у яких є запити на підпис (опитування /messages кожні кілька секунд);
розмови нешифровані, а права на зміну їх налаштувань має лише бот (див. Synapse.ensure_dm)."""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import time
from pathlib import Path

from .db import DB
from .matrix import MatrixError, Synapse
from .spilka import Spilka, SpilkaRefused, SpilkaUnavailable
from .util import normalize_email

log = logging.getLogger("strike.sign")

ALLOWED_EXT = (".pdf",)                       # лише PAdES-B-LTA: підпис усередині PDF, придатний для архіву
WRONG_EXT = (".p7s", ".asice", ".asics", ".sig", ".p7m", ".zip")
PADES_HOW = ("czo.gov.ua/sign або id.gov.ua/sign → ключ (файловий, хмарний чи Дія.Підпис) → PDF, що надійшов "
             "на підпис → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»")
MIME = {".p7s": "application/pkcs7-signature", ".p7m": "application/pkcs7-mime", ".pdf": "application/pdf",
        ".asice": "application/vnd.etsi.asic-e+zip", ".asics": "application/vnd.etsi.asic-s+zip",
        ".zip": "application/zip", ".sig": "application/octet-stream"}
PAPER_RE = re.compile(r"^\s*(?:я\s+)?(?:підписа\w*\s+)?(?:власноруч\w*|на\s+папер\w*|паперов\w*)\b", re.I)
REJECT_RE = re.compile(r"^\s*(?:повернути|повертаю|зауваження|відхилити|відхиляю)\b\s*[:\-—–]?\s*(.*)$", re.I | re.S)
HELP_RE = re.compile(r"^\s*(?:допомога|довідка|статус|що\s+на\s+підпис\w*|список|\?)\s*[.!?]*\s*$", re.I)
OPEN = ("pending", "delivering")
STATUS_UA = {"pending": "очікує підпису", "delivering": "передається в SPILKA", "signed": "підписано",
             "paper": "підписано власноруч", "rejected": "повернуто із зауваженнями", "closed": "закрито"}


class NoAccount(Exception):
    """У посадової особи немає активного акаунта Strike — SPILKA надішле лише лист."""


def _strip_fallback(body: str) -> str:
    """Відповідь у Matrix може містити цитату «> …» на початку — прибираємо її."""
    lines = (body or "").splitlines()
    while lines and lines[0].startswith(">"):
        lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).strip()


def doc_label(r: dict) -> str:
    out = r.get("title") or "Документ"
    if r.get("number"):
        out += f" № {r['number']}"
    if r.get("doc_date"):
        out += f" від {r['doc_date']}"
    return out


class SignDesk:
    def __init__(self, settings, db: DB, mx: Synapse, spilka: Spilka):
        self.s = settings
        self.db = db
        self.mx = mx
        self.spilka = spilka
        self.dir = settings.data_dir / "signatures"
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ запити з SPILKA
    async def request(self, meta: dict, pdf: bytes, filename: str) -> dict:
        email = normalize_email(meta.get("email") or "")
        acc = self.db.one("SELECT * FROM accounts WHERE email=? AND active=1", (email,)) if email else None
        if not acc:
            raise NoAccount(f"У {email or 'підписанта'} немає акаунта Strike")
        doc_id, sig_id = int(meta["doc_id"]), int(meta["sig_id"])
        rid = f"{doc_id}:{sig_id}"
        now = time.time()
        room = await self.mx.ensure_dm(acc["user_id"], self.db)
        old = self.db.one("SELECT * FROM sign_requests WHERE id=?", (rid,))
        info = {"title": str(meta.get("title") or "")[:300], "number": str(meta.get("number") or "")[:60],
                "doc_date": str(meta.get("doc_date") or "")[:20], "position": str(meta.get("position") or "")[:300],
                "link": str(meta.get("link") or "")[:500]}
        if old and old["status"] == "pending" and old["room_id"] == room and old.get("event_id") \
                and meta.get("reminder"):
            await self._notice(room, f"Нагадування: документ «{doc_label(old)}» досі чекає на ваш підпис. "
                                     "Надішліть підписаний PDF (PAdES-B-LTA) відповіддю на повідомлення вище, напишіть «власноруч» "
                                     "або «повернути: …».", reply_to=old["event_id"])
            self.db.update("sign_requests", "id", rid, {"updated_at": now})
            self.db.log("spilka", "sign_remind", {"request": rid})
            return {"request_id": rid, "user_id": acc["user_id"], "room_id": room, "event_id": old["event_id"],
                    "reminder": True}
        label = doc_label(info)
        summary = str(meta.get("summary") or "").strip()
        name = str(meta.get("name") or acc["name"] or "").strip()
        exts = "підписаний PDF (PAdES-B-LTA)"
        again = "повторно, " if old else ""
        body = (f"✍️ На підпис ({again}SPILKA): {label}" + (f" — {summary}" if summary else "") + "\n"
                + (f"{name}, ваша роль: {info['position']}.\n" if info["position"] else "")
                + "\nЯк підписати:\n"
                  f"1. Підпишіть PDF нижче (документ разом із додатками) у форматі PAdES-B-LTA: {PADES_HOW}.\n"
                  f"2. Надішліть сюди {exts} — відповіддю (Reply) на це повідомлення.\n"
                  "Підписали на папері — напишіть «власноруч». Є зауваження — напишіть «повернути: …» і що виправити."
                + (f"\nАбо підпишіть на сторінці SPILKA: {info['link']}" if info["link"] else ""))
        formatted = (f"✍️ <b>На підпис</b> ({again}SPILKA): {html.escape(label)}" + (f" — {html.escape(summary)}" if summary else "")
                     + "<br>" + (f"{html.escape(name)}, ваша роль: <i>{html.escape(info['position'])}</i>.<br>"
                                 if info["position"] else "")
                     + "<b>Як підписати</b><ol><li>Підпишіть PDF нижче (документ разом із додатками) у форматі "
                       f"<b>PAdES-B-LTA</b>: {html.escape(PADES_HOW)}.</li>"
                       f"<li>Надішліть сюди {html.escape(exts)} — <b>відповіддю</b> (Reply) на це повідомлення.</li></ol>"
                       "Підписали на папері — напишіть <code>власноруч</code>. Є зауваження — "
                       "<code>повернути: …</code> і що виправити."
                     + (f"<br>Або підпишіть <a href=\"{html.escape(info['link'])}\">на сторінці SPILKA</a>."
                        if info["link"] else ""))
        ev = await self.mx.send(room, {"msgtype": "m.text", "body": body, "format": "org.matrix.custom.html",
                                       "formatted_body": formatted})
        fname = re.sub(r"[\\/:*?\"<>|]+", "_", filename or f"document_{doc_id}.pdf")[:120]
        uri = await self.mx.upload_bytes(pdf, "application/pdf", fname)
        fev = await self.mx.send(room, {"msgtype": "m.file", "body": fname, "filename": fname, "url": uri,
                                        "info": {"mimetype": "application/pdf", "size": len(pdf)}})
        self.db.upsert("sign_requests", "id", {
            "id": rid, "doc_id": doc_id, "sig_id": sig_id, "email": email, "user_id": acc["user_id"],
            "room_id": room, "event_id": ev, "file_event_id": fev, **info,
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(), "status": "pending", "result": None, "reply_file": None,
            "created_at": old["created_at"] if old else now, "updated_at": now})
        self.db.log("spilka", "sign_request", {"request": rid, "user": acc["user_id"]})
        return {"request_id": rid, "user_id": acc["user_id"], "room_id": room, "event_id": ev}

    async def close(self, doc_id: int, sig_ids: list[int] | None, reason: str, note: str = "") -> dict:
        """SPILKA: запит більше не актуальний (підписано іншим способом, скасовано, повернуто)."""
        rows = [r for r in self.db.q("SELECT * FROM sign_requests WHERE doc_id=? AND status IN ('pending','delivering')",
                                     (int(doc_id),))
                if not sig_ids or r["sig_id"] in {int(x) for x in sig_ids}]
        closed = []
        for r in rows:
            label = doc_label(r)
            text = {
                "signed": f"Підпис на документі «{label}» уже отримано іншим способом — надсилати нічого не потрібно.",
                "paper": f"Документ «{label}» позначено як підписаний власноруч — надсилати нічого не потрібно.",
                "canceled": f"Підписання документа «{label}» скасовано в SPILKA. Надсилати підпис не потрібно.",
                "rejected": f"Документ «{label}» повернуто на доопрацювання"
                            + (f" (зауваження: {note})" if note else "") + ". Після виправлення його надішлють знову.",
            }.get(reason, f"Запит на підпис документа «{label}» закрито" + (f": {note}" if note else "."))
            self.db.update("sign_requests", "id", r["id"], {"status": "closed", "result": json.dumps(
                {"reason": reason, "note": note}, ensure_ascii=False), "updated_at": time.time()})
            try:
                await self._notice(r["room_id"], text, reply_to=r["event_id"])
            except MatrixError as e:
                log.warning("Сповіщення про закриття %s: %s", r["id"], e)
            closed.append(r["id"])
        if closed:
            self.db.log("spilka", "sign_close", {"doc": doc_id, "reason": reason, "requests": closed})
        return {"closed": closed}

    async def holder_changed(self, h: dict) -> None:
        """Акаунт посадової скриньки передано новій особі: запити на підпис, адресовані попередникові, закриваються
        (новій особі автор надішле документ з SPILKA повторно), у службовій розмові — привітання."""
        uid = h["user_id"]
        rows = self.db.q("SELECT * FROM sign_requests WHERE user_id=? AND status IN ('pending','delivering')", (uid,))
        room = await self.mx.ensure_dm(uid, self.db)
        for r in rows:
            self.db.update("sign_requests", "id", r["id"], {"status": "closed", "updated_at": time.time(),
                                                             "result": json.dumps({"reason": "holder_changed",
                                                                                   "old": h.get("old_name")},
                                                                                  ensure_ascii=False)})
        roles = ", ".join(h.get("positions") or [])
        text = (f"Вітаємо, {h['new_name']}! Цей службовий акаунт Strike" + (f" ({roles})" if roles else "")
                + f" передано вам замість {h.get('old_name') or 'попередника'}. Тут з'являтимуться документи з "
                  "SPILKA на підпис і записи засідань.")
        if rows:
            text += ("\n\nЗапити на підпис, адресовані попередникові, закрито: "
                     + "; ".join(doc_label(r) for r in rows)
                     + ". Якщо їх має підписати нова особа, автор надішле документи з SPILKA повторно.")
        await self._notice(room, text)
        self.db.log("sync", "sign_holder_changed", {"user": uid, "closed": [r["id"] for r in rows]})

    def list(self, doc_id: int | None = None) -> list[dict]:
        sql = ("SELECT id, doc_id, sig_id, email, user_id, title, number, status, created_at, updated_at "
               "FROM sign_requests") + (" WHERE doc_id=?" if doc_id else "") + " ORDER BY updated_at DESC LIMIT 300"
        return self.db.q(sql, (int(doc_id),) if doc_id else ())

    # ------------------------------------------------------------------ спостереження за розмовами
    async def loop(self) -> None:
        await asyncio.sleep(3)
        n = 0
        while True:
            try:
                await self.poll()
                n += 1
                if n % 500 == 0:
                    self.db.x("DELETE FROM seen_events WHERE ts<?", (time.time() - 30 * 86400,))
            except Exception as e:  # noqa: BLE001
                log.warning("Опитування розмов: %s", e)
            await asyncio.sleep(self.s.sign_poll_interval)

    async def poll(self) -> int:
        """Обробляє нові повідомлення в розмовах із відкритими (або нещодавно закритими) запитами."""
        recent = time.time() - 3 * 86400
        rooms = self.db.q("SELECT room_id, MIN(created_at) AS since FROM sign_requests "
                          "WHERE status IN ('pending','delivering') OR updated_at>? GROUP BY room_id", (recent,))
        handled = 0
        async with self._lock:
            for r in rooms:
                try:
                    handled += await self._poll_room(r["room_id"], r["since"])
                except MatrixError as e:
                    log.warning("Розмова %s: %s", r["room_id"], e)
        return handled

    async def _poll_room(self, room_id: str, since: float) -> int:
        fresh: list[dict] = []
        token = None
        for _ in range(6):
            res = await self.mx.messages(room_id, 50, token, "b")
            chunk = res.get("chunk", [])
            stop = False
            for ev in chunk:
                if ev.get("origin_server_ts", 0) / 1000 < since - 5:
                    stop = True
                    break
                if ev.get("sender") == self.mx.bot_user_id or ev.get("type") not in ("m.room.message",
                                                                                     "m.room.encrypted"):
                    continue
                if self.db.one("SELECT 1 FROM seen_events WHERE event_id=?", (ev["event_id"],)):
                    stop = True
                    break
                fresh.append(ev)
            token = res.get("end")
            if stop or not chunk or not token:
                break
        for ev in reversed(fresh):
            self.db.x("INSERT OR IGNORE INTO seen_events(event_id, ts) VALUES(?,?)", (ev["event_id"], time.time()))
            try:
                await self._handle(room_id, ev)
            except Exception as e:  # noqa: BLE001
                log.exception("Обробка %s", ev.get("event_id"), exc_info=e)
                await self._notice(room_id, f"Не вдалося обробити повідомлення: {e}", reply_to=ev["event_id"])
        return len(fresh)

    # ------------------------------------------------------------------ обробка відповіді
    async def _handle(self, room_id: str, ev: dict) -> None:
        sender = ev["sender"]
        content = ev.get("content") or {}
        rel = content.get("m.relates_to") or {}
        if rel.get("rel_type") == "m.replace":
            return
        mine = self.db.q("SELECT * FROM sign_requests WHERE room_id=? AND user_id=? ORDER BY created_at",
                         (room_id, sender))
        if not mine:
            return
        if ev["type"] == "m.room.encrypted":
            await self._notice(room_id, "Повідомлення зашифроване — бот Strike не може його прочитати. Надішліть "
                                        "підпис через сторінку SPILKA (посилання в листі) або попросіть Голову "
                                        "надіслати документ повторно: Strike створить нову службову розмову.",
                               reply_to=ev["event_id"])
            return
        target = (rel.get("m.in_reply_to") or {}).get("event_id") or (rel.get("event_id")
                                                                      if rel.get("rel_type") == "m.thread" else None)
        pending = [r for r in mine if r["status"] == "pending"]
        req = None
        if target:
            req = next((r for r in mine if target in (r["event_id"], r["file_event_id"])), None)
        msgtype = content.get("msgtype")
        is_file = msgtype in ("m.file", "m.image", "m.video", "m.audio") and content.get("url")
        text = _strip_fallback(content.get("body") or "") if msgtype in ("m.text", "m.notice", "m.emote") else ""
        command = "file" if is_file else "paper" if PAPER_RE.match(text) else "reject" if REJECT_RE.match(text) \
            else "help" if HELP_RE.match(text) else None
        if command is None:
            if pending and not req and self._may_help(room_id):
                await self._help(room_id, pending, ev["event_id"])
            return
        if command == "help":
            await self._help(room_id, pending, ev["event_id"], force=True)
            return
        if req and req["status"] != "pending":
            await self._notice(room_id, f"Документ «{doc_label(req)}» уже не чекає на ваш підпис "
                                        f"({STATUS_UA.get(req['status'], req['status'])}).", reply_to=ev["event_id"])
            return
        if not req:
            if not pending:
                await self._notice(room_id, "Зараз немає документів, що чекають на ваш підпис.", reply_to=ev["event_id"])
                return
            if len(pending) > 1:
                await self._notice(room_id, "На підписі кілька документів — надішліть відповідь саме на повідомлення "
                                            "з потрібним документом (наведіть на нього → «Відповісти»):\n"
                                   + "\n".join(f"• {doc_label(r)}" for r in pending), reply_to=ev["event_id"])
                return
            req = pending[0]
        if command == "file":
            await self._signature_file(req, ev, content)
        elif command == "paper":
            await self._action(req, ev, "paper", {"note": "Позначено в Strike: «" + text[:200] + "»"})
        else:
            comment = (REJECT_RE.match(text).group(1) or "").strip()
            if len(comment) < 3:
                await self._notice(room_id, "Напишіть, що саме виправити: «повернути: …».", reply_to=ev["event_id"])
                return
            await self._action(req, ev, "reject", {"comment": comment[:2000]})

    async def _signature_file(self, req: dict, ev: dict, content: dict) -> None:
        room_id = req["room_id"]
        filename = str(content.get("filename") or content.get("body") or "signature")
        filename = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", filename).strip()[:120] or "signature"
        ext = Path(filename).suffix.lower()
        if ext in WRONG_EXT:
            await self._notice(room_id, f"Файл «{filename}» — окремий підпис або контейнер, а для архіву потрібен "
                                        f"підписаний PDF у форматі PAdES-B-LTA. Як отримати: {PADES_HOW}.",
                               reply_to=ev["event_id"])
            return
        if ext not in ALLOWED_EXT:
            await self._notice(room_id, f"Файл «{filename}» не схожий на підпис. Очікується підписаний PDF "
                                        f"(PAdES-B-LTA): {PADES_HOW}.", reply_to=ev["event_id"])
            return
        size = (content.get("info") or {}).get("size") or 0
        limit = self.s.sign_max_mb * 1048576
        if size and size > limit:
            await self._notice(room_id, f"Файл завеликий (понад {self.s.sign_max_mb} МБ).", reply_to=ev["event_id"])
            return
        try:
            data, mime = await self.mx.download(content["url"], limit)
        except MatrixError as e:
            await self._notice(room_id, f"Не вдалося отримати файл із сервера: {e.message}", reply_to=ev["event_id"])
            return
        if not data:
            await self._notice(room_id, "Файл порожній.", reply_to=ev["event_id"])
            return
        if ext == ".pdf" and hashlib.sha256(data).hexdigest() == req["pdf_sha256"]:
            await self._notice(room_id, "Це той самий PDF, що надійшов на підпис, — без підпису. Підпишіть його: "
                                        f"{PADES_HOW} — і надішліть отриманий PDF.",
                               reply_to=ev["event_id"])
            return
        folder = self.dir / req["id"].replace(":", "_")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{int(time.time())}_{filename}"
        path.write_bytes(data)
        meta = self._meta(req, ev) | {"filename": filename}
        self.db.update("sign_requests", "id", req["id"], {"status": "delivering", "reply_file": str(path),
                                                           "result": json.dumps(meta, ensure_ascii=False),
                                                           "updated_at": time.time()})
        try:
            res = await self.spilka.deliver_signature(req["sig_id"], meta, filename, data,
                                                       MIME.get(ext) or mime or "application/octet-stream")
        except SpilkaRefused as e:
            self.db.update("sign_requests", "id", req["id"], {"status": "pending", "reply_file": None,
                                                               "updated_at": time.time()})
            await self._notice(room_id, f"SPILKA не прийняв файл: {e}", reply_to=ev["event_id"])
            return
        except SpilkaUnavailable as e:
            log.warning("SPILKA недоступний (%s) — підпис %s у черзі", e, req["id"])
            self.db.x("INSERT INTO outbox(kind, ref, next_at, last_error) VALUES('signature', ?, ?, ?)",
                      (req["id"], time.time() + 60, str(e)[:300]))
            await self._notice(room_id, "Підписаний PDF отримано. SPILKA зараз недоступний — передам його автоматично "
                                        "і повідомлю тут, щойно документ буде збережено.", reply_to=ev["event_id"])
            return
        await self._done(req, "signed", res, ev["event_id"])

    async def _action(self, req: dict, ev: dict, action: str, payload: dict) -> None:
        try:
            res = await self.spilka.sign_action(req["sig_id"], action, self._meta(req, ev) | payload)
        except SpilkaRefused as e:
            await self._notice(req["room_id"], f"SPILKA відповів: {e}", reply_to=ev["event_id"])
            return
        except SpilkaUnavailable:
            await self._notice(req["room_id"], "SPILKA зараз недоступний — спробуйте за кілька хвилин.",
                               reply_to=ev["event_id"])
            return
        await self._done(req, "paper" if action == "paper" else "rejected", res, ev["event_id"])

    def _meta(self, req: dict, ev: dict) -> dict:
        return {"request_id": req["id"], "doc_id": req["doc_id"], "sig_id": req["sig_id"], "email": req["email"],
                "user_id": req["user_id"], "event_id": ev["event_id"], "room_id": req["room_id"],
                "sent_at": ev.get("origin_server_ts", 0) / 1000}

    async def _done(self, req: dict, status: str, res: dict, reply_to: str) -> None:
        self.db.update("sign_requests", "id", req["id"], {"status": status, "reply_file": None,
                                                           "result": json.dumps(res, ensure_ascii=False)[:4000],
                                                           "updated_at": time.time()})
        self.db.log(req["user_id"], f"sign_{status}", {"request": req["id"]})
        label = doc_label(req)
        if res.get("number") and not req.get("number"):
            label += f" № {res['number']}"
        if status == "rejected":
            text = f"Документ «{label}» повернуто із зауваженнями. Автор отримав ваш коментар у SPILKA."
        else:
            head = "✅ Підпис отримано" if status == "signed" else "✅ Позначено: підписано власноруч"
            text = f"{head}: «{label}»."
            if res.get("doc_status") in ("signed", "archived"):
                text += (" Документ підписали всі підписанти — його зареєстровано"
                         + (f" (№ {res['reg_number']})" if res.get("reg_number") else "")
                         + (" і збережено в архіві SPILKA." if res.get("archived") else
                            "; збереження в архіві SPILKA — за кілька хвилин."))
            elif res.get("waiting"):
                text += " Підпис зареєстровано в SPILKA. Ще очікуємо: " + ", ".join(res["waiting"]) + "."
            else:
                text += " Підпис зареєстровано й збережено в SPILKA."
            if res.get("url"):
                text += f"\n{res['url']}"
        await self._notice(req["room_id"], text, reply_to=reply_to)

    # ------------------------------------------------------------------ черга (SPILKA був недоступний)
    async def retry_outbox(self) -> None:
        for row in self.db.q("SELECT * FROM outbox WHERE done=0 AND kind='signature' AND next_at<=? ORDER BY id",
                             (time.time(),)):
            req = self.db.one("SELECT * FROM sign_requests WHERE id=?", (row["ref"],))
            if not req or req["status"] != "delivering" or not req.get("reply_file") \
                    or not Path(req["reply_file"]).exists():
                self.db.x("UPDATE outbox SET done=1 WHERE id=?", (row["id"],))
                continue
            meta = json.loads(req["result"] or "{}")
            path = Path(req["reply_file"])
            try:
                res = await self.spilka.deliver_signature(req["sig_id"], meta, meta.get("filename") or path.name,
                                                           path.read_bytes(),
                                                           MIME.get(path.suffix.lower(), "application/octet-stream"))
            except SpilkaUnavailable as e:
                delay = min(3600, 60 * (2 ** min(row["attempts"], 6)))
                self.db.x("UPDATE outbox SET attempts=attempts+1, next_at=?, last_error=? WHERE id=?",
                          (time.time() + delay, str(e)[:300], row["id"]))
                continue
            except SpilkaRefused as e:
                self.db.x("UPDATE outbox SET done=1, last_error=? WHERE id=?", (str(e)[:300], row["id"]))
                self.db.update("sign_requests", "id", req["id"], {"status": "pending", "reply_file": None,
                                                                   "updated_at": time.time()})
                await self._notice(req["room_id"], f"SPILKA не прийняв підписаний PDF: {e}",
                                   reply_to=meta.get("event_id"))
                continue
            self.db.x("UPDATE outbox SET done=1 WHERE id=?", (row["id"],))
            await self._done(req, "signed", res, meta.get("event_id") or req["event_id"])

    # ------------------------------------------------------------------ допоміжне
    def _may_help(self, room_id: str) -> bool:
        key = f"sign_help:{room_id}"
        last = float(self.db.get_kv(key) or 0)
        if time.time() - last < 600:
            return False
        self.db.set_kv(key, str(time.time()))
        return True

    async def _help(self, room_id: str, pending: list[dict], reply_to: str, force: bool = False) -> None:
        if not pending:
            if force:
                await self._notice(room_id, "Зараз немає документів, що чекають на ваш підпис.", reply_to=reply_to)
            return
        await self._notice(room_id, "Чекають на ваш підпис:\n" + "\n".join(f"• {doc_label(r)}" for r in pending)
                           + "\n\nНадішліть підписаний PDF (PAdES-B-LTA — е-підпис для тривалого (архівного) зберігання) "
                             "відповіддю на повідомлення з документом. «власноруч» — підписано на папері; «повернути: …» — повернути із "
                             "зауваженнями.", reply_to=reply_to)

    async def _notice(self, room_id: str, text: str, reply_to: str | None = None) -> str:
        content = {"msgtype": "m.notice", "body": text}
        if "\n" in text:
            content |= {"format": "org.matrix.custom.html",
                        "formatted_body": html.escape(text).replace("\n", "<br>")}
        if reply_to:
            content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to}}
        return await self.mx.send(room_id, content)
