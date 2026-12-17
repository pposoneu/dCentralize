"""Три рівні доступу: Голова (усе), профком (усе, крім налаштувань), гість (власні документи, підпис — члену профкому
або на вказаний вручну e-mail)."""
from urllib.parse import quote

import kepfix
from conftest import DIRECTOR, GUEST, GUEST2, MEMBER

APPLICANT = {"role:applicant": "Петро СТУДЕНТ", "applicant_group": "38П", "applicant_faculty": "ФЕУП",
             "applicant_phone": "0671234567", "applicant_email": "student@example.com"}


def test_levels(client):
    st = {n: client.get("/api/status", headers=h).json() for n, h in (("d", DIRECTOR), ("m", MEMBER), ("g", GUEST))}
    assert [st[n]["user"]["role"] for n in "dmg"] == ["director", "member", "guest"]
    assert st["g"]["access"]["label"] == "Гість" and st["m"]["access"]["name"] == "повний доступ без налаштувань"
    # обліковий запис у групі профкому — рівень «Профком», навіть якщо e-mail немає в «Налаштуваннях ППОС»
    h = {**GUEST2, "X-Corp-User-Group-Names": quote("ППОС · Профспілковий комітет,Інша група")}
    assert client.get("/api/status", headers=h).json()["user"]["role"] == "member"
    # новий член профкому в «Налаштуваннях ППОС» — одразу рівень «Профком»
    from corp import access
    assert access.level("new.member@pposoneu.org") == "guest"
    client.post("/api/settings/people", json={"position": "Заступник Голови", "name": "нова особа",
                                              "email": "new.member@pposoneu.org"}, headers=DIRECTOR)
    assert access.level("new.member@pposoneu.org") == "member"
    assert access.level("NEW.member@pposoneu.org") == "member" and access.level("comitee@pposoneu.org") == "director"
    assert access.uid_for("student@example.com") == 41      # для доступу до архіву після підписання


def test_settings_and_configuration_only_for_director(client):
    full = client.get("/api/settings", headers=DIRECTOR).json()
    assert "mail" in full and not full.get("limited")
    for h in (MEMBER, GUEST):
        s = client.get("/api/settings", headers=h).json()
        assert s["limited"] and "mail" not in s and "mail_accounts" not in s and s["units"] and s["people"]
        assert client.put("/api/settings/people", json={"legal_director": {"name": "Х"}}, headers=h).status_code == 403
        assert client.put("/api/settings/units", json={}, headers=h).status_code == 403
        assert client.post("/api/blanks/16/template", headers=h, files={"file": ("x.docx", b"x")}).status_code == 403
        assert client.post("/api/instruction", headers=h, files={"file": ("x.pdf", b"%PDF-1.4")}).status_code == 403
        assert client.put("/api/assistant/kb", json={"text": "x"}, headers=h).status_code == 403
        assert client.post("/api/maindocs/reconcile", headers=h).status_code == 403
        assert client.get("/api/audit", headers=h).status_code == 403
        assert client.get("/api/access", headers=h).status_code == 403
    a = client.get("/api/access", headers=DIRECTOR).json()
    assert "events@pposoneu.org" in a["member_emails"] and "comitee@pposoneu.org" not in a["member_emails"]
    assert client.get("/api/access/members").status_code == 401
    assert "zahyst@pposoneu.org" in client.get("/api/access/members", headers={"X-Corp-Secret": "test-secret"}).json()["member_emails"]


def test_member_has_full_document_access(client):
    d = client.post("/api/docs", json={"blank": "11"}, headers=DIRECTOR).json()
    assert client.get(f"/api/docs/{d['id']}", headers=MEMBER).status_code == 200
    assert client.patch(f"/api/docs/{d['id']}", json={"changes": {"f1": "про план"}}, headers=MEMBER).status_code == 200
    assert client.get("/api/registry", headers=MEMBER).status_code == 200
    r = client.post(f"/api/docs/{d['id']}/register", json={"manual_number": "77/2026"}, headers=MEMBER)
    assert r.status_code == 200 and r.json()["reg_number"] == "77/2026"
    assert client.post(f"/api/docs/{d['id']}/void", json={"reason": "дубль"}, headers=MEMBER).status_code == 200
    assert client.get("/api/assistant/kb", headers=MEMBER).status_code == 200


