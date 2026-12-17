"""Динамічні права (corp/rights.py): власники за замовчуванням із посад, передача й надання (Голова або власник),
строк дії, скасування; розповсюдження в Strike, VNESOK, вікі й profBOT; паролі редакторів вікі."""
from datetime import date, timedelta

import pytest

from conftest import DIRECTOR, GUEST, MEMBER

KMK = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "pr@pposoneu.org"}


@pytest.fixture(autouse=True)
def _clean():
    from corp import db
    db.connect()
    yield
    db.ex("UPDATE right_grants SET revoked_at=?, revoked_by='test' WHERE revoked_at IS NULL", db.now_iso())
    db.kv_set("wiki_passwords", {})
    db.kv_set("rights_settings", {})


def test_defaults_from_positions(client):
    from corp import rights
    assert [h["holder"] for h in rights.holders("wiki.edit")] == ["pr@pposoneu.org"]       # голова КМК
    assert rights.has("wiki.edit", "comitee@pposoneu.org")                                # Голова — завжди
    assert "events@pposoneu.org" in rights.emails("strike.meetings:06")                   # голова КМЗ
    assert "events@pposoneu.org" in rights.emails("spilka.profkom")
    assert rights.emails("strike.credentials") == [] and rights.tg_ids("profbot.broadcast") == []
    keys = rights.keys()
    assert "strike.meetings:02" in keys and "strike.meetings:06" in keys and "wiki.edit" in keys


def test_transfer_add_and_who_may_grant(client):
    from corp import access, rights
    body = {"key": "wiki.edit", "mode": "add", "holder": "student@example.com"}
    r = client.post("/api/rights/grant", json=body, headers=GUEST)
    assert r.status_code == 400 and "поточний власник" in r.json()["detail"]
    # власник (голова КМК) надає право ще одній особі
    r = client.post("/api/rights/grant", json={**body, "holder_name": "Петро Студент"}, headers=KMK)
    assert r.status_code == 200
    assert {h["holder"] for h in rights.holders("wiki.edit")} == {"pr@pposoneu.org", "student@example.com"}
    # власник передає власне право — у нього забирається
    r = client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "transfer", "holder": "other@example.com"},
                    headers=KMK)
    assert r.status_code == 200 and not rights.has("wiki.edit", "pr@pposoneu.org")
    assert rights.has("wiki.edit", "other@example.com") and rights.has("wiki.edit", "student@example.com")
    # не власник більше не може передати; Голова — будь-яке, у будь-кого
    assert client.post("/api/rights/grant", json={**body, "holder": "x@example.com"}, headers=KMK).status_code == 400
    r = client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "transfer", "holder": "pr@pposoneu.org",
                                               "from_holder": "other@example.com"}, headers=DIRECTOR)
    assert r.status_code == 200 and rights.has("wiki.edit", "pr@pposoneu.org") and not rights.has("wiki.edit", "other@example.com")
    # Голові права надавати не потрібно; строк — не в минулому
    assert client.post("/api/rights/grant", json={**body, "holder": "comitee@pposoneu.org"}, headers=DIRECTOR).status_code == 400
    past = (date.today() - timedelta(days=1)).isoformat()
    assert client.post("/api/rights/grant", json={**body, "holder": "y@example.com", "until": past},
                       headers=DIRECTOR).status_code == 400
    # рівень «Профком» передається так само (і діє одразу)
    assert access.level("student@example.com") == "guest"
    r = client.post("/api/rights/grant", json={"key": "spilka.profkom", "mode": "transfer", "holder": "student@example.com",
                                               "from_holder": "events@pposoneu.org", "until": (date.today() + timedelta(days=7)).isoformat()},
                    headers=DIRECTOR)
    assert r.status_code == 200
    assert access.level("student@example.com") == "member" and access.level("events@pposoneu.org") == "guest"
    gid = r.json()["id"]
    # скасувати може Голова, той, хто надав, або отримувач; сторонній — ні
    assert client.post(f"/api/rights/{gid}/revoke", headers=KMK).status_code == 400
    assert client.post(f"/api/rights/{gid}/revoke", headers=GUEST).status_code == 200      # отримувач відмовився
    assert access.level("events@pposoneu.org") == "member" and access.level("student@example.com") == "guest"


def test_expired_grant_stops_working(client):
    from corp import db, rights
    db.ex("INSERT INTO right_grants(right_key,mode,holder,until,created_by,created_at) VALUES(?,?,?,?,?,?)",
          "wiki.edit", "add", "late@example.com", (date.today() - timedelta(days=1)).isoformat(), "test", db.now_iso())
    assert not rights.has("wiki.edit", "late@example.com")


def test_overview_for_holder_and_director(client):
    d = client.get("/api/rights", headers=DIRECTOR).json()
    assert d["is_director"] and d["wiki"][0]["source"] == "Голова" and any(i["key"] == "strike.meetings:06" for i in d["items"])
    k = client.get("/api/rights", headers=KMK).json()
    assert not k["is_director"] and [i["key"] for i in k["items"] if i["mine"]] == ["spilka.profkom", "wiki.edit", "strike.meetings:07"]
    assert "wiki" not in k
    g = client.get("/api/rights", headers=GUEST).json()
    assert g["items"] == []


