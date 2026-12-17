"""«Звіт» і «Кошторис» за півріччя — шаблони VNESOK (корпоративна збірка Firefly III).

З 25.11.2026 ці документи складаються лише в VNESOK (Голова або Головний бухгалтер); у SPILKA створення й зміни
заблоковано (catalog.vnesok_only, api._vnesok_only_guard). Модуль лишається для перегляду бланків 44/45 і документів,
створених раніше: стовпці «За кошторисом» / «Фактично», залишки, підписанти Голова і Головний бухгалтер."""
from __future__ import annotations

import io
import re
import shutil
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

from lxml import etree

from . import articles as A
from . import config, db, org, titles, words
from . import render as rnd
from .blanks.names import is_valid
from .periods import Period, balance_dates, conference_date_text, kosht_period, zvit_period

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS

ZVIT_ROWS = {"1.01": 23, "1.01-a": 24, "1.02": 25, "1.03": 26, "1.04": 27, "passive": 28, "1.05": 29,
             "2.01": 33, "2.02": 34, "2.03": 35, "2.04": 36, "2.05": 37, "2.06": 38, "2.07": 39, "2.08": 40,
             "2.09": 41, "2.10": 42, "2.11": 43, "2.12": 44}


def r2(x):
    return None if x is None else round(float(x) + 0.0, 2)


def template_path(kind: str) -> Path:
    name = "zvit.xls" if kind == "zvit" else "kosht.docx"
    custom = config.settings.data_dir / "templates" / "finance" / name
    return custom if custom.exists() else config.settings.templates_dir / "finance" / name


def _signers() -> dict:
    ps = org.people()
    return {"director": {"title": "Голова", "name": ps["director"].get("name", "")},
            "finance_director": {"title": "Головний бухгалтер", "name": ps.get("finance_director", {}).get("name", "")}}


def new_values(kind: str, on: date | None = None, period_key: str | None = None) -> dict:
    on = on or date.today()
    p = Period.parse(period_key) if period_key else (zvit_period(on) if kind == "zvit" else kosht_period(on))[0]
    o = org.current()
    opening, closing = balance_dates(kind, p, on)
    data: dict[str, Any] = {"kind": kind, "period": p.key, "half": p.half, "year": p.year, "label": p.label,
                            "rows": {a.key: {"plan": None, "fact": None} for a in A.ALL},
                            "opening": {"plan": None, "fact": None}, "closing": {"plan": None, "fact": None},
                            "doc_date": on.isoformat(), "source": "manual"}
    if kind == "zvit":
        data["dates"] = {"opening": opening, "closing": closing, "balance_sheet": closing, "title": f"за {p.roman} півріччя {p.year} року"}
    else:
        data["dates"] = {"opening": opening, "closing": closing, "title_half": p.roman, "title_year": str(p.year),
                         "table_year": str(p.year), "conference": None, "conference_text": conference_date_text(None)}
    data["header"] = {"org_name": o.get("name_doc"), "address": o.get("address", ""), "phone": o.get("phone", ""),
                      "iban": o.get("iban", ""), "bank": o.get("bank", ""), "members_working": 0}
    data["signers"] = _signers()
    data["dues"] = {}
    data["balance_sheet"] = {"assets": {}, "liabilities": {}}
    totals(data)
    return data


def totals(data: dict) -> None:
    rows = data["rows"]

    def s(side, col):
        vals = [rows[a.key][col] for a in A.ALL if a.side == side and rows.get(a.key, {}).get(col) is not None]
        return r2(sum(vals)) if vals else None

    t = {"income_plan": s("income", "plan"), "income_fact": s("income", "fact"),
         "expense_plan": s("expense", "plan"), "expense_fact": s("expense", "fact")}
    data["totals"] = t
    man = data.get("closing_manual") or {}
    for col in ("plan", "fact"):
        if man.get(col):
            continue
        o = data["opening"].get(col)
        if o is None and t[f"income_{col}"] is None and t[f"expense_{col}"] is None:
            data["closing"][col] = None
            continue
        data["closing"][col] = r2((o or 0) + (t[f"income_{col}"] or 0) - (t[f"expense_{col}"] or 0))
    if data.get("kind") == "zvit":
        bs = data.setdefault("balance_sheet", {"assets": {}, "liabilities": {}})
        if data["closing"].get("fact") is not None and not data.get("balance_manual"):
            bs["assets"]["311"] = data["closing"]["fact"]
            bs["liabilities"]["481"] = data["closing"]["fact"]