def test_guest_documents_are_private(client):
    r = client.post("/api/docs", json={"blank": "39"}, headers=GUEST)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["created_by"] == "student@example.com"
    assert client.patch(f"/api/docs/{doc['id']}", json={"changes": APPLICANT}, headers=GUEST).status_code == 200
    # інший гість не бачить і не змінює; профком і Голова — бачать
    for path in ("", "/signers", "/preview.png"):
        assert client.get(f"/api/docs/{doc['id']}{path}", headers=GUEST2).status_code == 403
    assert client.patch(f"/api/docs/{doc['id']}", json={"changes": {"f1": "x"}}, headers=GUEST2).status_code == 403
    assert client.delete(f"/api/docs/{doc['id']}", headers=GUEST2).status_code == 403
    assert client.get(f"/api/docs/{doc['id']}", headers=MEMBER).status_code == 200
    # гість бачить у списку лише власні документи, і чужі не потрапляють у «пов'язані»
    other = client.post("/api/docs", json={"blank": "16"}, headers=DIRECTOR).json()
    ids = [x["id"] for x in client.get("/api/docs", headers=GUEST).json()["documents"]]
    assert doc["id"] in ids and other["id"] not in ids
    assert other["id"] not in [x["id"] for x in client.get("/api/related?kind=protocol", headers=GUEST).json()["documents"]]
    assert client.post("/api/docs", json={"blank": "18", "attach_to": other["id"]}, headers=GUEST).status_code == 403
    # журнали, фінанси VNESOK і ручне архівування — лише профком
    assert client.get("/api/registry", headers=GUEST).status_code == 403
    assert client.post("/api/docs", json={"blank": "45"}, headers=GUEST).status_code == 403
    assert client.get("/api/finance/vnesok?kind=zvit", headers=GUEST).status_code == 403
    assert client.post(f"/api/docs/{doc['id']}/archive", headers=GUEST).status_code == 403
    assert client.post(f"/api/docs/{doc['id']}/register", json={}, headers=GUEST).status_code == 403
    reg = client.post("/api/docs", json={"blank": "5"}, headers=GUEST).json()
    assert client.post(f"/api/docs/{reg['id']}/fill-from", json={"source": "registry", "params": {}},
                       headers=GUEST).status_code == 403
    # перегляд і завантаження: бланки, Інструкція, основні документи
    assert client.get("/api/blanks/39/download", headers=GUEST).status_code == 200
    assert client.get("/api/instruction/pdf", headers=GUEST).headers["content-type"] == "application/pdf"
    assert client.get("/api/maindocs", headers=GUEST).json()["can_edit"] is False
    # рендер власного документа
    r = client.post(f"/api/docs/{doc['id']}/render", headers=GUEST)
    assert r.status_code == 200, r.text
    f = next(x for x in r.json()["files"] if x["fmt"] == "pdf")
    assert client.get(f"/api/docs/{doc['id']}/files/{f['id']}", headers=GUEST).status_code == 200
    assert client.get(f"/api/docs/{doc['id']}/files/{f['id']}", headers=GUEST2).status_code == 403