def test_wiki_password_and_login(client):
    from corp import rights, wiki_link
    body = {"email": "pr@pposoneu.org", "password": "Kmk-wiki-2026!"}
    assert client.put("/api/rights/wiki-password", json=body, headers=MEMBER).status_code == 403
    assert client.put("/api/rights/wiki-password", json={**body, "password": "short"}, headers=DIRECTOR).status_code == 400
    assert client.put("/api/rights/wiki-password", json={**body, "email": "student@example.com"},
                      headers=DIRECTOR).status_code == 400                              # немає права wiki.edit
    r = client.put("/api/rights/wiki-password", json=body, headers=DIRECTOR).json()
    assert r["set_at"] and r["delivered"]["ok"] is False                                  # Strike у тестах не підключено
    assert "Kmk-wiki" not in str(rights.wiki_passwords())                                 # зберігається лише геш
    ok = wiki_link._payload({"op": "wiki_login", **body})
    assert ok["ok"] and ok["email"] == "pr@pposoneu.org"
    assert not wiki_link._payload({"op": "wiki_login", **body, "password": "wrong-password"})["ok"]
    assert wiki_link._payload({"op": "wiki_can_edit", "email": "pr@pposoneu.org"})["ok"]
    # право передано — старий пароль більше не діє
    rights.grant("wiki.edit", "transfer", "other@example.com", "comitee@pposoneu.org", from_holder="pr@pposoneu.org")
    assert not wiki_link._payload({"op": "wiki_login", **body})["ok"]
    assert not wiki_link._payload({"op": "wiki_can_edit", "email": "pr@pposoneu.org"})["ok"]


def test_modules_receive_rights(client):
    from corp import bot_link, rights, strike, vnesok_link
    rights.grant("strike.credentials", "add", "finance@pposoneu.org", "comitee@pposoneu.org")
    with pytest.raises(rights.RightsError):
        rights.grant("strike.credentials", "add", "nobody@example.com", "comitee@pposoneu.org")   # немає акаунта Strike
    rights.grant("strike.meetings:06", "add", "finance@pposoneu.org", "comitee@pposoneu.org")
    d = strike.directory()
    assert d["credentials_to"][0] == "comitee@pposoneu.org" and "finance@pposoneu.org" in d["credentials_to"]
    kmz = next(u for u in d["units"] if u["id"] == "06")
    fin = next(m for m in kmz["members"] if m["email"] == "finance@pposoneu.org")
    assert fin["manage"] and next(m for m in kmz["members"] if m["email"] == "events@pposoneu.org")["manage"]
    rights.grant("profbot.broadcast", "add", "123456789", "comitee@pposoneu.org", holder_name="Секретар")
    with pytest.raises(rights.RightsError):
        rights.grant("profbot.documents", "add", "someone@example.com", "comitee@pposoneu.org")
    assert bot_link._payload({"op": "rights"})["rights"]["profbot.broadcast"]["tg"] == [123456789]
    rights.grant("vnesok.quarterly", "add", "records@pposoneu.org", "comitee@pposoneu.org")
    v = vnesok_link._payload({})
    assert v["rights"]["rights"]["vnesok.quarterly"]["emails"] == ["records@pposoneu.org"]
    assert v["rights"]["head"] == "comitee@pposoneu.org"


def test_remove_disable_and_reset(client):
    """Гнучкість прав (03.12.2026): зняти право й із власника за замовчуванням, вимкнути право цілком, скинути."""
    from corp import rights
    # Голова знімає право з власника за замовчуванням; той не може сам його повернути
    r = client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "remove", "holder": "pr@pposoneu.org"}, headers=DIRECTOR)
    assert r.status_code == 200 and not rights.has("wiki.edit", "pr@pposoneu.org")
    gid = r.json()["id"]
    assert client.post(f"/api/rights/{gid}/revoke", headers=KMK).status_code == 400
    assert client.post(f"/api/rights/{gid}/revoke", headers=DIRECTOR).status_code == 200 and rights.has("wiki.edit", "pr@pposoneu.org")
    # власник може відмовитися від свого права, але не зняти чуже
    assert client.post("/api/rights/grant", json={"key": "strike.meetings:06", "mode": "remove", "holder": "pr@pposoneu.org"},
                       headers=KMK).status_code == 400
    r = client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "remove", "holder": "pr@pposoneu.org"}, headers=KMK)
    assert r.status_code == 200 and not rights.has("wiki.edit", "pr@pposoneu.org")
    assert client.post(f"/api/rights/{r.json()['id']}/revoke", headers=KMK).status_code == 200      # передумав
    # підрозділ, якого вже немає: право вимикає лише Голова — тоді ним користується лише Голова
    key = "strike.meetings:04"
    assert client.post("/api/rights/state", json={"key": key, "action": "disable"}, headers=MEMBER).status_code == 400
    r = client.post("/api/rights/state", json={"key": key, "action": "disable", "note": "комісію ліквідовано"}, headers=DIRECTOR)
    assert r.status_code == 200 and r.json()["disabled"] and rights.holders(key) == []
    item = next(i for i in client.get("/api/rights", headers=DIRECTOR).json()["items"] if i["key"] == key)
    assert item["disabled"] and not item["can_grant"] and item["disabled_info"]["note"] == "комісію ліквідовано"
    assert client.post("/api/rights/grant", json={"key": key, "mode": "add", "holder": "pr@pposoneu.org"},
                       headers=DIRECTOR).status_code == 400
    assert rights.snapshot("strike.")["rights"][key]["emails"] == []
    assert client.post("/api/rights/state", json={"key": key, "action": "enable"}, headers=DIRECTOR).json()["disabled"] is False
    # скинути: усі передачі, надання й зняття скасовуються
    client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "add", "holder": "student@example.com"}, headers=DIRECTOR)
    client.post("/api/rights/grant", json={"key": "wiki.edit", "mode": "remove", "holder": "pr@pposoneu.org"}, headers=DIRECTOR)
    r = client.post("/api/rights/state", json={"key": "wiki.edit", "action": "reset"}, headers=DIRECTOR)
    assert [h["holder"] for h in r.json()["holders"]] == ["pr@pposoneu.org"]
