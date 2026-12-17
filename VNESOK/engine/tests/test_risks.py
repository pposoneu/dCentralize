"""Ризик-аналітика: реєстр членів, автоматичні ризики, комплаєнс-календар, права, квартальні документи."""
from datetime import date

import openpyxl
import pytest

from corp import db, org, reports, risks, sync

TODAY = date(2026, 11, 19)
FD_EMAIL = "fd@pposoneu.org"


def _registry(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["№ квитка", "ПІБ", "Факультет", "Курс", "Освітній рівень", "Група", "Дата вступу", "Дата виходу",
               "Причина виходу", "Посада в профбюро"])
    rows = []
    # ФЕУП: 40 членів на початок III кв.; 2 вийшли за бажанням у III кв., 1 — у II кв.; 4 курс — 10, 6 курс — 5
    for i in range(40):
        course = "2м" if i < 5 else 4 if i < 15 else (i % 3) + 1
        left, reason = "", ""
        if i in (20, 21):
            left, reason = "15.08.2026", "за власним бажанням"
        if i == 22:
            left, reason = "12.05.2026", "за власним бажанням"
        pos = "Голова профбюро" if i == 5 else "Секретар" if i == 30 else ""
        rows.append([f"A{i}", f"Студент А{i}", "Факультет економіки, управління та права", course,
                     "магістр" if i < 5 else "бакалавр", "", "01.09.2024", left, reason, pos])
    # ФФБС: 20 членів, виходів немає, голова — 6 курс (випускається)
    for i in range(20):
        rows.append([f"B{i}", f"Студент Б{i}", "Факультет фінансів та банківської справи", "2м" if i == 0 else 1, "", "", "01.09.2025",
                     "", "", "Голова профбюро" if i == 0 else ""])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def _load(env):
    sync.import_oschad(trigger="t")
    sync.push_to_firefly()
    sync.refresh_mirror()
    return risks.import_registry(_registry(env / "reg.xlsx"), "t")


def test_registry_import_and_moves(env):
    res = _load(env)
    assert res["members"] == 60 and res["bureaus"] == 2 and res["staff"] == 3
    b = {x["code"]: x for x in risks.bureaus()}
    assert set(b) == {"ФЕУП", "ФФБС"}
    from corp.periods import Quarter
    m = risks.quarter_moves(b["ФЕУП"]["id"], Quarter(3, 2026))
    assert m["start_count"] == 39 and m["left_voluntary"] == 2 and m["source"] == "registry"
    now = risks.bureau_now(b["ФЕУП"]["id"], TODAY)
    assert now["active"] == 37 and now["courses"]["6"] == 5 and now["courses"]["4"] == 10


def test_auto_risks(env):
    _load(env)
    reg = risks.registry(TODAY)
    by = {r["auto_key"]: r for r in reg["risks"]}
    b = {x["code"]: x["id"] for x in risks.bureaus()}
    vol = by[f"exit_voluntary:{b['ФЕУП']}"]
    # III кв.: 2/39 = 5,13 %; II, I, IV кв.: 1/40, 0/40, 0/40 → 0,5·5,13 % + 0,5·(2,5 % + 0 + 0)/3 = 2,98 % → ймовірність 2
    assert vol["probability"] == 2 and abs(vol["calc"]["прогнозна частка за квартал"] - 0.0298) < 0.0005
    assert vol["calc"]["очікувані виходи"] == round(0.0298 * 37, 2) or abs(vol["calc"]["очікувані виходи"] - 1.10) < 0.02
    grad = by[f"exit_graduation:{b['ФЕУП']}"]
    # очікувано вийдуть: 4 курс 10 × 0,6 + 6 курс 5 × 100 % = 11
    assert grad["calc"]["очікувані виходи"] == 11.0 and grad["probability"] == 4
    assert grad["financial"] > 0 and grad["impact"] >= 3
    # ФФБС: голова — 6 курс → ключова посада під загрозою; заступник і секретар вакантні
    staff = by[f"staffing:{b['ФФБС']}"]
    assert staff["impact"] == 4 and staff["probability"] == 5
    # без історії у VNESOK законодавчі ризики не завищуються (строки до початку обліку не враховуються)
    assert by["legal:tax"]["score"] <= 2
    assert reg["kpi"]["active"] == len([r for r in reg["risks"] if r["score"]])
    assert {lv["key"] for lv in reg["levels"]} == {"low", "medium", "high", "critical"}


