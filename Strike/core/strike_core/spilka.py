"""Звернення Strike до SPILKA: порядок денний (ШІ SPILKA), записи засідань, підписи з особистих повідомлень."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

import httpx

from .util import signed_headers

log = logging.getLogger("strike.spilka")


class SpilkaUnavailable(Exception):
    pass


class Spilka:
    def __init__(self, settings):
        self.s = settings
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10))

    @property
    def enabled(self) -> bool:
        return bool(self.s.spilka_url)

    def _headers(self, method: str, path: str, body: bytes) -> dict:
        return signed_headers(self.s.shared_secret, method, path, body)

    async def post_json(self, path: str, payload: dict) -> dict:
        if not self.enabled:
            raise SpilkaUnavailable("SPILKA_URL не задано")
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            r = await self.http.post(self.s.spilka_url + path, content=body,
                                     headers={"Content-Type": "application/json", **self._headers("POST", path, body)})
        except httpx.TransportError as e:
            raise SpilkaUnavailable(str(e)) from e
        if r.status_code >= 400:
            raise SpilkaUnavailable(f"{r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    async def post_files(self, path: str, meta: dict, files: dict[str, tuple[str, bytes, str]]) -> dict:
        """multipart із байтів: meta (JSON, підписано; містить sha256 кожного файлу) + файли."""
        if not self.enabled:
            raise SpilkaUnavailable("SPILKA_URL не задано")
        meta = dict(meta)
        meta["files"] = {k: {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                         for k, (n, b, _m) in files.items()}
        meta_bytes = json.dumps(meta, ensure_ascii=False).encode()
        multipart = {"meta": ("meta.json", meta_bytes, "application/json")}
        multipart.update({k: (n, b, m) for k, (n, b, m) in files.items()})
        try:
            r = await self.http.post(self.s.spilka_url + path, files=multipart,
                                     headers=self._headers("POST", path, meta_bytes))
        except httpx.TransportError as e:
            raise SpilkaUnavailable(str(e)) from e
        return _answer(r)

    async def deliver_signature(self, sig_id: int, meta: dict, filename: str, content: bytes, mime: str) -> dict:
        return await self.post_files(f"{self.s.signatures_path}/{int(sig_id)}", meta,
                                     {"file": (filename, content, mime or "application/octet-stream")})

    async def sign_action(self, sig_id: int, action: str, payload: dict) -> dict:
        """action: paper | reject."""
        return await self.post_json(f"{self.s.signatures_path}/{int(sig_id)}/{action}", payload)

    async def post_checked(self, path: str, payload: dict) -> dict:
        """Як post_json, але відмова SPILKA по суті (4xx) — SpilkaRefused із поясненням для людини."""
        if not self.enabled:
            raise SpilkaUnavailable("SPILKA_URL не задано")
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            r = await self.http.post(self.s.spilka_url + path, content=body,
                                     headers={"Content-Type": "application/json", **self._headers("POST", path, body)})
        except httpx.TransportError as e:
            raise SpilkaUnavailable(str(e)) from e
        return _answer(r)

    async def questions(self, unit_id: str) -> list[dict]:
        """Питання, що чекають на розгляд підрозділу (заяви на вступ із profBOT, перевірені ШІ-агентом SPILKA)."""
        res = await self.post_checked(self.s.questions_path, {"unit_id": unit_id})
        return [q for q in res.get("items") or [] if isinstance(q, dict) and clean_ref(q.get("ref"))]

    async def delegate(self, ref: str, actor: dict) -> dict:
        return await self.post_checked(self.s.questions_path + "/delegate", {"ref": ref, "actor": actor})

    async def agenda_draft(self, payload: dict) -> list[dict]:
        res = await self.post_json(self.s.agenda_path, payload)
        return normalize_items(res.get("items") or res.get("agenda") or [])

    async def deliver_meeting(self, meta: dict, files: dict[str, Path]) -> dict:
        """multipart: meta (JSON, підписано) + файли. У meta — sha256 кожного файлу, тож підпис покриває і їх."""
        if not self.enabled:
            raise SpilkaUnavailable("SPILKA_URL не задано")
        meta = dict(meta)
        meta["files"] = {}
        for key, path in files.items():
            h = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            meta["files"][key] = {"name": path.name, "size": path.stat().st_size, "sha256": h.hexdigest()}
        meta_bytes = json.dumps(meta, ensure_ascii=False).encode()
        path = self.s.meetings_path
        handles = {k: p.open("rb") for k, p in files.items()}
        try:
            multipart = {"meta": ("meta.json", meta_bytes, "application/json")}
            for k, fh in handles.items():
                multipart[k] = (files[k].name, fh, _mime(files[k]))
            r = await self.http.post(self.s.spilka_url + path, files=multipart,
                                     headers=self._headers("POST", path, meta_bytes))
        except httpx.TransportError as e:
            raise SpilkaUnavailable(str(e)) from e
        finally:
            for fh in handles.values():
                fh.close()
        if r.status_code >= 400:
            raise SpilkaUnavailable(f"{r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}


class SpilkaRefused(Exception):
    """SPILKA відповів відмовою по суті (4xx, крім 401/404/408/429): повторювати немає сенсу."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _answer(r: httpx.Response) -> dict:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.json().get("error") or r.text[:300]
        except ValueError:
            detail = r.text[:300]
        if 400 <= r.status_code < 500 and r.status_code not in (401, 404, 408, 429):
            raise SpilkaRefused(r.status_code, str(detail))
        raise SpilkaUnavailable(f"{r.status_code}: {str(detail)[:300]}")
    return r.json() if r.content else {}


def _mime(p: Path) -> str:
    return {".ogg": "audio/ogg", ".opus": "audio/ogg", ".mp4": "video/mp4", ".m4a": "audio/mp4",
            ".txt": "text/plain; charset=utf-8", ".json": "application/json", ".vtt": "text/vtt"}.get(
        p.suffix.lower(), "application/octet-stream")


def clean_ref(v) -> str | None:
    """Посилання на питання SPILKA (app:<id> — заява на вступ): лише такий формат, інше відкидається."""
    v = str(v or "").strip()
    return v if re.fullmatch(r"app:\d{1,9}", v) else None


def normalize_items(items) -> list[dict]:
    out = []
    for it in items or []:
        ref = None
        if isinstance(it, str):
            title, speaker = it, ""
        elif isinstance(it, dict):
            title = it.get("title") or it.get("text") or it.get("question") or ""
            speaker = it.get("speaker") or it.get("reporter") or it.get("dopovidach") or ""
            ref = clean_ref(it.get("ref"))
        else:
            continue
        title = re.sub(r"^\s*\d+[.)]\s*", "", " ".join(str(title).split()))
        if title:
            out.append({"title": title[:500], "speaker": " ".join(str(speaker).split())[:200], **({"ref": ref} if ref else {})})
    return out[:30]
