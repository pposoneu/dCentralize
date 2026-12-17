"""Реєстр членів із SPILKA (захищений канал), шифрування ПІБ, борг за внесками, справи про виключення."""
import json
import time
from datetime import date

import httpx
import pytest

from corp import config, db, dues, expel, link, linkproto as lp, notify, risks, sync, vault
from corp.categorize import Txn

SECRET = "x" * 40
TODAY = date(2026, 11, 23)
DUES_CAT = "Членські профвнески студентів (100%)"


# ------------------------------------------------------------------ протокол
def _exchange(payload, secret_c=SECRET, secret_s=SECRET, pinned_server=None, pinned_client=None, nonces=None, tamper=False):
    server_key, client_key = lp.new_private(), lp.new_private()
    body, state = lp.client_request("t/ch", secret_c, client_key, {"a": 1})
    resp, cpub = lp.serve(body, "t/ch", secret_s, server_key, pinned_client, lambda q: {"q": q, **payload}, nonces or lp.NonceStore())
    if tamper:
        ct = bytearray(lp.b64d(resp["ct"]))
        ct[5] ^= 1
        resp["ct"] = lp.b64e(bytes(ct))
    data, spub = lp.client_open(state, resp, pinned_server)
    return data, spub, server_key, client_key, cpub


def test_link_protocol_roundtrip_and_attacks():
    data, spub, sk, ck, cpub = _exchange({"members": [{"uid": "1", "full_name": "Тест"}]})
    assert data["members"][0]["full_name"] == "Тест" and data["q"] == {"a": 1}
    assert spub == lp.pub_raw(sk) and cpub == lp.pub_raw(ck)
    with pytest.raises(lp.LinkError, match="Підпис"):
        _exchange({}, secret_s="y" * 40)                         # інший секрет — запит не приймається
    with pytest.raises(lp.LinkError, match="цілісності"):
        _exchange({}, tamper=True)                               # зміна шифротексту виявляється
    with pytest.raises(lp.LinkError, match="закріпленим"):
        _exchange({}, pinned_server=b"\x00" * 32)                # підміна ключа сервера
    with pytest.raises(lp.LinkError, match="закріпленим"):
        _exchange({}, pinned_client=b"\x00" * 32)                # чужий клієнт
    with pytest.raises(lp.LinkError, match="закороткий"):
        _exchange({}, secret_c="short", secret_s="short")
    # повтор і прострочення
    store, server_key, client_key = lp.NonceStore(), lp.new_private(), lp.new_private()
    body, _ = lp.client_request("t/ch", SECRET, client_key)
    lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, store)
    with pytest.raises(lp.LinkError, match="Повтор"):
        lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, store)
    with pytest.raises(lp.LinkError, match="Прострочено|прострочено"):
        lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, lp.NonceStore(), now=time.time() + 3600)
    # відповідь не можна підставити до іншого запиту
    b1, s1 = lp.client_request("t/ch", SECRET, client_key)
    b2, s2 = lp.client_request("t/ch", SECRET, client_key)
    r1, _ = lp.serve(b1, "t/ch", SECRET, server_key, None, lambda q: {}, lp.NonceStore())
    with pytest.raises(lp.LinkError):
        lp.client_open(s2, r1, None)


def test_link_sealed_request():
    """Зашифрований запит (поле qe, profBOT): вміст запиту не видно в тілі, читає лише сервер із закріпленим ключем."""
    server_key, client_key, other = lp.new_private(), lp.new_private(), lp.new_private()
    secret_q = {"op": "upsert", "full_name": "Петренко Олена", "phone": "+380501112233"}
    body, state = lp.client_request("t/ch", SECRET, client_key, secret_q, server_pub=lp.pub_raw(server_key))
    raw = json.dumps(body, ensure_ascii=False)
    assert "Петренко" not in raw and "380501112233" not in raw and "q" not in body["req"]
    resp, _ = lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {"got": q}, lp.NonceStore(), require_sealed=True)
    data, _ = lp.client_open(state, resp, lp.pub_raw(server_key))
    assert data["got"] == secret_q
    # інший ключ сервера (клієнт закріпив старий) — запит не читається
    body, _ = lp.client_request("t/ch", SECRET, client_key, secret_q, server_pub=lp.pub_raw(other))
    with pytest.raises(lp.LinkError, match="не розшифровано"):
        lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, lp.NonceStore())
    # підміна qe ламає підпис запиту
    body, _ = lp.client_request("t/ch", SECRET, client_key, secret_q, server_pub=lp.pub_raw(server_key))
    qe = bytearray(lp.b64d(body["req"]["qe"]))
    qe[20] ^= 1
    body["req"]["qe"] = lp.b64e(bytes(qe))
    with pytest.raises(lp.LinkError, match="Підпис"):
        lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, lp.NonceStore())
    # сервер вимагає шифрування: відкритий запит відхиляється, крім дозволених (hello)
    need = lambda q: q.get("op") != "hello"  # noqa: E731
    body, _ = lp.client_request("t/ch", SECRET, client_key, secret_q)
    with pytest.raises(lp.LinkError, match="зашифрованим"):
        lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {}, lp.NonceStore(), require_sealed=need)
    body, st = lp.client_request("t/ch", SECRET, client_key, {"op": "hello"})
    resp, _ = lp.serve(body, "t/ch", SECRET, server_key, None, lambda q: {"ok": True}, lp.NonceStore(), require_sealed=need)
    assert lp.client_open(st, resp, None)[0]["ok"] is True


