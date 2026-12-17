from datetime import date

import openpyxl
import pytest

from corp import db, inventory, sync


def _orig_total():
    wb = openpyxl.load_workbook(inventory.config.settings.import_dir / "inventory" / "Журнал обліку інвентаря.xlsx")
    ws = wb.active
    return round(sum((ws.cell(r, 5).value or 0) * (ws.cell(r, 6).value or 0) for r in range(5, 86)), 2)


def test_import_matches_journal(env):
    res = inventory.import_initial()
    assert res == {"items": 81, "groups": 5, "started": "2026-05-01"}
    j = inventory.journal()
    assert j["totals"]["positions"] == 81
    assert abs(j["totals"]["active"] - _orig_total()) < 0.005
    assert [g["count"] for g in j["groups"]] == [5, 28, 11, 23, 14]
    first = j["groups"][0]["items"][0]
    assert first["name"] == "КОНДИЦІОНЕР БК-2500" and first["received"] == "1981-06-01" and first["nomenclature"] == "УК/1087"
    assert inventory.import_initial() is None  # повторно не імпортує


def test_crud_writeoff_and_checks(env):
    inventory.import_initial()
    g = inventory.groups()[1]
    it = inventory.add_item({"group_id": g["id"], "received": "12.11.2026", "name": "Ноутбук Lenovo", "unit": "шт.",
                             "qty": "1", "price": "18 500,00", "nomenclature": "10406413", "location": "Каб. 214, Іван СУШКОВ"}, "t")
    assert it["price"] == 18500.0 and it["received"] == "2026-11-12"
    j = inventory.journal()
    assert j["totals"]["positions"] == 82
    dup = next(c for c in j["checks"] if c["name"].startswith("Номенклатурні"))
    assert not dup["ok"]  # номер 10406413 вже є
    inventory.update_item(it["id"], {"nomenclature": "10499999"}, "t")
    before = inventory.journal()["totals"]["active"]
    with pytest.raises(inventory.InventoryError):
        inventory.write_off(it["id"], "13.11.2026", "", "t")
    inventory.write_off(it["id"], "13.11.2026", "Акт списання № 1", "t")
    j = inventory.journal()
    assert abs(j["totals"]["active"] - (before - 18500)) < 0.005
    item = next(i for gg in j["groups"] for i in gg["items"] if i["id"] == it["id"])
    assert item["writeoff_text"] == "13.11.2026, Акт списання № 1"
    hist = inventory.get_item(it["id"])["history"]
    assert {h["action"] for h in hist} >= {"create", "edit", "write_off"}
    with pytest.raises(inventory.InventoryError):
        inventory.add_item({"name": "", "qty": 1}, "t")
    with pytest.raises(inventory.InventoryError):
        inventory.add_item({"name": "X", "qty": -1}, "t")


def test_export_xlsx_formulas(env):
    inventory.import_initial()
    inventory.set_meta({"started": "01.05.2026"}, "t")
    p = inventory.export("xlsx")
    ws = openpyxl.load_workbook(p).active
    assert ws["A2"].value == 'розпочато: "01" травня 2026 р.'
    assert ws["G5"].value == "=F5*E5"
    assert ws["K9"].value == '=SUMPRODUCT((J5:J9="")*G5:G9)'
    assert ws["C86"].value == "ВСЬОГО" and ws["K86"].value == "=SUM(K9,K37,K48,K71,K85)"
    pdf = inventory.export("pdf")
    assert pdf.read_bytes()[:4] == b"%PDF"


def test_bank_suggestions(env):
    sync.import_oschad(trigger="t"); sync.push_to_firefly(); sync.refresh_mirror()
    inventory.import_initial()
    inventory.set_meta({"started": "01.01.2024"}, "t")
    s = inventory.suggestions()
    assert s, "очікуються підказки з господарських витрат"
    assert all(x["amount"] >= 300 for x in s)
    ext = s[0]["ext_id"]
    inventory.add_item({"name": "Маршрутизатор", "qty": 1, "price": s[0]["amount"]}, "t", source="bank:" + ext)
    assert ext not in {x["ext_id"] for x in inventory.suggestions()}


def test_inventory_api(env):
    from fastapi.testclient import TestClient
    from corp.api import app
    sync.import_oschad(trigger="t"); sync.push_to_firefly(); sync.refresh_mirror()
    inventory.import_initial()
    c = TestClient(app)
    hd = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "comitee@pposoneu.org"}
    hv = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "someone@example.org"}
    j = c.get("/api/inventory", headers=hv).json()
    assert j["totals"]["positions"] == 81 and len(j["groups"]) == 5
    # глядач не змінює журнал
    assert c.post("/api/inventory/items", json={"name": "X", "qty": 1}, headers=hv).status_code == 403
    gid = j["groups"][0]["id"]
    r = c.post("/api/inventory/items", json={"group_id": str(gid), "name": "Стілець", "unit": "шт.", "qty": "2", "price": "1 250,50",
                                            "received": "2026-11-01"}, headers=hd)
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    r = c.post("/api/inventory/bulk", json={"changes": {str(iid): {"qty": "3"}}}, headers=hd).json()
    assert r["updated"] == 1
    assert c.post(f"/api/inventory/items/{iid}/writeoff", json={"date": "2026-11-10", "basis": ""}, headers=hd).status_code == 400
    assert c.post(f"/api/inventory/items/{iid}/writeoff", json={"date": "2026-11-10", "basis": "Акт № 1"}, headers=hd).status_code == 200
    it = c.get(f"/api/inventory/items/{iid}", headers=hd).json()
    assert it["writeoff_basis"] == "Акт № 1" and [h["action"] for h in it["history"]][:2] == ["write_off", "edit"]
    s = c.get("/api/inventory/suggestions", headers=hd).json()["suggestions"]
    ext = s[0]["ext_id"]
    assert ":" in ext  # ідентифікатор передається в тілі запиту, а не в шляху
    assert c.post("/api/inventory/suggestions/dismiss", json={"ext_id": ext}, headers=hd).status_code == 200
    assert ext not in {x["ext_id"] for x in c.get("/api/inventory/suggestions", headers=hd).json()["suggestions"]}
    assert c.get("/api/inventory/preview.png?page=1", headers=hd).content[:4] == b"\x89PNG"
