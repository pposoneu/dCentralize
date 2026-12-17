"""Засідання: скликання, оголошення, запис (LiveKit Egress), присутність, доставка запису."""
from __future__ import annotations

import asyncio
import html
import logging
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import ai
from .db import DB
from .livekit import ACTIVE_STATUSES, DONE_STATUSES, FAILED_STATUSES, LiveKit, LiveKitError, g
from .matrix import MatrixError, Synapse
from .spilka import Spilka, SpilkaRefused, SpilkaUnavailable
from .provision import CALL_STATE_EVENTS, MEETING_STATE, Provisioner
from .transcribe import extract_audio, media_duration, segments_to_text, transcribe
from .util import livekit_room_alias

log = logging.getLogger("strike.meetings")
TZ = ZoneInfo("Europe/Kyiv")
OPEN = ("scheduled", "announced", "recording", "processing")
STATUS_LABELS = {"scheduled": "скликано", "announced": "оголошено", "recording": "йде запис",
                 "processing": "обробляється", "done": "завершено", "cancelled": "скасовано", "failed": "помилка"}


class Forbidden(Exception):
    pass


class Conflict(Exception):
    pass


def now_local() -> datetime:
    return datetime.now(TZ)


def ua_date(iso: str) -> str:
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return iso or ""


def iso_ts(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds") if ts else None


def human_duration(sec: float) -> str:
    sec = int(sec)
    h, m = sec // 3600, sec % 3600 // 60
    return f"{h} год {m} хв" if h else f"{m} хв"


class Meetings:
    def __init__(self, settings, db: DB, mx: Synapse, prov: Provisioner, lk: LiveKit, spilka: Spilka):
        self.s = settings
        self.db = db
        self.mx = mx
        self.prov = prov
        self.lk = lk
        self.spilka = spilka
        self._tasks: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------ контекст
    def context(self, room_id: str, user_id: str) -> dict:
        found = self.prov.unit_for_room(room_id)
        if not found:
            raise KeyError(room_id)
        unit, kind = found
        role = self.prov.role_in_unit(unit["unit_id"], user_id)
        meeting_room = unit["meeting_id"]
        current = self.current(meeting_room)
        recent = self.db.q("SELECT id, status, title, date, time, started_at, ended_at, spilka_ref FROM meetings "
                           "WHERE unit_id=? AND status IN ('done','failed') ORDER BY created_at DESC LIMIT 5",
                           (unit["unit_id"],))
        return {
            "user_id": user_id, "unit": {k: unit[k] for k in ("unit_id", "kind", "name", "short")},
            "room_kind": kind, "role": role, "can_manage": self.prov.can_manage(unit["unit_id"], user_id),
            "meeting": self.public(current) if current else None,
            "recent": [self.public(m) for m in recent],
            "spilka_url": self.s.spilka_public_url or None,
        }

    def public(self, m: dict) -> dict:
        out = {k: m.get(k) for k in ("id", "status", "title", "date", "time", "place", "agenda", "convened_by",
                                     "announced_at", "started_at", "ended_at", "error")}
        out["status_label"] = STATUS_LABELS.get(m["status"], m["status"])
        out["held_on"] = datetime.fromtimestamp(m["started_at"], TZ).strftime("%Y-%m-%d") if m.get("started_at") else None
        out["attendance_count"] = len(m.get("attendance") or {})
        ref = m.get("spilka_ref")
        out["protocol_url"] = ref if ref and ref.startswith("http") else None
        return out

    def current(self, meeting_room: str) -> dict | None:
        return self.db.one(f"SELECT * FROM meetings WHERE room_id=? AND status IN ({','.join('?' * len(OPEN))}) "
                           "ORDER BY CASE status WHEN 'recording' THEN 0 WHEN 'processing' THEN 1 ELSE 2 END, "
                           "created_at DESC LIMIT 1", (meeting_room, *OPEN))

    def _require_manager(self, room_id: str, user_id: str) -> tuple[dict, str]:
        found = self.prov.unit_for_room(room_id)
        if not found:
            raise KeyError(room_id)
        unit, _ = found
        role = self.prov.role_in_unit(unit["unit_id"], user_id)
        if not self.prov.can_manage(unit["unit_id"], user_id):
            raise Forbidden("Керувати засіданнями можуть голова й секретар підрозділу, Голова ППОС або той, кому це "
                            "право передано в SPILKA")
        return unit, role

    def _meeting_for(self, meeting_id: str, user_id: str) -> tuple[dict, dict]:
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not m:
            raise KeyError(meeting_id)
        unit, _ = self._require_manager(m["room_id"], user_id)
        return m, unit

    async def _set_room_status(self, unit: dict, m: dict | None) -> None:
        content = {"status": "idle"}
        if m and m["status"] in OPEN:
            content = {"status": m["status"], "meeting_id": m["id"], "date": m["date"], "time": m["time"],
                       "title": m["title"], "started_at": int(m["started_at"] * 1000) if m.get("started_at") else None}
        try:
            await self.mx.put_state_if_changed(unit["meeting_id"], MEETING_STATE, content)
        except MatrixError as e:
            log.warning("Не вдалося оновити стан засідання: %s", e)

    def _name(self, user_id: str | None) -> str:
        p = self.prov.person(user_id) if user_id else None
        return p["name"] if p else (user_id or "")

    # ------------------------------------------------------------------ скликання
    async def convene(self, room_id: str, user_id: str, data: dict) -> dict:
        unit, _ = self._require_manager(room_id, user_id)
        date = (data.get("date") or "").strip()
        tm = (data.get("time") or "").strip()
        try:
            datetime.strptime(date, "%Y-%m-%d")
            datetime.strptime(tm, "%H:%M")
        except ValueError as e:
            raise ValueError("Вкажіть дату (РРРР-ММ-ДД) і час (ГГ:ХХ)") from e
        agenda = [i for i in (data.get("agenda") or []) if (i.get("title") or "").strip()]
        if not agenda:
            raise ValueError("Порядок денний порожній — додайте хоча б одне питання")
        from .spilka import clean_ref
        agenda = [{"title": " ".join(i["title"].split())[:500], "speaker": " ".join((i.get("speaker") or "").split())[:200],
                   **({"ref": clean_ref(i.get("ref"))} if clean_ref(i.get("ref")) else {})}     # app:<id> — заява з SPILKA
                  for i in agenda]
        place = " ".join((data.get("place") or "Strike, кімната «Засідання»").split())[:200]
        title = " ".join((data.get("title") or f"Засідання: {unit['name']}").split())[:200]
        now = time.time()
        existing = self.db.one("SELECT * FROM meetings WHERE room_id=? AND status IN ('scheduled','announced') "
                               "ORDER BY created_at DESC LIMIT 1", (unit["meeting_id"],))
        if existing and data.get("meeting_id") == existing["id"]:
            mid = existing["id"]
            self.db.update("meetings", "id", mid, {"date": date, "time": tm, "agenda": agenda, "place": place,
                                                   "title": title, "updated_at": now})
            verb = "Змінено"
        else:
            if self.db.one("SELECT id FROM meetings WHERE room_id=? AND status IN ('recording','processing')",
                           (unit["meeting_id"],)):
                raise Conflict("Зараз триває або обробляється інше засідання")
            mid = uuid.uuid4().hex[:12]
            self.db.upsert("meetings", "id", {"id": mid, "unit_id": unit["unit_id"], "room_id": unit["meeting_id"],
                                              "status": "scheduled", "title": title, "date": date, "time": tm,
                                              "place": place, "agenda": agenda, "convened_by": user_id,
                                              "attendance": {}, "created_at": now, "updated_at": now})
            verb = "Скликано"
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
        items = "".join(f"<li>{html.escape(i['title'])}" + (f" <i>(доп. {html.escape(i['speaker'])})</i>" if i['speaker'] else "")
                        + "</li>" for i in agenda)
        body = (f"{verb} засідання на {ua_date(date)} о {tm} ({place}). Скликав(ла): {self._name(user_id)}.\n"
                + "\n".join(f"{n}. {i['title']}" for n, i in enumerate(agenda, 1)))
        await self.mx.send(unit["meeting_id"], {
            "msgtype": "m.notice", "body": body, "format": "org.matrix.custom.html",
            "formatted_body": f"<b>{verb} засідання</b> на {ua_date(date)} о {tm} ({html.escape(place)}). "
                              f"Скликав(ла): {html.escape(self._name(user_id))}.<br>Порядок денний:<ol>{items}</ol>",
        })
        await self._set_room_status(unit, m)
        self.db.log(user_id, "convene", {"meeting": mid, "date": date, "time": tm})
        return self.public(m)

    async def cancel(self, meeting_id: str, user_id: str) -> dict:
        m, unit = self._meeting_for(meeting_id, user_id)
        if m["status"] not in ("scheduled", "announced"):
            raise Conflict("Скасувати можна лише скликане засідання, яке ще не почалося")
        self.db.update("meetings", "id", meeting_id, {"status": "cancelled", "updated_at": time.time()})
        await self.mx.send(unit["meeting_id"], {"msgtype": "m.notice",
                                                "body": f"Засідання {ua_date(m['date'])} о {m['time']} скасовано."})
        await self._set_room_status(unit, None)
        self.db.log(user_id, "cancel", {"meeting": meeting_id})
        return self.public(self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,)))

    # ------------------------------------------------------------------ питання до розгляду (заяви з SPILKA)
    async def questions(self, room_id: str, user_id: str, data: dict | None = None) -> dict:
        found = self.prov.unit_for_room(room_id)
        if not found:
            raise KeyError(room_id)
        unit, _ = found
        role = self.prov.role_in_unit(unit["unit_id"], user_id)
        if role is None:
            raise Forbidden("Ви не входите до складу цього підрозділу")
        try:
            items = await self.spilka.questions(unit["unit_id"])
        except SpilkaRefused as e:
            raise ValueError(str(e)) from e
        m = self.db.one("SELECT agenda FROM meetings WHERE room_id=? AND status IN ('scheduled','announced') "
                        "ORDER BY created_at DESC LIMIT 1", (unit["meeting_id"],))
        agenda = (m or {}).get("agenda") or []
        if isinstance(agenda, str):
            import json as _json
            agenda = _json.loads(agenda or "[]")
        planned = {i.get("ref") for i in agenda if isinstance(i, dict) and i.get("ref")}
        for q in items:
            q["planned"] = q["ref"] in planned
            q["delegable"] = bool(q.get("delegable")) and unit["kind"] == "profkom"
        return {"items": items, "can_manage": self.prov.can_manage(unit["unit_id"], user_id)}

    async def delegate(self, room_id: str, user_id: str, data: dict) -> dict:
        from .spilka import clean_ref
        unit, _ = self._require_manager(room_id, user_id)
        if unit["kind"] != "profkom":
            raise Forbidden("Передати питання профбюро може лише профспілковий комітет")
        ref = clean_ref(data.get("ref"))
        if not ref:
            raise ValueError("Невідоме питання")
        person = self.prov.person(user_id) or {}
        try:
            res = await self.spilka.delegate(ref, {"name": person.get("name") or user_id, "email": person.get("email") or ""})
        except SpilkaRefused as e:
            raise ValueError(str(e)) from e
        title = " ".join(str(data.get("title") or "").split())[:300]
        await self.mx.send(unit["meeting_id"], {
            "msgtype": "m.notice",
            "body": f"Питання{(' «' + title + '»') if title else ''} передано на розгляд: {res.get('unit_name') or res.get('short')} "
                    f"(передав(ла): {self._name(user_id)}). Файли й підсумок перевірки — у групі профбюро."})
        self.db.log(user_id, "delegate", {"ref": ref, "unit": res.get("unit_id")})
        return res

    async def agenda_draft(self, room_id: str, user_id: str, data: dict) -> dict:
        unit, _ = self._require_manager(room_id, user_id)
        d = self.prov.last_directory
        u = d.unit(unit["unit_id"]) if d else None
        prev = self.db.q("SELECT date, agenda FROM meetings WHERE unit_id=? AND status='done' ORDER BY created_at DESC "
                         "LIMIT 5", (unit["unit_id"],))
        payload = {
            "unit_id": unit["unit_id"], "unit_name": unit["name"], "unit_kind": unit["kind"],
            "unit_kind_label": {"profkom": "профспілковий комітет", "profburo": "профбюро",
                                "commission": "постійна комісія", "temp_commission": "тимчасова комісія",
                                "working_group": "робоча група"}.get(unit["kind"], unit["kind"]),
            "date": data.get("date"), "time": data.get("time"), "hint": (data.get("hint") or "")[:2000],
            "current": [i for i in (data.get("agenda") or []) if (i.get("title") or "").strip()],
            "previous": prev, "requested_by": self.prov.person(user_id),
            "chairs": [d.officials[e].name for e in u.emails("chair")] if u else [],
            "secretaries": [d.officials[e].name for e in u.emails("secretary")] if u else [],
        }
        source = "spilka"
        try:
            items = await self.spilka.agenda_draft(payload)
        except (SpilkaUnavailable, SpilkaRefused) as e:
            log.info("SPILKA не склав порядок денний (%s) — пробую запасний ШІ", e)
            source = "strike"
            try:
                items = await ai.draft_agenda(self.s, payload)
            except Exception as e2:  # noqa: BLE001
                raise RuntimeError(f"ШІ недоступний: SPILKA — {e}; запасний — {e2}") from e2
        return {"items": items, "source": source}

    # ------------------------------------------------------------------ оголошення
    async def announce(self, room_id: str, user_id: str, meeting_id: str | None = None) -> dict:
        unit, _ = self._require_manager(room_id, user_id)
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,)) if meeting_id else self.current(unit["meeting_id"])
        now = time.time()
        if not m or m["status"] not in ("scheduled", "announced", "recording"):
            # оголошення «просто зараз» без попереднього скликання
            n = now_local()
            mid = uuid.uuid4().hex[:12]
            self.db.upsert("meetings", "id", {"id": mid, "unit_id": unit["unit_id"], "room_id": unit["meeting_id"],
                                              "status": "scheduled", "title": f"Засідання: {unit['name']}",
                                              "date": n.strftime("%Y-%m-%d"), "time": n.strftime("%H:%M"),
                                              "place": "Strike, кімната «Засідання»", "agenda": [],
                                              "convened_by": user_id, "attendance": {}, "created_at": now,
                                              "updated_at": now})
            m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
            when, when_html = "просто зараз", "<b>просто зараз</b>"
        else:
            when = f"{ua_date(m['date'])} о {m['time']}"
            when_html = f"<b>{ua_date(m['date'])} о {m['time']}</b>"
        link = f"{self.s.public_url.rstrip('/')}/#/room/{unit['meeting_id']}"
        agenda = m["agenda"] or []
        items_txt = "\n".join(f"{n}. {i['title']}" for n, i in enumerate(agenda, 1))
        items_html = ("<ol>" + "".join(f"<li>{html.escape(i['title'])}</li>" for i in agenda) + "</ol>") if agenda else ""
        body = (f"@room Запрошуємо на засідання: {unit['name']} — {when}.\n"
                f"Місце: {m['place']}. Приєднатися: {link} (кнопка «Відеовиклик» (значок камери) у шапці кімнати).\n"
                + (f"Порядок денний:\n{items_txt}\n" if agenda else "")
                + "Засідання записується для протоколу.")
        formatted = (f"@room 📣 <b>Запрошуємо на засідання</b>: {html.escape(unit['name'])} — {when_html}.<br>"
                     f"Місце: {html.escape(m['place'])}. <a href=\"{link}\">Перейти до кімнати «Засідання»</a> "
                     "і натиснути «Відеовиклик» (значок камери) у шапці.<br>"
                     + (f"Порядок денний:{items_html}" if agenda else "")
                     + "<i>Засідання записується для протоколу.</i>")
        content = {"msgtype": "m.text", "body": body, "format": "org.matrix.custom.html",
                   "formatted_body": formatted, "m.mentions": {"room": True}}
        await self.mx.send(unit["meeting_id"], content)
        status = m["status"] if m["status"] == "recording" else "announced"
        self.db.update("meetings", "id", m["id"], {"status": status, "announced_at": now, "updated_at": now})
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (m["id"],))
        await self._set_room_status(unit, m)
        self.db.log(user_id, "announce", {"meeting": m["id"]})
        return self.public(m)

    # ------------------------------------------------------------------ запис
    async def start(self, room_id: str, user_id: str, meeting_id: str | None = None) -> dict:
        unit, _ = self._require_manager(room_id, user_id)
        cur = self.current(unit["meeting_id"])
        if cur and cur["status"] == "recording":
            raise Conflict("Запис уже йде")
        if cur and cur["status"] == "processing":
            raise Conflict("Попередній запис ще обробляється — зачекайте хвилину")
        lk_room = livekit_room_alias(unit["meeting_id"])
        try:
            room = await self.lk.room(lk_room)
        except LiveKitError as e:
            raise RuntimeError(f"Сервер відеозв'язку недоступний: {e}") from e
        if not room or int(g(room, "num_participants", default=0) or 0) == 0:
            raise Conflict("Спершу почніть відеодзвінок у цій кімнаті (кнопка «Відеовиклик» (значок камери) у шапці) "
                           "і приєднайтеся до нього, потім натисніть «Почати засідання».")
        now = time.time()
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,)) if meeting_id else cur
        if not m or m["status"] not in ("scheduled", "announced"):
            n = now_local()
            mid = uuid.uuid4().hex[:12]
            self.db.upsert("meetings", "id", {"id": mid, "unit_id": unit["unit_id"], "room_id": unit["meeting_id"],
                                              "status": "scheduled", "title": f"Засідання: {unit['name']}",
                                              "date": n.strftime("%Y-%m-%d"), "time": n.strftime("%H:%M"),
                                              "place": "Strike, кімната «Засідання»", "agenda": [],
                                              "convened_by": user_id, "attendance": {}, "created_at": now,
                                              "updated_at": now})
            m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
        audio_only = self.s.record_mode == "audio"
        filename = f"{unit['unit_id']}_{now_local().strftime('%Y-%m-%d_%H%M')}_{m['id']}.{'ogg' if audio_only else 'mp4'}"
        try:
            info = await self.lk.start_recording(lk_room, f"{self.s.egress_out_dir.rstrip('/')}/{filename}", audio_only)
        except LiveKitError as e:
            if "no response from servers" in str(e) or " 503 " in str(e):
                raise RuntimeError("Сервер запису (strike-egress) не відповідає: перевірте, що контейнер egress "
                                   "запущено і йому вистачає ресурсів (2+ ядра ЦП).") from e
            raise RuntimeError(f"Не вдалося почати запис: {e}") from e
        egress_id = g(info, "egress_id")
        self.db.update("meetings", "id", m["id"], {"status": "recording", "started_by": user_id, "started_at": now,
                                                   "egress_id": egress_id, "lk_room": lk_room,
                                                   "recording_path": filename, "updated_at": now, "error": None})
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (m["id"],))
        await self._poll_attendance(m)
        await self.mx.send(unit["meeting_id"], {
            "msgtype": "m.notice", "format": "org.matrix.custom.html",
            "body": f"🔴 Розпочато засідання і запис ({self._name(user_id)}).",
            "formatted_body": f"🔴 <b>Розпочато засідання і запис</b> ({html.escape(self._name(user_id))})."})
        await self._set_room_status(unit, m)
        self._spawn(m["id"], self._watch(m["id"]))
        self.db.log(user_id, "start", {"meeting": m["id"], "egress": egress_id})
        return self.public(m)

    async def stop(self, room_id: str, user_id: str, meeting_id: str | None = None) -> dict:
        unit, _ = self._require_manager(room_id, user_id)
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,)) if meeting_id else self.current(unit["meeting_id"])
        if not m or m["status"] != "recording":
            raise Conflict("Запис не йде")
        return await self._stop(m, user_id)

    async def _stop(self, m: dict, actor: str) -> dict:
        unit = self.db.one("SELECT * FROM units WHERE unit_id=?", (m["unit_id"],))
        await self._poll_attendance(m)
        try:
            if m.get("egress_id"):
                await self.lk.stop_recording(m["egress_id"])
        except LiveKitError as e:
            log.info("StopEgress: %s (можливо, запис уже завершився сам)", e)
        now = time.time()
        self.db.update("meetings", "id", m["id"], {"status": "processing", "ended_at": now, "updated_at": now})
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (m["id"],))
        await self.mx.send(unit["meeting_id"], {
            "msgtype": "m.notice", "body": f"🏁 Засідання завершено ({self._name(actor) if actor != 'auto' else 'дзвінок закінчився'}). "
                                           "Запис обробляється: секретар отримає його в особисті повідомлення, "
                                           "а SPILKA — для чернетки протоколу."})
        await self._set_room_status(unit, m)
        self._spawn(m["id"], self._finalize(m["id"]))
        self.db.log(actor, "stop", {"meeting": m["id"]})
        return self.public(m)

    def _spawn(self, mid: str, coro) -> None:
        old = self._tasks.get(mid)
        if old and not old.done() and old is not asyncio.current_task():
            old.cancel()
        self._tasks[mid] = asyncio.create_task(coro)

    async def _poll_attendance(self, m: dict) -> None:
        """Хто в дзвінку — за подіями MatrixRTC у кімнаті (їх публікує Element Call)."""
        try:
            state = await self.mx.get_state(m["room_id"])
        except MatrixError:
            return
        now_ms = time.time() * 1000
        present = set()
        for ev in state:
            if ev.get("type") not in CALL_STATE_EVENTS:
                continue
            c = ev.get("content") or {}
            if not c or c.get("memberships") == []:
                continue
            exp_ts = c.get("expires_ts")
            if exp_ts is None and c.get("expires"):
                exp_ts = (c.get("created_ts") or ev.get("origin_server_ts", 0)) + c["expires"]
            if exp_ts and exp_ts < now_ms:
                continue
            present.add(ev.get("sender"))
        # учасники LiveKit: застаріла ідентичність Element Call — "@user:server:DEVICE"
        if m.get("lk_room"):
            try:
                for p in await self.lk.participants(m["lk_room"]):
                    ident = g(p, "identity") or ""
                    if ident.startswith("@") and ident.count(":") >= 2:
                        present.add(ident.rsplit(":", 1)[0])
            except LiveKitError:
                pass
        present.discard(self.mx.bot_user_id)
        present = {u for u in present if u and u.endswith(":" + self.s.server_name)}
        att = dict(m.get("attendance") or {})
        t = time.time()
        for uid in present:
            p = att.get(uid) or {"first_seen": t}
            p["last_seen"] = t
            att[uid] = p
        self.db.update("meetings", "id", m["id"], {"attendance": att})

    async def _watch(self, mid: str) -> None:
        """Поки йде запис: кожні 15 с — присутність; якщо Egress зупинився сам — завершуємо."""
        while True:
            await asyncio.sleep(15)
            m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
            if not m or m["status"] != "recording":
                return
            await self._poll_attendance(m)
            try:
                info = await self.lk.egress(m["egress_id"]) if m.get("egress_id") else None
            except LiveKitError:
                continue
            status = g(info, "status") if info else "EGRESS_COMPLETE"
            if status not in ACTIVE_STATUSES:
                log.info("Запис %s завершився сам (%s)", mid, status)
                await self._stop(m, "auto")
                return

    async def _finalize(self, mid: str) -> None:
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
        unit = self.db.one("SELECT * FROM units WHERE unit_id=?", (m["unit_id"],))
        try:
            src = await self._wait_file(m)
            work = self.s.recordings_dir / "processed"
            work.mkdir(parents=True, exist_ok=True)
            audio = extract_audio(src, work / f"{src.stem}.ogg")
            segments = await transcribe(self.s, audio)
            transcript_path = None
            if segments is not None:
                transcript_path = work / f"{src.stem}.txt"
                header = (f"Стенограма (автоматичне розпізнавання, потребує перевірки)\n{unit['name']}\n"
                          f"{ua_date(m['date'])}, початок {datetime.fromtimestamp(m['started_at'], TZ):%H:%M}\n\n")
                transcript_path.write_text(header + segments_to_text(segments), encoding="utf-8")
            self.db.update("meetings", "id", mid, {"recording_path": str(src), "audio_path": str(audio),
                                                   "transcript": str(transcript_path) if transcript_path else None,
                                                   "updated_at": time.time()})
            m = self.db.one("SELECT * FROM meetings WHERE id=?", (mid,))
            ref = await self._deliver_spilka(m, unit, segments)
            await self._deliver_secretary(m, unit, src, audio, transcript_path, ref)
            self.db.update("meetings", "id", mid, {"status": "done", "updated_at": time.time()})
        except Exception as e:  # noqa: BLE001
            log.exception("Обробка запису %s не вдалася", mid)
            self.db.update("meetings", "id", mid, {"status": "failed", "error": str(e)[:500], "updated_at": time.time()})
            try:
                await self.mx.send(unit["meeting_id"], {"msgtype": "m.notice",
                                                        "body": f"⚠ Запис засідання не вдалося обробити: {e}"})
            except MatrixError:
                pass
        finally:
            await self._set_room_status(unit, self.current(unit["meeting_id"]))

    async def _wait_file(self, m: dict, timeout: int = 900) -> Path:
        deadline = time.time() + timeout
        name = Path(m["recording_path"]).name
        local = self.s.recordings_dir / name
        while time.time() < deadline:
            info = None
            if m.get("egress_id"):
                try:
                    info = await self.lk.egress(m["egress_id"])
                except LiveKitError:
                    info = None
            status = g(info, "status") if info else None
            if status in FAILED_STATUSES:
                raise RuntimeError(f"Сервер запису повідомив про помилку: {g(info, 'error') or status}")
            if (status in DONE_STATUSES or info is None) and local.exists() and local.stat().st_size > 0:
                return local
            if status in DONE_STATUSES and info:
                fn = self.lk.egress_file(info)
                if fn and (self.s.recordings_dir / Path(fn).name).exists():
                    return self.s.recordings_dir / Path(fn).name
            await asyncio.sleep(5)
        raise RuntimeError("Файл запису не з'явився за 15 хвилин")

    def _attendance_list(self, m: dict) -> list[dict]:
        out = []
        for uid, p in (m.get("attendance") or {}).items():
            person = self.prov.person(uid) or {}
            out.append({"user_id": uid, "name": person.get("name") or uid, "email": person.get("email"),
                        "first_seen": iso_ts(p.get("first_seen")), "last_seen": iso_ts(p.get("last_seen"))})
        return sorted(out, key=lambda x: x["name"])

    def _composition(self, unit: dict) -> list[dict]:
        d = self.prov.last_directory
        u = d.unit(unit["unit_id"]) if d else None
        if not u:
            return []
        return [{"name": d.officials[mm.email].name, "email": mm.email, "user_id": self.prov.uid(mm.email),
                 "role": mm.role, "title": mm.title} for mm in u.members]

    def _meta(self, m: dict, unit: dict, segments: list[dict] | None) -> dict:
        comp = self._composition(unit)
        return {
            "version": 1, "meeting_id": m["id"],
            "unit": {k: unit[k] for k in ("unit_id", "kind", "name", "short")},
            "room_id": m["room_id"], "title": m["title"], "date": m["date"], "time": m["time"], "place": m["place"],
            "agenda": m["agenda"] or [],
            "convened_by": self.prov.person(m["convened_by"]) if m.get("convened_by") else None,
            "started_by": self.prov.person(m["started_by"]) if m.get("started_by") else None,
            "started_at": iso_ts(m["started_at"]), "ended_at": iso_ts(m["ended_at"]),
            "held_on": datetime.fromtimestamp(m["started_at"], TZ).strftime("%Y-%m-%d") if m.get("started_at") else None,
            "duration_sec": int((m["ended_at"] or 0) - (m["started_at"] or 0)) if m.get("started_at") else 0,
            "members": comp,
            "chair": [c for c in comp if c["role"] == "chair"],
            "secretary": [c for c in comp if c["role"] == "secretary"],
            "attendance": self._attendance_list(m),
            "transcript": {"language": self.s.whisper_language, "engine": self.s.transcribe,
                           "segments": segments} if segments is not None else None,
            "recording": {"download_path": f"/strike/api/meetings/{m['id']}/recording",
                          "audio_download_path": f"/strike/api/meetings/{m['id']}/audio"},
        }

    async def _send_spilka(self, m: dict, unit: dict, segments: list[dict] | None) -> str:
        """Одна спроба доставки; SpilkaUnavailable піднімається вище."""
        files = {"audio": Path(m["audio_path"])}
        if m.get("transcript") and Path(m["transcript"]).exists():
            files["transcript"] = Path(m["transcript"])
        res = await self.spilka.deliver_meeting(self._meta(m, unit, segments), files)
        ref = str(res.get("url") or res.get("id") or "ok")
        if res.get("url") and not ref.startswith("http") and self.s.spilka_public_url:
            ref = self.s.spilka_public_url + ref
        self.db.update("meetings", "id", m["id"], {"spilka_ref": ref})
        self.db.log("strike", "spilka_delivered", {"meeting": m["id"], "ref": ref})
        return ref

    async def _deliver_spilka(self, m: dict, unit: dict, segments: list[dict] | None) -> str | None:
        try:
            return await self._send_spilka(m, unit, segments)
        except SpilkaUnavailable as e:
            log.warning("SPILKA недоступний (%s) — запис %s поставлено в чергу", e, m["id"])
            self.db.x("INSERT INTO outbox(kind, ref, next_at, last_error) VALUES('meeting', ?, ?, ?)",
                      (m["id"], time.time() + 300, str(e)[:300]))
            return None

    async def _deliver_secretary(self, m: dict, unit: dict, video: Path, audio: Path,
                                 transcript: Path | None, ref: str | None) -> None:
        comp = self._composition(unit)
        targets = self._dm_targets(unit)
        duration = (m["ended_at"] or time.time()) - (m["started_at"] or time.time())
        att = self._attendance_list(m)
        started = datetime.fromtimestamp(m["started_at"], TZ)
        ended = datetime.fromtimestamp(m["ended_at"] or time.time(), TZ)
        agenda = m["agenda"] or []
        text = (f"Запис засідання: {unit['name']}, {started:%d.%m.%Y}, {started:%H:%M}–{ended:%H:%M} "
                f"({human_duration(duration)}).\n"
                f"Присутні в дзвінку: {len(att)} з {len(comp) or '?'} — " + (", ".join(a['name'] for a in att) or "—") + ".\n"
                + ("Порядок денний:\n" + "\n".join(f"{n}. {i['title']}" for n, i in enumerate(agenda, 1)) + "\n" if agenda else "")
                + (f"Чернетка протоколу в SPILKA: {ref}" if ref and ref.startswith("http")
                   else "Запис передано в SPILKA — чернетка протоколу з'явиться там." if ref
                   else "SPILKA зараз недоступний — запис буде передано автоматично, щойно він відповість."))
        size_mb = video.stat().st_size / 1048576
        send_video = size_mb <= self.s.max_upload_mb
        uploads = []
        if send_video:
            mime = "video/mp4" if video.suffix == ".mp4" else "audio/ogg"
            uri = await self.mx.upload(video, mime, video.name)
            uploads.append({"msgtype": "m.video" if video.suffix == ".mp4" else "m.audio", "body": video.name,
                            "url": uri, "info": {"mimetype": mime, "size": video.stat().st_size,
                                                 "duration": int(media_duration(video) * 1000)}})
        if not send_video or video.suffix == ".mp4":
            uri = await self.mx.upload(audio, "audio/ogg", audio.name)
            uploads.append({"msgtype": "m.audio", "body": audio.name, "url": uri,
                            "info": {"mimetype": "audio/ogg", "size": audio.stat().st_size,
                                     "duration": int(media_duration(audio) * 1000)}})
        if transcript:
            uri = await self.mx.upload(transcript, "text/plain", transcript.name)
            uploads.append({"msgtype": "m.file", "body": transcript.name, "url": uri,
                            "info": {"mimetype": "text/plain", "size": transcript.stat().st_size}})
        if not send_video:
            text += (f"\nВідеофайл ({size_mb:.0f} МБ) завеликий для повідомлення — він на сервері Strike: "
                     f"{video.name}. Нижче — аудіо.")
        for uid in targets:
            dm = await self.mx.ensure_dm(uid, self.db)
            await self.mx.send(dm, {"msgtype": "m.text", "body": text})
            for content in uploads:
                await self.mx.send(dm, content)

    # ------------------------------------------------------------------ фонові задачі
    async def retry_outbox(self) -> None:
        for row in self.db.q("SELECT * FROM outbox WHERE done=0 AND kind='meeting' AND next_at<=? ORDER BY id",
                             (time.time(),)):
            m = self.db.one("SELECT * FROM meetings WHERE id=?", (row["ref"],))
            unit = self.db.one("SELECT * FROM units WHERE unit_id=?", (m["unit_id"],)) if m else None
            if not m or not unit or not m.get("audio_path"):
                self.db.x("UPDATE outbox SET done=1 WHERE id=?", (row["id"],))
                continue
            try:
                ref = await self._send_spilka(m, unit, self._segments_from_file(m))
            except SpilkaUnavailable as e:
                delay = min(3600 * 6, 300 * (2 ** min(row["attempts"], 6)))
                self.db.x("UPDATE outbox SET attempts=attempts+1, next_at=?, last_error=? WHERE id=?",
                          (time.time() + delay, str(e)[:300], row["id"]))
                continue
            self.db.x("UPDATE outbox SET done=1 WHERE id=?", (row["id"],))
            for uid in self._dm_targets(unit):
                dm = await self.mx.ensure_dm(uid, self.db)
                await self.mx.send(dm, {"msgtype": "m.notice",
                                        "body": f"SPILKA прийняв запис засідання «{unit['name']}» від "
                                                f"{ua_date(m['date'])}" + (f": {ref}" if ref.startswith("http") else ".")})

    @staticmethod
    def _segments_from_file(m: dict) -> list[dict] | None:
        p = m.get("transcript")
        if not p or not Path(p).exists():
            return None
        segments = []
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.startswith("[") and "] " in line:
                ts, txt = line[1:].split("] ", 1)
                try:
                    h, mi, se = (int(x) for x in ts.split(":"))
                except ValueError:
                    continue
                segments.append({"start": h * 3600 + mi * 60 + se, "end": None, "text": txt})
        return segments

    def _dm_targets(self, unit: dict) -> list[str]:
        comp = self._composition(unit)
        return ([c["user_id"] for c in comp if c["role"] == "secretary" and c["user_id"]]
                or [c["user_id"] for c in comp if c["role"] == "chair" and c["user_id"]])

    async def resume(self) -> None:
        """Після перезапуску: продовжити стеження за записами й обробку."""
        for m in self.db.q("SELECT * FROM meetings WHERE status IN ('recording','processing')"):
            if m["status"] == "recording":
                self._spawn(m["id"], self._watch(m["id"]))
            else:
                self._spawn(m["id"], self._finalize(m["id"]))

    def recording_file(self, meeting_id: str, kind: str) -> Path | None:
        m = self.db.one("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if not m:
            return None
        p = m.get("audio_path") if kind == "audio" else m.get("recording_path")
        return Path(p) if p and Path(p).exists() else None


def disk_free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9