# ------------------------------------------------------------------ синхронізація з SPILKA
def _spilka_members():
    return [
        {"uid": "u1", "full_name": "Коваленко Анна Олегівна", "faculty": "ФЕУП", "group": "38П", "status": "member", "joined_on": "2024-09-01",
         "position": "Голова профбюро", "phone": "+380000000000"},
        {"uid": "u2", "full_name": "Шевчук Іван Петрович", "faculty": "ФЕУП", "group": "16/1", "status": "member", "joined_on": "2026-09-05"},
        {"uid": "u3", "full_name": "Бондар Марія Сергіївна", "faculty": "ФМЕ", "group": "25м", "status": "member", "joined_on": "2024-09-01"},
        {"uid": "u4", "full_name": "Ткаченко Олег Іванович", "faculty": "ФМЕ", "group": "41Е", "status": "left", "left_on": "2026-10-01",
         "leave_reason": "voluntary", "joined_on": "2023-09-01"},
        {"uid": "u5", "full_name": "Заявник Новий", "faculty": "ФМЕ", "status": "applied"},
        {"uid": "u6", "full_name": "Мельник Дарина Олексіївна", "faculty": "ФФБС", "group": "21Ф", "status": "member", "joined_on": "2025-02-01"},
        {"uid": "u7", "full_name": "Литвин Софія Василівна", "faculty": "ФФБС", "group": "31Ф", "status": "member", "joined_on": "2024-09-01"},
    ]


OFFICIALS = [{"faculty": "ФФБС", "position": "Секретар профбюро", "name": "Ольга СТОРОННЯ"}]


def _server(members_fn):
    skey = lp.new_private()
    store = lp.NonceStore()
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == link.PATH
        body = json.loads(req.content)
        try:
            resp, cpub = lp.serve(body, link.CHANNEL, seen.get("secret", SECRET), skey, seen.get("c"),
                                  lambda q: {"members": members_fn(), "officials": OFFICIALS, "generated_at": "x"}, store)
        except lp.LinkError as e:
            return httpx.Response(403, json={"detail": str(e)})
        seen["c"] = cpub
        return httpx.Response(200, json=resp)
    return httpx.Client(transport=httpx.MockTransport(handler)), skey


@pytest.fixture()
def linked(env, monkeypatch):
    monkeypatch.setenv("SPILKA_LINK_URL", "http://spilka-engine:8000")
    monkeypatch.setenv("SPILKA_LINK_SECRET", SECRET)
    config.reload()
    vault.reset()
    return env


