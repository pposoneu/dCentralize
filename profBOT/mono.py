# mono.py
# ==========================================
# monobank: РЕГУЛЯРНІ ПЛАТЕЖІ (підписка на членські внески)
# Документація: https://monobank.ua/api-docs/acquiring/methods/subscription/post--api--merchant--subscription--create
#
#   POST /api/merchant/subscription/create  {amount (коп.), ccy, interval "1m", redirectUrl,
#                                            webHookUrls {chargeUrl, statusUrl}, validity}
#        → {subscriptionId, pageUrl}
#   GET  /api/merchant/subscription/status?subscriptionId=…   → {status: active|cancelled, nextChargeDate, …}
#   GET  /api/merchant/subscription/payments?subscriptionId=…&dateFrom=RFC3339
#        → {payments: [{amount, ccy, status: new|success|failed, chargedAt}], pagination}
#   POST /api/merchant/subscription/remove  {subscriptionId}
#   GET  /api/merchant/pubkey  — ключ для перевірки X-Sign (ECDSA P-256, SHA-256)
#
# Поля «призначення платежу» чи нашого ID у subscription/create немає, тому
# платника визначаємо за subscriptionId, який бот зберігає в себе.
# Джерело істини — status/payments; вебхук лише прискорює оновлення.
# ==========================================

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

import aiohttp
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import config
import database as db

log = logging.getLogger("profbot.mono")


class MonoError(Exception):
    def __init__(self, message: str, status: int | None = None, err_code: str = ""):
        super().__init__(message)
        self.status = status
        self.err_code = err_code


class MonoClient:
    def __init__(self, token: str, base_url: str = "https://api.monobank.ua", timeout: int = 30):
        self.token = token
        self.base = base_url.rstrip("/")
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    async def _req(self, method: str, path: str, *, params=None, json_body=None) -> dict:
        if not self.token:
            raise MonoError("MONO_TOKEN не задано")
        async with aiohttp.ClientSession(timeout=self.timeout) as s:
            async with s.request(method, self.base + path, params=params, json=json_body,
                                 headers={"X-Token": self.token}) as r:
                try:
                    data = await r.json(content_type=None)
                except Exception:
                    data = {}
                if r.status != 200:
                    data = data or {}
                    raise MonoError(f"monobank {path}: HTTP {r.status} {data.get('errText') or data.get('errorDescription') or ''}",
                                    r.status, data.get("errCode", ""))
                return data or {}

    async def create_subscription(self, amount_kop: int, interval: str, redirect_url: str = "",
                                  charge_url: str = "", status_url: str = "", validity_s: int = 86400) -> dict:
        body = {"amount": int(amount_kop), "ccy": 980, "interval": interval, "validity": int(validity_s)}
        if redirect_url:
            body["redirectUrl"] = redirect_url
        hooks = {k: v for k, v in (("chargeUrl", charge_url), ("statusUrl", status_url)) if v}
        if hooks:
            body["webHookUrls"] = hooks
        data = await self._req("POST", "/api/merchant/subscription/create", json_body=body)
        if not data.get("subscriptionId") or not data.get("pageUrl"):
            raise MonoError(f"monobank: неочікувана відповідь {list(data)}")
        return data

    async def status(self, sub_id: str) -> dict:
        return await self._req("GET", "/api/merchant/subscription/status", params={"subscriptionId": sub_id})

    async def payments(self, sub_id: str, date_from: datetime) -> list[dict]:
        out, page = [], 1
        while True:
            data = await self._req("GET", "/api/merchant/subscription/payments", params={
                "subscriptionId": sub_id, "dateFrom": date_from.isoformat(timespec="seconds"),
                "limit": 50, "page": page})
            batch = data.get("payments") or []
            out.extend(batch)
            if len(batch) < 50 or page >= 20:
                return out
            page += 1

    async def remove(self, sub_id: str) -> None:
        await self._req("POST", "/api/merchant/subscription/remove", json_body={"subscriptionId": sub_id})

    async def pubkey(self) -> str:
        return (await self._req("GET", "/api/merchant/pubkey")).get("key", "")


