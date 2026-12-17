"""Заяви на вступ із profBOT: перевірка КЕП і ПІБ → реєстрація (№ N-З) → група профкому в Strike → передача профбюро →
протокол → «Відмітка про реєстрацію» і статус у реєстрі."""
import base64
import hashlib
import io
import json
import re
import time
import zipfile
from pathlib import Path

import pytest

import kepfix

SECRET = "s" * 40
PDF = b"%PDF-1.7\n% test document Olena PETRENKO\n"
_n = [0]


@pytest.fixture(autouse=True)
def _cleanup():
    """Записи реєстру й черга документів, створені тут, не мають заважати іншим тестам (пошук за ПІБ, bot_inbox)."""
    from corp import db
    db.connect()
    before_m = db.q1("SELECT MAX(id) m FROM members")["m"] or 0
    before_b = db.q1("SELECT MAX(id) m FROM bot_docs")["m"] or 0
    yield
    time.sleep(0.3)                     # фонові потоки (передача профбюро, черга документів)
    for r in db.q("SELECT path FROM bot_docs WHERE id > ?", before_b):
        if r["path"]:
            Path(r["path"]).unlink(missing_ok=True)
    db.ex("DELETE FROM bot_docs WHERE id > ?", before_b)
    db.ex("DELETE FROM members WHERE id > ?", before_m)


@pytest.fixture()
def strike_on(monkeypatch):
    from corp import config, strike
    monkeypatch.setattr(config.settings, "strike_url", "http://strike-core.test:8000")
    monkeypatch.setattr(config.settings, "strike_secret", SECRET)
    monkeypatch.setattr(config.settings, "strike_public_url", "https://strike.test")
    monkeypatch.setattr(strike, "notify_sync", lambda *a, **k: None)
    calls = []

    def fake_http(method, path, *, body=None, files=None, meta=None, timeout=30):
        calls.append({"method": method, "path": path, "body": body, "files": files, "meta": meta})
        if path == "/strike/api/broadcast":
            return {"sent": 1, "total": 1, "results": [{"unit_id": u, "ok": True} for u in meta["units"]]}
        return {}

    monkeypatch.setattr(strike, "_http", fake_http)
    return calls


def _member(name="Петренко Олена Іванівна", faculty="ФЕУП"):
    from corp import db, members
    db.connect()
    _n[0] += 1
    mid = members.create({"name": name, "tg": str(900000 + _n[0]), "faculty": faculty, "grp": "38П",
                          "phone": f"+38050000{_n[0]:04d}", "email": f"st{_n[0]}@example.com", "status": "applied"}, "test")
    return mid, members._row(mid)["uid"]


def _file(kind, name, data):
    return {"kind": kind, "filename": name, "mime": "application/octet-stream",
            "content_b64": base64.b64encode(data).decode(), "sha256": hashlib.sha256(data).hexdigest()}


def _submit(uid, files, **kw):
    from corp import applications
    return applications.submit({"member_id": uid, "files": files, "_sync": True, **kw}, "profBOT: test")