def test_spilka_sync_encrypts_and_minimises(linked):
    members = _spilka_members()
    client, skey = _server(lambda: members)
    st = link.sync("t", client)
    assert st["ok"] and st["received"] == 7 and st["members"] == 6 and st["active"] == 5
    raw = db.q("SELECT ext_id, full_name, grp, course, source FROM members ORDER BY ext_id")
    assert all(r["full_name"].startswith("e1.") for r in raw)             # ПІБ у базі лише зашифровано
    assert "Коваленко" not in (config.settings.data_dir / "corp.db").read_bytes().decode("latin-1")
    lst = {m["ext_id"]: m for m in risks.members_list()}
    assert lst["spilka:u1"]["full_name"] == "Коваленко Анна Олегівна" and lst["spilka:u1"]["course"] == 3
    assert "spilka:u5" not in lst                                         # заявники не переносяться
    assert lst["spilka:u4"]["left_on"] == "2026-10-01" and lst["spilka:u4"]["leave_reason"] == "voluntary"
    assert {b["code"] for b in risks.bureaus()} == {"ФЕУП", "ФМЕ", "ФФБС"}
    assert any(s["holder"] == "Коваленко Анна Олегівна" for s in risks.staff())
    assert any(s["holder"] == "Ольга СТОРОННЯ" and s["position"] == "Секретар профбюро" for s in risks.staff())   # з «Посадових осіб»
    assert link.status()["active"] and st["officials"] == 1
    # ключ сервера закріплено після першого обміну; підміна сервера — відмова
    assert db.kv_get("spilka_link_server_pub") == lp.b64e(lp.pub_raw(skey))
    evil, _ = _server(lambda: members)
    with pytest.raises(lp.LinkError, match="закріпленим"):
        link.sync("t", evil)
    assert db.kv_get("spilka_sync")["ok"] is False
    # повторна синхронізація: id стабільні, вибулі з SPILKA видаляються
    mid = lst["spilka:u2"]["id"]
    members.pop(1)
    st = link.sync("t", client)
    assert st["removed"] == 1 and not db.q1("SELECT 1 FROM members WHERE id=?", mid)
    assert db.q1("SELECT id FROM members WHERE ext_id='spilka:u1'")["id"] == lst["spilka:u1"]["id"]


def test_vault_migrates_plaintext(env):
    db.ex("INSERT INTO members(ext_id, full_name, bureau_id, source) VALUES('a', 'Відкрите Ім''я', 1, 'import')")
    assert vault.status(db.connect())["plaintext"] == 1
    vault.migrate(db.connect())
    r = db.q1("SELECT * FROM members WHERE ext_id='a'")
    assert vault.is_enc(r["full_name"]) and vault.member_name(r) == "Відкрите Ім'я"
    assert vault.status(db.connect())["plaintext"] == 0


# ------------------------------------------------------------------ борг
def _txn(i, day, amount, payer, purpose, stipend=False):
    return Txn(ext_id=f"t:{i}", source="oschad", account_key="oschad", ts=f"{day}T10:00:00", amount=amount, description=purpose,
               counterparty="ОНЕУ" if stipend else payer, category=DUES_CAT, kind="deposit")


def _bank():
    tx = [
        # Коваленко — щомісяця «за <місяць>», листопад сплачено наперед
        _txn(1, "2026-08-29", 20, "Коваленко Анна Олегівна", "Сплата внесків за вересень"),
        _txn(2, "2026-09-28", 20, "Коваленко Анна Олегівна", "Сплата внесків за жовтень"),
        _txn(3, "2026-10-29", 20, "Коваленко Анна Олегівна", "Сплата внесків за листопад"),
        # Бондар — сплатила лише вересень
        _txn(4, "2026-09-10", 20, "Бондар Марія Сергіївна", "Внесок"),
        # Мельник — за неї платить мама, ім'я в призначенні (родовий відмінок), за вересень–листопад
        _txn(5, "2026-09-03", 60, "Мельник Ольга Петрівна", "Профспілкові внески від Мельник Дарини Олексіївни (вересень-листопад)"),
        # ОНЕУ — відрахування зі стипендії за вересень і жовтень
        _txn(6, "2026-10-12", 310, "", "Вiдрах.вiд.член.профвн.iз соц.стип.за 09.26р.1%, зг.заяв студентiв.", stipend=True),
        _txn(7, "2026-11-11", 305, "", "Вiдрах.вiд.член.профвн.iз соц.стип.за 10.26р.1%, зг.заяв студентiв.", stipend=True),
        # нерозпізнаний платіж
        _txn(8, "2026-11-20", 20, "Невідомий Платник", "внесок"),
        # банк даних: операція 22.11 (дані охоплюють поточний місяць)
        Txn(ext_id="t:9", source="oschad", account_key="oschad", ts="2026-11-22T10:00:00", amount=-5.0, description="Комісія банку",
            counterparty="Банк", category="Розрахунково-касове обслуговування", kind="withdrawal"),
    ]
    sync.stage(tx)


