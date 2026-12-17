"""Синхронізація Strike з SPILKA: акаунти, профілі, простори, кімнати, права, віджет засідань."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from .credentials import Credential, deliver
from .db import DB
from .directory import UNIT_KINDS, Directory, Unit
from .matrix import MatrixError, Synapse
from .util import generate_password, localpart_candidates, short_hash

log = logging.getLogger("strike.provision")

UNIT_STATE = "org.pposoneu.strike.unit"
MEETING_STATE = "org.pposoneu.strike.meeting"
WIDGET_ID = "strike_meeting"
WIDGET_TYPE = "org.pposoneu.strike.meeting"
STATUS_FIELD = "org.matrix.msc4426.status"
POSITION_FIELD = "org.pposoneu.position"
STATUS_EMOJI = "💼"
TOP_KEY = "top_space"
# події MatrixRTC / Element Call, які мають право надсилати всі учасники
CALL_STATE_EVENTS = ["org.matrix.msc3401.call.member", "org.matrix.msc3401.call", "m.call.member", "m.call",
                     "org.matrix.msc4143.rtc.member", "m.rtc.member"]


class SyncAborted(RuntimeError):
    pass


def _norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").casefold()
    s = re.sub(r"[’ʼ`´]", "'", s)
    s = re.sub(r"[^\w' -]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def same_person(old: str, new: str) -> bool:
    """Чи та сама людина за ім'ям у SPILKA. Регістр, апостроф, порядок слів і одна-дві літери (виправлення
    помилки) — та сама; інше ім'я чи прізвище — нова особа на посаді."""
    a, b = _norm_name(old), _norm_name(new)
    if not a or not b or a == b or sorted(a.split()) == sorted(b.split()):
        return True
    if len(a.split()) != len(b.split()):
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.9


def _status_text(positions: list[str]) -> str:
    text = "; ".join(positions) or "Посадова особа"
    raw = text.encode()
    if len(raw) <= 250:
        return text
    return raw[:247].decode(errors="ignore").rstrip("; ") + "…"