def _wait(calls, path, n, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if len([c for c in calls if c["path"] == path]) >= n:
            return
        time.sleep(0.05)


def _docx_text(doc_id):
    from corp import db
    r = db.q1("SELECT path FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='docx' ORDER BY id DESC LIMIT 1", doc_id)
    x = zipfile.ZipFile(io.BytesIO(Path(r["path"]).read_bytes())).read("word/document.xml").decode()
    return " ".join(re.sub(r"<[^>]+>", "", p) for p in re.findall(r"<w:p[ >].*?</w:p>", x))


def test_signed_application_registered_posted_delegated_and_decided(client, strike_on):
    from corp import applications, db, docs, members, strike
    mid, uid = _member()
    cert, key = kepfix.make_cert()
    res = _submit(uid, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])
    st = applications.status(res["application_id"], uid)
    assert st["status"] == "registered", st
    assert st["reg_number"].endswith("-З") and st["reg_date"]
    a = applications._row(res["application_id"])
    d = docs.get(a["doc_id"])
    assert d["status"] == "review" and str(d["blank_no"]) == "33"
    assert d["values"]["review_deadline"]
    sig = [s for s in d["signatures"] if s["role"] == "applicant"][0]
    assert sig["status"] == "signed" and sig["signature_name"] == "Петренко Олена Іванівна"
    assert any(f["role"] == "signature" for f in d["files"])
    assert "зареєстровано" in _docx_text(a["doc_id"]) and st["reg_number"] in _docx_text(a["doc_id"])
    # група профкому в Strike: PDF/DOCX заяви + оригінал заявника, підсумок перевірки
    b = [c for c in strike_on if c["path"] == "/strike/api/broadcast"][-1]
    assert b["meta"]["units"] == ["02"] and b["meta"]["number"] == st["reg_number"]
    assert "✅ КЕП: Петренко Олена Іванівна" in b["meta"]["note"] and "ПІБ підписувача збігається" in b["meta"]["note"]
    assert "PAdES-B-LTA" in b["meta"]["note"] and "архівна позначка часу" in b["meta"]["note"]
    assert "Передати профбюро" in b["meta"]["note"]
    assert any(k.startswith("orig") for k in b["files"]) and "file" in b["files"]
    # питання для віджета «Засідання» і проєкту порядку денного
    qs = applications.questions("02")
    q = [x for x in qs if x["ref"] == f"app:{a['id']}"][0]
    assert q["title"].startswith("Про заяву про вступ до Профспілки (Олена ПЕТРЕНКО, ФЕУП, гр. 38П; № ")
    assert q["delegable"] and q["bureau"]["unit_id"] == "11-feup"
    assert strike._pending_questions("02", {"current": []})[0]["ref"].startswith("app:")
    assert not strike._pending_questions("02", {"current": [{"title": "x", "ref": q["ref"]} for q in qs]})
    # підписаний запит Strike → SPILKA
    body = json.dumps({"unit_id": "02"}).encode()
    r = client.post("/api/strike-link/questions", content=body,
                    headers={**strike.headers("POST", "/api/strike-link/questions", body), "Content-Type": "application/json"})
    assert r.status_code == 200 and any(x["ref"] == q["ref"] for x in r.json()["items"])
    # профком передає профбюро ФЕУП
    body = json.dumps({"ref": q["ref"], "actor": {"name": "Іван СУШКОВ", "email": "comitee@pposoneu.org"}}).encode()
    r = client.post("/api/strike-link/questions/delegate", content=body,
                    headers={**strike.headers("POST", "/api/strike-link/questions/delegate", body),
                             "Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["unit_id"] == "11-feup"
    _wait(strike_on, "/strike/api/broadcast", 2)
    b2 = [c for c in strike_on if c["path"] == "/strike/api/broadcast"][-1]
    assert b2["meta"]["units"] == ["11-feup"] and "Іван СУШКОВ" in b2["meta"]["note"]
    assert applications.status(a["id"])["status"] == "delegated"
    assert not [x for x in applications.questions("02") if x["ref"] == q["ref"]]
    q2 = [x for x in applications.questions("11-feup") if x["ref"] == q["ref"]][0]
    assert not q2["delegable"]
    # засідання профбюро: питання з посиланням → протокол; «Ухвалили» → рішення у відмітці
    meta = {"meeting_id": "m-app", "unit": {"unit_id": "11-feup", "name": "Профбюро ФЕУП"}, "held_on": "2026-12-03",
            "agenda": [{"title": q2["title"], "speaker": "", "ref": q2["ref"]}], "attendance": [], "members": [],
            "chair": [], "secretary": []}
    pr = strike.meeting_protocol(meta, {})
    pid = pr["id"]
    assert applications._row(a["id"])["status"] == "considered"
    p = docs.get(pid)
    assert p["values"]["questions"][0]["ref"] == q2["ref"]
    qq = dict(p["values"]["questions"][0], decided=["Прийняти Олену ПЕТРЕНКО до членів Профспілки."], za="5", proty="0")
    docs.update(pid, {"questions": [qq], "doc_date": "2026-12-03"}, "test")
    docs.register(pid, "test", manual_number="16")
    num = docs.get(pid)["reg_number"]
    assert applications.on_protocol_signed(pid, "test") == 1
    st = applications.status(a["id"])
    assert st["status"] == "approved" and st["protocol"]["number"] == num and st["protocol"]["date"] == "2026-12-03"
    txt = _docx_text(a["doc_id"])
    assert "розглянуто профспілковим бюро ФЕУП, протокол від «03» грудня 2026 р." in txt, txt[-400:]
    assert members.get(mid)["status"] == "member"
    assert docs.get(a["doc_id"])["status"] in ("signed", "archived")
    assert db.q1("SELECT COUNT(*) n FROM bot_docs WHERE member_id=?", mid)["n"] >= 1


def test_unsigned_scan_needs_fix_then_allowed(client, strike_on):
    from corp import applications, docs
    mid, uid = _member("Коваль Ірина Петрівна")
    jpg = b"\xff\xd8\xff\xe0" + b"0" * 80
    res = _submit(uid, [_file("zayava_vstup", "заява.jpg", jpg)])
    st = applications.status(res["application_id"], uid)
    assert st["status"] == "needs_fix" and "КЕП" in st["problems"][0]
    with pytest.raises(applications.AppError):
        applications.status(res["application_id"], "чужий")
    res2 = _submit(uid, [_file("zayava_vstup", "заява.jpg", jpg)], allow_unsigned=True)
    assert res2["application_id"] != res["application_id"]
    assert applications._row(res["application_id"])["status"] == "superseded"
    st2 = applications.status(res2["application_id"], uid)
    assert st2["status"] == "registered" and any("без КЕП" in w for w in st2["warnings"])
    d = docs.get(applications._row(res2["application_id"])["doc_id"])
    assert [s for s in d["signatures"] if s["role"] == "applicant"][0]["status"] == "pending"
    # повторне подання, поки заява на розгляді, — та сама заява
    assert _submit(uid, [_file("zayava_vstup", "заява.jpg", jpg)])["duplicate"] is True
    # рішення вносить Голова вручну
    out = applications.decide(res2["application_id"], "rejected", "17", "2026-12-04", "comitee@pposoneu.org")
    assert out["status"] == "rejected" and out["protocol"]["number"] == "17"
    from corp import members
    assert members.get(mid)["status"] == "rejected"
    assert "розглянуто профспілковим комітетом, протокол від «04» грудня 2026 р." in _docx_text(d["id"])


def test_other_person_signature_and_detached_issued(client, strike_on):
    from corp import applications
    _mid, uid = _member("Шевчук Андрій Олегович")
    cert, key = kepfix.make_cert(cn="Коваленко Петро Іванович", surname="Коваленко", given="Петро Іванович", tax="1111111111")
    res = _submit(uid, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])
    st = applications.status(res["application_id"], uid)
    assert st["status"] == "needs_fix" and "іншої особи" in st["problems"][0]
    cert, key = kepfix.make_cert(cn="Шевчук Андрій Олегович", surname="Шевчук", given="Андрій Олегович")
    # формати, які не підходять для архіву: окремий .p7s, ASiC-E, PAdES нижчих рівнів
    for name, data, want in (("заява.pdf.p7s", kepfix.cms(PDF, cert, key, detached=True), "PAdES-B-LTA"),
                             ("заява.asice", kepfix.asice("заява.pdf", PDF, cert, key), "PAdES-B-LTA"),
                             ("заява.pdf", kepfix.pades_lta(PDF, cert, key, level="B-B"), "PAdES-B-B"),
                             ("заява.pdf", kepfix.pades_lta(PDF, cert, key, level="B-LT"), "PAdES-B-LT")):
        res = _submit(uid, [_file("zayava_vstup", name, data)])
        st = applications.status(res["application_id"], uid)
        assert st["status"] == "needs_fix" and want in st["problems"][0] and "B-LTA" in st["problems"][0], (name, st)
    # PAdES-B-LTA на заяву, яку видав бот: початок підписаного PDF = виданий PDF
    applications.record_issued(uid, "zayava_vstup", PDF)
    res = _submit(uid, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])
    st = applications.status(res["application_id"], uid)
    assert st["status"] == "registered", st
    chk = json.loads(applications._row(res["application_id"])["check_json"])
    assert chk["signer"]["binding"] == "issued" and chk["signer"]["format"].startswith("PAdES-B-LTA")