def apply_changes(vals: dict, changes: dict) -> dict:
    """changes: {"rows|2.01|plan": 100.0, "opening|fact": 5.0, "dates|conference": "2026-12-01", ...}"""
    for path, v in changes.items():
        keys = path.split("|")
        cur = vals
        for k in keys[:-1]:
            cur = cur.setdefault(k, {})
        last = keys[-1]
        if keys[0] in ("rows", "opening", "closing", "balance_sheet"):
            v = None if v in ("", None) else float(str(v).replace(" ", "").replace(" ", "").replace(",", "."))
        cur[last] = v
        if keys[0] == "closing":
            vals.setdefault("closing_manual", {})[keys[1]] = v is not None
        if keys[0] == "balance_sheet":
            vals["balance_manual"] = True
        if path == "dates|conference":
            d = words.parse_date(v)
            vals["dates"]["conference_text"] = conference_date_text(d)
    totals(vals)
    return vals


def subject(vals: dict) -> str:
    k = "Звіт" if vals.get("kind") == "zvit" else "Кошторис"
    return f"{k} {('за ' if vals.get('kind') == 'zvit' else 'на ')}{vals.get('label', '')}"


def checks(vals: dict) -> list[dict]:
    out = []
    t = vals.get("totals") or {}

    def add(name, ok, detail="", level="error"):
        out.append({"name": name, "ok": bool(ok), "detail": detail, "level": "ok" if ok else level})

    any_sum = any(v.get("plan") is not None or v.get("fact") is not None for v in vals["rows"].values())
    add("Суми за статтями внесено", any_sum, "Внесіть суми вручну або підтягніть з VNESOK.", "error")
    for col, label in (("plan", "За кошторисом"), ("fact", "Фактично")):
        o, c = vals["opening"].get(col), vals["closing"].get(col)
        if o is None and c is None:
            continue
        calc = r2((o or 0) + (t.get(f"income_{col}") or 0) - (t.get(f"expense_{col}") or 0))
        add(f"Баланс «{label}»: залишок на кінець = початок + доходи − витрати", c is not None and abs(calc - c) < 0.01,
            f"{o or 0:.2f} + {t.get(f'income_{col}') or 0:.2f} − {t.get(f'expense_{col}') or 0:.2f} = {calc:.2f}; у документі {c}")
    if vals.get("kind") == "kosht":
        c = vals["closing"].get("plan")
        add("Кошторис збалансований (плановий залишок ≥ 0)", c is None or c >= 0, f"Плановий залишок {c}", "warn")
        add("Дата Конференції, що затвердила кошторис, заповнена", bool(vals["dates"].get("conference")),
            "Заповніть дату Конференції перед підписанням.", "warn")
    else:
        bs = vals.get("balance_sheet", {})
        sa = r2(sum(v or 0 for v in bs.get("assets", {}).values()))
        sl = r2(sum(v or 0 for v in bs.get("liabilities", {}).values()))
        add("Баланс: Актив = Пасив", abs((sa or 0) - (sl or 0)) < 0.01, f"Актив {sa}, Пасив {sl}")
    for role, label in (("director", "Голова"), ("finance_director", "Головний бухгалтер")):
        nm = (vals.get("signers", {}).get(role) or {}).get("name") or ""
        add(f"Підпис «{label}»: «Ім’я ПРІЗВИЩЕ» (п. 6.10 Інструкції)", is_valid(nm), nm or "Не заповнено")
    return out


# ------------------------------------------------------------------ VNESOK
def vnesok_configured() -> bool:
    return bool(config.settings.vnesok_url and config.settings.vnesok_secret)


def _vnesok(path: str) -> Any:
    import httpx
    r = httpx.get(config.settings.vnesok_url + path, timeout=60,
                  headers={"X-Corp-Secret": config.settings.vnesok_secret, "X-Corp-User-Email": config.settings.director_email})
    r.raise_for_status()
    return r.json()