class Provisioner:
    def __init__(self, settings, db: DB, mx: Synapse):
        self.s = settings
        self.db = db
        self.mx = mx
        self.lock = asyncio.Lock()
        self.last_directory: Directory | None = None
        self.last_report: dict | None = None
        self._room_version: str | None = None
        self._profile_fields_ok = True
        self.on_holder_change = None   # async callback(handover: dict) — Core: закрити запити на підпис тощо
        self.dm_send = None            # async Notifier.send — архів облікових даних Голові в особисті повідомлення

    # ------------------------------------------------------------------ helpers
    async def room_version(self) -> str:
        if self._room_version is None:
            try:
                caps = await self.mx.request("GET", "/_matrix/client/v3/capabilities")
                self._room_version = str(caps["capabilities"]["m.room_versions"]["default"])
            except (MatrixError, KeyError):
                self._room_version = "10"
        return self._room_version

    async def creator_is_privileged(self) -> bool:
        """Кімнати v12+ (MSC4289): творець має необмежені права й не вказується в power_levels.users."""
        v = await self.room_version()
        return v.isdigit() and int(v) >= 12

    def account_by_email(self, email: str) -> dict | None:
        return self.db.one("SELECT * FROM accounts WHERE email=?", (email,))

    def uid(self, email: str) -> str | None:
        acc = self.account_by_email(email)
        return acc["user_id"] if acc and acc["active"] else None

    async def power_levels(self, managers: list[str], head: str | None) -> dict:
        users: dict[str, int] = {}
        if not await self.creator_is_privileged():
            users[self.mx.bot_user_id] = 100
        if head:
            users[head] = max(users.get(head, 0), self.s.head_power)
        for m in managers:
            users[m] = max(users.get(m, 0), self.s.manager_power)
        events = {
            "m.room.name": 100, "m.room.topic": 100, "m.room.avatar": 100, "m.room.power_levels": 100,
            "m.room.history_visibility": 100, "m.room.canonical_alias": 100, "m.room.tombstone": 100,
            "m.room.server_acl": 100, "m.room.encryption": 100, "m.room.join_rules": 100,
            "m.room.guest_access": 100, "m.space.child": 100, "m.space.parent": 100,
            "m.room.pinned_events": self.s.manager_power, "im.vector.modular.widgets": 100,
            "io.element.widgets.layout": 100, UNIT_STATE: 100, MEETING_STATE: 100,
            "m.room.redaction": 0, "m.reaction": 0, "m.room.message": 0,
        }
        for ev in CALL_STATE_EVENTS:
            events[ev] = 0
        return {
            "users": users, "users_default": 0, "events": events, "events_default": 0, "state_default": 100,
            "ban": self.s.head_power, "kick": self.s.head_power, "redact": self.s.manager_power, "invite": 100,
            "notifications": {"room": self.s.manager_power},
        }

    # ------------------------------------------------------------------ main
    async def reconcile(self, directory: Directory, force: bool = False, actor: str = "sync") -> dict:
        async with self.lock:
            report = {"started_at": time.time(), "created": [], "updated": [], "reactivated": [], "deactivated": [],
                      "handed_over": [], "replaced": [],
                      "units_created": [], "units_updated": [], "orphaned_units": [], "chats_removed": [], "joined": 0, "kicked": 0,
                      "warnings": list(directory.warnings), "credentials": None}
            await self.mx.ensure_bot()
            creds = await self._sync_accounts(directory, report, force)
            top = await self._ensure_top_space(directory)
            for unit in sorted(directory.units, key=lambda u: u.order):
                try:
                    await self._sync_unit(unit, directory, top, report)
                except MatrixError as e:
                    report["warnings"].append(f"Підрозділ {unit.id}: {e}")
                    log.exception("Помилка синхронізації підрозділу %s", unit.id)
            await self._sync_top_members(top, directory, report)
            try:
                await self._sync_avatars(directory, top, report)
            except Exception as e:  # noqa: BLE001 — аватарки не мають зупиняти синхронізацію
                report["warnings"].append(f"Аватарки з вікі: {e}")
                log.warning("Аватарки з вікі: %s", e)
            if self.on_holder_change:
                for h in report["handed_over"]:
                    try:
                        await self.on_holder_change(h)
                    except Exception as e:  # noqa: BLE001
                        report["warnings"].append(f"Передача акаунта {h['email']}: {e}")
            known = {u.id for u in directory.units}
            for row in self.db.q("SELECT unit_id, name FROM units WHERE active=1"):
                if row["unit_id"] not in known:
                    report["orphaned_units"].append({"unit_id": row["unit_id"], "name": row["name"]})
            if creds:
                recipients = directory.credentials_to or self.s.credentials_to
                report["credentials"] = await deliver(self.s, creds, recipients, "після синхронізації з SPILKA",
                                                      dm=self.dm_send)
            report["finished_at"] = time.time()
            self.last_directory = directory
            self.last_report = report
            self.db.set_kv("last_sync", json.dumps({k: v for k, v in report.items() if k != "warnings"},
                                                   ensure_ascii=False, default=str))
            self.db.log(actor, "sync", {k: (len(v) if isinstance(v, list) else v) for k, v in report.items()
                                       if k in ("created", "reactivated", "deactivated", "units_created",
                                                "joined", "kicked", "handed_over", "replaced")})
            return report

    # ------------------------------------------------------------------ accounts
    async def _find_or_pick_localpart(self, email: str) -> tuple[str, bool]:
        """Повертає (user_id, exists). Спершу шукає користувача з таким e-mail у Synapse."""
        try:
            res = await self.mx.request("GET", f"/_synapse/admin/v1/threepid/email/users/{email}")
            if res.get("user_id"):
                return res["user_id"], True
        except MatrixError as e:
            if e.status not in (404, 400):
                raise
        taken = {r["user_id"] for r in self.db.q("SELECT user_id FROM accounts")}
        for lp in localpart_candidates(email):
            if lp == self.s.bot_localpart:
                continue
            uid = self.mx.user_id(lp)
            if uid in taken:
                continue
            existing = await self.mx.get_user(uid)
            if existing is None:
                return uid, False
            mails = {t.get("address", "").lower() for t in existing.get("threepids", []) if t.get("medium") == "email"}
            if email in mails:
                return uid, True
        raise RuntimeError(f"Не вдалося підібрати логін для {email}")

    async def _sync_accounts(self, d: Directory, report: dict, force: bool) -> list[Credential]:
        creds: list[Credential] = []
        wanted = set(d.officials)
        active = {r["email"]: r for r in self.db.q("SELECT * FROM accounts WHERE active=1")}
        to_deactivate = [e for e in active if e not in wanted]
        if (self.s.deactivate_removed and active and not force
                and len(to_deactivate) > max(2, int(len(active) * self.s.max_deactivate_share))):
            raise SyncAborted(
                f"SPILKA прибрав {len(to_deactivate)} з {len(active)} акаунтів — це схоже на помилку довідника. "
                "Синхронізацію зупинено; якщо так і треба, запустіть її з force=true.")

        for email, off in d.officials.items():
            positions = d.positions_of(email)
            is_head = email == d.head_email
            admin = bool(is_head and self.s.head_server_admin)
            acc = self.account_by_email(email)
            now = time.time()
            if acc is None:
                user_id, exists = await self._find_or_pick_localpart(email)
                if exists:
                    info = await self.mx.get_user(user_id) or {}
                    fields = {"displayname": off.name, "admin": admin,
                              "threepids": [{"medium": "email", "address": email}]}
                    action = None
                    if info.get("deactivated"):
                        password = generate_password(self.s.password_length)
                        fields.update({"deactivated": False, "password": password})
                        action = "reactivated"
                    await self.mx.put_user(user_id, **fields)
                    if action:
                        creds.append(Credential(off.name, positions, email, user_id, password, action))
                        report["reactivated"].append(email)
                    else:
                        report["updated"].append(email)
                else:
                    password = generate_password(self.s.password_length)
                    await self.mx.put_user(user_id, password=password, displayname=off.name, admin=admin,
                                           threepids=[{"medium": "email", "address": email}])
                    creds.append(Credential(off.name, positions, email, user_id, password, "created"))
                    report["created"].append(email)
                self.db.upsert("accounts", "email", {
                    "email": email, "user_id": user_id, "name": off.name, "positions": positions, "active": 1,
                    "created_at": now, "updated_at": now, "password_set_at": now if not exists else None,
                    "status_hash": ""})
                acc = self.account_by_email(email)
            else:
                info = await self.mx.get_user(acc["user_id"])
                if info is None or info.get("deactivated") or not acc["active"]:
                    password = generate_password(self.s.password_length)
                    await self.mx.put_user(acc["user_id"], password=password, displayname=off.name, admin=admin,
                                           deactivated=False, threepids=[{"medium": "email", "address": email}])
                    creds.append(Credential(off.name, positions, email, acc["user_id"], password, "reactivated"))
                    report["reactivated"].append(email)
                    self.db.update("accounts", "email", email, {"active": 1, "password_set_at": now,
                                                                 "status_hash": ""})
                elif not same_person(acc["name"], off.name):
                    # та сама скринька, інша людина: попередник втрачає доступ, акаунт — новій особі
                    password = await self._handover(acc, off.name, admin, email)
                    note = f"замість {acc['name']}"
                    creds.append(Credential(off.name, positions, email, acc["user_id"], password, "handover", note))
                    report["handed_over"].append({"email": email, "user_id": acc["user_id"], "old_name": acc["name"],
                                                  "new_name": off.name, "positions": positions})
                    self.db.update("accounts", "email", email, {"password_set_at": now, "status_hash": ""})
                else:
                    changes = {}
                    if info.get("displayname") != off.name:
                        changes["displayname"] = off.name
                    if bool(info.get("admin")) != admin:
                        changes["admin"] = admin
                    mails = {t.get("address", "").lower() for t in info.get("threepids", [])
                             if t.get("medium") == "email"}
                    if email not in mails:
                        changes["threepids"] = [{"medium": "email", "address": email}]
                    if changes:
                        await self.mx.put_user(acc["user_id"], **changes)
                        report["updated"].append(email)
                self.db.update("accounts", "email", email, {"name": off.name, "positions": positions,
                                                             "updated_at": now})
                acc = self.account_by_email(email)
            await self._sync_status(acc, positions)

        # посада перейшла до особи з іншою поштою: новий акаунт створено вище, старий деактивується нижче
        new_by_pos = {}
        for c in creds:
            if c.action in ("created", "reactivated"):
                for pos in c.positions:
                    new_by_pos.setdefault(pos, c)
        for email in to_deactivate:
            old_pos = list(active[email].get("positions") or [])
            for pos in old_pos:
                c = new_by_pos.get(pos)
                if c and c.email != email:
                    c.note = (c.note + "; " if c.note else "") + f"замість {active[email]['name']} ({email})"
                    report["replaced"].append({"position": pos, "old_email": email, "old_name": active[email]["name"],
                                               "new_email": c.email, "new_name": c.name,
                                               "deactivated": bool(self.s.deactivate_removed)})
                    break

        if self.s.deactivate_removed:
            for email in to_deactivate:
                acc = active[email]
                if acc["user_id"] == self.mx.bot_user_id:
                    continue
                try:
                    await self.mx.deactivate(acc["user_id"])
                except MatrixError as e:
                    if e.status != 404:
                        report["warnings"].append(f"Не вдалося деактивувати {email}: {e}")
                        continue
                self.db.update("accounts", "email", email, {"active": 0, "updated_at": time.time()})
                report["deactivated"].append(email)
        return creds

    async def _handover(self, acc: dict, new_name: str, admin: bool, email: str) -> str:
        """Нова особа на посаді з тією самою скринькою: (1) акаунт іще під іменем попередника виходить з його
        особистих розмов — кімнати підрозділів і службова розмова з ботом Strike лишаються; (2) новий пароль, усі
        сеанси й пристрої попередника завершено (разом із push-сповіщеннями на його телефон); (3) нове ім'я,
        аватар попередника прибрано. Повертає новий пароль (піде в архів облікових даних)."""
        uid = acc["user_id"]
        keep = {r for row in self.db.q("SELECT space_id, chat_id, meeting_id FROM units")
                for r in (row["space_id"], row["chat_id"], row["meeting_id"]) if r}
        keep |= {x for x in (self.db.get_kv(TOP_KEY), self.db.get_kv(f"dm:{uid}")) if x}
        bots = {self.mx.bot_user_id}
        left = 0
        try:
            for room in await self.mx.user_rooms(uid):
                if room in keep:
                    continue
                try:
                    others = set(await self.mx.room_members_admin(room)) - {uid}
                    if others and others <= bots:
                        continue                   # службова розмова з ботом Strike
                    await self.mx.leave_as(uid, room)
                    left += 1
                except MatrixError as e:
                    log.warning("Передача %s: кімната %s — %s", uid, room, e)
        except MatrixError as e:
            log.warning("Передача %s: перелік кімнат — %s", uid, e)
        password = generate_password(self.s.password_length)
        await self.mx.set_password(uid, password, logout_devices=True)
        self.mx.drop_puppet(uid)
        await self.mx.put_user(uid, displayname=new_name, avatar_url="", admin=admin,
                               threepids=[{"medium": "email", "address": email}])
        self.db.log("sync", "handover", {"user": uid, "old": acc["name"], "new": new_name, "left_rooms": left})
        log.info("Акаунт %s передано: %s → %s (вийшов з %d особистих розмов)", uid, acc["name"], new_name, left)
        return password

    async def _sync_status(self, acc: dict, positions: list[str]) -> None:
        """Посада у «описі» користувача: статус MSC4426 (показує Element) + власне поле профілю."""
        if not self._profile_fields_ok:
            return
        text = _status_text(positions)
        h = hashlib.sha256(text.encode()).hexdigest()[:16]
        if acc.get("status_hash") == h:
            return
        try:
            await self.mx.set_profile_field(acc["user_id"], STATUS_FIELD, {"emoji": STATUS_EMOJI, "text": text})
            await self.mx.set_profile_field(acc["user_id"], POSITION_FIELD, positions)
            self.db.update("accounts", "email", acc["email"], {"status_hash": h})
        except MatrixError as e:
            log.warning("Сервер не приймає поля профілю (MSC4133): %s — посади не буде в описі", e)
            self._profile_fields_ok = False

    # ------------------------------------------------------------------ spaces & rooms
    async def _ensure_top_space(self, d: Directory) -> str:
        top = self.db.get_kv(TOP_KEY)
        if top and await self.mx.room_exists(top):
            await self.mx.put_state_if_changed(top, "m.room.name", {"name": d.org_short})
            return top
        head = self.uid(d.head_email)
        top = await self.mx.create_room({
            "preset": "private_chat", "visibility": "private", "name": d.org_short,
            "topic": f"{d.org_name} — робочий простір Strike",
            "creation_content": {"type": "m.space"},
            "power_level_content_override": await self.power_levels([], head),
            "initial_state": [
                {"type": "m.room.history_visibility", "state_key": "", "content": {"history_visibility": "shared"}},
                {"type": UNIT_STATE, "state_key": "", "content": {"room": "top"}},
            ],
        })
        self.db.set_kv(TOP_KEY, top)
        return top

    async def _sync_top_members(self, top: str, d: Directory, report: dict) -> None:
        desired = {self.uid(e) for e in d.officials} - {None}
        await self._sync_membership(top, desired, report)

    async def _create_room(self, name: str, topic: str, pl: dict, unit_state: dict, space: bool = False,
                           encrypted: bool = False, extra_state: list | None = None) -> str:
        initial = [
            {"type": "m.room.history_visibility", "state_key": "", "content": {"history_visibility": "shared"}},
            {"type": "m.room.guest_access", "state_key": "", "content": {"guest_access": "forbidden"}},
            {"type": UNIT_STATE, "state_key": "", "content": unit_state},
        ]
        if encrypted:
            initial.append({"type": "m.room.encryption", "state_key": "",
                            "content": {"algorithm": "m.megolm.v1.aes-sha2"}})
        initial += extra_state or []
        body = {"preset": "private_chat", "visibility": "private", "name": name, "topic": topic,
                "power_level_content_override": pl, "initial_state": initial}
        if space:
            body["creation_content"] = {"type": "m.space"}
        return await self.mx.create_room(body)

    def _unit_state(self, unit: Unit, room_kind: str) -> dict:
        return {
            "unit_id": unit.id, "kind": unit.kind, "kind_label": UNIT_KINDS[unit.kind][0], "name": unit.name,
            "short": unit.short, "room": room_kind,
            "chairs": sorted({u for u in map(self.uid, unit.emails("chair")) if u}),
            "secretaries": sorted({u for u in map(self.uid, unit.emails("secretary")) if u}),
            "managers": sorted({u for u in map(self.uid, unit.managers()) if u}),
        }

    def widget_content(self, unit: Unit) -> dict:
        st = self._unit_state(unit, "meeting")
        url = (self.s.widget_url + "?room=$matrix_room_id&user=$matrix_user_id"
               "&theme=$org.matrix.msc2873.client_theme&lang=$org.matrix.msc2873.client_language")
        return {"type": WIDGET_TYPE, "url": url, "name": "Засідання", "id": WIDGET_ID,
                "creatorUserId": self.mx.bot_user_id, "waitForIframeLoad": True,
                "data": {"unit_id": unit.id, "title": unit.name, "chairs": st["chairs"],
                         "secretaries": st["secretaries"]}}

    async def _sync_unit(self, unit: Unit, d: Directory, top: str, report: dict) -> None:
        row = self.db.one("SELECT * FROM units WHERE unit_id=?", (unit.id,))
        head = self.uid(d.head_email)
        managers = sorted({u for u in map(self.uid, unit.managers()) if u})
        pl = await self.power_levels(managers, head)
        names = {"space": unit.name, "meeting": f"{unit.short} · Засідання"}
        chair_names = ", ".join(d.officials[e].name for e in unit.emails("chair")) or "—"
        secr_names = ", ".join(d.officials[e].name for e in unit.emails("secretary")) or "—"
        topics = {
            "space": f"{UNIT_KINDS[unit.kind][0]}. Голова: {chair_names}; секретар: {secr_names}",
            "meeting": f"Засідання: {unit.name}. Голова: {chair_names}; секретар: {secr_names}. "
                       "Засідання записуються для протоколу.",
        }
        now = time.time()
        created = False
        ids = {"space": row and row["space_id"], "meeting": row and row["meeting_id"]}
        for kind in ("space", "meeting"):
            rid = ids[kind]
            if rid and await self.mx.room_exists(rid):
                continue
            extra = []
            if kind == "meeting":
                extra = [
                    {"type": "im.vector.modular.widgets", "state_key": WIDGET_ID, "content": self.widget_content(unit)},
                    {"type": "io.element.widgets.layout", "state_key": "",
                     "content": {"widgets": {WIDGET_ID: {"container": "top", "index": 0, "width": 100, "height": 35}}}},
                ]
            ids[kind] = await self._create_room(names[kind], topics[kind], pl, self._unit_state(unit, kind),
                                                space=(kind == "space"), extra_state=extra)
            created = True
        self.db.upsert("units", "unit_id", {
            "unit_id": unit.id, "kind": unit.kind, "name": unit.name, "short": unit.short,
            "space_id": ids["space"], "chat_id": None, "meeting_id": ids["meeting"], "active": 1,
            "created_at": row["created_at"] if row else now, "updated_at": now, "deleted_at": None})
        (report["units_created"] if created and (not row or not row["active"]) else report["units_updated"]).append(unit.id)
        if row and row["chat_id"]:               # кімнати «Чат» більше немає: усе йде в «Засідання»
            await self._retire_chat(unit, row["chat_id"], ids["space"], report)

        # стан: назви, теми, права, мітка підрозділу, віджет
        for kind, rid in ids.items():
            state = {(e["type"], e["state_key"]): e["content"] for e in await self.mx.get_state(rid)}
            await self.mx.put_state_if_changed(rid, "m.room.name", {"name": names[kind]},
                                               current=state.get(("m.room.name", "")))
            await self.mx.put_state_if_changed(rid, "m.room.topic", {"topic": topics[kind]},
                                               current=state.get(("m.room.topic", "")))
            await self.mx.put_state_if_changed(rid, UNIT_STATE, self._unit_state(unit, kind),
                                               current=state.get((UNIT_STATE, "")))
            cur_pl = state.get(("m.room.power_levels", ""), {})
            if cur_pl.get("users") != pl["users"] or cur_pl.get("events") != pl["events"]:
                await self.mx.put_state(rid, "m.room.power_levels", pl)
            if kind == "meeting":
                await self.mx.put_state_if_changed(rid, "im.vector.modular.widgets", self.widget_content(unit),
                                                   WIDGET_ID, current=state.get(("im.vector.modular.widgets", WIDGET_ID)))
            if kind != "space":
                parent = {"via": [self.s.server_name], "canonical": True}
                await self.mx.put_state_if_changed(rid, "m.space.parent", parent, ids["space"],
                                                   current=state.get(("m.space.parent", ids["space"])))
        # ієрархія просторів
        await self.mx.put_state_if_changed(top, "m.space.child", {"via": [self.s.server_name], "order": unit.order[:50]},
                                           ids["space"])
        await self.mx.put_state_if_changed(ids["space"], "m.space.child",
                                           {"via": [self.s.server_name], "order": "0"}, ids["meeting"])
        # учасники
        desired = {u for u in map(self.uid, unit.emails()) if u}
        if head and self.s.head_in_all_units:
            desired.add(head)
        for rid in ids.values():
            await self._sync_membership(rid, desired, report)
        if created and ids["meeting"] and not (row and row["meeting_id"] == ids["meeting"]):
            await self.mx.send(ids["meeting"], {
                "msgtype": "m.notice",
                "body": (f"Кімнату «{unit.name}» створено через SPILKA. Угорі — панель «Засідання»: "
                         "голова й секретар скликають, оголошують, починають і завершують засідання. "
                         "Запис потрапляє секретарю в особисті повідомлення і в SPILKA для протоколу."),
            })

    # ------------------------------------------------------------------ аватарки з вікі (avatars.py)
    async def _set_room_avatar(self, room_id: str, path, cache: dict, photo: bool = False) -> bool:
        from . import avatars
        digest = avatars.digest(path, photo)
        key = f"avatar:{room_id}"
        if self.db.get_kv(key) == digest:
            return False
        data = avatars.render(path, photo)
        uri = cache.get(digest) or await self.mx.upload_bytes(data, "image/png", "avatar.png")
        cache[digest] = uri
        await self.mx.put_state(room_id, "m.room.avatar", {"url": uri, "info": {"mimetype": "image/png", "w": avatars.SIZE,
                                                                                  "h": avatars.SIZE, "size": len(data)}})
        self.db.set_kv(key, digest)
        return True

    async def _sync_avatars(self, d: Directory, top: str | None, report: dict) -> None:
        """Знаки підрозділів — на простори й «Засідання»; фото з вікі — посадовим особам профкому; бот Strike — знак
        Strike на чорному тлі (і на його службових розмовах із кожним)."""
        from . import avatars
        n = await self._sync_bot_avatar()
        root = self.s.wiki_dir
        if not root or not (root / "vault").is_dir():
            if n:
                report["avatars"] = n
            return
        cache: dict[str, str] = {}
        if top and (img := avatars.org_image(root)):
            n += await self._set_room_avatar(top, img, cache)
        for unit in d.units:
            row = self.db.one("SELECT space_id, meeting_id FROM units WHERE unit_id=? AND active=1", (unit.id,))
            img = avatars.unit_image(root, unit.id, unit.kind)
            if not row or not img:
                continue
            for rid in (row["space_id"], row["meeting_id"]):
                if rid:
                    n += await self._set_room_avatar(rid, img, cache)
        photos = avatars.profkom_photos(root)
        pk = d.unit("02")
        for email in (pk.emails() if pk else []):
            off = d.officials.get(email)
            uid = self.uid(email)
            f = photos.get(" ".join(off.name.split()).casefold()) if off else None
            if not off or not uid or not f:
                continue
            key = f"avatar_user:{uid}"
            stamp = f"{avatars.digest(f, True)}:{off.name}"   # нова особа на посаді — нове фото, навіть якщо файл той самий
            if self.db.get_kv(key) == stamp:
                continue
            uri = await self.mx.upload_bytes(avatars.render(f, photo=True), "image/png", "photo.png")
            await self.mx.put_user(uid, avatar_url=uri)
            self.db.set_kv(key, stamp)
            n += 1
        if n:
            report["avatars"] = n

    async def _sync_bot_avatar(self) -> int:
        from . import avatars
        f = avatars.BOT_IMAGE
        if not f.is_file():
            return 0
        stamp = avatars.hashlib.sha256(f.read_bytes()).hexdigest()[:20]
        if self.db.get_kv("avatar_bot") == stamp:
            return 0
        data = f.read_bytes()
        uri = await self.mx.upload_bytes(data, "image/png", "strike.png")
        await self.mx.put_user(self.mx.bot_user_id, avatar_url=uri)
        self.db.set_kv("avatar_bot_uri", uri)
        n = 1
        for r in self.db.q("SELECT value FROM kv WHERE key LIKE 'dm:%'"):
            try:
                await self.mx.put_state(r["value"], "m.room.avatar", {"url": uri, "info": {"mimetype": "image/png",
                                                                                          "w": 512, "h": 512, "size": len(data)}})
                n += 1
            except MatrixError as e:
                log.info("аватарка службової розмови %s: %s", r["value"], e)
        self.db.set_kv("avatar_bot", stamp)
        return n

    async def _retire_chat(self, unit: Unit, chat_id: str, space_id: str | None, report: dict) -> None:
        """Кімната «Чат» (до 02.12.2026) прибирається: історія — в export/archive, кімната — з простору й із сервера.
        Оголошення, розсилки документів і питання до розгляду відтепер ідуть у «Засідання»."""
        try:
            if await self.mx.room_exists(chat_id):
                archive_dir = self.s.export_dir / "archive"
                archive_dir.mkdir(parents=True, exist_ok=True)
                path = archive_dir / f"{unit.id}_chat_{time.strftime('%Y-%m-%d_%H%M%S')}.json"
                try:
                    history = await self.mx.export_history(chat_id)
                except MatrixError as e:
                    history = []
                    log.warning("Чат %s: історію не експортовано: %s", unit.id, e)
                path.write_text(json.dumps({"unit": {"unit_id": unit.id, "name": unit.name}, "room": "chat",
                                            "room_id": chat_id, "removed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                            "events": history}, ensure_ascii=False, indent=1), encoding="utf-8")
                if space_id:
                    try:
                        await self.mx.put_state(space_id, "m.space.child", {}, chat_id)
                    except MatrixError:
                        pass
                await self.mx.delete_room(chat_id, f"Кімнату «Чат» прибрано: усе для «{unit.name}» — у кімнаті «Засідання»")
                report.setdefault("chats_removed", []).append(unit.id)
                self.db.log("sync", "chat_removed", {"unit_id": unit.id, "room_id": chat_id, "archive": str(path)})
            self.db.update("units", "unit_id", unit.id, {"chat_id": None})
        except MatrixError as e:
            report["warnings"].append(f"Кімнату «Чат» підрозділу {unit.id} не прибрано: {e}")

    async def _sync_membership(self, room_id: str, desired: set[str], report: dict) -> None:
        members = await self.mx.members(room_id)
        for uid in desired:
            if members.get(uid) != "join":
                try:
                    await self.mx.force_join(room_id, uid)
                    report["joined"] += 1
                except MatrixError as e:
                    report["warnings"].append(f"Не вдалося додати {uid} до {room_id}: {e}")
        for uid, membership in members.items():
            if uid == self.mx.bot_user_id or uid in desired or membership not in ("join", "invite"):
                continue
            try:
                await self.mx.kick(room_id, uid, "Склад підрозділу змінено в SPILKA")
                report["kicked"] += 1
            except MatrixError as e:
                report["warnings"].append(f"Не вдалося вилучити {uid} з {room_id}: {e}")

    # ------------------------------------------------------------------ deletion & regeneration
    async def delete_unit(self, unit_id: str, actor: str = "spilka") -> dict:
        async with self.lock:
            row = self.db.one("SELECT * FROM units WHERE unit_id=? AND active=1", (unit_id,))
            if not row:
                raise KeyError(unit_id)
            archive_dir = self.s.export_dir / "archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d_%H%M%S")
            exported = {}
            for kind in ("chat_id", "meeting_id"):
                rid = row[kind]
                if rid and await self.mx.room_exists(rid):
                    exported[kind] = await self.mx.export_history(rid)
            path = archive_dir / f"{unit_id}_{stamp}.json"
            path.write_text(json.dumps({"unit": {k: row[k] for k in ("unit_id", "kind", "name", "short")},
                                        "deleted_at": stamp, "rooms": exported}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
            top = self.db.get_kv(TOP_KEY)
            if top and row["space_id"]:
                try:
                    await self.mx.put_state(top, "m.space.child", {}, row["space_id"])
                except MatrixError:
                    pass
            for kind in ("meeting_id", "chat_id", "space_id"):
                rid = row[kind]
                if rid and await self.mx.room_exists(rid):
                    await self.mx.delete_room(rid, f"Підрозділ «{row['name']}» видалено в SPILKA")
            self.db.update("units", "unit_id", unit_id, {"active": 0, "deleted_at": time.time()})
            self.db.log(actor, "delete_unit", {"unit_id": unit_id, "archive": str(path)})
            return {"unit_id": unit_id, "archive": str(path)}

    async def regenerate(self, emails: list[str], directory: Directory, actor: str = "spilka",
                         recipients: list[str] | None = None) -> dict:
        """Новий пароль (або новий акаунт) для вказаних посадових осіб; архів — Голові/секретарю."""
        async with self.lock:
            await self.mx.ensure_bot()
            creds: list[Credential] = []
            results = []
            for email in emails:
                off = directory.officials.get(email)
                if not off:
                    results.append({"email": email, "status": "not_official"})
                    continue
                positions = directory.positions_of(email)
                acc = self.account_by_email(email)
                password = generate_password(self.s.password_length)
                admin = bool(email == directory.head_email and self.s.head_server_admin)
                now = time.time()
                if acc is None:
                    user_id, exists = await self._find_or_pick_localpart(email)
                    if exists:
                        await self.mx.put_user(user_id, password=password, displayname=off.name, admin=admin,
                                               deactivated=False, threepids=[{"medium": "email", "address": email}])
                        await self.mx.set_password(user_id, password, logout_devices=True)
                        action = "reset"
                    else:
                        await self.mx.put_user(user_id, password=password, displayname=off.name, admin=admin,
                                               threepids=[{"medium": "email", "address": email}])
                        action = "created"
                    self.db.upsert("accounts", "email", {
                        "email": email, "user_id": user_id, "name": off.name, "positions": positions, "active": 1,
                        "created_at": now, "updated_at": now, "password_set_at": now, "status_hash": ""})
                else:
                    user_id = acc["user_id"]
                    info = await self.mx.get_user(user_id) or {}
                    if info.get("deactivated") or not acc["active"]:
                        await self.mx.put_user(user_id, password=password, deactivated=False, displayname=off.name)
                        action = "reactivated"
                    else:
                        await self.mx.set_password(user_id, password, logout_devices=True)
                        action = "reset"
                    self.db.update("accounts", "email", email, {"active": 1, "password_set_at": now,
                                                                 "updated_at": now})
                creds.append(Credential(off.name, positions, email, user_id, password, action))
                results.append({"email": email, "user_id": user_id, "status": action})
                await self._sync_status(self.account_by_email(email), positions)
            delivery = await deliver(self.s, creds, recipients or directory.credentials_to or self.s.credentials_to,
                                     "(генерація з SPILKA)", dm=self.dm_send)
            self.db.log(actor, "regenerate", {"emails": emails, "results": [r["status"] for r in results]})
            return {"results": results, "credentials": delivery}

    # ------------------------------------------------------------------ lookups for UI
    def unit_for_room(self, room_id: str) -> tuple[dict, str] | None:
        row = self.db.one("SELECT * FROM units WHERE active=1 AND (space_id=? OR chat_id=? OR meeting_id=?)",
                          (room_id, room_id, room_id))
        if not row:
            return None
        kind = "space" if row["space_id"] == room_id else "chat" if row["chat_id"] == room_id else "meeting"
        return row, kind

    def role_in_unit(self, unit_id: str, user_id: str) -> str | None:
        d = self.last_directory
        if not d:
            return None
        unit = d.unit(unit_id)
        if not unit:
            return None
        for m in unit.members:
            if self.uid(m.email) == user_id:
                return m.role
        if self.uid(d.head_email) == user_id:
            return "head"
        return None

    def can_manage(self, unit_id: str, user_id: str) -> bool:
        """Керувати засіданнями: Голова (закріплено) або власник права SPILKA «Керування засіданнями підрозділу»."""
        d = self.last_directory
        if not d or not user_id:
            return False
        if self.uid(d.head_email) == user_id:
            return True
        unit = d.unit(unit_id)
        return bool(unit) and any(m.can_manage and self.uid(m.email) == user_id for m in unit.members)

    def person(self, user_id: str) -> dict | None:
        return self.db.one("SELECT email, user_id, name, positions FROM accounts WHERE user_id=?", (user_id,))


def stable_id(*parts: str) -> str:
    return short_hash(*parts, n=12)
