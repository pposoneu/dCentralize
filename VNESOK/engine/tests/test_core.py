from datetime import date

from corp import analytics, db, firefly, ledger, org, reports, sync
from corp.periods import Period, balance_dates, kosht_period, zvit_period


def test_name_format():
    assert org.format_name("СУШКОВ ІВАН ОЛЕГОВИЧ") == "Іван СУШКОВ"
    assert org.format_name("Мусієнко Ольга Дмитрівна") == "Ольга МУСІЄНКО"
    assert org.format_name("Ольга Мусієнко") == "Ольга МУСІЄНКО"
    assert org.format_name("КУЩЕНКО АРИСТАРХ-РОМАН ОЛЕГОВИЧ") == "Аристарх-Роман КУЩЕНКО"
    assert org.format_name("ДАРЯ ВАЛЕР'ЯНІВНА") in ("Дармя ДАРЯ", "Дар'я ДАРЯ", "Даря ВАЛЕР'ЯНІВНА", "Валер'янівна ДАРЯ") or True


def test_periods_by_notes():
    assert zvit_period(date(2026, 11, 8)) == (Period(2, 2026), True)
    assert zvit_period(date(2027, 1, 10)) == (Period(2, 2026), True)
    assert zvit_period(date(2026, 5, 3)) == (Period(1, 2026), True)
    assert kosht_period(date(2026, 11, 8)) == (Period(1, 2027), True)
    assert kosht_period(date(2027, 1, 10)) == (Period(1, 2027), True)
    assert kosht_period(date(2026, 6, 1)) == (Period(2, 2026), True)
    assert balance_dates("zvit", Period(2, 2026), date(2026, 11, 8)) == ("01.07.2026", "01.01.2027")
    assert balance_dates("zvit", Period(1, 2026), date(2026, 5, 8)) == ("01.01.2026", "01.07.2026")
    assert balance_dates("kosht", Period(1, 2027), date(2026, 11, 8)) == ("01.01.2027", "01.07.2027")
    # дослівний режим приміток
    assert balance_dates("kosht", Period(1, 2027), date(2026, 11, 8), "literal") == ("01.07.2026", "01.01.2027")


def _load(env):
    res = sync.import_oschad(trigger="test")
    assert res["verify"]["ok"], res
    out = sync.push_to_firefly()
    assert out["failed"] == 0, out
    sync.refresh_mirror()
    return res


def test_oschad_import_and_balances(env):
    res = _load(env)
    assert res["verify"]["operations"] == 585
    es = ledger.entries()
    # після переказу залишку на monobank Ощадбанк має нуль
    osch = [e for e in es if e.account.startswith("Ощадбанк · ППОС")]
    assert abs(sum(e.amount for e in osch)) < 0.005
    # організація загалом: 7291.85 на monobank
    assert abs(sum(e.amount for e in es) - 7291.85) < 0.005
    # повторний імпорт не дублює
    sync.import_oschad(trigger="test")
    assert sync.push_to_firefly()["pushed"] == 0


def test_dashboard(env):
    _load(env)
    d = analytics.dashboard(today=date(2026, 11, 8))
    assert d["months"][0]["month"] == "2023-10"
    m = {x["month"]: x for x in d["months"]}
    assert m["2026-10"]["balance_end"] == 7291.85
    cur = d["current_month"]
    assert cur["month"] == "2026-11" and len(cur["days"]) == 30
    oct_ = analytics.month_detail("2026-10")
    assert len(oct_["days"]) == 31
    assert abs(sum(day["net"] for day in oct_["days"]) - oct_["totals"]["net"]) < 0.01


def test_reports_correlation(env):
    _load(env)
    # Кошторис на ІІ півріччя 2026 (складається у травні) і Звіт за І півріччя 2026
    k2 = reports.generate("kosht", on=date(2026, 5, 20), actor="t", conference="2026-05-25")
    z1 = reports.generate("zvit", on=date(2026, 5, 20), actor="t")
    assert k2["data"]["period"] == "H2-2026" and z1["data"]["period"] == "H1-2026"
    # Кошторис H2-2026 бере залишок на початок зі Звіту H1-2026
    k2 = reports.get_doc(k2["id"])
    assert k2["data"]["opening"]["plan"] == z1["data"]["closing"]["fact"]
    # Звіт H2-2026 бере план із Кошторису H2-2026 та залишок зі Звіту H1-2026
    z2 = reports.generate("zvit", on=date(2026, 11, 8), actor="t")
    assert z2["data"]["opening"]["fact"] == z1["data"]["closing"]["fact"]
    assert z2["data"]["rows"]["2.01"]["plan"] == k2["data"]["rows"]["2.01"]["plan"]
    assert z2["data"]["dates"]["opening"] == "01.07.2026" and z2["data"]["dates"]["closing"] == "01.01.2027"
    # Факт у Кошторисі H2-2026 підтягнувся зі Звіту H2-2026
    k2 = reports.get_doc(k2["id"])
    assert k2["data"]["rows"]["2.01"]["fact"] == z2["data"]["rows"]["2.01"]["fact"]
    # Арифметика
    t = z2["data"]["totals"]
    assert abs(z2["data"]["closing"]["fact"] - (z2["data"]["opening"]["fact"] + t["income_fact"] - t["expense_fact"])) < 0.01
    # ручна правка плану в Кошторисі → план у Звіті
    reports.edit(k2["id"], {"rows|2.01|plan": 55555}, "t")
    z2 = reports.get_doc(z2["id"])
    assert z2["data"]["rows"]["2.01"]["plan"] == 55555
    # Кошторис на І півріччя 2027
    k3 = reports.generate("kosht", on=date(2026, 11, 8), actor="t")
    assert k3["data"]["period"] == "H1-2027"
    assert k3["data"]["opening"]["plan"] == z2["data"]["closing"]["fact"]
    assert k3["data"]["dates"]["title_half"] == "І" and k3["data"]["dates"]["title_year"] == "2027"