def test_guest_signing(client):
    from corp import db
    doc = client.post("/api/docs", json={"blank": "33"}, headers=GUEST).json()      # заява на вступ до Профспілки
    client.patch(f"/api/docs/{doc['id']}", json={"changes": APPLICANT}, headers=GUEST)
    s = client.get(f"/api/docs/{doc['id']}/signers", headers=GUEST).json()
    assert s["guest"] is True
    prop = {x["email"]: x for x in s["proposed"]}
    # сам заявник і член профкому, якого стосується заява (адресат — Голова Профспілки)
    assert list(prop) == ["student@example.com", "comitee@pposoneu.org"]
    assert prop["comitee@pposoneu.org"]["role"] == "director"
    # підміна посади запропонованого підписанта не діє; e-mail, вказаний вручну, — «зовнішній» підписант
    body = {"signers": [{"email": "student@example.com", "position": "Заявник"},
                        {"email": "comitee@pposoneu.org", "role": "director", "position": "Будь-хто"},
                        {"email": "Friend@Example.com", "role": "director", "position": "Голова Профспілки", "name": "Друг"}]}
    sig = client.put(f"/api/docs/{doc['id']}/signers", json=body, headers=GUEST).json()["signatures"]
    assert [x["email"] for x in sig] == ["student@example.com", "comitee@pposoneu.org", "friend@example.com"]
    assert sig[1]["position"] != "Будь-хто" and sig[1]["role"] == "director"
    assert sig[2]["role"] == "external" and all(x["method"] == "email" for x in sig)
    too_many = {"signers": [{"email": f"p{i}@example.com"} for i in range(6)]}
    assert client.put(f"/api/docs/{doc['id']}/signers", json=too_many, headers=GUEST).status_code == 400
    r = client.post(f"/api/docs/{doc['id']}/sign", headers=GUEST)
    assert r.status_code == 200, r.text
    d = client.get(f"/api/docs/{doc['id']}", headers=GUEST).json()
    assert d["status"] == "signing" and d["reg_number"]
    # гість завантажує лише власний підпис; позначка «власноруч» — лише профком
    other = next(x for x in d["signatures"] if x["email"] == "comitee@pposoneu.org")
    mine = next(x for x in d["signatures"] if x["email"] == "student@example.com")
    from corp import docs
    cert, key = kepfix.make_cert(cn="Студент Петро Іванович", surname="Студент", given="Петро Іванович", tax="3333333333")
    f = {"file": ("s.pdf", kepfix.pades_lta(docs.signing_pdf(doc["id"])[0], cert, key), "application/pdf")}
    assert client.post(f"/api/docs/{doc['id']}/signatures/{other['id']}/upload", files=f, headers=GUEST).status_code == 403
    assert client.post(f"/api/docs/{doc['id']}/signatures/{mine['id']}/upload", files=f, headers=GUEST).status_code == 200
    assert client.post(f"/api/docs/{doc['id']}/signatures/{other['id']}/paper", json={}, headers=GUEST).status_code == 403
    assert client.post(f"/api/docs/{doc['id']}/signatures/{other['id']}/paper", json={}, headers=MEMBER).status_code == 200
    assert client.get(f"/api/docs/{doc['id']}", headers=GUEST).json()["status"] == "partially_signed"
    ext = next(x for x in d["signatures"] if x["role"] == "external")
    assert client.post(f"/api/docs/{doc['id']}/signatures/{ext['id']}/paper", json={}, headers=MEMBER).status_code == 200
    assert client.get(f"/api/docs/{doc['id']}", headers=GUEST).json()["status"] == "signed"
    assert db.q1("SELECT COUNT(*) n FROM signatures WHERE doc_id=? AND role='external'", doc["id"])["n"] == 1


def test_guest_default_signers_and_unit_addressee(client):
    # заява про вступ до складу комісії: адресат — голова обраної комісії (КМЗ → events@)
    doc = client.post("/api/docs", json={"blank": "34", "unit": "06"}, headers=GUEST).json()
    prop = client.get(f"/api/docs/{doc['id']}/signers", headers=GUEST).json()["proposed"]
    assert [p["email"] for p in prop] == ["student@example.com", "events@pposoneu.org"]
    # службова записка без адресата-посадовця — голова підрозділу або Голова
    doc = client.post("/api/docs", json={"blank": "23"}, headers=GUEST).json()
    prop = client.get(f"/api/docs/{doc['id']}/signers", headers=GUEST).json()["proposed"]
    assert prop[0]["email"] == "student@example.com" and prop[-1]["email"] == "comitee@pposoneu.org"