def verify_webhook(pubkey_b64: str, body: bytes, x_sign_b64: str) -> bool:
    """X-Sign: base64(DER ECDSA-SHA256) тіла; ключ: base64(PEM)."""
    try:
        pub = serialization.load_pem_public_key(base64.b64decode(pubkey_b64))
        pub.verify(base64.b64decode(x_sign_b64), body, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


_client: MonoClient | None = None


def client() -> MonoClient:
    global _client
    if _client is None:
        _client = MonoClient(config.MONO_TOKEN, config.MONO_API_URL)
    return _client


# ------------------------------------------
# Сервіс підписок
# ------------------------------------------

def _hook_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def start_subscription(user_id, bot_username: str) -> dict:
    """Створює підписку або повертає вже створене й ще чинне посилання (захист від подвійної підписки)."""
    existing = db.current_subscription(user_id)
    if existing:
        if existing["status"] == "active":
            return existing
        if existing["status"] == "pending" and existing["expires_at"] > time.time() + 60:
            return existing
        await _expire(existing)

    hook_token = secrets.token_urlsafe(24)
    charge_url = status_url = ""
    if config.MONO_WEBHOOK_BASE_URL:
        base = config.MONO_WEBHOOK_BASE_URL.rstrip("/")
        charge_url = f"{base}/mono/charge/{hook_token}"
        status_url = f"{base}/mono/status/{hook_token}"
    redirect = f"https://t.me/{bot_username}?start=dues" if bot_username else ""
    data = await client().create_subscription(config.DUES_MONTHLY_UAH * 100, config.DUES_INTERVAL, redirect,
                                              charge_url, status_url, config.MONO_LINK_VALIDITY_S)
    try:
        db.add_subscription(data["subscriptionId"], user_id, data["pageUrl"], _hook_hash(hook_token),
                            int(time.time()) + config.MONO_LINK_VALIDITY_S)
    except Exception:
        # не змогли записати — прибираємо підписку в банку, щоб не було «нічиєї» підписки
        try:
            await client().remove(data["subscriptionId"])
        finally:
            raise
    return db.current_subscription(user_id)


async def _expire(sub: dict) -> None:
    try:
        await client().remove(sub["sub_id"])
    except MonoError as e:
        if e.status != 404:
            log.warning("Не вдалося анулювати прострочене посилання %s: %s", sub["sub_id"], e)
    db.update_subscription(sub["sub_id"], status="expired", ended_at=int(time.time()))


async def cancel_user_subscriptions(user_id) -> int:
    """При виході з профспілки: припинити всі списання."""
    n = 0
    for sub in db.subscriptions_to_sync():
        if sub["user_id"] != str(user_id):
            continue
        try:
            await client().remove(sub["sub_id"])
        except MonoError as e:
            if e.status != 404:
                raise
        db.update_subscription(sub["sub_id"], status="cancelled", ended_at=int(time.time()))
        n += 1
    return n


async def sync_subscription(sub: dict, notify=None) -> dict:
    """Звіряє одну підписку з банком. notify(event, sub, extra) — колбек для повідомлень.
    Події: activated, charge_ok, charge_failed, cancelled, expired."""
    events = []
    try:
        st = await client().status(sub["sub_id"])
    except MonoError as e:
        if e.status == 404 and sub["status"] == "pending" and sub["expires_at"] < time.time():
            db.update_subscription(sub["sub_id"], status="expired", ended_at=int(time.time()))
            events.append(("expired", {}))
        else:
            log.warning("status %s: %s", sub["sub_id"], e)
        for ev in events:
            if notify:
                await notify(ev[0], sub, ev[1])
        return sub

    status = st.get("status")
    fields = {"last_sync": int(time.time()), "next_charge_date": st.get("nextChargeDate") or None}

    # списання
    created = datetime.fromtimestamp(sub["created_at"], tz=timezone.utc) - timedelta(days=1)
    try:
        pays = await client().payments(sub["sub_id"], created)
    except MonoError as e:
        log.warning("payments %s: %s", sub["sub_id"], e)
        pays = []
    successes = 0
    for p in pays:
        p_status = p.get("status")
        if p_status not in ("success", "failed"):
            continue
        amount = int(p.get("amount") or 0)
        charged = p.get("chargedAt") or ""
        if p_status == "success":
            successes += 1
        if db.add_charge(sub["user_id"], sub["sub_id"], amount, p_status, charged):
            events.append(("charge_ok" if p_status == "success" else "charge_failed",
                           {"amount_kop": amount, "charged_at": charged}))

    if status == "active" and sub["status"] == "pending":
        fields.update(status="active", activated_at=int(time.time()))
        events.insert(0, ("activated", {}))
    elif status == "cancelled" and sub["status"] in ("pending", "active"):
        if sub["status"] == "pending" and successes == 0:
            fields.update(status="expired", ended_at=int(time.time()))
            events.append(("expired", {}))
        else:
            fields.update(status="cancelled", ended_at=int(time.time()))
            events.append(("cancelled", {"reason": st.get("cancellationDesc", "")}))
    elif sub["status"] == "pending" and status != "active" and sub["expires_at"] < time.time():
        await _expire(sub)
        events.append(("expired", {}))

    db.update_subscription(sub["sub_id"], **{k: v for k, v in fields.items() if k != "status" or v})
    fresh = {**sub, **fields}
    if notify:
        for name, extra in events:
            await notify(name, fresh, extra)
    return fresh


async def sync_all(notify=None) -> None:
    for sub in db.subscriptions_to_sync():
        try:
            await sync_subscription(sub, notify)
        except Exception as e:
            log.error("Синхронізація підписки %s: %s", sub["sub_id"], e)


# ------------------------------------------
# Вебхуки (лише якщо задано MONO_WEBHOOK_BASE_URL і є публічний HTTPS через Caddy)
# ------------------------------------------

_pubkey_cache: dict[str, str] = {}


async def _verified(body: bytes, sign: str) -> bool:
    if not sign:
        return False
    if "key" not in _pubkey_cache:
        _pubkey_cache["key"] = await client().pubkey()
    if verify_webhook(_pubkey_cache["key"], body, sign):
        return True
    _pubkey_cache["key"] = await client().pubkey()      # банк міг змінити ключ
    return verify_webhook(_pubkey_cache["key"], body, sign)


def webhook_app(notify):
    from aiohttp import web

    async def handler(request: web.Request):
        body = await request.read()
        sub = db.subscription_by_hook(_hook_hash(request.match_info["token"]))
        if not sub:
            return web.Response(status=404)
        try:
            if not await _verified(body, request.headers.get("X-Sign", "")):
                log.warning("Вебхук monobank із невірним підписом")
                return web.Response(status=400)
        except MonoError as e:
            log.warning("Перевірка підпису: %s", e)
            return web.Response(status=503)
        await sync_subscription(sub, notify)
        return web.Response(text="ok")

    app = web.Application(client_max_size=64 * 1024)
    app.router.add_post("/mono/charge/{token}", handler)
    app.router.add_post("/mono/status/{token}", handler)
    return app