def vnesok_list(kind: str) -> list[dict]:
    if not vnesok_configured():
        return []
    docs = _vnesok("/api/reports").get("documents", [])
    return [d for d in docs if d.get("kind") == kind and d.get("status") != "void"]


def import_vnesok(vals: dict, vnesok_doc_id: int) -> dict:
    d = _vnesok(f"/api/reports/{vnesok_doc_id}")
    data = d.get("data") or {}
    if data.get("kind") != vals.get("kind"):
        raise ValueError("Тип документа VNESOK не збігається")
    for k in ("rows", "opening", "closing", "dates", "header", "dues", "balance_sheet", "period", "half", "year", "label"):
        if k in data:
            vals[k] = data[k]
    sig = data.get("signers") or {}
    for role in ("director", "finance_director"):
        if (sig.get(role) or {}).get("name"):
            vals.setdefault("signers", {}).setdefault(role, {})["name"] = sig[role]["name"]
    vals["source"] = f"VNESOK: документ №{vnesok_doc_id}, ред. v{d.get('version')} ({d.get('status_label') or d.get('status')})"
    vals.pop("closing_manual", None)
    totals(vals)
    return vals


# ------------------------------------------------------------------ формування файлів (як у VNESOK)
def _xlsx_template() -> Path:
    src = template_path("zvit")
    if src.suffix.lower() == ".xlsx":
        return src
    import hashlib
    digest = hashlib.sha256(src.read_bytes()).hexdigest()[:16]
    cache = config.settings.data_dir / "cache" / f"zvit_template_{digest}.xlsx"
    if cache.exists():
        return cache
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "zvit_template.xls"
        shutil.copy(src, t)
        out = rnd.lo_convert(t, "xlsx")
        shutil.move(str(out), cache)
    return cache


def _strip_comments(ws) -> None:
    from openpyxl.cell.cell import MergedCell
    for row in ws.iter_rows():
        for c in row:
            if not isinstance(c, MergedCell) and c.comment is not None:
                c.comment = None


def render_zvit(data: dict, out_dir: Path, basename: str) -> dict:
    import openpyxl
    from openpyxl.styles import Alignment
    wb = openpyxl.load_workbook(_xlsx_template())
    ws = wb["Фінанси"] if "Фінанси" in wb.sheetnames else wb.worksheets[0]
    _strip_comments(ws)
    titles.rename_workbook(wb)   # шаблон, завантажений до перейменування посад (20.11.2026)
    num = "#,##0.00"
    h = data["header"]
    ws["F2"] = data["dates"]["title"]
    ws["A4"] = f"Назва ПО: {h['org_name']}"
    ws["A5"] = f"Адреса: {h['address']}"
    ws["A6"] = f"Кількість працюючих членів Профспілки: {h.get('members_working', 0)}"
    d = data.get("dues", {}) or {}

    def put(cell, value, fmt=num):
        ws[cell] = value
        if value is not None and fmt:
            ws[cell].number_format = fmt
            ws[cell].alignment = Alignment(horizontal="right", vertical="center", wrap_text=False)

    put("A13", d.get("total_amount"))
    put("M13", d.get("students_amount"))
    ws["B20"] = f"Залишок бюджетних коштів на {data['dates']['opening']}"
    ws["A45"] = f"Залишок бюджетних коштів на {data['dates']['closing']}"
    put("L20", data["opening"].get("plan"))
    put("N20", data["opening"].get("fact"))
    t = data["totals"]
    put("L21", t.get("income_plan"))
    put("N21", t.get("income_fact"))
    put("L31", t.get("expense_plan"))
    put("N31", t.get("expense_fact"))
    for key, r in ZVIT_ROWS.items():
        title = ws[f"B{r}"].value
        if isinstance(title, str) and title != title.rstrip():
            ws[f"B{r}"] = title.rstrip()
        row = data["rows"].get(key, {})
        put(f"L{r}", row.get("plan"))
        put(f"N{r}", row.get("fact"))
    put("L45", data["closing"].get("plan"))
    put("N45", data["closing"].get("fact"))
    s = data["signers"]
    ws["K47"] = s["director"].get("name") or ""
    ws["K49"] = s["finance_director"].get("name") or ""
    if "Баланс" in wb.sheetnames:
        bs = wb["Баланс"]
        _strip_comments(bs)
        bs["B1"] = f"БАЛАНС на {data['dates']['balance_sheet']}"
        sheet = data.get("balance_sheet", {})
        rows_a = {"311": 19, "301": 18, "313": 20, "331": 21, "372": 22, "377": 23, "92": 38, "949": 39}
        rows_l = {"481": 10, "484": 11, "372": 8, "377": 9, "631": 12, "685": 25, "719/1": 27, "719/2": 28, "719/3": 29,
                  "719/4": 30, "732": 32}
        for code, r in rows_a.items():
            v = (sheet.get("assets") or {}).get(code)
            if v is not None:
                bs[f"D{r}"] = v
                bs[f"D{r}"].number_format = num
        for code, r in rows_l.items():
            v = (sheet.get("liabilities") or {}).get(code)
            if v is not None:
                bs[f"H{r}"] = v
                bs[f"H{r}"].number_format = num
        bs["D40"] = r2(sum(v or 0 for v in (sheet.get("assets") or {}).values()))
        bs["H40"] = r2(sum(v or 0 for v in (sheet.get("liabilities") or {}).values()))
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx = out_dir / f"{basename}.xlsx"
    wb.save(xlsx)
    files: dict = {"xlsx": xlsx}
    for fmt in ("xls", "pdf"):
        try:
            files[fmt] = rnd.lo_convert(xlsx, fmt, out_dir)
        except Exception as e:  # noqa: BLE001
            files[f"{fmt}_error"] = e
    return files


