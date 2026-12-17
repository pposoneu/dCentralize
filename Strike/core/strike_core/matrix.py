"""Клієнт Synapse: Client-Server API від імені бота Strike і Admin API."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .util import generate_password

log = logging.getLogger("strike.matrix")


class MatrixError(Exception):
    def __init__(self, status: int, errcode: str, message: str):
        super().__init__(f"{status} {errcode}: {message}")
        self.status = status
        self.errcode = errcode
        self.message = message


def q(s: str) -> str:
    return quote(s, safe="")


class Synapse:
    def __init__(self, base_url: str, server_name: str, bot_localpart: str, registration_secret: str,
                 secrets_dir: Path, bot_displayname: str = "Strike"):
        self.base = base_url.rstrip("/")
        self.server_name = server_name
        self.bot_localpart = bot_localpart
        self.bot_user_id = f"@{bot_localpart}:{server_name}"
        self.bot_displayname = bot_displayname
        self.registration_secret = registration_secret
        self.secrets_dir = secrets_dir
        self.token: str | None = None
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
        self._puppets: dict[str, tuple[str, float]] = {}

    async def close(self) -> None:
        await self.http.aclose()

    # ---------------- низький рівень ----------------
    async def request(self, method: str, path: str, *, token: str | None = None, json: Any = None,
                      params: dict | None = None, content: bytes | None = None, headers: dict | None = None,
                      auth: bool = True, retries: int = 4) -> Any:
        url = self.base + path
        hdrs = dict(headers or {})
        tok = token or (self.token if auth else None)
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
        for attempt in range(retries + 1):
            try:
                r = await self.http.request(method, url, json=json, params=params, content=content, headers=hdrs)
            except httpx.TransportError as e:
                if attempt >= retries:
                    raise MatrixError(0, "M_CONNECTION", str(e)) from e
                await asyncio.sleep(1 + attempt * 2)
                continue
            if r.status_code == 429 and attempt < retries:
                try:
                    wait = r.json().get("retry_after_ms", 1000) / 1000
                except ValueError:
                    wait = 1
                await asyncio.sleep(min(wait, 10))
                continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                except ValueError:
                    body = {"errcode": "M_UNKNOWN", "error": r.text[:300]}
                raise MatrixError(r.status_code, body.get("errcode", "M_UNKNOWN"), body.get("error", ""))
            if not r.content:
                return {}
            try:
                return r.json()
            except ValueError:
                return r.content
        raise MatrixError(0, "M_UNKNOWN", "unreachable")

    # ---------------- бот ----------------
    async def wait_ready(self, timeout: float = 300) -> None:
        deadline = time.time() + timeout
        while True:
            try:
                await self.request("GET", "/_matrix/client/versions", auth=False, retries=0)
                return
            except MatrixError:
                if time.time() > deadline:
                    raise
                await asyncio.sleep(3)

    async def ensure_bot(self) -> None:
        """Реєструє службовий акаунт бота (адміністратор сервера) і отримує токен."""
        token_file = self.secrets_dir / "bot_access_token"
        pw_file = self.secrets_dir / "bot_password"
        if token_file.exists():
            self.token = token_file.read_text().strip()
            try:
                who = await self.request("GET", "/_matrix/client/v3/account/whoami", retries=0)
                if who.get("user_id") == self.bot_user_id:
                    await self._unlimit()
                    return
            except MatrixError:
                pass
        password = pw_file.read_text().strip() if pw_file.exists() else generate_password(64)
        try:
            nonce = (await self.request("GET", "/_synapse/admin/v1/register", auth=False))["nonce"]
            # HMAC-SHA1 від nonce\0user\0password\0admin (shared-secret registration Synapse)
            mac = hmac.new(self.registration_secret.encode(),
                           b"\x00".join([nonce.encode(), self.bot_localpart.encode(), password.encode(), b"admin"]),
                           hashlib.sha1)
            res = await self.request("POST", "/_synapse/admin/v1/register", auth=False, json={
                "nonce": nonce, "username": self.bot_localpart, "displayname": self.bot_displayname,
                "password": password, "admin": True, "mac": mac.hexdigest(),
            })
            self.token = res["access_token"]
            self.secrets_dir.mkdir(parents=True, exist_ok=True)
            pw_file.write_text(password)
        except MatrixError as e:
            if e.errcode != "M_USER_IN_USE":
                raise
            if not pw_file.exists():
                raise RuntimeError("Бот уже зареєстрований, але немає secrets/bot_password") from e
            res = await self.request("POST", "/_matrix/client/v3/login", auth=False, json={
                "type": "m.login.password", "identifier": {"type": "m.id.user", "user": self.bot_localpart},
                "password": password, "initial_device_display_name": "strike-core",
            })
            self.token = res["access_token"]
        token_file.write_text(self.token)
        await self._unlimit()
        for f in (token_file, pw_file):
            try:
                f.chmod(0o600)
            except OSError:
                pass
        log.info("Бот %s готовий", self.bot_user_id)

    async def _unlimit(self) -> None:
        """Бот масово створює кімнати й додає учасників — знімаємо з нього обмеження частоти."""
        if getattr(self, "_unlimited", False):
            return
        try:
            await self.request("POST", f"/_synapse/admin/v1/users/{q(self.bot_user_id)}/override_ratelimit",
                               json={"messages_per_second": 0, "burst_count": 0})
            self._unlimited = True
        except MatrixError as e:
            log.warning("Не вдалося зняти обмеження частоти для бота: %s", e)

    # ---------------- користувачі (Admin API) ----------------
    def user_id(self, localpart: str) -> str:
        return f"@{localpart}:{self.server_name}"

    async def get_user(self, user_id: str) -> dict | None:
        try:
            return await self.request("GET", f"/_synapse/admin/v2/users/{q(user_id)}")
        except MatrixError as e:
            if e.status == 404:
                return None
            raise

    async def put_user(self, user_id: str, **fields) -> dict:
        return await self.request("PUT", f"/_synapse/admin/v2/users/{q(user_id)}", json=fields)

    async def set_password(self, user_id: str, password: str, logout_devices: bool = True) -> None:
        await self.request("POST", f"/_synapse/admin/v1/reset_password/{q(user_id)}",
                           json={"new_password": password, "logout_devices": logout_devices})

    async def deactivate(self, user_id: str) -> None:
        await self.request("POST", f"/_synapse/admin/v1/deactivate/{q(user_id)}", json={"erase": False})
        self._puppets.pop(user_id, None)

    async def puppet_token(self, user_id: str) -> str:
        """Короткоживучий токен від імені користувача (Admin API login-as) для полів профілю."""
        cached = self._puppets.get(user_id)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        valid_until = int((time.time() + 1800) * 1000)
        res = await self.request("POST", f"/_synapse/admin/v1/users/{q(user_id)}/login",
                                 json={"valid_until_ms": valid_until})
        self._puppets[user_id] = (res["access_token"], valid_until / 1000)
        return res["access_token"]

    def drop_puppet(self, user_id: str) -> None:
        """Після скидання пароля з виходом з усіх пристроїв токен login-as більше не дійсний."""
        self._puppets.pop(user_id, None)

    async def user_rooms(self, user_id: str) -> list[str]:
        res = await self.request("GET", f"/_synapse/admin/v1/users/{q(user_id)}/joined_rooms")
        return list(res.get("joined_rooms") or [])

    async def room_members_admin(self, room_id: str) -> list[str]:
        """Учасники будь-якої кімнати (Admin API — бот не мусить у ній бути)."""
        res = await self.request("GET", f"/_synapse/admin/v1/rooms/{q(room_id)}/members")
        return list(res.get("members") or [])

    async def leave_as(self, user_id: str, room_id: str, forget: bool = True) -> None:
        tok = await self.puppet_token(user_id)
        await self.request("POST", f"/_matrix/client/v3/rooms/{q(room_id)}/leave", token=tok, json={})
        if forget:
            await self.request("POST", f"/_matrix/client/v3/rooms/{q(room_id)}/forget", token=tok, json={})

    async def set_profile_field(self, user_id: str, key: str, value: Any) -> None:
        token = await self.puppet_token(user_id)
        path = f"/_matrix/client/v3/profile/{q(user_id)}/{q(key)}"
        try:
            await self.request("PUT", path, token=token, json={key: value})
        except MatrixError as e:
            if e.status not in (400, 404) and e.errcode not in ("M_UNRECOGNIZED", "M_NOT_FOUND"):
                raise
            # сервери без стабільного MSC4133
            await self.request("PUT", f"/_matrix/client/unstable/uk.tcpip.msc4133/profile/{q(user_id)}/{q(key)}",
                               token=token, json={key: value})

    async def delete_profile_field(self, user_id: str, key: str) -> None:
        token = await self.puppet_token(user_id)
        try:
            await self.request("DELETE", f"/_matrix/client/v3/profile/{q(user_id)}/{q(key)}", token=token)
        except MatrixError:
            pass

    async def get_profile(self, user_id: str) -> dict:
        try:
            return await self.request("GET", f"/_matrix/client/v3/profile/{q(user_id)}")
        except MatrixError:
            return {}

    async def openid_userinfo(self, access_token: str) -> str | None:
        try:
            res = await self.request("GET", "/_matrix/federation/v1/openid/userinfo",
                                     params={"access_token": access_token}, auth=False, retries=1)
            return res.get("sub")
        except MatrixError:
            return None

    # ---------------- кімнати ----------------
    async def create_room(self, body: dict) -> str:
        return (await self.request("POST", "/_matrix/client/v3/createRoom", json=body))["room_id"]

    async def get_state(self, room_id: str) -> list[dict]:
        return await self.request("GET", f"/_matrix/client/v3/rooms/{q(room_id)}/state")

    async def get_state_event(self, room_id: str, etype: str, state_key: str = "") -> dict | None:
        try:
            return await self.request("GET", f"/_matrix/client/v3/rooms/{q(room_id)}/state/{q(etype)}/{q(state_key)}")
        except MatrixError as e:
            if e.status == 404:
                return None
            raise

    async def put_state(self, room_id: str, etype: str, content: dict, state_key: str = "") -> str:
        res = await self.request("PUT", f"/_matrix/client/v3/rooms/{q(room_id)}/state/{q(etype)}/{q(state_key)}",
                                 json=content)
        return res.get("event_id", "")

    async def put_state_if_changed(self, room_id: str, etype: str, content: dict, state_key: str = "",
                                   current: dict | None = None) -> bool:
        if current is None:
            current = await self.get_state_event(room_id, etype, state_key)
        if current == content:
            return False
        await self.put_state(room_id, etype, content, state_key)
        return True

    async def send(self, room_id: str, content: dict, etype: str = "m.room.message", token: str | None = None) -> str:
        txn = uuid.uuid4().hex
        res = await self.request("PUT", f"/_matrix/client/v3/rooms/{q(room_id)}/send/{q(etype)}/{txn}",
                                 json=content, token=token)
        return res.get("event_id", "")

    async def joined_members(self, room_id: str) -> dict[str, dict]:
        res = await self.request("GET", f"/_matrix/client/v3/rooms/{q(room_id)}/joined_members")
        return res.get("joined", {})

    async def members(self, room_id: str) -> dict[str, str]:
        """user_id -> membership (join/invite/leave/ban)."""
        res = await self.request("GET", f"/_matrix/client/v3/rooms/{q(room_id)}/members")
        return {e["state_key"]: e["content"].get("membership", "") for e in res.get("chunk", [])}

    async def force_join(self, room_id: str, user_id: str) -> None:
        """Admin API: локальний користувач одразу стає учасником (бот має право запрошувати)."""
        await self.request("POST", f"/_synapse/admin/v1/join/{q(room_id)}", json={"user_id": user_id})

    async def kick(self, room_id: str, user_id: str, reason: str = "") -> None:
        await self.request("POST", f"/_matrix/client/v3/rooms/{q(room_id)}/kick",
                           json={"user_id": user_id, "reason": reason})

    async def invite(self, room_id: str, user_id: str) -> None:
        await self.request("POST", f"/_matrix/client/v3/rooms/{q(room_id)}/invite", json={"user_id": user_id})

    async def room_exists(self, room_id: str) -> bool:
        try:
            await self.request("GET", f"/_synapse/admin/v1/rooms/{q(room_id)}")
            return True
        except MatrixError as e:
            if e.status == 404:
                return False
            raise

    async def delete_room(self, room_id: str, message: str = "") -> str | None:
        res = await self.request("DELETE", f"/_synapse/admin/v2/rooms/{q(room_id)}",
                                 json={"block": False, "purge": True, "message": message,
                                       "new_room_user_id": None})
        return res.get("delete_id")

    async def messages(self, room_id: str, limit: int = 100, from_token: str | None = None,
                       direction: str = "b") -> dict:
        params = {"limit": str(limit), "dir": direction}
        if from_token:
            params["from"] = from_token
        return await self.request("GET", f"/_matrix/client/v3/rooms/{q(room_id)}/messages", params=params)

    async def export_history(self, room_id: str, max_events: int = 50000) -> list[dict]:
        events: list[dict] = []
        token = None
        while len(events) < max_events:
            res = await self.messages(room_id, 500, token, "b")
            chunk = res.get("chunk", [])
            events.extend(chunk)
            token = res.get("end")
            if not chunk or not token:
                break
        events.reverse()
        return events

    # ---------------- медіа ----------------
    async def upload(self, path: Path, content_type: str, filename: str | None = None) -> str:
        data = path.read_bytes()
        res = await self.request("POST", "/_matrix/media/v3/upload", params={"filename": filename or path.name},
                                 content=data, headers={"Content-Type": content_type}, retries=1)
        return res["content_uri"]

    # ---------------- особисті повідомлення ----------------
    async def _mark_direct(self, owner: str, other: str, room_id: str, token: str | None = None) -> None:
        path = f"/_matrix/client/v3/user/{q(owner)}/account_data/m.direct"
        try:
            direct = await self.request("GET", path, token=token)
        except MatrixError:
            direct = {}
        rooms = direct.setdefault(other, [])
        if room_id not in rooms:
            rooms.append(room_id)
            await self.request("PUT", path, json=direct, token=token)

    async def ensure_dm(self, user_id: str, db) -> str:
        """Службові особисті повідомлення бота з користувачем: записи засідань, документи на підпис.

        Кімната без шифрування (бот має читати файли підписів і надсилати PDF), пресет private_chat:
        користувач не має прав змінювати стан кімнати, тож не може й увімкнути шифрування. Користувача одразу
        додаємо в кімнату й позначаємо її як особисту — запрошення приймати не треба."""
        key = f"dm:{user_id}"
        room_id = db.get_kv(key)
        if room_id:
            try:
                if await self.get_state_event(room_id, "m.room.encryption"):
                    log.warning("DM %s зашифровано — створюю нову службову розмову", room_id)
                    raise MatrixError(409, "M_ENCRYPTED", "encrypted")
                members = await self.members(room_id)
                if members.get(user_id) != "join":
                    await self.force_join(room_id, user_id)
                if not db.get_kv(f"dm_safe:{room_id}"):
                    await self._harden_dm(room_id, user_id)
                    db.set_kv(f"dm_safe:{room_id}", "1")
                return room_id
            except MatrixError:
                pass
        room_id = await self.create_room({
            "preset": "private_chat", "is_direct": True, "invite": [user_id], "visibility": "private",
            "name": f"{self.bot_displayname}",
            "topic": "Службові повідомлення Strike: документи на підпис, записи засідань, сповіщення",
            "initial_state": [{"type": "m.room.history_visibility", "state_key": "",
                               "content": {"history_visibility": "shared"}}]
            + ([{"type": "m.room.avatar", "state_key": "", "content": {"url": db.get_kv("avatar_bot_uri")}}]
               if db.get_kv("avatar_bot_uri") else []),
        })
        db.set_kv(key, room_id)
        db.set_kv(f"dm_safe:{room_id}", "1")
        await self._mark_direct(self.bot_user_id, user_id, room_id)
        try:
            await self.force_join(room_id, user_id)
            await self._mark_direct(user_id, self.bot_user_id, room_id, token=await self.puppet_token(user_id))
        except MatrixError as e:
            log.warning("DM %s: не вдалося додати користувача одразу (%s) — лишається запрошення", user_id, e)
        return room_id

    async def _harden_dm(self, room_id: str, user_id: str) -> None:
        """Старі службові розмови (trusted_private_chat): забрати в користувача права на стан кімнати."""
        try:
            pl = await self.get_state_event(room_id, "m.room.power_levels") or {}
            users = dict(pl.get("users") or {})
            if users.get(user_id, pl.get("users_default", 0)) > 0:
                users[user_id] = 0
                pl["users"] = users
                await self.put_state(room_id, "m.room.power_levels", pl)
        except MatrixError as e:
            log.info("DM %s: права не змінено (%s)", room_id, e)

    # ---------------- медіа (завантаження файлів користувачів) ----------------
    async def download(self, mxc: str, max_bytes: int = 50 * 1048576) -> tuple[bytes, str]:
        """Файл з mxc:// (автентифіковані медіа, Synapse ≥ 1.120)."""
        if not mxc.startswith("mxc://"):
            raise MatrixError(400, "M_INVALID_PARAM", "очікується mxc://")
        server, _, media_id = mxc[6:].partition("/")
        url = f"{self.base}/_matrix/client/v1/media/download/{q(server)}/{q(media_id)}"
        hdrs = {"Authorization": f"Bearer {self.token}"}
        async with self.http.stream("GET", url, headers=hdrs, follow_redirects=True) as r:
            if r.status_code == 404:
                # сервери без автентифікованих медіа
                legacy = f"{self.base}/_matrix/media/v3/download/{q(server)}/{q(media_id)}"
                r2 = await self.http.get(legacy, headers=hdrs, follow_redirects=True)
                if r2.status_code >= 400:
                    raise MatrixError(r2.status_code, "M_NOT_FOUND", "файл не знайдено")
                if len(r2.content) > max_bytes:
                    raise MatrixError(413, "M_TOO_LARGE", "файл завеликий")
                return r2.content, r2.headers.get("content-type", "application/octet-stream")
            if r.status_code >= 400:
                raise MatrixError(r.status_code, "M_UNKNOWN", "не вдалося завантажити файл")
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > max_bytes:
                    raise MatrixError(413, "M_TOO_LARGE", "файл завеликий")
            return bytes(buf), r.headers.get("content-type", "application/octet-stream")

    async def upload_bytes(self, data: bytes, content_type: str, filename: str) -> str:
        res = await self.request("POST", "/_matrix/media/v3/upload", params={"filename": filename},
                                 content=data, headers={"Content-Type": content_type}, retries=1)
        return res["content_uri"]