def test_name_match_and_classify():
    from corp import applications as ap
    s = {"name": "Петренко Олена Іванівна", "surname": "Петренко", "given": "Олена Іванівна"}
    assert ap.name_match("Олена ПЕТРЕНКО", s) == "exact"
    assert ap.name_match("Петренко Олена", s) == "exact"
    assert ap.name_match("Петренко Ольга", s) == "partial"
    assert ap.name_match("Коваль Ірина", s) == "mismatch"
    assert ap.classify({"decided": ["Прийняти Олену ПЕТРЕНКО до членів Профспілки"]}) == "approved"
    assert ap.classify({"decided": ["Відмовити у прийнятті до Профспілки"]}) == "rejected"
    assert ap.classify({"decided": ["Не приймати до членів Профспілки"]}) == "rejected"
    assert ap.classify({"decided": ["Повернутися до питання пізніше"]}) is None
    assert ap.classify({"decided": []}) is None


def test_bot_link_ops(client, strike_on):
    from corp import bot_link
    _mid, uid = _member("Мельник Софія Андріївна")
    cert, key = kepfix.make_cert(cn="Мельник Софія Андріївна", surname="Мельник", given="Софія Андріївна")
    data = kepfix.pades_lta(PDF, cert, key)
    res = bot_link._payload({"op": "application_submit", "member_id": uid, "actor": "test",
                             "files": [_file("zayava_vstup", "заява.pdf", data)]})
    assert res["status"] == "checking"
    end = time.time() + 10
    st = {}
    while time.time() < end:
        st = bot_link._payload({"op": "application_status", "member_id": uid, "application_id": res["application_id"]})
        if st.get("status") != "checking":
            break
        time.sleep(0.1)
    assert st["status"] == "registered", st
    assert bot_link._payload({"op": "application_status", "member_id": "x", "application_id": res["application_id"]})["error"]
    assert "error" in bot_link._payload({"op": "application_submit", "member_id": uid, "files": []})