def _texts_between(body, cid: str) -> list:
    out, inside = [], False
    for el in body.iter():
        if el.tag == W + "commentRangeStart" and el.get(W + "id") == cid:
            inside = True
        elif el.tag == W + "commentRangeEnd" and el.get(W + "id") == cid:
            break
        elif inside and el.tag == W + "t":
            out.append(el)
    return out


def _replace_range(body, cid: str, text: str) -> None:
    ts = _texts_between(body, cid)
    if not ts:
        return
    ts[0].text = text
    ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in ts[1:]:
        t.text = ""


def _replace_exact(body, old: str, new: str) -> int:
    n = 0
    for t in body.iter(W + "t"):
        if t.text and t.text.strip() == old.strip():
            t.text = t.text.replace(old.strip(), new)
            n += 1
    return n


def _set_cell(tc, text: str, align: str = "right") -> None:
    p = tc.find(W + "p")
    if p is None:
        p = etree.SubElement(tc, W + "p")
    for r in p.findall(W + "r"):
        p.remove(r)
    ppr = p.find(W + "pPr")
    if ppr is None:
        ppr = etree.SubElement(p, W + "pPr")
        p.insert(0, ppr)
    for ind in ppr.findall(W + "ind"):
        ppr.remove(ind)
    jc = ppr.find(W + "jc")
    if jc is None:
        jc = etree.SubElement(ppr, W + "jc")
    jc.set(W + "val", align)
    r = etree.SubElement(p, W + "r")
    base = ppr.find(W + "rPr")
    if base is not None:
        r.append(etree.fromstring(etree.tostring(base)))
    t = etree.SubElement(r, W + "t")
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _cell_text(tc) -> str:
    return "".join(t.text or "" for t in tc.iter(W + "t")).strip()


def _uah(v):
    if v is None:
        return ""
    s = f"{abs(v):,.2f}".replace(",", " ").replace(".", ",")
    return ("−" if v < 0 else "") + s