def test_debt_categories(linked):
    client, _ = _server(_spilka_members)
    link.sync("t", client)
    _bank()
    dues.set_settings({"since": "2026-09", "fee": 20}, "t")
    lst = {m["full_name"]: m for m in risks.members_list()}
    dues.set_method(lst["Литвин Софія Василівна"]["id"], "stipend", "заява на відрахування", "t")
    r = dues.compute(TODAY)
    assert r["eval_month"] == "2026-11" and not r["stale"]
    by = {lst[n]["id"]: n for n in lst}
    res = {by[mid]: d for mid, d in r["members"].items()}
    k = res["Коваленко Анна Олегівна"]
    assert k["debt_months"] == 0 and k["category"]["label"] == "Немає" and k["category"]["color"] == "green"
    b = res["Бондар Марія Сергіївна"]
    assert b["debt_list"] == ["2026-10", "2026-11"] and b["category"]["label"] == "2 місяці" and b["category"]["color"] == "yellow"
    m = res["Мельник Дарина Олексіївна"]
    assert m["debt_months"] == 0 and m["payments"][0]["match"] == "purpose"
    s = res["Литвин Софія Василівна"]
    assert s["method"] == "stipend" and s["debt_list"] == ["2026-11"]          # за листопад ОНЕУ ще не перерахував
    n = res["Шевчук Іван Петрович"]                                             # вступив 05.09.2026, жодного внеску
    assert n["debt_months"] == 3 and n["reliable"] and n["category"]["color"] == "red" and n["category"]["label"] == "3 місяці"
    assert r["unmatched"] and r["unmatched"][0]["payer"] == "Невідомий Платник"
    # ручне призначення нерозпізнаного платежу
    dues.assign("t:8", lst["Шевчук Іван Петрович"]["id"], "t")
    assert dues.compute(TODAY)["members"][lst["Шевчук Іван Петрович"]["id"]]["debt_months"] == 2
    # ризик заборгованості за профбюро
    auto = {x["auto_key"]: x for x in risks.compute_auto(TODAY)}
    feup = [x for k_, x in auto.items() if k_.startswith("dues_debt:")]
    assert feup and all(x["probability"] and x["impact"] for x in feup)


def test_expel_cases_mail_strike_and_fuse(linked, monkeypatch):
    client, _ = _server(_spilka_members)
    link.sync("t", client)
    _bank()
    dues.set_settings({"since": "2026-09", "fee": 20, "mass_limit": 10}, "t")
    sent = []
    monkeypatch.setattr("corp.mailer.send", lambda to, subj, body, atts=None: sent.append((to, subj, [a[0] for a in atts or []])) or True)
    monkeypatch.setattr("corp.mailer.configured", lambda: True)
    res = expel.run("t", TODAY)
    assert res["created"] == 1 and res["sent"] == 1                       # лише Шевчук: 3 місяці, надійні дані
    c = expel.cases()[0]
    assert c["status"] == "sent" and c["full_name"] == "Шевчук Іван Петрович" and c["debt_months"] == 3
    assert vault.is_enc(db.q1("SELECT name_enc FROM expel_cases WHERE id=?", c["id"])["name_enc"])
    to, subj, atts = sent[0]
    assert set(to) == {"comitee@pposoneu.org", "finance@pposoneu.org"} and "Шевчук" in subj and any(a.endswith(".docx") for a in atts)
    from docx import Document
    text = "\n".join(p.text for p in Document(expel.file_path(c["id"], 0)).paragraphs)
    for w in ("ДОВІДКА", "ПОВІДОМЛЕННЯ", "ПОДАННЯ", "ПОСТАНОВА (ПРОЄКТ)", "Шевчук Іван Петрович", "60,00"):
        assert w in text
    assert c["ai"] == "шаблон"                                              # ШІ не налаштовано → шаблон
    q = db.q("SELECT * FROM notify_outbox")
    assert len(q) == 1 and q[0]["status"] == "pending" and json.loads(q[0]["files"])   # Strike ще не підключено — чекає в черзі
    assert q[0]["channel"] == "strike"
    # повторний прохід не дублює справу; після оплати — закривається з повідомленням
    assert expel.run("t", TODAY)["created"] == 0
    sync.stage([_txn(20, "2026-11-23", 60, "Шевчук Іван Петрович", "Сплата внесків за вересень-листопад")])
    res = expel.run("t", TODAY)
    assert res["closed"] == 1 and expel.cases()[0]["status"] == "paid" and "погашено" in sent[-1][1]
    # запобіжник: забагато нових справ — надсилання утримується
    dues.set_settings({"mass_limit": 1, "since": "2026-06"}, "t")
    res = expel.run("t", TODAY)
    assert res["created"] >= 2 and res["held"] == res["created"] and "утримано" in sent[-1][1]
    assert all(c["status"] == "held" for c in expel.cases() if c["open"])
    assert expel.release_held("t")["released"] == res["created"]


