import base64
import json
from datetime import date, datetime, timezone

import httpx
import pytest

import kepfix
from corp import db, ledger, mono, reports, render, signing, sync


def _mono_transport(items, balance):
    calls = []

    def handler(req: httpx.Request):
        calls.append(str(req.url))
        assert req.headers["X-Token"] == "tok"
        if req.url.path == "/ext/v1/accounts":
            return httpx.Response(200, json=[{"iban": "UA503220010000026003700023549", "currency": 980, "balance": balance}])
        if req.url.path.startswith("/ext/v1/statement/UA503220010000026003700023549/"):
            parts = req.url.path.split("/")
            frm, to = int(parts[-2]), int(parts[-1])
            limit = int(req.url.params.get("limit"))
            sel = sorted([i for i in items if frm <= i["time"] <= to], key=lambda i: -i["time"])[:limit]
            return httpx.Response(200, json=sel)
        return httpx.Response(404)
    return httpx.MockTransport(handler), calls


def ts(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def test_mono_business_sync_links_oschad_transfer(env, monkeypatch):
    sync.import_oschad(trigger="test")
    items = [
        {"id": "m1", "time": ts("2026-10-25T20:00:10"), "amount": 729185, "description": "Переказ залишку з Ощадбанку",
         "counterName": "ППО СТУДЕНТІВ ОДЕСЬКОГО НАЦІОНАЛЬНОГО ЕКОНОМІЧНОГО УНІВЕРСИТЕТУ", "counterEdrpou": "35991611",
         "counterIban": "UA073288450000026008300337645", "currencyCode": "UAH", "status": "DONE"},
        {"id": "m2", "time": ts("2026-11-03T09:00:00"), "amount": 6000, "description": "Сплата членських внесків за жовтень-грудень",
         "counterName": "Іваненко Олена Петрівна", "counterEdrpou": "1234567890", "currencyCode": "UAH", "status": "DONE"},
        {"id": "m3", "time": ts("2026-11-05T12:00:00"), "amount": -150000, "description": "Оплата оренди зали для проведення заходу «День студента»",
         "counterName": "ТОВ Зала", "counterEdrpou": "12345678", "currencyCode": "UAH", "status": "DONE"},
        {"id": "m4", "time": ts("2026-11-06T12:00:00"), "amount": -5000, "description": "Комісія за обслуговування рахунку",
         "counterName": "АТ Універсал Банк", "counterEdrpou": "21133352", "currencyCode": "UAH", "status": "DONE"},
        {"id": "m5", "time": ts("2026-11-07T12:00:00"), "amount": -10000, "description": "pending", "status": "PENDING"},
    ]
    balance = (729185 + 6000 - 150000 - 5000) / 100
    transport, calls = _mono_transport(items, balance)
    monkeypatch.setattr("corp.config.settings.mono_backfill_from", "2026-10-01")
    client = mono.MonoClient(token="tok", mode="auto", transport=transport, sleep=lambda s: None)
    res = sync.sync_mono("test", client=client)
    assert res["status"] == "ok", res
    assert res["mode"] == "business"
    assert res["fetched"] == 5
    # дзеркальний переказ не дублюється
    rows = {r["ext_id"]: dict(r) for r in db.q("SELECT * FROM staging WHERE source='mono'")}
    assert rows["mono:m1"]["linked_to"] is not None
    assert "mono:m5" not in rows  # PENDING пропущено
    assert rows["mono:m2"]["category"] == "Членські профвнески студентів (100%)"
    assert rows["mono:m3"]["category"] == "Культурно-масова робота"
    assert rows["mono:m4"]["category"] == "Банківське обслуговування"
    # залишок організації = баланс monobank (Ощадбанк обнулено)
    total = round(sum(e.amount for e in ledger.entries()), 2)
    assert abs(total - balance) < 0.005, (total, balance)
    # повторна синхронізація нічого не дублює
    res2 = sync.sync_mono("test", client=mono.MonoClient(token="tok", mode="business", transport=transport, sleep=lambda s: None))
    assert res2["staged"]["new"] == 0


def test_monokep_request_signed(env, monkeypatch):
    sync.import_oschad(trigger="test")
    sync.push_to_firefly(); sync.refresh_mirror()
    from corp import org
    org.set_finance_director({"full_name": "Мусієнко Ольга Дмитрівна", "email": "fd@example.org", "tin": "1000000002"}, "t")
    z = reports.generate("zvit", on=date(2026, 11, 8), actor="t")
    render.render(reports.get_doc(z["id"]), "t")
    info = signing.generate_key()
    sent = {}

    def fake_request(method, url, params=None, json=None, headers=None, timeout=None):
        sent.update(method=method, url=url, json=json, headers=headers, params=params)
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        pub = serialization.load_pem_public_key(signing.public_pem().encode())
        path = httpx.URL(url).path
        pub.verify(base64.b64decode(headers["X-Sign"]), (headers["X-Time"] + path).encode(), ec.ECDSA(hashes.SHA256()))
        assert headers["X-Key-Id"] == info["key_id"]
        if path.endswith("/create"):
            return httpx.Response(200, json={"requestId": "req-1", "deeplink": "https://mbnk.app/kep/req-1"})
        if path.endswith("/status"):
            name = json_doc["name"]
            return httpx.Response(200, json={"documents": [{"name": name, "status": "signed", "signers": [
                {"name": "СУШКОВ ІВАН ОЛЕГОВИЧ", "tin": "1000000001", "certSerial": "A1", "signature": base64.b64encode(b"sig1").decode(), "date": "2026-11-09T10:00:00Z"},
                {"name": "МУСІЄНКО ОЛЬГА ДМИТРІВНА", "tin": "1000000002", "certSerial": "B2", "signature": base64.b64encode(b"sig2").decode(), "date": "2026-11-09T11:00:00Z"}]}]})
        return httpx.Response(404)

    monkeypatch.setattr(signing.httpx, "request", fake_request)
    # API monoКЕП повертає CAdES-підпис геша, а не PAdES-B-LTA — за замовчуванням вимкнено
    with pytest.raises(signing.SigningError, match="PAdES-B-LTA"):
        signing.send_for_signing([z["id"]], "monokep", "t")
    assert not sent
    monkeypatch.setattr(signing, "MONOKEP_API_ENABLED", True)          # регресія коду API на майбутнє
    res = signing.send_for_signing([z["id"]], "monokep", "t")
    assert res["deeplink"].startswith("https://")
    json_doc = sent["json"]["documents"][0]
    assert json_doc["hashType"] == "Dstu256" and len(json_doc["hash"]) == 64
    assert sent["json"]["oneSigner"] is False
    assert reports.get_doc(z["id"])["status"] == "signing"
    signing.poll()
    d = reports.get_doc(z["id"])
    assert d["status"] == "signed", [dict(s) for s in d["signatures"]]
    assert {s["role"] for s in d["signatures"] if s["status"] == "signed"} == {"director", "finance_director"}


def test_manual_signing_and_archive(env):
    sync.import_oschad(trigger="test"); sync.push_to_firefly(); sync.refresh_mirror()
    from corp import org
    org.set_finance_director({"full_name": "Мусієнко Ольга Дмитрівна", "email": "fd@example.org"}, "t")
    k = reports.generate("kosht", on=date(2026, 11, 8), actor="t", conference="2026-11-20")
    render.render(reports.get_doc(k["id"]), "t")
    signing.send_for_signing([k["id"]], "manual", "t")
    doc = reports.get_doc(k["id"])
    pdf = open(db.q1("SELECT path FROM doc_files WHERE id=?", signing._pdf_files(doc)[0]["id"])["path"], "rb").read()
    dcert, dkey = kepfix.make_cert(cn="Сушков Іван Олегович", surname="Сушков", given="Іван Олегович", tax="1000000001")
    fcert, fkey = kepfix.make_cert(cn="Мусієнко Ольга Дмитрівна", surname="Мусієнко", given="Ольга Дмитрівна", tax="1000000002")
    # окремий .p7s, PAdES без архівної позначки часу, інший PDF, чужий КЕП — відмова
    for role, name, data, want in (("director", "k.pdf.p7s", kepfix.cms(pdf, dcert, dkey, detached=True), "PAdES-B-LTA"),
                                   ("director", "k.pdf", kepfix.pades_lta(pdf, dcert, dkey, level="B-LT"), "PAdES-B-LTA"),
                                   ("director", "k.pdf", kepfix.pades_lta(b"%PDF-1.7 other", dcert, dkey), "інший документ"),
                                   ("director", "k.pdf", kepfix.pades_lta(pdf, fcert, fkey), "іншої особи")):
        with pytest.raises(signing.SigningError, match=want):
            signing.upload_signed(k["id"], role, name, data, "t", "")
    assert reports.get_doc(k["id"])["status"] == "signing"
    signed1 = kepfix.pades_lta(pdf, dcert, dkey)
    signing.upload_signed(k["id"], "director", "k.pdf", signed1, "t", "")
    assert reports.get_doc(k["id"])["status"] == "partially_signed"
    # Головний бухгалтер підписує вже підписаний Головою PDF — в архіві один файл з обома підписами
    signing.upload_signed(k["id"], "finance_director", "k2.pdf", kepfix.pades_lta(signed1, fcert, fkey), "t", "")
    d = reports.get_doc(k["id"])
    assert d["status"] == "signed"
    names = {s["role"]: s["signer_name"] for s in d["signatures"] if s["status"] == "signed"}
    assert names == {"director": "Сушков Іван Олегович", "finance_director": "Мусієнко Ольга Дмитрівна"}
    with pytest.raises(PermissionError):
        reports.edit(k["id"], {"rows|2.01|plan": 1}, "t")


def test_mono_opening_balance_applied(env):
    sync.import_oschad(trigger="test"); sync.push_to_firefly(); sync.refresh_mirror()  # рахунок mono вже створено
    items = [{"id": "x1", "time": ts("2026-11-03T09:00:00"), "amount": 10000, "description": "внесок", "counterName": "Петренко Петро Петрович",
              "counterEdrpou": "1234567890", "status": "DONE"}]
    transport, _ = _mono_transport(items, 7291.85 + 100 + 500)  # у банку на 500 більше, ніж видно з операцій
    import corp.config as cfg
    cfg.settings.mono_backfill_from = "2026-11-01"
    res = sync.sync_mono("test", client=mono.MonoClient(token="tok", mode="business", transport=transport, sleep=lambda s: None))
    assert res["status"] == "ok"
    mono_bal = sum(e.amount for e in ledger.entries() if e.account.startswith("monobank"))
    assert abs(mono_bal - (7291.85 + 100 + 500)) < 0.005, mono_bal