def test_api_for_spilka_ui(client, strike_on):
    from conftest import DIRECTOR, EDITOR, GUEST
    _mid, uid = _member("Бондар Марта Ігорівна")
    cert, key = kepfix.make_cert(cn="Бондар Марта Ігорівна", surname="Бондар", given="Марта Ігорівна")
    aid = _submit(uid, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])["application_id"]
    r = client.get("/api/applications?status=open", headers=DIRECTOR).json()
    a = [x for x in r["items"] if x["id"] == aid][0]
    assert r["can_decide"] and a["status"] == "registered" and a["posted"] and a["files"] and a["check"]
    assert client.get("/api/applications", headers=EDITOR).status_code == 200
    assert client.get("/api/applications", headers=GUEST).status_code == 403
    f = a["files"][0]["id"]
    assert client.get(f"/api/applications/{aid}/files/{f}", headers=EDITOR).status_code == 403
    assert client.get(f"/api/applications/{aid}/files/{f}", headers=DIRECTOR).content[:4] == b"%PDF"
    body = {"decision": "approved", "protocol_number": "", "protocol_date": ""}
    assert client.post(f"/api/applications/{aid}/decide", json=body, headers=DIRECTOR).status_code == 400
    assert client.post(f"/api/applications/{aid}/decide", json={**body, "protocol_number": "18", "protocol_date": "2026-12-05"},
                       headers=EDITOR).status_code == 403
    r = client.post(f"/api/applications/{aid}/decide", json={**body, "protocol_number": "18", "protocol_date": "2026-12-05"},
                    headers=DIRECTOR)
    assert r.status_code == 200 and r.json()["status"] == "approved"


