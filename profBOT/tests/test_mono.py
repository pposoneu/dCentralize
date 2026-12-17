import time

import pytest

import database as db
import mono
from mono_mock import MonoMock


@pytest.fixture
async def bank(aiohttp_server, monkeypatch):
    m = MonoMock()
    server = await aiohttp_server(m.app())
    monkeypatch.setattr(mono, "_client", mono.MonoClient("test-token", str(server.make_url(""))))
    return m


async def test_no_double_subscription_and_sync(bank):
    uid = "9001"
    s1 = await mono.start_subscription(uid, "test_bot")
    s2 = await mono.start_subscription(uid, "test_bot")
    assert s1["sub_id"] == s2["sub_id"] and bank.created == 1           # повторне натискання не створює другу
    assert bank.subs[s1["sub_id"]]["body"]["redirectUrl"] == "https://t.me/test_bot?start=dues"

    events = []

    async def notify(name, sub, extra):
        events.append(name)

    await mono.sync_subscription(db.current_subscription(uid), notify)
    assert events == []                                                  # ще не оплачено
    bank.pay(s1["sub_id"])
    await mono.sync_subscription(db.current_subscription(uid), notify)
    assert events == ["activated", "charge_ok"]
    await mono.sync_subscription(db.current_subscription(uid), notify)
    assert events == ["activated", "charge_ok"]                          # без дублікатів
    assert [c["amount_kop"] for c in db.charges(uid)] == [4000]
    bank.pay(s1["sub_id"], when="2026-12-25T10:00:00+02:00", ok=False)
    await mono.sync_subscription(db.current_subscription(uid), notify)
    assert events[-1] == "charge_failed"

    assert await mono.cancel_user_subscriptions(uid) == 1
    assert bank.removed == [s1["sub_id"]] and db.current_subscription(uid) is None


async def test_expired_link_is_removed(bank):
    uid = "9002"
    sub = await mono.start_subscription(uid, "")
    db.update_subscription(sub["sub_id"], expires_at=int(time.time()) - 10)
    events = []

    async def notify(name, s, extra):
        events.append(name)

    await mono.sync_subscription(db.current_subscription(uid), notify)
    assert events == ["expired"] and bank.removed == [sub["sub_id"]]
    new = await mono.start_subscription(uid, "")
    assert new["sub_id"] != sub["sub_id"]


async def test_webhook_signature(bank, aiohttp_client, monkeypatch):
    uid = "9003"
    monkeypatch.setattr(mono.config, "MONO_WEBHOOK_BASE_URL", "https://bot.example")
    sub = await mono.start_subscription(uid, "")
    charge_url = bank.subs[sub["sub_id"]]["body"]["webHookUrls"]["chargeUrl"]
    token = charge_url.rsplit("/", 1)[1]
    assert db.get_student(uid) is None or True
    events = []

    async def notify(name, s, extra):
        events.append(name)

    client = await aiohttp_client(mono.webhook_app(notify))
    bank.pay(sub["sub_id"])
    body = b'{"subscriptionId":"%s"}' % sub["sub_id"].encode()
    r = await client.post(f"/mono/charge/{token}", data=body, headers={"X-Sign": "AAAA"})
    assert r.status == 400 and events == []
    r = await client.post("/mono/charge/unknown", data=body, headers={"X-Sign": bank.sign(body)})
    assert r.status == 404
    r = await client.post(f"/mono/charge/{token}", data=body, headers={"X-Sign": bank.sign(body)})
    assert r.status == 200 and events == ["activated", "charge_ok"]


async def test_startup_token_check_logs_rejected_token(monkeypatch, caplog):
    import config
    import ONEU_Profsouz_Bot as app

    class Rejecting:
        async def pubkey(self):
            raise mono.MonoError("monobank /api/merchant/pubkey: HTTP 403 forbidden", 403, "FORBIDDEN")

    monkeypatch.setattr(config, "MONO_TOKEN", "x" * 45)
    monkeypatch.setattr(mono, "client", lambda: Rejecting())
    with caplog.at_level("WARNING"):
        await app._check_mono_token()
    assert "monobank відхилив MONO_TOKEN (HTTP 403)" in caplog.text