def test_no_exit_data_and_manual_moves(env):
    sync.import_oschad(trigger="t")
    bid = risks.ensure_bureau("Факультет міжнародної економіки")
    reg = risks.registry(TODAY)
    vol = next(r for r in reg["risks"] if r["auto_key"] == f"exit_voluntary:{bid}")
    assert vol["data_ok"] is False and vol["score"] is None
    risks.set_moves(bid, "Q3-2026", {"start_count": 50, "joined": 2, "left_voluntary": 6, "left_graduation": 0,
                                     "courses": {"1": 10, "2": 12, "3": 10, "4": 12, "5": 4, "6": 4}}, "t")
    reg = risks.registry(TODAY)
    vol = next(r for r in reg["risks"] if r["auto_key"] == f"exit_voluntary:{bid}")
    assert vol["data_ok"] and vol["probability"] == 5          # 6/50 = 12 % > 10 %
    grad = next(r for r in reg["risks"] if r["auto_key"] == f"exit_graduation:{bid}")
    assert grad["calc"]["6 курс"] == 4


def test_compliance_calendar(env):
    sync.import_oschad(trigger="t")
    risks.compliance_since(TODAY)
    ev = risks.events(TODAY)
    npo = [e for e in ev if e["code"] == "tax_npo_report"]
    assert any(e["due"] == "2026-03-02" for e in npo)       # 01.03.2026 — неділя → 02.03 (п. 49.20 ПКУ)
    assert all(e["status"] == "untracked" for e in npo if e["due"] < TODAY.isoformat())
    # місяці без виплат фізособам — «не застосовується»
    assert any(e["code"] == "tax_payroll_calc" and e["status"] == "na" for e in ev)
    # якщо облік ведеться з початку року — неподаний неприбутковий звіт = прострочення → критична ймовірність
    risks.set_compliance_since("2026-01-01", "t")
    reg = risks.registry(TODAY)
    tax = next(r for r in reg["risks"] if r["auto_key"] == "legal:tax")
    assert tax["probability"] == 5 and tax["impact"] == 5
    e = next(x for x in risks.events(TODAY) if x["code"] == "tax_npo_report" and x["due"] == "2026-03-02")
    risks.set_event(e["id"], {"status": "filed", "filed_on": "2026-02-20"}, "t")
    for x in risks.events(TODAY):
        if x["overdue"]:
            risks.set_event(x["id"], {"status": "filed", "filed_on": x["due"]}, "t")
    tax = next(r for r in risks.registry(TODAY)["risks"] if r["auto_key"] == "legal:tax")
    assert tax["probability"] < 5


def test_api_roles_and_manual_risk(env):
    from fastapi.testclient import TestClient

    from corp.api import app
    sync.import_oschad(trigger="t")
    org.set_finance_director({"full_name": "Олена Петренко", "email": FD_EMAIL}, "t")
    c = TestClient(app)
    hv = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "viewer@example.org"}
    hf = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": FD_EMAIL}
    r = c.get("/api/risk", headers=hv).json()
    assert r["can_edit"] is False
    body = {"title": "Втрата приміщення профкому", "category": "operational", "probability": 2, "impact": 4,
            "measures": "Домовитися про резервне приміщення", "response": "reduce"}
    assert c.post("/api/risk/items", json=body, headers=hv).status_code == 403
    rr = c.post("/api/risk/items", json=body, headers=hf)
    assert rr.status_code == 200, rr.text
    rid = rr.json()["id"]
    assert rr.json()["score"] == 8 and rr.json()["level"]["key"] == "medium"
    rr = c.patch(f"/api/risk/items/{rid}", json={"residual_p": 1, "residual_i": 3}, headers=hf).json()
    assert rr["residual_score"] == 3
    auto = next(x for x in c.get("/api/risk", headers=hf).json()["risks"] if x["kind"] == "auto")
    assert c.delete(f"/api/risk/items/{auto['id']}", headers=hf).status_code == 409
    assert c.patch(f"/api/risk/items/{auto['id']}", json={"probability": 1}, headers=hf).json()["probability"] == auto["probability"]
    assert c.delete(f"/api/risk/items/{rid}", headers=hf).status_code == 200
    # персональні дані членів — лише Голові / Головному бухгалтеру
    assert c.get("/api/risk/members", headers=hv).status_code == 403
    assert c.get("/api/risk/members", headers=hf).status_code == 200


