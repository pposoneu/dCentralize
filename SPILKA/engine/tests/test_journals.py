"""«Журнали» (corp/journals.py): записи за формами бланків № 2–4, редагування з історією, скасування й відновлення,
Excel; ШІ-діловод (classify.py) вносить вхідні, вихідні й внутрішні документи й прив'язує скан до наявного запису."""
from datetime import date

import pytest

from conftest import DIRECTOR, GUEST, MEMBER

TODAY = date.today().isoformat()
YEAR = TODAY[:4]


def test_add_edit_cancel_restore_and_export(client):
    r = client.post("/api/journals/out/entries", json={"journal": "out", "fields": {
        "summary": "Лист до ректорату щодо гуртожитків", "correspondent": "Ректорат ОНЕУ", "reg_date": TODAY}}, headers=MEMBER)
    assert r.status_code == 200, r.text
    x = r.json()
    assert x["reg_number"].startswith("04-12/") and x["source"] == "внесено вручну"
    rid = x["id"]
    # доповнення стовпців, яких ШІ не знає, — з історією
    r = client.patch(f"/api/journals/entries/{rid}", json={"fields": {"send_form": "електронна, e-mail", "sent_date": TODAY,
                                                                     "executor": "КМК"}}, headers=MEMBER)
    assert r.status_code == 200
    h = r.json()["history"]
    assert h[0]["action"] == "edit" and "send_form" in h[0]["changes"] and h[-1]["action"] == "create"
    # індекс змінює лише Голова; дата — у форматі дд.мм.рррр
    assert client.patch(f"/api/journals/entries/{rid}", json={"reg_number": "04-12/999"}, headers=MEMBER).status_code == 400
    assert client.patch(f"/api/journals/entries/{rid}", json={"fields": {"sent_date": "вчора"}}, headers=MEMBER).status_code == 400
    assert client.patch(f"/api/journals/entries/{rid}", json={"reg_number": "04-12/999"}, headers=DIRECTOR).json()["reg_number"] == "04-12/999"
    v = client.get(f"/api/journals/out?year={YEAR}", headers=MEMBER).json()
    row = next(x for g in v["groups"] for x in g["rows"] if x["id"] == rid)
    assert row["cells"][1] == "04-12/999" and "електронна, e-mail" in row["cells"] and v["totals"]["sent"] >= 1
    assert len(v["columns"]) == 9 and v["blank"] == "3"
    # скасування — профком, відновлення — Голова
    assert client.post(f"/api/journals/entries/{rid}/cancel", json={"reason": "помилка"}, headers=MEMBER).json()["canceled"] == 1
    assert client.post(f"/api/journals/entries/{rid}/restore", headers=MEMBER).status_code == 403
    assert client.post(f"/api/journals/entries/{rid}/restore", headers=DIRECTOR).json()["canceled"] == 0
    # гостям журнали недоступні; Excel — форма з шапкою
    assert client.get("/api/journals/out", headers=GUEST).status_code == 403
    r = client.get(f"/api/journals/out/export.xlsx?year={YEAR}", headers=MEMBER)
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_internal_journal_choices_and_manual_number(client):
    v = client.get("/api/journals/int", headers=MEMBER).json()
    keys = {c["key"] for c in v["choices"]}
    assert {"post:02", "rozp:03", "proto:02", "rish:05", "int"} <= keys
    # документ, складений до SPILKA, — під своїм номером; номер займає місце в послідовності
    r = client.post("/api/journals/int/entries", json={"journal": "rozp:03", "manual_number": f"41/{YEAR}", "fields": {
        "summary": "Про відрядження", "kind": "Розпорядження", "reg_date": TODAY, "signed_by": "Голова"}}, headers=MEMBER)
    assert r.status_code == 200 and r.json()["reg_number"] == f"41/{YEAR}" and r.json()["case_index"] == "03-01"
    nxt = client.post("/api/journals/int/entries", json={"journal": "rozp:03", "fields": {"summary": "Про чергування",
                                                                                       "reg_date": TODAY}}, headers=MEMBER)
    assert nxt.json()["reg_number"] == f"42/{YEAR}"
    dup = client.post("/api/journals/int/entries", json={"journal": "rozp:03", "manual_number": f"41/{YEAR}",
                                                          "fields": {"summary": "x", "reg_date": TODAY}}, headers=MEMBER)
    assert dup.status_code == 400


@pytest.fixture()
def archive(monkeypatch):
    """Paperless-ngx без мережі: документи архіву, оновлення полів і нотатки — у пам'яті."""
    from corp import paperless
    store: dict[int, dict] = {}
    calls: list = []
    monkeypatch.setattr(paperless, "document", lambda pid: store[pid])
    monkeypatch.setattr(paperless, "taxonomy", lambda: {"tags": {}, "fields": {}, "types": {}})
    monkeypatch.setattr(paperless, "update_document", lambda pid, **kw: calls.append((pid, kw)) or {})
    monkeypatch.setattr(paperless, "add_note", lambda pid, note: calls.append((pid, {"note": note})))
    monkeypatch.setattr(paperless, "doc_url", lambda pid: f"http://archive/{pid}")
    return store, calls


