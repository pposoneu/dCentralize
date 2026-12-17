"""Залишки: вхідні залишки рахунків у Firefly III з українськими назвами службових рахунків.

Регресія: раніше бік операції «opening balance» визначався за англійськими словами «initial balance» у назві
службового рахунку. У Firefly III з мовою uk_UA він зветься «Початковий баланс для …», тому вхідний залишок
потрапляв на службовий рахунок зі знаком «−» і всі залишки ставали від'ємними.
"""
from datetime import date

from corp import analytics, db, ledger, reports, sync
from corp.periods import Period


def _load():
    assert sync.import_oschad(trigger="test")["verify"]["ok"]
    assert sync.push_to_firefly()["failed"] == 0
    sync.refresh_mirror()


def _check_balances():
    es = ledger.entries()
    names = {e.account for e in es}
    assert not any(n.startswith("Початковий баланс") for n in names), names
    # вхідний залишок попереднього рахунку Ощадбанку — додатний, на самому рахунку
    ob = [e for e in es if e.kind == "opening"]
    assert ob and all(e.amount > 0 for e in ob), [(e.account, e.amount) for e in ob]
    assert any(abs(e.amount - 44301.56) < 0.005 and e.account.startswith("Ощадбанк · попередній") for e in ob)
    d = analytics.dashboard(today=date(2026, 11, 18))
    assert abs(d["balance_now"] - 7291.85) < 0.005
    bal = {b["account"]: b["balance"] for b in d["balances"]}
    assert all(v > -0.005 for v in bal.values()), bal
    # залишок ніде не від'ємний і різниця між сусідніми місяцями = рух за місяць (доходи − витрати + інше)
    prev = 0.0
    for m in d["months"]:
        assert m["balance_end"] > -0.005, m
        assert abs(m["balance_end"] - prev - m["change"]) < 0.01, m
        prev = m["balance_end"]
    # півріччя: кінцевий = початковий + доходи − витрати (вхідних залишків усередині немає)
    f = analytics.period_facts(Period(2, 2025), es)
    assert f["opening"] > 0 and f["closing"] > 0
    assert abs(f["closing"] - (f["opening"] + f["income"] - f["expense"])) < 0.01
    return d


def test_opening_balance_with_localized_service_account(env):
    _load()
    raw = db.q("SELECT * FROM mirror WHERE type='opening balance'")
    assert raw and all(r["source_name"].startswith("Початковий баланс для") for r in raw)
    assert all(r["source_type"] == "Initial balance account" for r in raw)
    d = _check_balances()
    # залишок на кінець жовтня 2026 = 7 291,85 (усе переказано на monobank)
    oct26 = next(m for m in d["months"] if m["month"] == "2026-10")
    assert abs(oct26["balance_end"] - 7291.85) < 0.005


def test_opening_balance_old_mirror_without_types(env):
    """Дзеркало, збережене до оновлення (без типів рахунків), — бік визначається за рахунками організації."""
    _load()
    db.ex("UPDATE mirror SET source_type=NULL, destination_type=NULL")
    _check_balances()


def test_zvit_balances_positive(env):
    _load()
    d = reports.generate("zvit", on=date(2026, 11, 8), actor="t")
    data = d["data"] if "data" in d else d
    o, c = data["opening"]["fact"], data["closing"]["fact"]
    assert o > 0 and c > 0, (o, c)
