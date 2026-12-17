"""profBOT ↔ SPILKA: канал link v1 (/api/link/bot) — реєстр, заяви, картки комісій і клубів."""
import base64
import hashlib
import io
import json

import pytest

from corp import botdocs, config, db, linkproto as lp, members
from conftest import DIRECTOR, MEMBER

SECRET = "profbot-secret-for-tests-0123456789"
CH = "profbot->spilka"
_CLIENT = lp.new_private()


@pytest.fixture
def bot(client, monkeypatch):
    monkeypatch.setattr(config.settings, "profbot_secret", SECRET)
    db.kv_set("bot_link_client_pub", None)
    before = (db.q1("SELECT MAX(id) m FROM members")["m"] or 0)
    state = {"server": None}

    def call(query, *, sealed=True, key=_CLIENT, extra_headers=None):
        if sealed and state["server"] is None:
            call({"op": "hello"}, sealed=False, key=key)
        body, st = lp.client_request(CH, lp.derived_secret(SECRET, CH), key, query,
                                     server_pub=state["server"] if sealed else None)
        r = client.post("/api/link/bot", json=body, headers=extra_headers or {})
        if r.status_code != 200:
            return r
        data, spub = lp.client_open(st, r.json(), state["server"])
        state["server"] = spub
        return data
    yield call
    # спільна база тестової сесії: прибрати створене, щоб не впливати на інші тести реєстру
    db.ex("DELETE FROM members WHERE id > ?", before)
    db.ex("DELETE FROM bot_docs")
    db.kv_set("bot_content", None)


def test_hello_pins_keys_and_plain_requests_refused(bot, client):
    assert bot({"op": "hello"}, sealed=False)["ok"] is True
    assert db.kv_get("bot_link_client_pub")                               # ключ бота закріплено
    r = bot({"op": "find", "tg_id": "1"}, sealed=False)                    # дані — лише зашифровано
    assert r.status_code == 403
    r = bot({"op": "hello"}, sealed=False, key=lp.new_private())           # чужий ключ клієнта
    assert r.status_code == 403
    r = bot({"op": "hello"}, sealed=False, extra_headers=MEMBER)           # через проксі Paperless — ні
    assert r.status_code == 403
    assert client.post("/api/bot/members", json={}).status_code in (404, 405)   # старий маршрут прибрано


def test_registration_flow(bot, client):
    q = {"op": "upsert", "tg_id": "5550001111", "fio": "Петренко Олена Іванівна", "phone": "0501112299",
         "email": "olena@example.com", "faculty": "ФЕУП", "group": "38П", "form": "Контракт", "study_type": "Очна",
         "status": "applied", "actor": "profBOT"}
    res = bot(q)
    uid = res["member_id"]
    assert res["status"] == "applied" and len(uid) >= 16
    row = db.q1("SELECT * FROM members WHERE uid=?", uid)
    assert row["applied_at"] and row["funding"] == "Контракт" and row["study_form"] == "Очна"
    assert "Петренко" not in (row["name_enc"] or "")                       # ПІБ зашифровано в реєстрі
    # пошук: Telegram і підтверджений номер — з контактами; ПІБ — без
    f = bot({"op": "find", "tg_id": "5550001111"})
    assert f["found"] and f["member"]["match"] == "tg" and f["member"]["fio"] == "Петренко Олена Іванівна"
    f = bot({"op": "find", "phone": "+380501112299"})
    assert f["member"]["match"] == "phone" and f["member"]["phone"] == "+380501112299"
    f = bot({"op": "find", "name": "Петренко Олена", "faculty": "ФЕУП", "group": "38 П"})
    assert f["member"]["match"] == "name" and "phone" not in f["member"] and "fio" not in f["member"]
    assert bot({"op": "find", "name": "Петренко Олена", "faculty": "ФМЕ"})["found"] is False
    # рішення профбюро
    r = bot({"op": "status", "member_id": uid, "status": "member", "actor": "Профбюро ФЕУП", "note": "заява №1"})
    assert r["status"] == "member"
    row = db.q1("SELECT * FROM members WHERE uid=?", uid)
    assert row["status"] == "member" and row["decided_at"] and "Профбюро ФЕУП" in row["confirmed_by"]
    ev = [dict(e) for e in db.q("SELECT * FROM member_events WHERE member_id=?", row["id"])]
    assert any(e["action"] == "bot_note" for e in ev)
    # повторна заява з того самого Telegram не створює дубль
    again = bot({**q, "status": "applied"})
    assert again["member_id"] == uid
    assert bot({"op": "status", "member_id": "nope", "status": "member"})["error"]


