"""Мінімальний клієнт LiveKit Server API (Twirp/JSON): кімнати, учасники, запис (Egress)."""
from __future__ import annotations

import time

import httpx

from .util import jwt_hs256

ACTIVE_STATUSES = {"EGRESS_STARTING", "EGRESS_ACTIVE", "EGRESS_ENDING", 0, 1, 2}
DONE_STATUSES = {"EGRESS_COMPLETE", 3}
FAILED_STATUSES = {"EGRESS_FAILED", "EGRESS_ABORTED", "EGRESS_LIMIT_REACHED", 4, 5, 6}


def g(obj: dict, *names, default=None):
    """Поле в snake_case або camelCase."""
    for n in names:
        if n in obj:
            return obj[n]
        parts = n.split("_")
        camel = parts[0] + "".join(p.title() for p in parts[1:])
        if camel in obj:
            return obj[camel]
    return default


class LiveKitError(Exception):
    pass


class LiveKit:
    def __init__(self, url: str, key: str, secret: str):
        self.url = url.rstrip("/")
        self.key = key
        self.secret = secret
        self.http = httpx.AsyncClient(timeout=30)

    def _token(self, **video) -> str:
        now = int(time.time())
        return jwt_hs256(self.secret, {"iss": self.key, "sub": "strike-core", "nbf": now - 5, "exp": now + 600,
                                       "video": video})

    async def _call(self, service: str, method: str, body: dict, **grants) -> dict:
        r = await self.http.post(f"{self.url}/twirp/livekit.{service}/{method}", json=body,
                                 headers={"Authorization": f"Bearer {self._token(**grants)}"})
        if r.status_code != 200:
            try:
                msg = r.json().get("msg", r.text)
            except ValueError:
                msg = r.text
            raise LiveKitError(f"{service}.{method}: {r.status_code} {msg}")
        return r.json() if r.content else {}

    async def room(self, name: str) -> dict | None:
        res = await self._call("RoomService", "ListRooms", {"names": [name]}, roomList=True)
        rooms = res.get("rooms") or []
        return rooms[0] if rooms else None

    async def participants(self, room: str) -> list[dict]:
        res = await self._call("RoomService", "ListParticipants", {"room": room}, roomAdmin=True, room=room)
        return res.get("participants") or []

    async def start_recording(self, room: str, filepath: str, audio_only: bool) -> dict:
        body = {
            "room_name": room,
            "layout": "grid",
            "audio_only": audio_only,
            "file_outputs": [{"file_type": "OGG" if audio_only else "MP4", "filepath": filepath}],
        }
        return await self._call("Egress", "StartRoomCompositeEgress", body, roomRecord=True)

    async def stop_recording(self, egress_id: str) -> dict:
        return await self._call("Egress", "StopEgress", {"egress_id": egress_id}, roomRecord=True)

    async def egress(self, egress_id: str) -> dict | None:
        res = await self._call("Egress", "ListEgress", {"egress_id": egress_id}, roomRecord=True)
        items = res.get("items") or []
        return items[0] if items else None

    @staticmethod
    def egress_file(info: dict) -> str | None:
        results = g(info, "file_results") or []
        if results:
            return g(results[0], "filename") or g(results[0], "location")
        f = g(info, "file") or {}
        return g(f, "filename") or g(f, "location")
