"""Strike: довідник для акаунтів і кімнат, підписання в особистих повідомленнях, розсилка, протоколи засідань."""
import hashlib
import json

import pytest

import kepfix
from conftest import DIRECTOR, EDITOR, GUEST

SECRET = "s" * 40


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
        if path == "/strike/api/sign/requests":
            if meta["email"] == "noaccount@example.com":
                e = strike.StrikeError("У noaccount немає акаунта Strike")
                e.status = 404
                raise e
            return {"request_id": f"{meta['doc_id']}:{meta['sig_id']}", "room_id": "!dm:strike.test", "event_id": "$e"}
        if path == "/strike/api/broadcast/targets":
            return [{"unit_id": "02", "name": "Профспілковий комітет", "short": "Профком", "room_id": "!pk"},
                    {"unit_id": "06", "name": "Комісія масових заходів", "short": "КМЗ", "room_id": "!kmz"}]
        if path == "/strike/api/broadcast":
            return {"sent": 2, "total": 2, "results": [{"unit_id": "02", "short": "Профком", "ok": True},
                                                        {"unit_id": "06", "short": "КМЗ", "ok": True}]}
        if path == "/strike/api/sync":
            return {"created": [], "units_created": [], "units_updated": [], "deactivated": ["old@pposoneu.org"],
                    "handed_over": [{"email": "finance@pposoneu.org", "user_id": "@finance:s", "old_name": "Ольга МУСІЄНКО",
                                     "new_name": "Петро КОВАЛЕНКО"}],
                    "replaced": [{"position": "Голова комісії масових заходів", "old_email": "old@pposoneu.org",
                                  "old_name": "Ольга ДАНИЛКО", "new_email": "petro@pposoneu.org", "new_name": "Петро ШЕВЧУК"}]}
        if path == "/strike/api/accounts/regenerate":
            return {"results": [{"email": e, "status": "created"} for e in body["emails"]], "credentials": {}}
        if path == "/strike/api/status":
            return {"accounts": [], "units": [], "outbox": []}
        if path == "/strike/api/notify":
            known = [t for t in body["to"] if not t.startswith("noaccount")]
            if not known:
                e = strike.StrikeError("Жоден адресат не має активного акаунта Strike")
                e.status = 404
                raise e
            return {"sent": [{"to": t, "user_id": "@" + t.split("@")[0] + ":s"} for t in known],
                    "unknown": [t for t in body["to"] if t not in known]}
        return {}

    monkeypatch.setattr(strike, "_http", fake_http)
    return calls


def signed(method, path, body=b""):
    from corp import strike
    return strike.headers(method, path, body)


def test_directory_officials_and_units(client, strike_on):
    from corp import strike
    client.put("/api/settings/people", json={"finance_director": {"name": "Ольга МУСІЄНКО", "email": "finance@pposoneu.org"},
                                             "unit_dir:05": {"name": "Петро КОВАЛЕНКО", "email": "zahyst@pposoneu.org"},
                                             "unit_secretary:05": {"name": "Анна ЛИСЕНКО", "email": "anna@pposoneu.org"}},
               headers=DIRECTOR)
    d = strike.directory()
    emails = {o["email"]: o for o in d["officials"]}
    assert d["head"]["email"] == "comitee@pposoneu.org"
    assert emails["comitee@pposoneu.org"]["name"]                     # Голова (ім'я з ЄДР)
    assert "Голова Профспілки" in emails["comitee@pposoneu.org"]["positions"]
    assert emails["finance@pposoneu.org"]["name"] == "Ольга МУСІЄНКО"
    # Головний секретар має ту саму скриньку, що й Голова — окремого акаунта немає, є попередження
    assert any("ГОРДІЄНКО" in w and "comitee@pposoneu.org" in w for w in d["spilka"]["warnings"])
    units = {u["id"]: u for u in d["units"]}
    assert units["02"]["kind"] == "profkom"
    roles = {m["email"]: m["role"] for m in units["02"]["members"]}
    assert roles["comitee@pposoneu.org"] == "chair" and roles["finance@pposoneu.org"] == "member"
    assert units["05"]["kind"] == "commission"
    assert {(m["email"], m["role"]) for m in units["05"]["members"]} == {("zahyst@pposoneu.org", "chair"),
                                                                       ("anna@pposoneu.org", "secretary")}
    assert "zahyst@pposoneu.org" in {m["email"] for m in units["02"]["members"]}   # голова постійної комісії — у профкомі
    assert units["06"]["members"][0]["title"].startswith("Голова комісії масових заходів")
    assert "01" not in units and "03" not in units                    # збори й Голова — без кімнат
    assert any(x["code"] == "13" for x in d["spilka"]["units_without_people"])