def test_quarterly_documents(env):
    from fastapi.testclient import TestClient

    from corp.api import app
    _load(env)
    org.set_finance_director({"full_name": "Олена Петренко", "email": FD_EMAIL}, "t")
    c = TestClient(app)
    hf = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": FD_EMAIL}
    for kind, period in (("compliance", "Q3-2026"), ("bcp", "Q1-2027")):
        r = c.post("/api/reports/generate", json={"kind": kind, "period": period}, headers=hf)
        assert r.status_code == 200, r.text
        d = r.json()["documents"][0]
        assert d["kind"] == kind and d["data"]["quarter"] == period
        assert {f["fmt"] for f in d["files"]} >= {"docx"}
        assert len(d["data"]["bureaus"]) == 2
    docs = {d["kind"]: d for d in c.get("/api/reports", headers=hf).json()["documents"]}
    assert docs["compliance"]["period"] == "III квартал 2026 року" and docs["bcp"]["kind_label"] == "План безперервності"
    did = docs["compliance"]["id"]
    d = c.patch(f"/api/reports/{did}", json={"changes": {"text|conclusion": "Порушень не виявлено."}}, headers=hf).json()
    assert d["data"]["text"]["conclusion"] == "Порушень не виявлено." and d["overrides"]["text|conclusion"]
    assert c.patch(f"/api/reports/{did}", json={"changes": {"rows|1.01|plan": 5}}, headers=hf).status_code == 400
    bcp = reports.get_doc(docs["bcp"]["id"])
    ffbs = next(b for b in bcp["data"]["bureaus"] if b["code"] == "ФФБС")
    head = next(p for p in ffbs["positions"] if p["critical"])
    assert head["course"] == 6 and "Визначити резерв" in head["action"]   # голова ФФБС — випускник, резерву немає
    # Звіт і Кошторис складають лише Голова й Головний бухгалтер: ГБ — може, редактор (власник Firefly) — ні
    r = c.post("/api/reports/generate", json={"kind": "zvit"}, headers=hf)
    assert r.status_code == 200, r.text
    zid = r.json()["documents"][0]["id"]
    he = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "editor@example.org", "X-Corp-User-Owner": "1"}
    assert c.post("/api/reports/generate", json={"kind": "kosht"}, headers=he).status_code == 403
    assert c.patch(f"/api/reports/{zid}", json={"changes": {}}, headers=he).status_code == 403
    assert c.get(f"/api/reports/{zid}", headers=he).json()["can_edit"] is False
    assert c.get(f"/api/reports/{zid}", headers=hf).json()["can_edit"] is True
    assert c.put("/api/settings", json={"date_mode": "period"}, headers=he).status_code == 403
    import docx
    p = next(f for f in reports.get_doc(did)["files"] if f["fmt"] == "docx")
    path = db.q1("SELECT path FROM doc_files WHERE id=?", p["id"])["path"]
    text = "\n".join(par.text for par in docx.Document(path).paragraphs)
    assert "КОМПЛАЄНС ППОС ОНЕУ за III квартал 2026 року" in text and "Порушень не виявлено." in text
    assert "ЗАТВЕРДЖУЮ" in "\n".join(cell.text for t in docx.Document(path).tables for row in t.rows for cell in row.cells)


@pytest.mark.parametrize("raw,level,expected", [("4", None, 4), ("1м", None, 5), ("2", "магістр", 6), ("IV", None, 4), ("", None, None)])
def test_course_parsing(raw, level, expected):
    assert risks._course(raw, level) == expected


def test_reimport_keeps_moves_filing_date(env):
    _load(env)
    risks.set_compliance_since("2026-09-01", "t")
    db.kv_set("registry_imported", {"at": "2026-10-05T10:00:00+03:00", "by": "t", "file": "reg.xlsx", "count": 60})
    ev = [e for e in risks.events(TODAY) if e["code"] == "bureau_moves" and e["period"] == "Q3-2026"]
    assert ev and all(e["status"] == "filed" and e["filed_on"] == "2026-10-05" and not e["late"] for e in ev)
    # повторний імпорт пізніше не робить уже зараховане подання запізнілим
    db.kv_set("registry_imported", {"at": "2026-11-18T10:00:00+03:00", "by": "t", "file": "reg.xlsx", "count": 60})
    ev = [e for e in risks.events(TODAY) if e["code"] == "bureau_moves" and e["period"] == "Q3-2026"]
    assert all(e["filed_on"] == "2026-10-05" and not e["late"] for e in ev)
