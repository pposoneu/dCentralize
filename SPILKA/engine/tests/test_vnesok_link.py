"""Реєстр членів → VNESOK захищеним каналом dcentralized link v1 (серверна частина)."""
import json

import pytest

from conftest import DIRECTOR

ENGINE_SECRET = "vnesok-engine-secret-0123456789abcdef"


@pytest.fixture()
def link(client, monkeypatch):
    from corp import config, db, members, org, vnesok_link
    monkeypatch.setenv("VNESOK_ENGINE_SECRET", ENGINE_SECRET)
    config.reload()
    db.kv_set("vnesok_link_client_pub", None)
    db.ex("DELETE FROM members WHERE uid LIKE 'pl%' OR source='link-test'")
    a = members.create({"name": "Коваленко Анна Олегівна", "faculty": "ФЕУП", "grp": "38П", "status": "member",
                        "phone": "+380971112233", "email": "anna@example.com", "tg": "123456789",
                        "applied_at": "2025-09-04", "decided_at": "2025-09-10"}, "t", "link-test")
    members.link_document(a, 501, "Заява про відрахування зі стипендії членських профспілкових внесків", "Заява_КОВАЛЕНКО")
    members.create({"name": "Шевчук Іван Петрович", "faculty": "ФМЕ", "grp": "16/1", "status": "member", "decided_at": "2026-09-05"},
                   "t", "link-test")
    v = members.create({"name": "Бондар Марія Сергіївна", "faculty": "ФМЕ", "grp": "41Е", "status": "member"}, "t", "link-test")
    members.update(v, {"status": "left"}, "t")
    members.create({"name": "Заявник Новий", "faculty": "ФМЕ", "status": "applied"}, "t", "link-test")
    org.set_people({"unit_dir:11-feup": {"name": "Анна КОВАЛЕНКО"}, "unit_secretary:11-fme": {"name": "Ольга СТОРОННЯ"}}, "t")
    yield vnesok_link
    db.ex("DELETE FROM members WHERE source='link-test'")
    org.set_people({"unit_dir:11-feup": {"name": ""}, "unit_secretary:11-fme": {"name": ""}}, "t")
    monkeypatch.delenv("VNESOK_ENGINE_SECRET", raising=False)
    config.reload()


def _request(client_key):
    from corp import linkproto as lp, vnesok_link
    secret = lp.derived_secret(ENGINE_SECRET, vnesok_link.CHANNEL)        # так само рахує VNESOK з CORP_ENGINE_SECRET
    return lp.client_request(vnesok_link.CHANNEL, secret, client_key, {"fields": "registry/v1"})


def test_registry_over_link(client, link):
    from corp import linkproto as lp
    ck = lp.new_private()
    body, state = _request(ck)
    r = client.post("/api/link/vnesok/registry", json=body)
    assert r.status_code == 200, r.text
    raw = r.text
    assert "Коваленко" not in raw and "anna@example.com" not in raw          # у мережі — лише шифротекст
    data, spub = lp.client_open(state, r.json(), None)
    assert spub == lp.b64d(link.public_key())
    m = {x["full_name"]: x for x in data["members"]}
    assert {"Коваленко Анна Олегівна", "Шевчук Іван Петрович", "Бондар Марія Сергіївна"} <= set(m)
    assert "Заявник Новий" not in m and all(x["status"] in ("member", "left") for x in data["members"])   # без заявників
    k = m["Коваленко Анна Олегівна"]
    assert k["faculty"] == "ФЕУП" and k["group"] == "38П" and k["joined_on"] == "2025-09-10"
    assert k["pay_hint"] == "stipend" and k["position"] == "Голова профбюро"
    assert not ({"phone", "email", "tg", "links", "note"} & set(k))          # контакти не передаються
    assert m["Бондар Марія Сергіївна"]["status"] == "left" and m["Бондар Марія Сергіївна"]["left_on"]
    assert data["officials"] == [{"faculty": "ФМЕ", "position": "Секретар профбюро", "name": "Ольга СТОРОННЯ"}]
    # ключ VNESOK закріплено; чужий клієнт навіть із правильним секретом — відмова
    other, _ = _request(lp.new_private())
    r2 = client.post("/api/link/vnesok/registry", json=other)
    assert r2.status_code == 403 and "закріпленим" in r2.json()["detail"]
    # повтор того самого запиту — відмова
    assert client.post("/api/link/vnesok/registry", json=body).status_code == 403
    # з даними користувача (через проксі Paperless) — службовий маршрут недоступний
    body3, _ = _request(ck)
    assert client.post("/api/link/vnesok/registry", json=body3, headers=DIRECTOR).status_code == 403


def test_wrong_secret_and_not_configured(client, link, monkeypatch):
    from corp import config, linkproto as lp
    body, _ = lp.client_request(link.CHANNEL, "z" * 40, lp.new_private())
    r = client.post("/api/link/vnesok/registry", json=body)
    assert r.status_code == 403 and "Підпис" in r.json()["detail"]
    monkeypatch.delenv("VNESOK_ENGINE_SECRET")
    config.reload()
    assert client.post("/api/link/vnesok/registry", json=body).status_code == 404


def test_proxy_blocks_link_routes():
    import re
    src = open(__file__.replace("engine/tests/test_vnesok_link.py", "paperless/corp/views.py"), encoding="utf-8").read()
    rx = re.compile(re.search(r'INTERNAL = re\.compile\(r"(.+?)"\)', src).group(1))
    assert rx.match("link/vnesok/registry") and rx.match("bot/members")
    assert json.dumps(None) == "null"