def test_bind_tg_protects_existing_binding(bot):
    mid = members.create({"name": "Коваль Андрій", "phone": "0671234500", "faculty": "ФМЕ", "status": "member"}, "test", "test")
    uid = db.q1("SELECT uid FROM members WHERE id=?", mid)["uid"]
    assert bot({"op": "bind_tg", "member_id": uid, "tg_id": "7770001111", "actor": "Профбюро ФМЕ"})["tg_bound"]
    assert bot({"op": "find", "tg_id": "7770001111"})["member"]["member_id"] == uid
    assert "іншого Telegram" in bot({"op": "bind_tg", "member_id": uid, "tg_id": "7770002222"})["error"]


def test_document_queue_and_extras(bot, monkeypatch):
    res = bot({"op": "upsert", "tg_id": "5550002222", "fio": "Шевчук Марія", "faculty": "ФМЕ", "status": "applied"})
    uid = res["member_id"]
    sent = []
    monkeypatch.setattr(botdocs.paperless, "configured", lambda: True)
    monkeypatch.setattr(botdocs.paperless, "post_document", lambda data, name, **kw: sent.append((name, kw)) or "task-1")
    monkeypatch.setattr(botdocs.paperless, "wait_task", lambda task, wait=0: 4242)
    monkeypatch.setattr(botdocs.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: None})())
    pdf = b"%PDF-1.7 signed"
    bad = bot({"op": "document_add", "member_id": uid, "kind": "zayava_vstup", "filename": "z.pdf", "mime": "application/pdf",
               "sha256": "0" * 64, "content_b64": base64.b64encode(pdf).decode()})
    assert "sha256" in bad["error"]
    ok = bot({"op": "document_add", "member_id": uid, "kind": "zayava_vstup", "filename": "../../z.pdf",
              "mime": "application/pdf", "sha256": hashlib.sha256(pdf).hexdigest(),
              "content_b64": base64.b64encode(pdf).decode(), "meta": {"decided_by": "Профбюро ФМЕ"}})
    assert ok["status"] == "queued"
    p7s = b"0\x82signature-container"
    bot({"op": "document_add", "member_id": uid, "kind": "zayava_vstup", "filename": "z.pdf.p7s", "mime": "application/pkcs7-mime",
         "sha256": hashlib.sha256(p7s).hexdigest(), "content_b64": base64.b64encode(p7s).decode()})
    assert botdocs.process_pending()["errors"] == 0
    name, kw = sent[0]
    assert name == "z.pdf" and kw["doc_type"] == "Заява на вступ до Профспілки"
    assert "Обмежений доступ" in kw["tags"] and "profBOT" in kw["tags"] and "Профбюро ФМЕ" in kw["tags"]
    docs = json.loads(db.q1("SELECT docs FROM members WHERE uid=?", uid)["docs"])
    assert {"id": 4242, "kind": "Заява на вступ", "title": "z.pdf", "restricted": True} in docs
    extra = [d for d in docs if d.get("batch") == "profbot"]
    assert extra and (config.settings.files_dir / "import" / "profbot" / extra[0]["file"]).read_bytes() == p7s
    assert not list((config.settings.data_dir / "bot_inbox").glob("*"))      # копії в черзі видалено
    dup = bot({"op": "document_add", "member_id": uid, "kind": "zayava_vstup", "filename": "z.pdf", "mime": "application/pdf",
               "sha256": hashlib.sha256(pdf).hexdigest(), "content_b64": base64.b64encode(pdf).decode()})
    assert dup["duplicate"] is True


def _png(color=(200, 80, 10)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buf, "PNG")
    return buf.getvalue()


def test_commission_and_club_cards(bot, client):
    # Голова заповнює картку КЗПС (05) і додає клуб
    assert client.put("/api/profbot/units/05", headers=MEMBER, json={"text": "x"}).status_code == 403
    r = client.put("/api/profbot/units/05", headers=DIRECTOR, json={"text": "Захищаємо права студентів."})
    assert r.status_code == 200
    r = client.post("/api/profbot/units/05/image", headers=DIRECTOR, files={"file": ("k.png", _png(), "image/png")})
    assert r.status_code == 200 and r.json()["image"]["mime"] in ("image/png", "image/jpeg")
    assert client.put("/api/profbot/units/02", headers=DIRECTOR, json={"text": "x"}).status_code == 400   # профком — не комісія
    assert client.post("/api/profbot/units/05/image", headers=DIRECTOR,
                       files={"file": ("k.png", b"not an image", "image/png")}).status_code == 400
    c = client.post("/api/profbot/clubs", headers=DIRECTOR, json={"name": "🎲 Настолки", "text": "Щочетверга.", "order": 1}).json()
    client.post(f"/api/profbot/clubs/{c['key']}/image", headers=DIRECTOR, files={"file": ("c.jpg", _png((10, 10, 10)), "image/jpeg")})
    client.post("/api/profbot/clubs", headers=DIRECTOR, json={"name": "Прихований", "active": False})
    info = client.get("/api/profbot", headers=DIRECTOR).json()
    assert info["units"]["05"]["text"] and len(info["clubs"]) == 2
    # бот бачить лише заповнені комісії й активні клуби
    comms = bot({"op": "content_list", "kind": "commissions"})["items"]
    assert [x["key"] for x in comms] == ["05"] and comms[0]["short"] == "КЗПС"
    assert comms[0]["name"].startswith("Комісія захисту прав студентів")
    clubs = bot({"op": "content_list", "kind": "clubs"})["items"]
    assert [x["name"] for x in clubs] == ["🎲 Настолки"]
    m = bot({"op": "content_media", "id": comms[0]["image"]["id"]})
    data = base64.b64decode(m["content_b64"])
    assert hashlib.sha256(data).hexdigest() == comms[0]["image"]["sha256"] == m["sha256"]
    assert bot({"op": "content_media", "id": "../etc/passwd"})["error"]
    assert client.get(f"/api/profbot/media/{comms[0]['image']['id']}", headers=DIRECTOR).status_code == 200
    # прибрати текст — комісія зникає з бота
    client.put("/api/profbot/units/05", headers=DIRECTOR, json={"text": ""})
    assert bot({"op": "content_list", "kind": "commissions"})["items"] == []
    assert client.delete(f"/api/profbot/clubs/{c['key']}", headers=DIRECTOR).json()["ok"]


