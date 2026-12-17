"""Підписання в особистих повідомленнях і розсилка в групи — з підробленими Synapse і SPILKA."""
import asyncio
import hashlib
import time
from types import SimpleNamespace

import pytest

from strike_core.broadcast import Broadcaster, Notifier
from strike_core.db import DB
from strike_core.spilka import SpilkaRefused, SpilkaUnavailable
from strike_core.signdesk import PAPER_RE, REJECT_RE, NoAccount, SignDesk, _strip_fallback

BOT = "@strike:test"
USER = "@finance:test"
PDF = b"%PDF-1.7 document"


class FakeMx:
    bot_user_id = BOT

    def __init__(self):
        self.sent, self.timeline, self.media, self.n = [], [], {}, 0

    async def ensure_dm(self, user_id, db):
        return "!dm:test"

    async def send(self, room_id, content):
        self.n += 1
        eid = f"$bot{self.n}"
        self.sent.append((room_id, content))
        self.timeline.append({"event_id": eid, "sender": BOT, "type": "m.room.message", "content": content,
                              "origin_server_ts": int(time.time() * 1000)})
        return eid

    async def upload_bytes(self, data, mime, name):
        uri = f"mxc://test/{hashlib.sha1(data).hexdigest()[:8]}"
        self.media[uri] = data
        return uri

    async def download(self, mxc, limit):
        return self.media[mxc], "application/octet-stream"

    async def messages(self, room_id, limit, token, direction):
        return {"chunk": list(reversed(self.timeline))[:limit], "end": None}

    def user_says(self, content):
        self.n += 1
        eid = f"$u{self.n}"
        self.timeline.append({"event_id": eid, "sender": USER, "type": "m.room.message", "content": content,
                              "origin_server_ts": int(time.time() * 1000)})
        return eid


class FakeSpilka:
    def __init__(self):
        self.calls, self.mode = [], "ok"

    async def deliver_signature(self, sig_id, meta, filename, data, mime):
        self.calls.append(("file", sig_id, filename, data))
        if self.mode == "down":
            raise SpilkaUnavailable("connection refused")
        if self.mode == "refuse":
            raise SpilkaRefused(400, "Ваш підпис на цьому документі вже отримано")
        return {"doc_status": "signed", "reg_number": "1-З", "archived": True, "waiting": [], "url": "http://pd/doc"}

    async def sign_action(self, sig_id, action, payload):
        self.calls.append((action, sig_id, payload))
        return {"doc_status": "ready" if action == "reject" else "partially_signed", "waiting": ["Іван СУШКОВ"]}


@pytest.fixture()
def desk(tmp_path):
    db = DB(tmp_path / "s.db")
    db.upsert("accounts", "email", {"email": "finance@pposoneu.org", "user_id": USER, "name": "Ольга МУСІЄНКО",
                                    "positions": [], "active": 1, "created_at": time.time(), "updated_at": time.time()})
    s = SimpleNamespace(data_dir=tmp_path, sign_poll_interval=1, sign_max_mb=5,
                        public_url="https://strike.test")
    mx, pd = FakeMx(), FakeSpilka()
    return SignDesk(s, db, mx, pd), mx, pd, db


def run(c):
    return asyncio.run(c)


def meta(**kw):
    return {"doc_id": 7, "sig_id": 3, "email": "finance@pposoneu.org", "name": "Ольга МУСІЄНКО", "title": "Заява",
            "number": "1-З", "doc_date": "25.11.2026", "position": "Головний бухгалтер", "link": "http://pd/sign/x"} | kw


def last_notice(mx):
    return [c for _r, c in mx.sent if c.get("msgtype") == "m.notice"][-1]["body"]


def test_commands():
    assert PAPER_RE.match("власноруч") and PAPER_RE.match("Підписав власноруч") and PAPER_RE.match("на папері")
    assert not PAPER_RE.match("підпишу завтра")
    assert REJECT_RE.match("повернути: виправте дату").group(1) == "виправте дату"
    assert _strip_fallback("> <@strike:test> На підпис\n\nвласноруч") == "власноруч"