def test_assistant_respects_levels(client):
    d = client.post("/api/docs", json={"blank": "11"}, headers=DIRECTOR).json()
    client.patch(f"/api/docs/{d['id']}", json={"changes": {"f1": "затвердження кошторису фестивалю квітнева веселка",
                                                           "g1": ["Затвердити кошторис фестивалю «Квітнева веселка»."]}},
                 headers=DIRECTOR)
    q = {"message": "Коли ухвалили рішення про фестиваль квітнева веселка?"}
    m = client.post("/api/assistant/chat", json=q, headers=MEMBER).json()["message"]
    assert any(s["type"] == "doc" for s in m["sources"])
    m = client.post("/api/assistant/chat", json=q, headers=GUEST).json()["message"]
    assert not any(s["type"] in ("doc", "registry", "kb") for s in m["sources"])
    ov = client.get("/api/assistant", headers=GUEST).json()
    assert ov["kb"]["visible"] is False and client.get("/api/assistant/kb", headers=GUEST).status_code == 403


def test_archive_opens_signed_document_to_its_author(client, monkeypatch):
    from corp import archive, db, paperless
    doc = client.post("/api/docs", json={"blank": "33"}, headers=GUEST).json()
    client.patch(f"/api/docs/{doc['id']}", json={"changes": APPLICANT}, headers=GUEST)
    db.ex("UPDATE docs SET status='signed' WHERE id=?", doc["id"])
    granted = []
    monkeypatch.setattr(paperless, "configured", lambda: True)
    monkeypatch.setattr(paperless, "upload", lambda *a, **k: 555)
    monkeypatch.setattr(paperless, "add_note", lambda *a, **k: None)
    monkeypatch.setattr(paperless, "grant_view", lambda pid, ids: granted.append((pid, ids)))
    assert archive.archive(doc["id"], "system") == {"paperless_id": 555}
    assert granted == [(555, [41])]


def test_guest_application_prefilled_from_account(client):
    d = client.post("/api/docs", json={"blank": "33"}, headers=GUEST).json()
    assert d["values"]["role:applicant"] == "Петро СТУДЕНТ" and d["values"]["applicant_email"] == "student@example.com"
    m = client.post("/api/docs", json={"blank": "33"}, headers=MEMBER).json()   # профком складає заяви від імені студентів
    assert not m["values"].get("role:applicant") and not m["values"].get("applicant_email")


def test_guest_daily_sign_limit(client, monkeypatch):
    from corp import config, db
    monkeypatch.setattr(config.settings, "guest_sign_per_day", 1)
    db.ex("DELETE FROM audit WHERE actor='other@example.com'")
    ids = []
    for _ in range(2):
        d = client.post("/api/docs", json={"blank": "33"}, headers=GUEST2).json()
        client.patch(f"/api/docs/{d['id']}", json={"changes": {**APPLICANT, "applicant_email": "other@example.com"}}, headers=GUEST2)
        ids.append(d["id"])
    assert client.post(f"/api/docs/{ids[0]}/sign", headers=GUEST2).status_code == 200
    r = client.post(f"/api/docs/{ids[1]}/sign", headers=GUEST2)
    assert r.status_code == 429 and "за добу" in r.json()["detail"]
    assert client.post(f"/api/docs/{ids[1]}/sign", headers=MEMBER).status_code == 200      # профкому обмеження немає


def test_internal_routes_not_reachable_through_user_proxy(client):
    """Проксі Paperless додає секрет і дані користувача до кожного запиту — службові маршрути таких запитів не приймають."""
    for h in (GUEST, MEMBER, DIRECTOR):
        assert client.post("/api/paperless/token", json={"token": "x"}, headers=h).status_code == 403
        assert client.post("/api/hooks/consumed", json={"document_id": 1}, headers=h).status_code == 403
        assert client.get("/api/access/members", headers=h).status_code == 403
    assert client.post("/api/paperless/token", json={"token": ""}, headers={"X-Corp-Secret": "test-secret"}).status_code == 200
