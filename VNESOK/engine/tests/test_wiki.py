"""Експорт для вікі ППОС ОНЕУ: фінанси за півріччями (факт vs затверджений Кошторис), члени, посадові особи."""
from datetime import date

from fastapi.testclient import TestClient

from corp import linkproto as lp
from corp.ledger import Entry

TOKEN = "wiki-token-0123456789"
CH = "vnesok->wiki"
_STATIC = lp.new_private()


def wcall(c, names=None, token=TOKEN, static=None, headers=None):
    """Клієнт каналу dcentralized link v1, як у PPOSwiki sync/sync.py. Повертає (відповідь HTTP, дані або None)."""
    body, st = lp.client_request(CH, lp.derived_secret(token, CH), static or _STATIC, {"op": "export", "names": names or []})
    r = c.post("/api/link/wiki", json=body, headers=headers or {})
    return r, (lp.client_open(st, r.json(), None)[0] if r.status_code == 200 else None)


def _e(d, amount, article, category="x"):
    return Entry(date=d, ts=d + "T10:00:00", amount=amount, kind="in" if amount > 0 else "out", category=category,
                 article=article, account="UA00", counterparty="ТОВ Тест", description="")


ENTRIES = [
    _e("2025-12-20", 5000.0, "1.01"),            # ІІ півріччя 2025 — архів
    _e("2025-12-22", -1200.0, "2.01"),
    _e("2026-02-10", 9000.0, "1.01-a"),          # І півріччя 2026
    _e("2026-03-01", -3000.0, "2.01"),
    _e("2026-04-15", -2500.0, "2.11"),
    _e("2026-05-01", -400.0, "unallocated"),
    _e("2026-09-05", 7000.0, "1.01-a"),          # ІІ півріччя 2026 — поточне
    _e("2026-10-10", -6200.0, "2.01"),
    _e("2026-10-12", -150.0, "2.08"),
]


def _setup(monkeypatch, env):
    from corp import config, ledger, reports, wiki
    monkeypatch.setenv("CORP_WIKI_TOKEN", TOKEN)
    config.reload()
    monkeypatch.setattr(ledger, "entries", lambda: list(ENTRIES))
    monkeypatch.setattr(ledger, "source", lambda: "firefly")
    docs = {("kosht", 2, 2026): {"id": 7, "version": 2, "status": "signed", "updated_at": "2026-07-01",
                                 "data": {"rows": {"2.01": {"plan": 5000.0}, "2.08": {"plan": 600.0}, "2.11": {"plan": 2000.0},
                                                   "1.01-a": {"plan": 8000.0}}}},
            ("kosht", 1, 2026): {"id": 5, "version": 1, "status": "draft", "updated_at": "2026-01-10",
                                 "data": {"rows": {"2.01": {"plan": 3000.0}, "2.11": {"plan": 2000.0}}}}}
    monkeypatch.setattr(reports, "best_doc", lambda kind, p, prefer_signed=True: docs.get((kind, p.half, p.year)))
    monkeypatch.setattr(wiki, "date", type("D", (date,), {"today": staticmethod(lambda: date(2026, 11, 19))}))