def _pdf_text(pdf: bytes) -> str:
    import subprocess
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "a.pdf"
        src.write_bytes(pdf)
        return subprocess.run(["pdftotext", "-layout", str(src), "-"], capture_output=True, text=True).stdout


@pytest.mark.skipif(not __import__("shutil").which("soffice"), reason="потрібен LibreOffice")
def test_blank_pdf_official_form(bot, monkeypatch):
    from corp import botblanks, org
    monkeypatch.setattr(org, "person", lambda role, unit=None: {"name": "Іван СУШКОВ"} if role == "director" else {})
    res = bot({"op": "blank_pdf", "kind": "zayava_vstup", "fio": "Петренко Олена Іванівна", "group": "38П",
               "faculty": "ФЕУП", "phone": "+380501112299", "email": "olena@example.com", "date": "2026-11-25"})
    pdf = base64.b64decode(res["content_b64"])
    assert pdf[:5] == b"%PDF-" and hashlib.sha256(pdf).hexdigest() == res["sha256"]
    assert res["filename"] == "Заява на вступ до Профспілки — Олена ПЕТРЕНКО.pdf"
    assert res["director_dat"] == "Івану СУШКОВУ"
    if __import__("shutil").which("pdftotext"):
        t = " ".join(_pdf_text(pdf).split())
        assert "Івану СУШКОВУ" in t and "студента(-ки) 38П групи" in t
        assert "факультету економіки та управління підприємництвом" in t and "підприємництвом факультету" not in t
        assert "тел.: +380 50 111 22 99" in t and "email: olena@example.com" in t
        assert "«25» листопада 2026 р." in t and "Олена ПЕТРЕНКО" in t and "/Ім’я ПРІЗВИЩЕ/" not in t
    # заява ректору (бланк 37): ім'я в «від кого» — заявника, ректор — з бланка
    v = botblanks.values("zayava_stypendia", {"fio": "Петренко Олена", "group": "38П", "faculty": "ЗФН"})
    assert v["role:applicant"] == "Олена ПЕТРЕНКО" and v["applicant_faculty"] == "Центру заочної форми навчання"
    assert bot({"op": "blank_pdf", "kind": "zayava_bad", "fio": "x"})["error"] == "Невідомий вид заяви"
    assert bot({"op": "blank_pdf", "kind": "zayava_vstup"})["error"] == "Бракує ПІБ заявника"


def test_maindoc_pdf(bot, monkeypatch, tmp_path):
    from corp import botblanks, maindocs
    pdf = b"%PDF-1.4 test statut"
    monkeypatch.setattr(maindocs, "current", lambda key: {"id": 7, "title": "Статут ППОНУ", "edition": "2020",
                                                          "approved_on": "2020-01-01", "sha256": "ab" * 32}
                        if key == "statut" else None)
    monkeypatch.setattr(maindocs, "file", lambda rid, original=True: (pdf, "statut.pdf", "application/pdf"))
    res = bot({"op": "maindoc_pdf", "key": "statut"})
    assert base64.b64decode(res["content_b64"]) == pdf and res["filename"] == "Статут ППОНУ.pdf"
    again = bot({"op": "maindoc_pdf", "key": "statut", "have": res["sha256"]})
    assert again["unchanged"] is True and "content_b64" not in again
    assert bot({"op": "maindoc_pdf", "key": "polozhennia-ppos"})["error"] == "Чинну редакцію не зареєстровано"
    assert bot({"op": "maindoc_pdf", "key": "../etc"})["error"] == "Невідомий основний документ"
    for f in (config.settings.data_dir / "bot_media").glob("maindoc_7_*.pdf"):
        f.unlink()