def test_request_and_signature_file(desk):
    d, mx, pd, db = desk
    with pytest.raises(NoAccount):
        run(d.request(meta(email="nobody@x.org"), PDF, "doc.pdf"))
    res = run(d.request(meta(), PDF, "Заява.pdf"))
    assert res["request_id"] == "7:3"
    assert mx.sent[0][1]["body"].startswith("✍️ На підпис") and mx.sent[1][1]["msgtype"] == "m.file"
    req_event = res["event_id"]
    # картинка — не підпис; той самий PDF — без підпису
    uri = run(mx.upload_bytes(b"jpeg", "image/jpeg", "a.jpg"))
    mx.user_says({"msgtype": "m.image", "body": "a.jpg", "url": uri})
    run(d.poll())
    assert "не схожий на підпис" in last_notice(mx)
    uri = run(mx.upload_bytes(PDF, "application/pdf", "doc.pdf"))
    mx.user_says({"msgtype": "m.file", "body": "doc.pdf", "url": uri})
    run(d.poll())
    assert "той самий PDF" in last_notice(mx)
    assert not pd.calls
    # окремий файл підпису (.p7s) — не для архіву: потрібен PAdES-B-LTA
    uri = run(mx.upload_bytes(b"0\x82cms", "application/pkcs7-signature", "Заява.pdf.p7s"))
    mx.user_says({"msgtype": "m.file", "body": "Заява.pdf.p7s", "url": uri,
                  "m.relates_to": {"m.in_reply_to": {"event_id": req_event}}})
    run(d.poll())
    assert "PAdES-B-LTA" in last_notice(mx) and not pd.calls
    # підписаний PDF відповіддю на запит → SPILKA (рівень підпису перевіряє SPILKA)
    uri = run(mx.upload_bytes(PDF + b"\n%signed", "application/pdf", "Заява (підписано).pdf"))
    mx.user_says({"msgtype": "m.file", "body": "Заява (підписано).pdf", "url": uri,
                  "m.relates_to": {"m.in_reply_to": {"event_id": req_event}}})
    run(d.poll())
    assert pd.calls[-1][:3] == ("file", 3, "Заява (підписано).pdf")
    assert "Підпис отримано" in last_notice(mx) and "збережено в архіві" in last_notice(mx)
    assert db.one("SELECT status FROM sign_requests WHERE id='7:3'")["status"] == "signed"
    # повторна обробка тих самих подій нічого не дублює
    n = len(mx.sent)
    run(d.poll())
    assert len(mx.sent) == n
    # інший файл після підписання — «уже не чекає»
    mx.user_says({"msgtype": "m.file", "body": "x.pdf", "url": uri,
                  "m.relates_to": {"m.in_reply_to": {"event_id": req_event}}})
    run(d.poll())
    assert "уже не чекає" in last_notice(mx)


def test_spilka_down_queue_and_retry(desk):
    d, mx, pd, db = desk
    run(d.request(meta(), PDF, "Заява.pdf"))
    pd.mode = "down"
    uri = run(mx.upload_bytes(b"%PDF-signed", "application/pdf", "s.pdf"))
    mx.user_says({"msgtype": "m.file", "body": "s.pdf", "url": uri})
    run(d.poll())
    assert "передам його автоматично" in last_notice(mx)
    assert db.one("SELECT status FROM sign_requests")["status"] == "delivering"
    pd.mode = "ok"
    db.x("UPDATE outbox SET next_at=0")
    run(d.retry_outbox())
    assert db.one("SELECT status FROM sign_requests")["status"] == "signed"
    assert "Підпис отримано" in last_notice(mx)


def test_paper_reject_several_and_close(desk):
    d, mx, pd, db = desk
    r1 = run(d.request(meta(), PDF, "a.pdf"))
    run(d.request(meta(doc_id=8, sig_id=4, title="Наказ"), PDF + b"2", "b.pdf"))
    mx.user_says({"msgtype": "m.text", "body": "власноруч"})
    run(d.poll())
    assert "кілька документів" in last_notice(mx) and not pd.calls
    mx.user_says({"msgtype": "m.text", "body": "власноруч", "m.relates_to": {"m.in_reply_to": {"event_id": r1["event_id"]}}})
    run(d.poll())
    assert pd.calls[-1][0] == "paper" and "власноруч" in last_notice(mx)
    mx.user_says({"msgtype": "m.text", "body": "повернути"})
    run(d.poll())
    assert "що саме виправити" in last_notice(mx)
    mx.user_says({"msgtype": "m.text", "body": "повернути: не той номер наказу"})
    run(d.poll())
    assert pd.calls[-1][0] == "reject" and pd.calls[-1][2]["comment"] == "не той номер наказу"
    assert db.one("SELECT status FROM sign_requests WHERE id='8:4'")["status"] == "rejected"
    # SPILKA закриває запит (скасування) — повідомлення в розмові
    run(d.request(meta(doc_id=9, sig_id=5, title="Протокол"), PDF + b"3", "c.pdf"))
    assert run(d.close(9, None, "canceled"))["closed"] == ["9:5"]
    assert "скасовано" in last_notice(mx)


