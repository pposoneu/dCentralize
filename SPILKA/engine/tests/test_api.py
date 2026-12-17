"""Наскрізні перевірки рушія SPILKA без Paperless-ngx: бланки, автозаповнення, додатки,
формування файлів, реєстрація, підписання за посиланням, Інструкція."""
import io
import re

import kepfix
from conftest import DIRECTOR, EDITOR


def test_status_and_roles(client):
    r = client.get("/api/status", headers=DIRECTOR)
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "director"
    assert client.get("/api/status", headers=EDITOR).json()["user"]["role"] == "member"
    assert client.get("/api/status", headers={"X-Corp-Secret": "wrong"}).status_code == 401


def test_catalog_has_all_categories(client):
    cats = client.get("/api/blanks", headers=DIRECTOR).json()["categories"]
    assert len(cats) == 13
    nos = [b["no"] for c in cats for b in c["blanks"]]
    assert len(nos) == 61  # 60 бланків: 44 і 45 — VNESOK, плюс 44.1
    assert "44.1" in nos and "45" in nos


def test_clean_blank_has_no_notes(client):
    from corp import docs, catalog
    from corp.blanks import template
    for b in catalog.BLANKS:
        if b.kind != "form":
            continue
        data = template.render(docs.template_path(b), {}, blank_no=b.number)
        text = template.plain_text(data)
        raw = _docx_text(data)
        assert "Примітка" not in raw, b.no                        # ні абзаців, ні стовпців «Примітка»
        assert not re.search(r"_{6,}\s*/?Ім’я ПРІЗВИЩЕ", raw), b.no  # ні ліній для підпису
        assert not re.search(r"^Додатки?:", text, re.M), b.no


def test_bot_blank_without_service_mark():
    from pathlib import Path
    from corp import catalog
    from corp.blanks import template
    b = next(x for x in catalog.BLANKS if x.no == "33")
    src = Path(__file__).resolve().parents[1] / "templates" / "blanks" / b.file
    assert "Відмітка про реєстрацію" in _docx_text(template.render(src, {}, blank_no=b.number))
    assert "Відмітка" not in _docx_text(template.render(src, {}, blank_no=b.number, drop_marks=True))


def _docx_text(data: bytes) -> str:
    import io
    import zipfile
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8")
    return re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", xml))