def render_kosht(data: dict, out_dir: Path, basename: str) -> dict:
    src = template_path("kosht")
    zin = zipfile.ZipFile(io.BytesIO(titles.rename_docx_bytes(src.read_bytes())))   # назви посад у шаблоні (20.11.2026)
    doc = etree.fromstring(zin.read("word/document.xml"))
    body = doc.find(W + "body")
    comments = {}
    if "word/comments.xml" in zin.namelist():
        croot = etree.fromstring(zin.read("word/comments.xml"))
        for c in croot.iter(W + "comment"):
            comments[c.get(W + "id")] = "".join(t.text or "" for t in c.iter(W + "t"))
    dates = data["dates"]
    for cid, text in comments.items():
        between = "".join(t.text or "" for t in _texts_between(body, cid))
        low = text.lower()
        if "01.07.хххх" in low and "01.01.хххх" in low:
            _replace_range(body, cid, dates["opening"] if low.index("01.07.хххх") < low.index("01.01.хххх") else dates["closing"])
        elif "вписати «і»" in low and "«іі»" in low:
            _replace_range(body, cid, dates["title_half"])
        elif "конференці" in low:
            _replace_range(body, cid, dates["conference_text"])
        elif "вписати наступний рік" in low:
            _replace_range(body, cid, dates["table_year"] if between.strip().isdigit() and len(between.strip()) == 4 else dates["title_year"])
    h = data["header"]
    tpl = {"address": "Україна, 65082, Одеська обл., місто Одеса, ВУЛИЦЯ ПРЕОБРАЖЕНСЬКА, будинок 8", "phone": "+380965315502",
           "iban": "UA503220010000026003700023549", "bank": "«Універсал Банк»"}
    for k, old in tpl.items():
        if h.get(k):
            _replace_exact(body, old, h[k])
    s = data["signers"]
    _replace_exact(body, "Іван СУШКОВ", s["director"].get("name") or "")
    _replace_exact(body, "Ольга МУСІЄНКО", s["finance_director"].get("name") or "")
    code_to_key = {a.kosht_code: a.key for a in A.ALL if a.kosht_code}
    t = data["totals"]
    for tbl in body.iter(W + "tbl"):
        for tr in tbl.iter(W + "tr"):
            tcs = [tc for tc in tr if tc.tag == W + "tc"]
            if len(tcs) < 5:
                continue
            texts = [_cell_text(tc) for tc in tcs]
            key = None
            plan = fact = None
            if texts[2] in code_to_key:
                key = code_to_key[texts[2]]
            elif texts[1].startswith("Пасивні доходи"):
                key = "passive"
            elif texts[1].startswith("Залишок бюджетних коштів"):
                if texts[2] == "2,14":
                    plan, fact, key = data["closing"].get("plan"), data["closing"].get("fact"), "_closing"
                elif texts[2] == "":
                    plan, fact, key = data["opening"].get("plan"), data["opening"].get("fact"), "_opening"
            elif texts[1].startswith("ДОХОДИ ВСЬОГО"):
                plan, fact, key = t.get("income_plan"), t.get("income_fact"), "_inc"
            elif texts[1].startswith("ВИТРАТИ ВСЬОГО"):
                plan, fact, key = t.get("expense_plan"), t.get("expense_fact"), "_exp"
            if key is None:
                continue
            if not key.startswith("_"):
                row = data["rows"].get(key, {})
                plan, fact = row.get("plan"), row.get("fact")
            _set_cell(tcs[3], _uah(plan))
            _set_cell(tcs[4], _uah(fact))
    for tag in ("commentRangeStart", "commentRangeEnd"):
        for el in list(body.iter(W + tag)):
            el.getparent().remove(el)
    for ref in list(body.iter(W + "commentReference")):
        run = ref.getparent()
        run.getparent().remove(run)
    out_dir.mkdir(parents=True, exist_ok=True)
    docx = out_dir / f"{basename}.docx"
    drop = {n for n in zin.namelist() if re.match(r"word/comments\w*\.xml$", n)}
    with zipfile.ZipFile(docx, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename in drop:
                continue
            payload = zin.read(item.filename)
            if item.filename == "word/document.xml":
                payload = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
            elif item.filename == "word/_rels/document.xml.rels":
                payload = re.sub(rb'<Relationship [^>]*Target="comments\w*\.xml"[^>]*/>', b"", payload)
            elif item.filename == "[Content_Types].xml":
                payload = re.sub(rb'<Override [^>]*PartName="/word/comments\w*\.xml"[^>]*/>', b"", payload)
            zout.writestr(item, payload)
    files: dict = {"docx": docx}
    try:
        files["pdf"] = rnd.lo_convert(docx, "pdf", out_dir)
    except Exception as e:  # noqa: BLE001
        files["pdf_error"] = e
    return files


def render(d: dict, out_dir: Path, stem: str) -> dict:
    vals = d["values"]
    totals(vals)
    return render_zvit(vals, out_dir, stem) if vals.get("kind") == "zvit" else render_kosht(vals, out_dir, stem)