def test_broadcast(tmp_path):
    db = DB(tmp_path / "s.db")
    for uid, kind, chat in (("02", "profkom", "!pk"), ("06", "commission", "!kmz")):
        db.upsert("units", "unit_id", {"unit_id": uid, "kind": kind, "name": uid, "short": uid, "chat_id": chat,
                                       "meeting_id": chat + "m", "space_id": "!s" + uid, "active": 1,
                                       "created_at": time.time(), "updated_at": time.time()})
    mx = FakeMx()
    b = Broadcaster(SimpleNamespace(public_url="https://strike.test"), db, mx)
    res = run(b.send({"doc_id": 1, "title": "Постанова", "number": "02-01/5", "units": ["06"], "note": "До відома",
                      "actor": {"name": "Іван СУШКОВ"}}, [("p.pdf", PDF, "application/pdf")]))
    assert res["sent"] == 1 and [r for r, _c in mx.sent] == ["!kmzm", "!kmzm"]          # кімната «Засідання»
    assert mx.sent[0][1]["m.mentions"] == {"room": True} and "Постанова № 02-01/5" in mx.sent[0][1]["body"]
    res = run(b.send({"title": "Наказ", "units": "all", "mention_all": False}, [("n.pdf", PDF, "application/pdf")]))
    assert res["total"] == 2 and "@room" not in mx.sent[-2][1]["body"]
    with pytest.raises(ValueError):
        run(b.send({"title": "x", "units": ["99"]}, [("n.pdf", PDF, "application/pdf")]))


def test_notify_from_other_module(desk):
    d, mx, pd, db = desk
    n = Notifier(SimpleNamespace(), db, mx)
    res = run(n.send("VNESOK · фінанси", {"to": ["finance@pposoneu.org", "FINANCE@pposoneu.org", USER, "nobody@x.org"],
                                          "text": "Справа № 1", "ref": "case-1"},
                     [("case.pdf", PDF, "application/pdf")]))
    assert [x["user_id"] for x in res["sent"]] == [USER] and res["unknown"] == ["nobody@x.org"]   # один адресат — один раз
    assert mx.sent[0][1]["body"] == "VNESOK · фінанси\nСправа № 1" and "<b>VNESOK · фінанси</b>" in mx.sent[0][1]["formatted_body"]
    assert mx.sent[1][1]["msgtype"] == "m.file" and mx.sent[1][0] == "!dm:test"                     # та сама службова розмова
    with pytest.raises(LookupError):
        run(n.send("VNESOK", {"to": ["nobody@x.org"], "text": "x"}, []))


def test_chat_room_retired(tmp_path):
    """Кімнати «Чат» (до 02.12.2026) прибираються під час синхронізації: історія — в архів, кімната — з сервера."""
    import json
    from strike_core.directory import Unit
    from strike_core.provision import Provisioner

    class Mx:
        bot_user_id = BOT

        def __init__(self):
            self.deleted, self.state = [], []

        async def room_exists(self, rid):
            return rid not in self.deleted

        async def export_history(self, rid):
            return [{"type": "m.room.message", "content": {"body": "привіт"}}]

        async def put_state(self, rid, typ, content, key=""):
            self.state.append((rid, typ, content, key))

        async def delete_room(self, rid, message=""):
            self.deleted.append(rid)

    db = DB(tmp_path / "s.db")
    db.upsert("units", "unit_id", {"unit_id": "02", "kind": "profkom", "name": "Профком", "short": "ПК",
                                   "chat_id": "!chat", "meeting_id": "!meet", "space_id": "!space", "active": 1,
                                   "created_at": time.time(), "updated_at": time.time()})
    mx = Mx()
    p = Provisioner(SimpleNamespace(export_dir=tmp_path), db, mx)
    report = {"warnings": []}
    unit = Unit("02", "profkom", "Профком", "ПК", [])
    run(p._retire_chat(unit, "!chat", "!space", report))
    assert mx.deleted == ["!chat"] and ("!space", "m.space.child", {}, "!chat") in mx.state
    assert report["chats_removed"] == ["02"] and db.one("SELECT chat_id FROM units WHERE unit_id='02'")["chat_id"] is None
    arch = list((tmp_path / "archive").glob("02_chat_*.json"))
    assert len(arch) == 1 and json.loads(arch[0].read_text(encoding="utf-8"))["events"][0]["content"]["body"] == "привіт"
    run(p._retire_chat(unit, "!chat", "!space", report))                      # повторно — без помилок
    assert mx.deleted == ["!chat"]