def test_new_commission_members_and_tabs(client, strike_on):
    from corp import strike
    r = client.post("/api/settings/units", json={"code": "13-rg1", "nom": "робоча група з цифровізації",
                                                 "gen": "робочої групи з цифровізації", "short": "РГ цифровізації",
                                                 "kind": "working_group", "valid_until": "2027-06-30"}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    assert r.json()["units"]["13-rg1"]["kind"] == "working_group"
    bad = client.post("/api/settings/units", json={"code": "14", "nom": "x", "gen": "x", "kind": "party"}, headers=DIRECTOR)
    assert bad.status_code == 400
    client.put("/api/settings/people", json={"unit_dir:13-rg1": {"name": "Іван ПЕТРЕНКО", "email": "ivan.p@pposoneu.org"}},
               headers=DIRECTOR)
    r = client.put("/api/settings/units/13-rg1/members", json={"members": [{"name": "Марія ІВАНЕНКО", "email": "maria@pposoneu.org"},
                                                                         {"name": "", "email": ""}]}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    assert r.json()["members"] == [{"name": "Марія ІВАНЕНКО", "email": "maria@pposoneu.org", "note": ""}]
    assert client.put("/api/settings/units/13-rg1/members", json={"members": [{"name": "марія", "email": "m@x.org"}]},
                      headers=DIRECTOR).status_code == 400
    assert client.get("/api/settings/units/13-rg1/members", headers=EDITOR).status_code == 403
    u = {x["id"]: x for x in strike.directory()["units"]}["13-rg1"]
    assert u["kind"] == "working_group" and u["valid_until"] == "2027-06-30"
    assert {(m["email"], m["role"]) for m in u["members"]} == {("ivan.p@pposoneu.org", "chair"), ("maria@pposoneu.org", "member")}
    # видалення підрозділу — і кімнат у Strike
    r = client.delete("/api/settings/units/13-rg1", headers=DIRECTOR)
    assert r.status_code == 200, r.text
    assert any(c["method"] == "DELETE" and c["path"] == "/strike/api/units/13-rg1" for c in strike_on)
    assert "13-rg1" not in (strike.unit_members() or {})


def test_strike_settings_routes(client, strike_on):
    st = client.get("/api/strike/status", headers=DIRECTOR).json()
    assert st["configured"] and st["directory"]["officials"]
    assert client.get("/api/strike/status", headers=EDITOR).json().keys() == {"configured", "ok", "public_url"}
    assert client.get("/api/strike/status", headers=GUEST).status_code == 403
    r = client.post("/api/strike/accounts", json={"email": "finance@pposoneu.org"}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    call = next(c for c in strike_on if c["path"] == "/strike/api/accounts/regenerate")
    assert call["body"]["emails"] == ["finance@pposoneu.org"] and call["body"]["directory"]["officials"]
    assert client.post("/api/strike/accounts", json={"email": "nobody@pposoneu.org"}, headers=DIRECTOR).status_code == 502
    assert client.post("/api/strike/accounts", json={"email": "finance@pposoneu.org"}, headers=EDITOR).status_code == 403
    r = client.put("/api/strike/settings", json={"credentials_to_secretary": True}, headers=DIRECTOR)
    assert r.json() == {"credentials_to_secretary": True}


def test_link_auth(client, strike_on):
    path = "/api/strike-link/directory"
    assert client.get(path).status_code == 401
    h = signed("GET", path)
    r = client.get(path, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 1
    assert client.get(path, headers=h).status_code == 401                       # повтор того самого підпису
    assert client.get(path, headers={**signed("GET", path), "X-Corp-User-Email": "x@y"}).status_code == 403
    bad = signed("GET", "/api/strike-link/other")
    assert client.get(path, headers=bad).status_code == 401


def _send_for_signing(client, strike_on, email="finance@pposoneu.org"):
    from corp import db
    d = client.post("/api/docs", json={"blank": "33"}, headers=EDITOR).json()
    doc_id = d["id"]
    client.patch(f"/api/docs/{doc_id}", json={"changes": {"role:applicant": "Марія ІВАНЕНКО", "applicant_group": "38П",
                                                          "applicant_faculty": "ФЕУП", "applicant_phone": "0671234567",
                                                          "applicant_email": "maria@example.com"}}, headers=EDITOR)
    client.put(f"/api/docs/{doc_id}/signers", json={"signers": [
        {"role": "applicant", "name": "Марія ІВАНЕНКО", "email": "noaccount@example.com", "position": "Заявник"},
        {"role": "finance_director", "name": "Ольга МУСІЄНКО", "email": email, "position": "Головний бухгалтер"}]},
        headers=EDITOR)
    r = client.post(f"/api/docs/{doc_id}/sign", headers=EDITOR)
    assert r.status_code == 200, r.text
    sigs = {s["email"]: s for s in client.get(f"/api/docs/{doc_id}", headers=EDITOR).json()["signatures"]}
    return doc_id, sigs, r.json(), db


def _post_files(client, path, meta, files):
    m = dict(meta)
    m["files"] = {k: {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for k, (n, b) in files.items()}
    mb = json.dumps(m, ensure_ascii=False).encode()
    parts = {"meta": ("meta.json", mb, "application/json")}
    parts.update({k: (n, b, "application/octet-stream") for k, (n, b) in files.items()})
    return client.post(path, files=parts, headers=signed("POST", path, mb))


def test_sign_via_strike_dm(client, strike_on):
    doc_id, sigs, res, db = _send_for_signing(client, strike_on)
    reqs = [c for c in strike_on if c["path"] == "/strike/api/sign/requests"]
    assert {c["meta"]["email"] for c in reqs} == {"noaccount@example.com", "finance@pposoneu.org"}
    fin = next(c for c in reqs if c["meta"]["email"] == "finance@pposoneu.org")
    assert fin["files"]["file"][1].startswith(b"%PDF") and fin["meta"]["link"].startswith("http://localhost:8000/corp/sign/")
    assert fin["meta"]["title"] and fin["meta"]["number"]
    assert res["strike"] == ["Ольга МУСІЄНКО"]                      # без акаунта Strike — лише лист
    sig = sigs["finance@pposoneu.org"]
    path = f"/api/strike-link/signatures/{sig['id']}"
    meta = {"doc_id": doc_id, "sig_id": sig["id"], "email": "finance@pposoneu.org", "event_id": "$reply",
            "filename": "zayava.pdf"}
    cert, key = kepfix.make_cert(cn="Мусієнко Ольга Петрівна", surname="Мусієнко", given="Ольга Петрівна", tax="4444444444")
    signed_pdf = kepfix.pades_lta(fin["files"]["file"][1], cert, key)
    # чужий e-mail, неправильна контрольна сума, без підпису — відмова
    r = _post_files(client, path, {**meta, "email": "other@pposoneu.org"}, {"file": ("zayava.pdf", signed_pdf)})
    assert r.status_code == 400 and "іншій особі" in r.json()["detail"]
    m2 = dict(meta, files={"file": {"sha256": "0" * 64}})
    mb = json.dumps(m2).encode()
    r = client.post(path, files={"meta": ("meta.json", mb, "application/json"), "file": ("a.p7s", b"x", "application/octet-stream")},
                    headers=signed("POST", path, mb))
    assert r.status_code == 400
    # не той формат (окремий .p7s, PAdES-B-LT) або чужий КЕП — відмова з поясненням
    other_cert, other_key = kepfix.make_cert(cn="Коваленко Петро Іванович", surname="Коваленко", given="Петро Іванович")
    for name, data, want in (("zayava.pdf.p7s", kepfix.cms(fin["files"]["file"][1], cert, key, detached=True), "B-LTA"),
                             ("zayava.pdf", kepfix.pades_lta(fin["files"]["file"][1], cert, key, level="B-LT"), "B-LTA"),
                             ("zayava.pdf", kepfix.pades_lta(fin["files"]["file"][1], other_cert, other_key), "іншої особи"),
                             ("zayava.pdf", kepfix.pades_lta(b"%PDF-1.7 other", cert, key), "інший документ")):
        r = _post_files(client, path, dict(meta, filename=name), {"file": (name, data)})
        assert r.status_code == 400 and want in r.json()["detail"], (name, r.text)
    r = _post_files(client, path, meta, {"file": ("zayava.pdf", signed_pdf)})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["doc_status"] == "partially_signed" and out["waiting"] == ["Марія ІВАНЕНКО"]
    assert out["url"].endswith(f"/corp/blanky?doc={doc_id}")
    row = db.q1("SELECT * FROM signatures WHERE id=?", sig["id"])
    assert row["status"] == "signed" and row["signature_path"].endswith("zayava.pdf")
    assert db.q1("SELECT 1 FROM doc_files WHERE doc_id=? AND role='signature'", doc_id)
    assert db.q1("SELECT 1 FROM audit WHERE action='strike_signature' AND object=?", f"doc:{doc_id}")
    # повторно той самий підпис — відмова
    r = _post_files(client, path, meta, {"file": ("zayava.pdf", signed_pdf)})
    assert r.status_code == 400 and "вже отримано" in r.json()["detail"]
    # другий підписант — власноруч через сайт: Strike-запит закривається
    other = sigs["noaccount@example.com"]
    strike_on.clear()
    client.post(f"/api/docs/{doc_id}/signatures/{other['id']}/paper", json={"note": "власноруч"}, headers=DIRECTOR)
    import time
    for _ in range(50):
        if any(c["path"] == "/strike/api/sign/close" for c in strike_on):
            break
        time.sleep(0.02)
    close = next(c for c in strike_on if c["path"] == "/strike/api/sign/close")
    assert close["body"] == {"doc_id": doc_id, "sig_ids": [other["id"]], "reason": "paper", "note": ""}
    assert client.get(f"/api/docs/{doc_id}", headers=EDITOR).json()["status"] == "signed"


def test_sign_paper_and_reject_from_strike(client, strike_on):
    doc_id, sigs, _res, db = _send_for_signing(client, strike_on)
    sig = sigs["finance@pposoneu.org"]
    base = {"doc_id": doc_id, "sig_id": sig["id"], "email": "finance@pposoneu.org"}
    path = f"/api/strike-link/signatures/{sig['id']}/reject"
    body = json.dumps({**base, "comment": ""}).encode()
    r = client.post(path, content=body, headers={**signed("POST", path, body), "Content-Type": "application/json"})
    assert r.status_code == 400
    strike_on.clear()
    body = json.dumps({**base, "comment": "Виправте дату"}).encode()
    r = client.post(path, content=body, headers={**signed("POST", path, body), "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    assert r.json()["doc_status"] == "ready"
    row = db.q1("SELECT * FROM signatures WHERE id=?", sig["id"])
    assert row["status"] == "rejected" and row["comment"].startswith("Виправте дату")
    import time
    for _ in range(50):
        if any(c["path"] == "/strike/api/sign/close" for c in strike_on):
            break
        time.sleep(0.02)
    close = next(c for c in strike_on if c["path"] == "/strike/api/sign/close")
    assert sig["id"] not in close["body"]["sig_ids"] and close["body"]["reason"] == "rejected"   # той, хто повернув, — не дублюється
    # власноруч
    doc_id, sigs, _res, db = _send_for_signing(client, strike_on)
    sig = sigs["finance@pposoneu.org"]
    path = f"/api/strike-link/signatures/{sig['id']}/paper"
    body = json.dumps({"doc_id": doc_id, "sig_id": sig["id"], "email": "finance@pposoneu.org", "note": "власноруч"}).encode()
    r = client.post(path, content=body, headers={**signed("POST", path, body), "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    assert db.q1("SELECT method, status FROM signatures WHERE id=?", sig["id"])["method"] == "paper"


def test_broadcast_signed_document(client, strike_on):
    doc_id, sigs, _res, db = _send_for_signing(client, strike_on)
    r = client.post(f"/api/docs/{doc_id}/strike/broadcast", json={}, headers=EDITOR)
    assert r.status_code == 400 and "підписаний" in r.json()["detail"]          # ще не підписано
    for s in sigs.values():
        client.post(f"/api/docs/{doc_id}/signatures/{s['id']}/paper", json={"note": ""}, headers=DIRECTOR)
    info = client.get(f"/api/docs/{doc_id}/strike", headers=EDITOR).json()
    assert info["allowed"] and len(info["targets"]) == 2
    r = client.post(f"/api/docs/{doc_id}/strike/broadcast", json={"units": ["02", "06"], "note": "До відома"}, headers=EDITOR)
    assert r.status_code == 200, r.text
    assert r.json()["sent"] == 2
    call = next(c for c in strike_on if c["path"] == "/strike/api/broadcast")
    assert call["meta"]["units"] == ["02", "06"] and call["meta"]["note"].startswith("До відома")
    assert "Підписали:" in call["meta"]["note"] and call["files"]["file"][1].startswith(b"%PDF")
    assert client.get(f"/api/docs/{doc_id}/strike", headers=EDITOR).json()["history"][0]["sent"] == 2
    assert client.post(f"/api/docs/{doc_id}/strike/broadcast", json={}, headers=GUEST).status_code == 403


def test_meeting_protocol_from_strike(client, strike_on):
    from corp import db, docs
    meta = {"meeting_id": "m1", "unit": {"unit_id": "06", "kind": "commission", "name": "Комісія масових заходів"},
            "held_on": "2026-11-20", "started_at": "2026-11-20T18:00:00+02:00", "ended_at": "2026-11-20T18:40:00+02:00",
            "agenda": [{"title": "Про план заходів на грудень", "speaker": "Ольга ДАНИЛКО"}, {"title": "Різне"}],
            "chair": [{"name": "Ольга ДАНИЛКО", "email": "events@pposoneu.org"}],
            "secretary": [{"name": "Анна ЛИСЕНКО", "email": "anna@pposoneu.org"}],
            "members": [{"name": "Ольга ДАНИЛКО"}, {"name": "Анна ЛИСЕНКО"}, {"name": "Петро КОВАЛЕНКО"}],
            "attendance": [{"name": "Ольга ДАНИЛКО", "email": "events@pposoneu.org",
                            "first_seen": "2026-11-20T18:00:05+02:00", "last_seen": "2026-11-20T18:40:00+02:00"},
                           {"name": "Анна ЛИСЕНКО", "email": "anna@pposoneu.org"}]}
    r = _post_files(client, "/api/strike-link/meetings", meta, {"audio": ("meeting.ogg", b"OggS-fake"),
                                                                "transcript": ("meeting.txt", "[00:00:05] Добрий вечір".encode())})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    assert r.json()["url"].endswith(f"/corp/blanky?doc={did}")
    d = docs.get(did)
    assert d["blank_no"] == 17 or str(d["blank_no"]) == "17"
    assert d["unit"] == "06" and d["created_by"] == "anna@pposoneu.org"
    v = d["values"]
    assert v["doc_date"] == "2026-11-20" and v["present"] == "Ольга ДАНИЛКО, Анна ЛИСЕНКО" and v["chair"] == "Ольга ДАНИЛКО"
    assert [q["title"] for q in v["questions"]] == ["Про план заходів на грудень", "Різне"]
    assert v["questions"][0]["heard"] == ["Ольга ДАНИЛКО"]
    assert {f["fmt"] for f in d["files"] if f["role"] == "meeting"} == {"ogg", "txt"}
    reg = next(a for a in d["attachments"] if a.get("linked_doc_id"))
    rv = docs.get(reg["linked_doc_id"])["values"]
    assert [row[0] for row in next(val for val in rv.values() if isinstance(val, list))] == ["Ольга ДАНИЛКО", "Анна ЛИСЕНКО"]
    # профком — бланк 16
    r = _post_files(client, "/api/strike-link/meetings", {**meta, "unit": {"unit_id": "02"}}, {"audio": ("a.ogg", b"OggS")})
    assert str(docs.get(r.json()["id"])["blank_no"]) == "16"
    r = _post_files(client, "/api/strike-link/meetings", {**meta, "unit": {"unit_id": "99"}}, {"audio": ("a.ogg", b"OggS")})
    assert r.status_code == 400
    assert db.q1("SELECT 1 FROM audit WHERE action='meeting_protocol'")


def test_sync_reports_person_changes(client, strike_on):
    from corp import db, strike
    strike.push_sync()
    lp = db.kv_get("strike_last_push")
    assert lp["deactivated"] == 1
    assert [c["kind"] for c in lp["changes"]] == ["handover", "replaced"]
    assert lp["changes"][0]["new"] == "Петро КОВАЛЕНКО" and lp["changes"][1]["old_email"] == "old@pposoneu.org"
    assert db.q1("SELECT 1 FROM audit WHERE action='strike_handover'")
    st = client.get("/api/strike/status", headers=DIRECTOR).json()
    assert st["last_push"]["changes"][0]["email"] == "finance@pposoneu.org"


def _wait(calls, path, n=1):
    import time
    for _ in range(100):
        if sum(1 for c in calls if c["path"] == path) >= n:
            return
        time.sleep(0.02)


def test_send_result_without_mail(client, strike_on):
    """Пошту вимкнено: доставлено тим, хто має Strike; іншим — особисте посилання для передачі вручну."""
    doc_id, sigs, res, db = _send_for_signing(client, strike_on)
    assert res["mail_configured"] is False and res["strike"] == ["Ольга МУСІЄНКО"] and res["sent"] == 1
    assert res["not_sent"] == ["Марія ІВАНЕНКО"]                                   # Головний бухгалтер — уже не в «не надіслано»
    assert len(res["links"]) == 1 and res["links"][0]["email"] == "noaccount@example.com"
    assert res["links"][0]["link"].startswith("http://localhost:8000/corp/sign/")
    assert db.q1("SELECT status FROM signatures WHERE id=?", sigs["finance@pposoneu.org"]["id"])["status"] == "sent"


def test_reject_notifies_author_in_strike(client, strike_on):
    from corp import config
    doc_id, sigs, _res, db = _send_for_signing(client, strike_on)
    sig = sigs["finance@pposoneu.org"]
    path = f"/api/strike-link/signatures/{sig['id']}/reject"
    body = json.dumps({"doc_id": doc_id, "sig_id": sig["id"], "email": "finance@pposoneu.org", "comment": "Виправте дату"}).encode()
    strike_on.clear()
    r = client.post(path, content=body, headers={**signed("POST", path, body), "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    _wait(strike_on, "/strike/api/notify")
    n = next(c for c in strike_on if c["path"] == "/strike/api/notify")
    assert set(n["body"]["to"]) == {"events@pposoneu.org", config.settings.director_email}
    assert "Виправте дату" in n["body"]["text"] and n["body"]["source"] == "spilka"
    assert n["body"]["ref"] == f"doc:{doc_id}:rejected"


def test_notify_queue_retry(client, strike_on, monkeypatch):
    """Strike недоступний — сповіщення чекає в черзі; без акаунта — без марних повторів."""
    from corp import db, strike
    db.ex("DELETE FROM strike_outbox")
    real = strike._http
    down = {"on": True}

    def flaky(method, path, **kw):
        if path == "/strike/api/notify" and down["on"]:
            raise strike.StrikeError("Strike недоступний")             # без коду — мережа
        return real(method, path, **kw)
    monkeypatch.setattr(strike, "_http", flaky)
    nid = strike.notify(["comitee@pposoneu.org"], "ЄДР: змінилися дані", ref="edr", background=False)
    row = db.q1("SELECT * FROM strike_outbox WHERE id=?", nid)
    assert row["status"] == "pending" and row["attempts"] == 1 and "недоступний" in row["last_error"]
    down["on"] = False
    res = strike.flush_outbox()
    assert res["sent"] == 1 and db.q1("SELECT status FROM strike_outbox WHERE id=?", nid)["status"] == "sent"
    nid2 = strike.notify("noaccount@example.com", "текст", background=False)
    assert db.q1("SELECT status FROM strike_outbox WHERE id=?", nid2)["status"] == "failed"      # 404 — одразу «не доставлено»
    assert strike.notify([], "текст") is None and strike.notify("not-an-email", "текст") is None
    st = strike.status(fresh=True)["notices"]
    assert st["failed"] == 1 and st["pending"] == 0
