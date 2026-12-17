"""profBOT ↔ VNESOK: канал link v1, списання підписки у внесках, історія розміру внеску, витрати за місяцями."""
import json
from datetime import date

import pytest

from corp import config, db, dues, ledger, linkproto as lp, monthly
from corp.ledger import Entry

SECRET = "profbot-pay-secret-for-tests-0123456789"
CH = "profbot->vnesok"
_CLIENT = lp.new_private()


@pytest.fixture
def bot(env, monkeypatch):
    from fastapi.testclient import TestClient
    from corp.api import app
    client = TestClient(app)
    monkeypatch.setattr(config.settings, "profbot_secret", SECRET)
    db.kv_set("bot_link_client_pub", None)
    state = {"server": None}

    def call(query, *, sealed=True, headers=None):
        if sealed and state["server"] is None:
            call({"op": "hello"}, sealed=False)
        body, st = lp.client_request(CH, lp.derived_secret(SECRET, CH), _CLIENT, query, server_pub=state["server"] if sealed else None)
        r = client.post("/api/link/bot", json=body, headers=headers or {})
        if r.status_code != 200:
            return r
        data, spub = lp.client_open(st, r.json(), state["server"])
        state["server"] = spub
        return data
    yield call
    db.ex("DELETE FROM dues_charges")


def _e(day, amount, article, cp="", desc="", kind=None, ext=None):
    return Entry(date=day, ts=day + "T10:00:00", amount=amount, kind=kind or ("in" if amount > 0 else "out"), category=None,
                 article=article, account="UAH", counterparty=cp, description=desc, ext_id=ext or f"{day}-{amount}-{article}")


def test_channel_security(bot):
    assert bot({"op": "hello"}, sealed=False)["system"] == "VNESOK"
    assert bot({"op": "member_dues", "member_id": "x"}, sealed=False).status_code == 403
    assert bot({"op": "hello"}, sealed=False, headers={"X-Corp-Secret": "x"}).status_code == 403


def test_subscription_charges_cover_months_and_fee_history(bot, monkeypatch):
    db.ex("DELETE FROM members WHERE ext_id LIKE 'spilka:bot-%'")
    db.ex("INSERT INTO members(ext_id, full_name, bureau_id, joined_on, source, updated_at) VALUES(?,?,?,?,?,?)",
          "spilka:bot-u1", None, None, "2026-09-10", "spilka", db.now_iso())
    mid = db.q1("SELECT id FROM members WHERE ext_id='spilka:bot-u1'")["id"]
    old = dict(db.kv_get("dues_settings") or {})
    try:
        db.kv_set("dues_settings", {**old, "fee": 20.0, "since": "2026-09", "fee_history": []})
        dues.invalidate()
        # 20 → 40 грн із грудня 2026: старі місяці — за 20 грн
        dues.set_settings({"fee": 40, "fee_from": "2026-12"}, "test")
        st = dues.settings()
        assert dues.fee_at(st, dues.ym(2026, 11)) == 20.0 and dues.fee_at(st, dues.ym(2026, 12)) == 40.0
        for day in ("2026-09-25", "2026-10-25", "2026-11-25"):
            assert bot({"op": "dues_charge", "member_id": "bot-u1", "sub_id": "sub-A", "amount_kop": 4000,
                        "charged_at": day + "T12:00:00+02:00", "status": "success", "purpose": "Членський внесок"})["new"]
        again = bot({"op": "dues_charge", "member_id": "bot-u1", "sub_id": "sub-A", "amount_kop": 4000,
                     "charged_at": "2026-11-25T12:00:00+02:00", "status": "success"})
        assert again["new"] is False                                        # повтор не дублюється
        bot({"op": "dues_charge", "member_id": "bot-u1", "sub_id": "sub-A", "amount_kop": 4000,
             "charged_at": "2026-12-25T12:00:00+02:00", "status": "failed"})
        # еквайринг на рахунку — загальна сума, не «нерозпізнаний» платіж
        es = [_e("2026-11-27", 117.5, "1.01-a", cp="АТ «Універсал Банк»", desc="Відшкодування за операціями еквайрингу 25.11"),
              _e("2026-12-27", -15.0, "2.08", desc="Комісія банку")]       # банківські дані охоплюють грудень
        res = dues.compute(today=date(2026, 12, 28), es=es)
        d = res["members"][mid]
        assert d["method"] == "subscription" and d["debt_list"] == ["2026-12"]      # грудневе списання не пройшло
        assert d["debt_amount"] == 40.0 and d["paid_total"] == 120.0
        assert not res["unmatched"] and res["acquiring"][0]["amount"] == 117.5
        assert any(p["match"] == "subscription" for p in d["payments"])
        monkeypatch.setattr(dues, "compute", lambda *a, **k: res)
        s = bot({"op": "member_dues", "member_id": "bot-u1"})
        assert s["found"] and s["total_uah"] == 120.0 and s["debt_months"] == 1 and "листопад 2026" in s["note"]
        assert bot({"op": "member_dues", "member_id": "nobody"})["found"] is False
        assert "Статус" in bot({"op": "dues_charge", "member_id": "bot-u1", "sub_id": "s", "amount_kop": 1,
                                "charged_at": "2026-11-01", "status": "weird"})["error"]
    finally:
        db.kv_set("dues_settings", old)
        db.ex("DELETE FROM members WHERE ext_id LIKE 'spilka:bot-%'")
        dues.invalidate()


