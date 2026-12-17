"""Службові чати profBOT у SPILKA (corp/botchats.py): бот повідомляє групи, Голова або власник права призначає ролі,
бот забирає призначення каналом link v1."""
import pytest

from conftest import DIRECTOR, MEMBER

ADMIN, AID, OLD = -1001000000001, -1001000000002, -1001000000003


@pytest.fixture(autouse=True)
def _clean():
    from corp import db
    db.connect()
    db.kv_set("bot_chats", {})
    yield
    db.ex("UPDATE right_grants SET revoked_at=?, revoked_by='test' WHERE revoked_at IS NULL", db.now_iso())
    db.kv_set("bot_chats", {})


def _report(chats):
    from corp import bot_link
    return bot_link._payload({"op": "chats_report", "actor": "profBOT", "chats": chats})


def test_report_and_assign(client):
    from corp import bot_link, botchats
    assert _report([{"id": ADMIN, "title": "Профком  ППОС", "type": "supergroup", "status": "administrator", "can_invite": True},
                    {"id": AID, "title": "Допомога", "type": "group", "status": "member"},
                    {"id": OLD, "title": "Стара група", "type": "group", "status": "left"},
                    {"id": 12345, "title": "особистий чат — не група"}])["ok"]
    v = client.get("/api/profbot/chats", headers=DIRECTOR).json()
    assert [(k["id"], k["title"], k["present"]) for k in v["known"]] == [
        (AID, "Допомога", True), (ADMIN, "Профком ППОС", True), (OLD, "Стара група", False)]
    assert set(v["roles"]) == set(botchats.ROLES) and "ФЕУП" in v["faculties"]

    # поки нічого не призначено — бот бере все з .env
    assert bot_link._payload({"op": "chats_config"}) == {"rev": 0, "roles": {}, "faculty": {}, "set_by": None, "set_at": None}

    r = client.put("/api/profbot/chats", json={"roles": {"admin": ADMIN, "aid": str(AID), "complaints": ""},
                                               "faculty": {"ФЕУП": ADMIN}}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    cfg = bot_link._payload({"op": "chats_config"})
    assert cfg["roles"] == {"admin": ADMIN, "aid": AID} and cfg["faculty"] == {"ФЕУП": ADMIN}
    assert cfg["rev"] == 1 and cfg["set_by"] == "comitee@pposoneu.org"

    # чат, якого бот не бачив, чат без бота, невідома роль, особистий чат — відмова
    for body, msg in (({"roles": {"admin": -1009}}, "не бачив"), ({"roles": {"admin": OLD}}, "Бота немає"),
                      ({"roles": {"boss": ADMIN}}, "Невідомі ролі"), ({"faculty": {"ХХХ": ADMIN}}, "Невідомі ролі"),
                      ({"roles": {"admin": 777}}, "група")):
        r = client.put("/api/profbot/chats", json=body, headers=DIRECTOR)
        assert r.status_code == 400 and msg in r.json()["detail"], (body, r.text)
    assert bot_link._payload({"op": "chats_config"})["rev"] == 1          # відмови нічого не змінили

    # бота прибрали з групи — у SPILKA вона позначена відсутньою, але призначення лишається, доки його не змінять
    _report([{"id": AID, "title": "Допомога", "type": "group", "status": "member"}])
    known = {k["id"]: k for k in client.get("/api/profbot/chats", headers=DIRECTOR).json()["known"]}
    assert known[ADMIN]["present"] is False and bot_link._payload({"op": "chats_config"})["roles"]["admin"] == ADMIN


def test_who_may_assign(client):
    _report([{"id": ADMIN, "title": "Профком", "type": "group", "status": "member"}])
    assert client.get("/api/profbot/chats", headers=MEMBER).status_code == 403
    assert client.put("/api/profbot/chats", json={"roles": {"admin": ADMIN}}, headers=MEMBER).status_code == 403
    # Голова надає право «Чати Телеграм-бота» — член профкому може призначати
    r = client.post("/api/rights/grant", json={"key": "spilka.bot_chats", "mode": "add", "holder": MEMBER["X-Corp-User-Email"]},
                    headers=DIRECTOR)
    assert r.status_code == 200, r.text
    r = client.put("/api/profbot/chats", json={"roles": {"admin": ADMIN}}, headers=MEMBER)
    assert r.status_code == 200 and r.json()["set_by"] == MEMBER["X-Corp-User-Email"]