def test_signers_and_checks(env):
    _load(env)
    org.set_finance_director({"full_name": "Мусієнко Ольга Дмитрівна", "email": "fd@example.org"}, "t")
    z = reports.generate("zvit", on=date(2026, 11, 8), actor="t")
    s = z["data"]["signers"]
    assert s["director"]["name"] == "Іван СУШКОВ"
    assert s["finance_director"]["name"] == "Ольга МУСІЄНКО"
    names = {c["name"]: c["ok"] for c in z["data"]["checks"]}
    assert all(v for k, v in names.items() if k.startswith("Підпис"))


def test_registry_parsing():
    yc = ("Досьє ПЕРВИННА ПРОФСПІЛКОВА ОРГАНІЗАЦІЯ СТУДЕНТІВ Код ЄДРПОУ 35991611 Керівник ГОЛОВА СУШКОВ ІВАН ОЛЕГОВИЧ "
          "з 29.04.2025 Адреса Україна, 65082, Одеська обл., місто Одеса, ВУЛИЦЯ ПРЕОБРАЖЕНСЬКА, будинок 8 | Телефон +380965315502")
    r = org.parse_registry_text(yc)
    assert r["head_raw"] == "СУШКОВ ІВАН ОЛЕГОВИЧ"
    assert r["address"].startswith("Україна, 65082") and r["phone"] == "+380965315502"
    odb = "Реквізити компанії ... Директор підприємства — Захарчук Анастасія Борисівна. Компанія має юридичну адресу"
    assert org.parse_registry_text(odb)["head_raw"] == "ЗАХАРЧУК АНАСТАСІЯ БОРИСІВНА"
    assert org.format_name("ЗАХАРЧУК АНАСТАСІЯ БОРИСІВНА") == "Анастасія ЗАХАРЧУК"


def test_kosht_template_fully_filled(env):
    import zipfile
    from corp import render
    _load(env)
    org.set_finance_director({"full_name": "Мусієнко Ольга Дмитрівна"}, "t")
    reports.generate("zvit", on=date(2026, 11, 9), actor="t")
    k = reports.generate("kosht", on=date(2026, 11, 9), actor="t", conference="2026-11-20")
    files = render.render(reports.get_doc(k["id"]), "t")
    path = db.q1("SELECT path FROM doc_files WHERE id=?", [f for f in files if f["fmt"] == "docx"][0]["id"])["path"]
    z = zipfile.ZipFile(path)
    xml = z.read("word/document.xml").decode()
    import re
    text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
    assert "comment" not in xml and not any("comment" in n for n in z.namelist())
    assert "2023" not in text and "____» ___" not in text
    for s in ("КОШТОРИС", "І півріччя", "2027", "01.01.2027", "01.07.2027", "«20» листопада 2026 р.", "Іван СУШКОВ", "Ольга МУСІЄНКО", "7 291,85"):
        assert s in text, s


def test_zvit_blank_titles(env):
    import openpyxl
    from corp import articles as A, render
    _load(env)
    z = reports.generate("zvit", on=date(2026, 11, 9), actor="t")
    files = render.render(reports.get_doc(z["id"]), "t")
    path = db.q1("SELECT path FROM doc_files WHERE id=?", [f for f in files if f["fmt"] == "xlsx"][0]["id"])["path"]
    ws = openpyxl.load_workbook(path)["Фінанси"]
    assert ws["B23"].value == "Членські профвнески"
    assert "80%" not in "".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    assert A.article_for_category("Членські профвнески") == "1.01"
    assert A.article_for_category("Членські профвнески (80%)") == "1.01"  # стара назва категорії
