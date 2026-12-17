"""Клієнт link v1 бота проти серверної частини, як у SPILKA/VNESOK (linkproto.serve з require_sealed)."""
import json

import pytest
from aiohttp import web

import linkproto as lp
from botapi import BotApiClient, BotApiError

SECRET = "k" * 24
CH = "profbot->spilka"


def make_app(server_key, seen):
    nonces = lp.NonceStore()

    async def handler(request):
        body = await request.json()
        seen["raw"].append(json.dumps(body, ensure_ascii=False))
        try:
            resp, cpub = lp.serve(body, CH, lp.derived_secret(SECRET, CH), server_key, seen.get("client"),
                                  lambda q: {"echo": q} if q.get("op") != "fail" else {"error": "нема"}, nonces,
                                  require_sealed=lambda q: q.get("op") != "hello")
        except lp.LinkError as e:
            return web.json_response({"detail": str(e)}, status=403)
        seen["client"] = cpub
        return web.json_response(resp)

    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_post("/api/link/bot", handler)
    return app


async def test_hello_pin_then_sealed(aiohttp_server, tmp_path):
    seen = {"raw": []}
    key = lp.new_private()
    server = await aiohttp_server(make_app(key, seen))
    api = BotApiClient(str(server.make_url("")), SECRET, channel=CH, keys_dir=tmp_path, name="spilka")
    res = await api.call("find", phone="+380501112233", name="Петренко Олена")
    assert res["echo"] == {"op": "find", "phone": "+380501112233", "name": "Петренко Олена"}
    assert '"hello"' in seen["raw"][0]                                   # перший обмін — без даних
    assert "380501112233" not in seen["raw"][1] and "Петренко" not in seen["raw"][1]   # дані — лише зашифровано
    assert (tmp_path / "link_spilka_server.pub").read_text() == lp.b64e(lp.pub_raw(key))
    with pytest.raises(BotApiError, match="нема"):
        await api.call("fail")
    fp = api.fingerprints()
    assert fp["server"] == lp.fingerprint(lp.pub_raw(key)) and fp["bot"]


async def test_server_key_change_is_refused(aiohttp_server, tmp_path):
    seen = {"raw": []}
    server = await aiohttp_server(make_app(lp.new_private(), seen))
    (tmp_path / "link_spilka_server.pub").write_text(lp.b64e(lp.pub_raw(lp.new_private())))   # закріплено інший
    api = BotApiClient(str(server.make_url("")), SECRET, channel=CH, keys_dir=tmp_path, name="spilka")
    with pytest.raises(BotApiError, match="403"):
        await api.call("find", tg_id="1")


async def test_wrong_secret(aiohttp_server, tmp_path):
    seen = {"raw": []}
    server = await aiohttp_server(make_app(lp.new_private(), seen))
    api = BotApiClient(str(server.make_url("")), "z" * 24, channel=CH, keys_dir=tmp_path, name="spilka")
    with pytest.raises(BotApiError, match="403"):
        await api.call("find", tg_id="1")