def test_wiki_export_auth(env, monkeypatch):
    _setup(monkeypatch, env)
    from corp.api import app
    c = TestClient(app)
    # відкритого маршруту більше немає — лише зашифрований канал
    assert c.get("/api/wiki/export", headers={"X-Wiki-Token": TOKEN}).status_code == 404
    assert wcall(c, token="nope-nope-nope-nope-nope")[0].status_code == 403
    # через Firefly III (секрет рушія, заголовок користувача) — службовий маршрут недоступний
    assert wcall(c, headers={"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "comitee@pposoneu.org"})[0].status_code == 403
    r, ex = wcall(c)
    assert r.status_code == 200 and "finance" in ex and "finance" not in r.text      # відповідь зашифрована
    assert wcall(c, static=lp.new_private())[0].status_code == 403                     # ключ PPOSwiki закріплено


def test_finance_periods_plan_vs_fact(env, monkeypatch):
    _setup(monkeypatch, env)
    from corp.api import app
    c = TestClient(app)
    r, ex = wcall(c)
    assert r.status_code == 200, r.text
    fin = ex["finance"]
    assert fin["current"] == "H2-2026"
    keys = [p["period"] for p in fin["periods"]]
    assert keys == ["H2-2026", "H1-2026", "H2-2025"]          # поточне першим, далі архів
    cur = fin["periods"][0]
    assert cur["status"] == "current" and cur["semester"] == "осінній семестр"
    assert cur["kosht"]["approved"] is True
    rows = {x["key"]: x for x in cur["rows"]}
    assert rows["2.01"]["plan"] == 5000.0 and rows["2.01"]["fact"] == 6200.0 and rows["2.01"]["over"] is True
    assert rows["2.01"]["pct"] == 124.0 and rows["2.01"]["diff"] == 1200.0
    assert rows["2.08"]["fact"] == 150.0 and rows["2.08"]["over"] is False
    assert rows["2.11"]["fact"] == 0.0 and rows["2.11"]["plan"] == 2000.0     # заплановано, ще не витрачено
    assert cur["expense"] == {"fact": 6350.0, "plan": 7600.0}
    prev = fin["periods"][1]
    assert prev["status"] == "closed" and prev["kosht"]["approved"] is False   # кошторис-проєкт
    prow = {x["key"]: x for x in prev["rows"]}
    assert prow["unallocated-expense"]["fact"] == 400.0
    assert prev["expense"]["fact"] == 5900.0


def test_members_and_people(env, monkeypatch):
    _setup(monkeypatch, env)
    from corp import db
    from corp.api import app
    c = TestClient(app)
    m = wcall(c)[1]["members"]
    assert m["count"] is None and m["source"] is None                # реєстру ще немає
    db.kv_set("members", {"total": 812, "paid": 790})
    m = wcall(c)[1]["members"]
    assert m["count"] == 812 and m["source"] == "settings"
    b1 = db.ex("INSERT INTO bureaus(code,name,ord,active) VALUES('ФЕУП','Профбюро ФЕУП',1,1)")
    b2 = db.ex("INSERT INTO bureaus(code,name,ord,active) VALUES('ФМЕ','Профбюро ФМЕ',2,1)")
    for name, b, grp, left in [("Чумак Аліна Сергіївна", b1, "21Е", None), ("Петренко Петро Петрович", b1, "11Е", None),
                               ("Дорошенко Кіра Миколаївна", b2, "31М", None), ("Вибулий Іван Іванович", b2, "41М", "2026-06-30")]:
        db.ex("INSERT INTO members(full_name,bureau_id,course,grp,joined_on,left_on,source) VALUES(?,?,?,?,?,?,'import')",
              name, b, 2, grp, "2025-09-01", left)
    r = wcall(c, ["Чумак Аліна Сергіївна", "ДОРОШЕНКО Кіра Миколаївна", "Невідома Особа", "Аліна ЧУМАК"])[1]
    assert r["members"]["count"] == 3 and r["members"]["source"] == "registry"
    assert {x["code"]: x["count"] for x in r["members"]["by_bureau"]} == {"ФЕУП": 2, "ФМЕ": 1}
    ppl = r["people"]
    assert ppl["Чумак Аліна Сергіївна"]["faculty"] == "ФЕУП" and ppl["Чумак Аліна Сергіївна"]["group"] == "21Е"
    assert ppl["ДОРОШЕНКО Кіра Миколаївна"]["group"] == "31М"
    assert "Невідома Особа" not in ppl
    assert ppl["Аліна ЧУМАК"]["group"] == "21Е"                       # SPILKA пише «Ім'я ПРІЗВИЩЕ»
    assert "full_name" not in str(r["members"])                      # персональних даних у підсумку немає