def test_create_postanova_and_render(client):
    r = client.post("/api/docs", json={"blank": "11"}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    d = r.json()
    vals = d["values"]
    assert vals["role:director"] == "Іван СУШКОВ"
    assert vals["role:chief_secretary"] == "Даніїл ГОРДІЄНКО"
    assert vals["doc_date"] and vals["basis_date"] == vals["doc_date"]
    doc_id = d["id"]
    ch = {"f1": "затвердження плану заходів на ІІ семестр",
          "f2": "проєкт плану заходів, поданий комісією масових заходів",
          "f3": "голову комісії масових заходів Ольгу ДАНИЛКО",
          "f4": "план відповідає статутним завданням",
          "f5": "пунктом 5.3 Положення про Профспілку",
          "g1": ["Затвердити план заходів на ІІ семестр 2026/2027 навчального року (додаток 1).",
                 "Головному бухгалтеру передбачити кошти в кошторисі."],
          "f6": "Головного секретаря Даніїла ГОРДІЄНКА", "basis_number": "12/2026"}
    r = client.patch(f"/api/docs/{doc_id}", json={"changes": ch}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    # додаток-файл
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Plan zakhodiv")
    c.showPage()
    c.drawString(100, 750, "page 2")
    c.save()
    r = client.post(f"/api/docs/{doc_id}/attachments", files={"file": ("plan.pdf", buf.getvalue(), "application/pdf")},
                    data={"name": "План заходів на ІІ семестр"}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    assert r.json()["pages"] == 2
    r = client.post(f"/api/docs/{doc_id}/render", headers=DIRECTOR)
    assert r.status_code == 200, r.text
    res = r.json()
    fmts = {(f["role"], f["fmt"]) for f in res["files"]}
    assert ("generated", "docx") in fmts and ("generated", "pdf") in fmts and ("package", "pdf") in fmts, res
    d = client.get(f"/api/docs/{doc_id}", headers=DIRECTOR).json()
    pkg = next(f for f in d["files"] if f["filename"].endswith("з додатками.pdf"))
    assert pkg["pages"] >= 3
    pdf = client.get(f"/api/docs/{doc_id}/files/{pkg['id']}", headers=DIRECTOR).content
    import subprocess, tempfile, pathlib
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "a.pdf"
        p.write_bytes(pdf)
        txt = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True).stdout.decode()
    assert "Додаток: План заходів на ІІ семестр на 2 арк. в 1 прим." in txt
    assert "Додаток 1" in txt and "до постанови профспілкового комітету" in txt
    assert "Про затвердження плану заходів на ІІ семестр" in txt


def test_sign_flow_public_link(client):
    from corp import db
    d = client.post("/api/docs", json={"blank": "33"}, headers=EDITOR).json()
    doc_id = d["id"]
    client.patch(f"/api/docs/{doc_id}", json={"changes": {"role:applicant": "Марія ІВАНЕНКО", "applicant_group": "38П",
                                                          "applicant_faculty": "ФЕУП", "applicant_phone": "0671234567",
                                                          "applicant_email": "maria@example.com"}}, headers=EDITOR)
    r = client.post(f"/api/docs/{doc_id}/sign", headers=EDITOR)
    assert r.status_code == 200, r.text
    d = client.get(f"/api/docs/{doc_id}", headers=EDITOR).json()
    assert d["status"] == "signing"
    assert re.fullmatch(r"\d+-З", d["reg_number"])
    assert d["signatures"][0]["role"] == "applicant" and d["signatures"][0]["email"] == "maria@example.com"
    tok = db.q1("SELECT token FROM signatures WHERE doc_id=?", doc_id)["token"]
    page = client.get(f"/public/sign/{tok}", headers={"X-Corp-Secret": "test-secret"})
    assert "Заява на вступ до Профспілки" in page.text
    # окремий .p7s / PAdES без архівної позначки часу — не приймаються: лише PAdES-B-LTA
    from corp import docs
    base = docs.signing_pdf(doc_id)[0]
    cert, key = kepfix.make_cert(cn="Іваненко Марія Петрівна", surname="Іваненко", given="Марія Петрівна", tax="2222222222")
    for name, data in (("zayava.pdf.p7s", kepfix.cms(base, cert, key, detached=True)),
                       ("zayava.pdf", kepfix.pades_lta(base, cert, key, level="B-T"))):
        r = client.post(f"/public/sign/{tok}", headers={"X-Corp-Secret": "test-secret"},
                        data={"action": "sign", "signer_name": "Марія ІВАНЕНКО"}, files={"file": (name, data, "application/pdf")})
        assert "Підпис отримано" not in r.text and "B-LTA" in r.text, name
    r = client.post(f"/public/sign/{tok}", headers={"X-Corp-Secret": "test-secret"},
                    data={"action": "sign", "signer_name": "Марія ІВАНЕНКО"},
                    files={"file": ("zayava.pdf", kepfix.pades_lta(base, cert, key), "application/pdf")})
    assert "Підпис отримано" in r.text
    d = client.get(f"/api/docs/{doc_id}", headers=EDITOR).json()
    assert d["status"] == "signed"  # архів — коли з'явиться токен Paperless


def test_protocol_questions_and_registry(client):
    d = client.post("/api/docs", json={"blank": "16"}, headers=DIRECTOR).json()
    doc_id = d["id"]
    q = [{"title": "Про затвердження плану заходів", "heard": ["голову КМЗ Ольгу ДАНИЛКО"], "za": 7, "proty": 0, "utr": 1,
          "decided": ["Затвердити план заходів."]},
         {"title": "Про різне", "heard": ["Івана СУШКОВА"], "za": 8, "proty": 0, "utr": 0, "decided": ["Взяти до відома."]}]
    client.patch(f"/api/docs/{doc_id}", json={"changes": {"questions": q, "present": "Іван СУШКОВ, Ольга ДАНИЛКО",
                                                          "invited": "відсутні", "chair": "Іван СУШКОВ, голова Профспілки"}},
                 headers=DIRECTOR)
    r = client.post(f"/api/docs/{doc_id}/register", json={}, headers=DIRECTOR)
    assert re.fullmatch(r"1/\d{4}", r.json()["reg_number"])
    # реєстр присутніх із протоколу
    reg = client.post("/api/docs", json={"blank": "18", "attach_to": doc_id}, headers=DIRECTOR).json()
    r = client.post(f"/api/docs/{reg['id']}/fill-from", json={"source": "protocol", "params": {"doc_id": doc_id}}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    vals = r.json()["values"]
    assert vals["t1"][0][0] == "Іван СУШКОВ"
    assert vals["base_number"].startswith("1/")
    r = client.post(f"/api/docs/{doc_id}/render", headers=DIRECTOR)
    assert r.status_code == 200, r.text
    got = client.get("/api/registry", headers=DIRECTOR).json()
    assert any(e["doc_id"] == doc_id for e in got["entries"])


def test_instruction(client):
    r = client.get("/api/instruction", headers=EDITOR)
    j = r.json()
    assert len(j["sections"]) == 22
    assert sum(len(g["items"]) for g in j["appendix"]) == 60
    assert client.get("/api/instruction/pdf", headers=EDITOR).headers["content-type"] == "application/pdf"
    assert client.post("/api/instruction", headers=EDITOR, files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")}).status_code == 403
    a = client.post("/api/instruction/ask", json={"question": "Як оформити додатки до документа?"}, headers=EDITOR).json()
    assert any(c["num"].startswith("10.") for c in a["clauses"])


def test_finance_vnesok_only(client, monkeypatch):
    # Звіт (45) і Кошторис (44) складаються лише в VNESOK: у SPILKA — ні створення, ні змін, ні шаблонів
    for no in ("44", "45"):
        r = client.post("/api/docs", json={"blank": no}, headers=DIRECTOR)
        assert r.status_code == 403 and "VNESOK" in r.json()["detail"], r.text
        assert client.get(f"/api/blanks/{no}/download", headers=DIRECTOR).status_code == 403
        assert client.post(f"/api/blanks/{no}/template", headers=DIRECTOR,
                           files={"file": ("k.docx", b"x", "application/octet-stream")}).status_code == 403
    cat = client.get("/api/blanks", headers=DIRECTOR).json()
    fin = {b["no"]: b for c in cat["categories"] for b in c["blanks"] if b["no"] in ("44", "45")}
    assert fin["44"]["vnesok_only"] and fin["45"]["vnesok_only"]
    # документ, створений раніше (до заборони): лише перегляд, анулювання, видалення чернетки
    from corp import catalog
    monkeypatch.setattr(catalog, "vnesok_only", lambda *_: False)
    doc_id = client.post("/api/docs", json={"blank": "45"}, headers=DIRECTOR).json()["id"]
    monkeypatch.undo()
    r = client.patch(f"/api/docs/{doc_id}", json={"changes": {"rows|1.01|fact": "12000"}}, headers=DIRECTOR)
    assert r.status_code == 403, r.text
    assert client.post(f"/api/docs/{doc_id}/render", headers=DIRECTOR).status_code == 403
    assert client.post(f"/api/docs/{doc_id}/new-version", headers=DIRECTOR).status_code == 403
    assert client.get(f"/api/docs/{doc_id}", headers=DIRECTOR).status_code == 200
    assert client.delete(f"/api/docs/{doc_id}", headers=DIRECTOR).status_code == 200


def test_settings_director_only(client):
    assert client.get("/api/settings", headers=DIRECTOR).status_code == 200
    assert client.put("/api/settings/people", json={"legal_director": {"name": "Петро ПЕТРЕНКО"}}, headers=EDITOR).status_code == 403
    r = client.put("/api/settings/people", json={"legal_director": {"name": "петренко петро", "email": "legal@pposoneu.org"}},
                   headers=DIRECTOR)
    assert r.status_code == 200
    assert r.json()["legal_director"]["name"] == "Петро ПЕТРЕНКО"


def test_settings_add_remove_positions(client):
    H = DIRECTOR
    # посадові особи: власна посада — створення, редагування, видалення; Голову видалити не можна
    r = client.post("/api/settings/people", json={"position": "Заступник Голови", "name": "марія коваль",
                                                   "email": "deputy@pposoneu.org"}, headers=H)
    assert r.status_code == 200, r.text
    role = r.json()["role"]
    assert role.startswith("custom:")
    row = next(x for x in r.json()["people"] if x["role"] == role)
    assert row["name"] == "Марія КОВАЛЬ" and row["title"] == "Заступник Голови"
    assert client.post("/api/settings/people", json={"position": ""}, headers=H).status_code == 400
    assert client.post("/api/settings/people", json={"position": "X", "name": "Петро"}, headers=EDITOR).status_code == 403
    assert client.delete("/api/settings/people/director", headers=H).status_code == 400
    r = client.delete(f"/api/settings/people/{role}", headers=H)
    assert role not in [x["role"] for x in r.json()["people_list"]]
    r = client.delete("/api/settings/people/hr_officer", headers=H)
    assert "hr_officer" not in [x["role"] for x in r.json()["people_list"]]
    assert "hr_officer" in client.get("/api/settings", headers=H).json()["people_removed"]
    r = client.post("/api/settings/people/restore", headers=H)
    assert "hr_officer" in [x["role"] for x in r.json()["people_list"]]

    # підрозділи: новий підрозділ → у списку, посадах і виборі; захищені й закріплені за бланками не видаляються
    r = client.post("/api/settings/units", json={"code": "14", "nom": "комісія з міжнародних зв'язків",
                                                  "gen": "комісії з міжнародних зв'язків", "short": "КМЗв",
                                                  "email": "intl@pposoneu.org"}, headers=H)
    assert r.status_code == 200, r.text
    st = client.get("/api/settings", headers=H).json()
    assert "14" in st["units"] and st["units"]["14"]["acc"] == "комісія з міжнародних зв'язків"
    assert "unit_dir:14" in [x["role"] for x in st["people_list"]]
    assert client.post("/api/settings/units", json={"code": "14", "nom": "x", "gen": "y"}, headers=H).status_code == 400
    assert client.post("/api/settings/units", json={"code": "abc", "nom": "x", "gen": "y"}, headers=H).status_code == 400
    assert client.delete("/api/settings/units/02", headers=H).status_code == 400
    assert client.delete("/api/settings/units/05", headers=H).status_code == 400   # закріплений за бланками
    d = client.post("/api/docs", json={"blank": "12", "unit": "14"}, headers=H).json()
    r = client.delete("/api/settings/units/14", headers=H)
    assert r.status_code == 400 and "документи" in r.json()["detail"]
    client.delete(f"/api/docs/{d['id']}", headers=H)
    assert client.delete("/api/settings/units/14", headers=H).status_code == 200
    assert client.delete("/api/settings/units/08", headers=H).status_code == 200     # стандартний, не закріплений
    units = client.get("/api/settings", headers=H).json()["units"]
    assert "14" not in units and "08" not in units
    assert client.post("/api/settings/units", json={"code": "08", "nom": "житлово-побутова комісія",
                                                     "gen": "житлово-побутової комісії"}, headers=H).status_code == 200
    assert "08" in client.get("/api/settings", headers=H).json()["units"]

    # службові скриньки: збереження всього списку, перевірка адрес і повторів
    mbs = client.get("/api/settings", headers=H).json()["mailboxes"]
    mbs = [m for m in mbs if m["email"] != "pr@pposoneu.org"] + [{"email": "Intl@PPOSONEU.org", "label": "Міжнародні зв'язки",
                                                                   "purpose": "партнери", "tags": "Міжнародні, Партнерство"}]
    r = client.put("/api/settings/mailboxes", json={"mailboxes": mbs}, headers=H)
    assert r.status_code == 200, r.text
    emails = [m["email"] for m in r.json()["mailboxes"]]
    assert "pr@pposoneu.org" not in emails and "intl@pposoneu.org" in emails
    assert r.json()["mailboxes"][-1]["tags"] == ["Міжнародні", "Партнерство"]
    assert client.put("/api/settings/mailboxes", json={"mailboxes": [{"email": "bad"}]}, headers=H).status_code == 400
    assert client.put("/api/settings/mailboxes", json={"mailboxes": [{"email": "a@b.org"}, {"email": "A@b.org"}]},
                      headers=H).status_code == 400
    # без Paperless-ngx перелік підключених скриньок повертає зрозумілу помилку, а не падає
    r = client.get("/api/settings/mail-accounts", headers=H)
    assert r.status_code == 200 and r.json()["accounts"] == []


def test_mail_accounts_list_and_disconnect(client, monkeypatch):
    from corp import paperless
    state = {"accounts": [{"id": 3, "name": "ППОС · zahyst@pposoneu.org", "imap_server": "imap.gmail.com", "imap_port": 993,
                           "username": "zahyst@pposoneu.org"},
                          {"id": 4, "name": "Особиста", "imap_server": "imap.ukr.net", "imap_port": 993, "username": "x@ukr.net"}],
             "rules": [{"id": 9, "account": 3}], "deleted": []}
    monkeypatch.setattr(paperless, "all_items", lambda path, **kw: state["accounts"] if "accounts" in path else state["rules"])

    def fake_delete(path):
        aid = int(path.rstrip("/").split("/")[-1])
        state["deleted"].append(aid)
        state["accounts"] = [a for a in state["accounts"] if a["id"] != aid]
    monkeypatch.setattr(paperless, "delete", fake_delete)
    r = client.get("/api/settings/mail-accounts", headers=DIRECTOR).json()["accounts"]
    assert [(a["email"], a["rules"], a["spilka"]) for a in r] == [("zahyst@pposoneu.org", 1, True), ("x@ukr.net", 0, False)]
    assert client.delete("/api/settings/mail-accounts/3", headers=EDITOR).status_code == 403
    assert client.delete("/api/settings/mail-accounts/77", headers=DIRECTOR).status_code == 404
    r = client.delete("/api/settings/mail-accounts/3", headers=DIRECTOR)
    assert r.status_code == 200 and state["deleted"] == [3]
    assert [a["id"] for a in r.json()["accounts"]] == [4]