def _doc(text, title="", added=f"{TODAY}T10:15:00+02:00"):
    return {"content": text, "title": title, "tags": [], "added": added, "created": TODAY}


def test_classifier_registers_incoming_outgoing_internal(client, archive):
    from corp import classify, db, journals
    store, calls = archive
    org = "Первинна профспілкова організація студентів Одеського національного економічного університету"
    store[9001] = _doc("ТОВ «Квітка» повідомляємо про готовність співпраці. Вих. № 12/7 від 01.12.2026", "Лист від ТОВ")
    store[9002] = _doc(f"{org}\nПРОТОКОЛ № 77\nзасідання профспілкового комітету\n02.12.2026\nПрисутні: …", "Протокол 77")
    store[9003] = _doc(f"{org}\nВих. № 04-12/55 від 02.12.2026\nРектору ОНЕУ\nЩодо гуртожитків", "Лист ректору")
    r1 = classify.on_consumed(9001, force=True)
    assert r1["direction"] == "in" and r1["journal"] == "in"
    e1 = db.q1("SELECT * FROM registry WHERE paperless_id=9001")
    x1 = journals.row(dict(e1))
    assert x1["received_at"].startswith(f"{TODAY}T10:15") and x1["corr_index"] == "12/7" and "ШІ-діловод" in x1["source"]
    r2 = classify.on_consumed(9002, force=True)
    assert r2["direction"] == "int" and r2["journal"] == "proto:02" and r2["reg_number"] == f"77/{YEAR}"
    r3 = classify.on_consumed(9003, force=True)
    assert r3["direction"] == "out" and r3["reg_number"] == "04-12/55"
    # повторна класифікація (напр. після збою) не дає другого номера
    n = db.q1("SELECT COUNT(*) n FROM registry WHERE paperless_id=9001")["n"]
    assert classify.on_consumed(9001, force=True)["existing"] and db.q1("SELECT COUNT(*) n FROM registry WHERE paperless_id=9001")["n"] == n
    # поля в архіві й нотатка
    assert any(pid == 9002 and kw.get("custom", {}).get("Реєстраційний індекс") == f"77/{YEAR}" for pid, kw in calls)
    assert any(pid == 9003 and "ШІ-діловод зареєстрував" in kw.get("note", "") for pid, kw in calls)


def test_scan_of_registered_document_is_linked(client, archive):
    from corp import classify, db
    store, calls = archive
    r = client.post("/api/journals/int/entries", json={"journal": "proto:02", "manual_number": f"88/{YEAR}", "fields": {
        "summary": "Засідання профкому", "reg_date": TODAY}}, headers=MEMBER)
    rid = r.json()["id"]
    store[9010] = _doc("Первинна профспілкова організація студентів ОНЕУ\nПРОТОКОЛ № 88\nзасідання профспілкового комітету")
    res = classify.on_consumed(9010, force=True)
    assert res["linked"] and res["reg_number"] == f"88/{YEAR}"
    e = db.q1("SELECT * FROM registry WHERE id=?", rid)
    assert e["paperless_id"] == 9010
    assert db.q1("SELECT COUNT(*) n FROM registry WHERE reg_number=? AND journal='proto:02'", f"88/{YEAR}")["n"] == 1
    h = client.get(f"/api/journals/entries/{rid}", headers=MEMBER).json()["history"]
    assert h[0]["action"] == "link"
    assert any(pid == 9010 and "прив'язано" in kw.get("note", "") for pid, kw in calls)


def test_form_row_columns():
    from corp import journals
    e = {"id": 1, "journal": "in", "scope": YEAR, "seq": 3, "reg_number": "3/04-11", "reg_date": TODAY, "direction": "in",
         "doc_id": None, "paperless_id": 5, "kind": "Вхідний лист", "summary": "Запрошення", "correspondent": "ОНЕУ",
         "case_index": "04-11", "executor": "КМЗ", "deadline": None, "created_at": f"{TODAY}T09:00:00", "created_by": "classifier",
         "canceled": 0, "extra": '{"corr_index": "15/2", "corr_date": "2026-12-01", "resolution": "До виконання", "done": "Виконано"}'}
    row = journals.form_row("2", e)
    assert len(row) == 9 and row[1] == "3/04-11" and row[3] == "01.12.2026 № 15/2" and row[5] == "електронна"
    assert row[6] == "До виконання; КМЗ" and row[8] == "Виконано; 04-11"