def test_fee_change_does_not_turn_old_payments_into_debt(env):
    st = {"fee": 40.0, "fee_history": [{"from": "2026-12", "fee": 40.0, "prev": 20.0}]}
    assert dues.fee_at(st, dues.ym(2026, 10)) == 20.0
    st2 = {"fee": 20.0, "fee_history": []}
    assert dues.fee_at(st2, dues.ym(2030, 1)) == 20.0


def test_monthly_expenses_and_ai_guard(bot, monkeypatch):
    es = [_e("2026-10-03", -9200, "2.01"), _e("2026-10-12", -6000, "2.11"), _e("2026-10-20", -1150.5, "2.08"),
          _e("2026-10-21", 500, "1.01-a"), _e("2026-10-22", -300, "x", kind="transfer"), _e("2026-09-05", -700, "unallocated")]
    monkeypatch.setattr(ledger, "entries", lambda: es)
    monkeypatch.setattr(ledger, "first_date", lambda es=None: "2026-01-01")
    f = monthly.facts("2026-10", es)
    assert f["total"] == 16350.5 and [c["name"] for c in f["categories"]][0] == "Культурно-масова робота"
    assert monthly.facts("2026-09", es)["categories"][0]["name"].startswith("Не розподілено")
    # ШІ «вигадав» число — текст не приймається; правильний — кешується
    monkeypatch.setattr(monthly.ai, "provider", lambda: "openai")
    monkeypatch.setattr(monthly.ai, "complete", lambda *a, **k: "Усього 99999 ₴")
    assert monthly.export(["2026-10"], background=False)[0]["text"] is None
    good = "За жовтень 2026 витрачено 16350,5 ₴.\nКультурно-масова робота — 9200 ₴\nМатеріальна допомога — 6000 ₴\nГосподарські витрати — 1150,5 ₴"
    monkeypatch.setattr(monthly.ai, "complete", lambda *a, **k: good)
    assert monthly.export(["2026-10"], background=False)[0]["text"] == good
    r = bot({"op": "expenses_monthly", "months": ["2026-10", "2026-09", "bad"]})
    assert [m["month"] for m in r["months"]] == ["2026-10", "2026-09"] and r["months"][0]["text"] == good
    from corp import wiki
    assert wiki._monthly(date(2026, 11, 25))[0]["month"] == "2026-10"
    assert json.dumps(r, ensure_ascii=False).count("контрагент") == 0