def test_bot_links_editable(client):
    from conftest import DIRECTOR, EDITOR
    from corp import bot_link
    r = client.get("/api/profbot", headers=DIRECTOR).json()
    assert r["links_default"] and any(l["url"] == "https://id.gov.ua/sign" for l in r["links"])
    items = bot_link._payload({"op": "content_list", "kind": "links"})["items"]
    assert items and {"group", "title", "url", "order"} <= set(items[0])
    bad = {"items": [{"group": "ППОС", "title": "Сайт", "url": "javascript:alert(1)"}]}
    assert client.put("/api/profbot/links", json=bad, headers=DIRECTOR).status_code == 400
    assert client.put("/api/profbot/links", json={"items": []}, headers=EDITOR).status_code == 403
    ok = {"items": [{"group": "ППОС ОНЕУ", "title": "📣 Телеграм-канал", "url": "https://t.me/pposoneu", "order": 5},
                    {"group": "ППОС ОНЕУ", "title": "Прихований", "url": "https://example.com", "active": False}]}
    r = client.put("/api/profbot/links", json=ok, headers=DIRECTOR)
    assert r.status_code == 200 and len(r.json()["links"]) == 2
    items = bot_link._payload({"op": "content_list", "kind": "links"})["items"]
    assert [i["title"] for i in items] == ["📣 Телеграм-канал"]
    r = client.delete("/api/profbot/links", headers=DIRECTOR).json()
    assert any(l["url"] == "https://czo.gov.ua/verify" for l in r["links"])


def test_kep_check_for_bot(client):
    """op kep_check: бот перевіряє формат заяв на вихід / про стипендію одразу під час надсилання."""
    from corp import bot_link
    import base64
    cert, key = kepfix.make_cert()
    def chk(name, data):
        return bot_link._payload({"op": "kep_check", "filename": name, "content_b64": base64.b64encode(data).decode()})
    r = chk("заява.pdf", kepfix.pades_lta(PDF, cert, key))
    assert r["ok"] and r["level"] == "B-LTA" and not r["problem"]
    for name, data in (("заява.pdf.p7s", kepfix.cms(PDF, cert, key, detached=True)),
                       ("заява.pdf", kepfix.pades_lta(PDF, cert, key, level="B-T"))):
        r = chk(name, data)
        assert not r["ok"] and "PAdES-B-LTA" in r["problem"], (name, r)
    r = chk("скан.jpg", b"\xff\xd8\xff\xe0 not a signature")
    assert not r["ok"] and r["unsigned"] and not r["problem"]


@pytest.fixture()
def review_reset():
    from corp import db
    yield
    db.kv_set("applications_review", None)


