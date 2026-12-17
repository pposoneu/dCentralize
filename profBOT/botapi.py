# botapi.py
# ==========================================
# Клієнт каналу dcentralized link v1 до рушіїв (SPILKA docs-engine, VNESOK corp-engine) — той самий протокол
# і той самий файл linkproto.py, що в SPILKA, VNESOK і PPOSwiki.
#
#  * перший обмін — «hello» без даних: бот дізнається й закріплює ключ сервера (data/<режим>/keys/*.pub);
#    рушій так само закріплює ключ бота;
#  * далі кожен запит шифрується ключем сервера (поле qe) — ПІБ, телефон і файли заяв не йдуть відкрито;
#    відповідь — з прямою секретністю (одноразові ключі обох сторін), спільний секрет, ±300 с, nonce;
#  * зміна ключа сервера — відмова (захист від підміни); якщо ключ змінено свідомо — видаліть *.pub.
# Рушії доступні лише в Docker-мережі dcentralized-link.
# ==========================================

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiohttp

import linkproto as lp

log = logging.getLogger("profbot.botapi")


class BotApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


LEGACY_NAMES = {"spilka": "profdoc", "vnesok": "profpay"}   # попередні назви модулів (до 26.11.2026)


class BotApiClient:
    def __init__(self, base_url: str, secret: str, *, channel: str, keys_dir: Path, name: str,
                 pinned_pub: str = "", timeout: int = 90):
        self.url = base_url.rstrip("/") + "/api/link/bot"
        self.channel = channel
        self.secret = lp.derived_secret(secret, channel) if secret else ""
        self.key_file = keys_dir / f"link_{name}.key"
        self.pin_file = keys_dir / f"link_{name}_server.pub"
        legacy = LEGACY_NAMES.get(name)
        if legacy:      # ключі, збережені до перейменування модулів (26.11.2026), переймаються без нового закріплення
            for new, old in ((self.key_file, keys_dir / f"link_{legacy}.key"),
                             (self.pin_file, keys_dir / f"link_{legacy}_server.pub")):
                if old.exists() and not new.exists():
                    old.rename(new)
        self.pinned_pub = pinned_pub.strip()
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._lock = asyncio.Lock()

    def _server_pub(self) -> bytes | None:
        if self.pinned_pub:
            return lp.b64d(self.pinned_pub)
        if self.pin_file.exists():
            return lp.b64d(self.pin_file.read_text().strip())
        return None

    def fingerprints(self) -> dict:
        me = lp.load_or_create_key(self.key_file)
        srv = self._server_pub()
        return {"bot": lp.fingerprint(lp.pub_raw(me)), "server": lp.fingerprint(srv) if srv else None}

    async def _post(self, body: dict) -> dict:
        async with aiohttp.ClientSession(timeout=self.timeout) as s:
            async with s.post(self.url, json=body) as r:
                if r.status != 200:
                    try:
                        detail = (await r.json(content_type=None)).get("detail")
                    except Exception:
                        detail = None
                    raise BotApiError(f"{self.channel}: HTTP {r.status}{': ' + str(detail) if detail else ''}", r.status)
                return await r.json(content_type=None)

    async def _exchange(self, query: dict, sealed: bool) -> dict:
        if not self.secret:
            raise BotApiError(f"{self.channel}: спільний секрет не задано (≥16 символів)")
        static = lp.load_or_create_key(self.key_file)
        pinned = self._server_pub()
        body, state = lp.client_request(self.channel, self.secret, static, query, server_pub=pinned if sealed else None)
        resp = await self._post(body)
        try:
            data, server_pub = lp.client_open(state, resp, pinned)
        except lp.LinkError as e:
            raise BotApiError(f"{self.channel}: {e}") from e
        if pinned is None:
            self.pin_file.parent.mkdir(parents=True, exist_ok=True)
            self.pin_file.write_text(lp.b64e(server_pub))
            log.warning("Закріплено ключ %s: %s", self.channel, lp.fingerprint(server_pub))
        return data

    async def call(self, op: str, **params) -> dict:
        """Зашифрований запит. Помилку рушія ({"error": …}) перетворює на BotApiError."""
        async with self._lock:
            if self._server_pub() is None:
                await self._exchange({"op": "hello"}, sealed=False)
        data = await self._exchange({"op": op, **params}, sealed=True)
        if data.get("error"):
            raise BotApiError(f"{self.channel} {op}: {data['error']}")
        return data