def _strike_env(monkeypatch, to="comitee@pposoneu.org, finance@pposoneu.org"):
    for k in ("STRIKE_NOTIFY_USERS",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("STRIKE_URL", "http://strike-core:8000")
    monkeypatch.setenv("STRIKE_NOTIFY_SECRET", "notify-secret")
    monkeypatch.setenv("STRIKE_NOTIFY_TO", to)
    config.reload()


def test_strike_notify_via_strike_bot(env, monkeypatch):
    """Окремого бота немає: VNESOK підписаним запитом просить бота Strike надіслати сповіщення з документами."""
    import hashlib, hmac
    _strike_env(monkeypatch)
    f = env / "a.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    notify.enqueue("strike", "Справа № 1", "<b>Справа № 1</b>", [{"path": str(f), "name": "Справа_1.pdf", "mime": "application/pdf"}], ref="case-1")
    notify.enqueue("strike", "Другий запис черги", ref="old")
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "strike-core" and req.url.path == "/strike/api/notify"
        body = req.read()
        boundary = req.headers["content-type"].split("boundary=")[1].encode()
        parts = {}
        for chunk in body.split(b"--" + boundary)[1:-1]:
            head, _, data = chunk.partition(b"\r\n\r\n")
            name = head.split(b'name="')[1].split(b'"')[0].decode()
            parts[name] = data[:-2]
        meta_b = parts["meta"]
        ts, nonce, sig = (req.headers[k] for k in ("x-strike-timestamp", "x-strike-nonce", "x-strike-signature"))
        want = hmac.new(b"notify-secret", f"{ts}.{nonce}.POST./strike/api/notify.".encode() + meta_b, hashlib.sha256).hexdigest()
        assert sig == want
        meta = json.loads(meta_b)
        calls.append(meta)
        for k, v in meta["files"].items():
            assert hashlib.sha256(parts[k]).hexdigest() == v["sha256"]
        return httpx.Response(200, json={"sent": [{"user_id": "@comitee:s"}, {"user_id": "@finance:s"}], "unknown": []})
    res = notify.flush(httpx.Client(transport=httpx.MockTransport(handler)))
    assert res == {"sent": 2, "failed": 0, "pending": 0}
    assert calls[0]["to"] == ["comitee@pposoneu.org", "finance@pposoneu.org"] and calls[0]["source"] == "vnesok"
    assert calls[0]["ref"] == "case-1" and calls[0]["html"] == "<b>Справа № 1</b>" and list(calls[0]["files"]) == ["file0"]
    assert calls[1]["text"].startswith("Другий запис") and calls[1]["files"] == {}
    st = notify.status()
    assert st["strike_configured"] and "finance@pposoneu.org" in st["room"] and st["sent"] >= 2


def test_strike_notify_errors_and_defaults(env, monkeypatch):
    _strike_env(monkeypatch, to="")
    assert config.settings.strike_notify_to == config.settings.expel_emails       # за замовчуванням — ті самі адресати
    notify.enqueue("strike", "Справа № 2", ref="case-2")
    res = notify.flush(httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(404, json={"detail": "Жоден адресат не має активного акаунта Strike"}))))
    assert res["failed"] == 1 and res["pending"] == 1
    assert "Жоден адресат" in notify.status()["last_error"]
    monkeypatch.setenv("STRIKE_NOTIFY_SECRET", "")
    config.reload()
    assert not notify.strike_configured()                                           # без секрету — черга чекає
    assert notify.flush(httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500))))["pending"] == 1


