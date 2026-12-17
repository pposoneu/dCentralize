from fastapi.testclient import TestClient

from corp import sync


def _client():
    from corp.api import app
    return TestClient(app)


H_DIR = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "comitee@pposoneu.org"}
H_VIEW = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "someone@example.org"}


def test_auth_and_roles(env):
    c = _client()
    assert c.get("/api/status").status_code == 401
    assert c.get("/api/status", headers={"X-Corp-Secret": "wrong"}).status_code == 401
    r = c.get("/api/status", headers=H_DIR)
    assert r.status_code == 200 and r.json()["user"]["role"] == "director"
    assert c.get("/api/status", headers=H_VIEW).json()["user"]["role"] == "viewer"
    # глядач не може змінювати дані Головного бухгалтера та формувати документи
    assert c.put("/api/signers/finance-director", json={"full_name": "X Y"}, headers=H_VIEW).status_code == 403
    assert c.post("/api/reports/generate", json={"kind": "pair"}, headers=H_VIEW).status_code == 403
    # динамічне право SPILKA «vnesok.quarterly» (прийшло з реєстром) — особа стає редактором; Голова — завжди Голова
    from corp import db
    db.kv_set("spilka_rights", {"head": "comitee@pposoneu.org",
                                "rights": {"vnesok.quarterly": {"emails": ["someone@example.org"], "tg": []}}})
    assert c.get("/api/status", headers=H_VIEW).json()["user"]["role"] == "editor"
    assert c.get("/api/status", headers=H_DIR).json()["user"]["role"] == "director"
    db.kv_set("spilka_rights", {"rights": {"vnesok.quarterly": {"emails": [], "tg": []}}})        # право передано далі
    assert c.get("/api/status", headers=H_VIEW).json()["user"]["role"] == "viewer"


def test_flow(env):
    sync.import_oschad(trigger="test"); sync.push_to_firefly(); sync.refresh_mirror()
    c = _client()
    assert c.put("/api/signers/finance-director", json={"full_name": "Мусієнко Ольга Дмитрівна", "email": "fd@example.org"}, headers=H_DIR).status_code == 200
    d = c.get("/api/dashboard", headers=H_DIR).json()
    assert d["months"] and d["current_month"]["days"]
    m = c.get("/api/dashboard/month/2026-05", headers=H_DIR).json()
    assert len(m["days"]) == 31
    a = c.get("/api/analytics?period=H1-2026", headers=H_DIR).json()
    assert any(k["key"] == "coverage" for k in a["indicators"])
    ai = c.post("/api/analytics/ai", json={"period": "H1-2026"}, headers=H_DIR).json()
    assert "І півріччя 2026" in ai["text"]
    g = c.post("/api/reports/generate", json={"kind": "pair", "conference": "2026-11-20"}, headers=H_DIR)
    assert g.status_code == 200, g.text
    docs = g.json()["documents"]
    assert [x["kind"] for x in docs] == ["zvit", "kosht"]
    k = docs[1]
    assert any(f["fmt"] == "pdf" for f in k["files"])
    r = c.patch(f"/api/reports/{k['id']}", json={"changes": {"rows|2.01|plan": "25 000,50"}}, headers=H_DIR)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["rows"]["2.01"]["plan"] == 25000.5
    assert "rows|2.01|plan" in r.json()["overrides"]
    f = [x for x in r.json()["files"] if x["fmt"] == "pdf"][0]
    pdf = c.get(f"/api/reports/{k['id']}/files/{f['id']}", headers=H_DIR)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert c.get(f"/api/reports/{k['id']}/preview.png", headers=H_DIR).content[:4] == b"\x89PNG"
    assert c.get("/api/qr?text=https://example.org", headers=H_DIR).headers["content-type"].startswith("image/svg")


def test_paper_approved_kosht_feeds_zvit(env):
    sync.import_oschad(trigger="test"); sync.push_to_firefly(); sync.refresh_mirror()
    c = _client()
    k = c.post("/api/reports/generate", json={"kind": "kosht", "period": "H2-2026"}, headers=H_DIR).json()["documents"][0]
    c.patch(f"/api/reports/{k['id']}", json={"changes": {"rows|2.01|plan": 40000}, "rerender": False}, headers=H_DIR)
    r = c.post(f"/api/reports/{k['id']}/approve-paper", data={"note": "Протокол Конференції № 3"}, headers=H_DIR)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "signed"
    z = c.post("/api/reports/generate", json={"kind": "zvit", "period": "H2-2026"}, headers=H_DIR).json()["documents"][0]
    assert z["data"]["rows"]["2.01"]["plan"] == 40000
    assert z["data"]["sources"]["plan"]["status"] == "signed"
    arch = c.get("/api/archive", headers=H_DIR).json()["documents"]
    assert any(d["id"] == k["id"] for d in arch)