def test_emergency_telegram_review(client, strike_on, review_reset):
    """Екстрений режим: заява після перевірки й реєстрації йде не в Strike, а в Telegram-групу розгляду заяв (profBOT);
    рішення з групи — «Прийняти» (реєстр «член», архів) або «Повернути на доопрацювання» (needs_fix, документ анульовано)."""
    from conftest import DIRECTOR, EDITOR
    from corp import applications, bot_link, docs, members
    assert client.put("/api/applications/review-mode", json={"channel": "telegram"}, headers=EDITOR).status_code == 403
    assert client.put("/api/applications/review-mode", json={"channel": "x"}, headers=DIRECTOR).status_code == 400
    r = client.put("/api/applications/review-mode", json={"channel": "telegram", "reason": "Strike ще не впроваджено"},
                   headers=DIRECTOR).json()
    assert r["channel"] == "telegram" and r["reason"] == "Strike ще не впроваджено" and r["changed_by"]
    assert client.get("/api/applications", headers=DIRECTOR).json()["review"]["channel"] == "telegram"
    sent = len([c for c in strike_on if c["path"] == "/strike/api/broadcast"])
    ids = []
    for name, sur, giv in (("Коваль Ірина Петрівна", "Коваль", "Ірина Петрівна"),
                           ("Мельник Тарас Олегович", "Мельник", "Тарас Олегович")):
        mid, uid = _member(name)
        cert, key = kepfix.make_cert(cn=name, surname=sur, given=giv)
        aid = _submit(uid, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])["application_id"]
        assert applications.status(aid)["status"] == "registered"
        ids.append((aid, mid, uid))
    time.sleep(0.2)
    assert len([c for c in strike_on if c["path"] == "/strike/api/broadcast"]) == sent      # у Strike — нічого
    assert not [q for q in applications.questions("02") if q["ref"] in {f"app:{i}" for i, _m, _u in ids}]
    with pytest.raises(applications.AppError):
        applications._post(ids[0][0])
    # profBOT забирає заяви для Telegram-групи: реєстрований PDF + оригінал заявника, підсумок перевірки
    q = bot_link._payload({"op": "application_review_queue", "limit": 5})
    assert q["channel"] == "telegram"
    got = {it["application_id"]: it for it in q["items"]}
    assert {i for i, _m, _u in ids} <= set(got)
    it = got[ids[0][0]]
    assert it["fio"] == "Коваль Ірина Петрівна" and it["faculty"] == "ФЕУП" and it["group"] == "38П"
    assert it["reg_number"].endswith("-З") and any("КЕП" in l for l in it["check"])
    assert len(it["files"]) == 2 and it["files"][0]["name"].startswith("Заява № ")
    for f in it["files"]:
        assert hashlib.sha256(base64.b64decode(f["content_b64"])).hexdigest() == f["sha256"]
    for aid, _m, _u in ids:
        bot_link._payload({"op": "application_review_posted", "application_id": aid, "chat": "-1001", "actor": "test"})
    q = bot_link._payload({"op": "application_review_queue", "limit": 5})
    assert not {i for i, _m, _u in ids} & {x["application_id"] for x in q["items"]}
    lst = {a["id"]: a for a in client.get("/api/applications?status=open", headers=DIRECTOR).json()["items"]}
    assert lst[ids[0][0]]["tg_posted"]
    # «✅ Прийняти»
    aid, mid, uid = ids[0]
    st = bot_link._payload({"op": "application_review_decide", "application_id": aid, "decision": "approved",
                            "actor": "Олег Адмін"})
    assert st["status"] == "approved" and "Telegram-група" in st["decided_by"] and "Олег Адмін" in st["decided_by"]
    assert members._row(mid)["status"] == "member"
    again = bot_link._payload({"op": "application_review_decide", "application_id": aid, "decision": "returned",
                               "actor": "Інший"})
    assert "розглянуто" in again["error"]
    # «❌ Повернути на доопрацювання»
    aid2, mid2, uid2 = ids[1]
    st = bot_link._payload({"op": "application_review_decide", "application_id": aid2, "decision": "returned",
                            "actor": "Олег Адмін"})
    assert st["status"] == "needs_fix" and st["returned"] and "підписано некоректно" in st["problems"][0]
    assert "Олег Адмін" in st["decided_by"] and "Олег" not in st["problems"][0]
    assert docs.get(applications._row(aid2)["doc_id"])["status"] == "void"
    assert members._row(mid2)["status"] == "applied"
    assert applications.status(aid2, uid2)["review_channel"] == "telegram"
    # повернення до Strike: кнопки Telegram-групи більше не діють
    client.put("/api/applications/review-mode", json={"channel": "strike"}, headers=DIRECTOR)
    assert bot_link._payload({"op": "application_review_queue"})["items"] == []
    _m3, uid3 = _member("Шевчук Анна Сергіївна")
    cert, key = kepfix.make_cert(cn="Шевчук Анна Сергіївна", surname="Шевчук", given="Анна Сергіївна")
    aid3 = _submit(uid3, [_file("zayava_vstup", "заява.pdf", kepfix.pades_lta(PDF, cert, key))])["application_id"]
    assert applications._row(aid3)["posted_at"]                                            # знову в Strike
    assert "Екстрений режим вимкнено" in bot_link._payload(
        {"op": "application_review_decide", "application_id": aid3, "decision": "approved", "actor": "x"})["error"]