def test_local_ai_only(env, monkeypatch):
    from corp import ai
    for url, local in (("http://host.docker.internal:11434/v1", True), ("http://ollama:11434/v1", True), ("http://192.168.1.5:11434/v1", True),
                       ("https://api.openai.com/v1", False)):
        monkeypatch.setenv("AI_PROVIDER", "openai")
        monkeypatch.setenv("AI_BASE_URL", url)
        config.reload()
        assert ai.is_local() is local
    # модель вигадала число — текст відкидається, лишається шаблон
    monkeypatch.setenv("AI_BASE_URL", "http://ollama:11434/v1")
    config.reload()
    facts = {"as_of": "23.11.2026", "n_text": "3 місяці", "months": "вересень 2026, жовтень 2026, листопад 2026", "amount": "60,00",
             "last_date": "", "method": "особисто", "limit_text": "3 місяці", "notice_text": "14 днів"}
    monkeypatch.setattr(ai, "complete", lambda *a, **k: "Зазначений член Профспілки має борг 999 грн, що триває вже понад рік і "
                                                         "свідчить про систематичне ухилення від сплати членських внесків.")
    assert expel.compose_reason(facts)[1] == "шаблон"
    good = ("Зазначений член Профспілки не сплачує членські профспілкові внески протягом 3 місяці, сума заборгованості становить "
            "60,00 грн. Повідомлення зі строком погашення 14 днів надіслано.")
    monkeypatch.setattr(ai, "complete", lambda *a, **k: good)
    txt, who = expel.compose_reason(facts)
    assert txt == good and who.startswith("локальний ШІ")


def test_default_url_and_derived_secret(env, monkeypatch):
    monkeypatch.delenv("SPILKA_LINK_SECRET", raising=False)
    monkeypatch.delenv("SPILKA_LINK_URL", raising=False)
    monkeypatch.setenv("CORP_ENGINE_SECRET", "e" * 48)
    config.reload()
    assert config.settings.spilka_link_url == "http://docs-engine:8000"
    assert link.configured() and link.secret() == lp.derived_secret("e" * 48, link.CHANNEL) and not link.active()
    assert link.status()["secret_source"] == "CORP_ENGINE_SECRET"
    monkeypatch.setenv("SPILKA_LINK_URL", "off")
    config.reload()
    assert not link.configured()


def test_stipend_hint_from_spilka(linked):
    members = _spilka_members()
    members[5]["pay_hint"] = "stipend"            # Мельник: у SPILKA прив'язана заява про відрахування зі стипендії
    client, _ = _server(lambda: members)
    link.sync("t", client)
    _bank()
    dues.set_settings({"since": "2026-09"}, "t")
    lst = {m["full_name"]: m for m in risks.members_list()}
    d = dues.compute(TODAY)["members"][lst["Мельник Дарина Олексіївна"]["id"]]
    assert d["method"] == "stipend" and d["method_hint"] == "stipend" and d["method_set"] == "auto"
    dues.set_method(lst["Мельник Дарина Олексіївна"]["id"], "individual", None, "t")      # ручне рішення Головного бухгалтера важливіше
    assert dues.compute(TODAY)["members"][lst["Мельник Дарина Олексіївна"]["id"]]["method"] == "individual"


def test_strike_notify_to_specific_people(env, monkeypatch):
    """Листи на підпис і ЄДР — конкретним особам у Strike (замість пошти); без адресатів — STRIKE_NOTIFY_TO."""
    _strike_env(monkeypatch)
    got = []
    monkeypatch.setattr(notify, "_strike_send",
                        lambda c, text, html, files, ref, to=None: got.append((text, to)) or {"sent": [], "unknown": []})
    notify.enqueue("strike", "A", to=["Comitee@pposoneu.org", "", "не-адреса"])
    notify.enqueue("strike", "B")
    res = notify.flush(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))))
    assert got == [("A", ["comitee@pposoneu.org"]), ("B", None)] and res["sent"] == 2


def test_signing_goes_to_strike(env, monkeypatch):
    from corp import db, signing
    _strike_env(monkeypatch)
    monkeypatch.setattr(notify, "flush_bg", lambda: None)
    res = {}
    signing._to_strike("Документи ППОС ОНЕУ на підпис\n…", [{"path": "/tmp/x.pdf", "name": "Zvit.pdf", "mime": "application/pdf"}],
                       {"director": "comitee@pposoneu.org", "finance_director": "finance@pposoneu.org"}, [{"id": 7}, {"id": 8}], res)
    row = db.q1("SELECT * FROM notify_outbox ORDER BY id DESC LIMIT 1")
    assert res["strike"] == ["comitee@pposoneu.org", "finance@pposoneu.org"]
    assert json.loads(row["recipients"]) == ["comitee@pposoneu.org", "finance@pposoneu.org"] and row["ref"] == "sign:7,8"
    assert json.loads(row["files"])[0]["name"] == "Zvit.pdf"
    monkeypatch.setenv("STRIKE_NOTIFY_SECRET", "")
    config.reload()
    res = {}
    signing._to_strike("x", [], {"director": "comitee@pposoneu.org"}, [{"id": 9}], res)
    assert res["strike"] == []                                          # Strike не підключено — нічого не ставиться в чергу
