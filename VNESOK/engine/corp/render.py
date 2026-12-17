"""Формування файлів Звіту (xlsx/xls/pdf) і Кошторису (docx/pdf) за шаблонами користувача.

Шаблони — оригінальні файли «Звіт.xls» і «Кошторис.docx» з примітками; примітки
(коментарі) прибираються з готових документів, а позначені ними поля
заповнюються автоматично.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

from . import articles as A
from . import config, db, titles
from .kupyna import kupyna256_hex

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS

LO_LOCALE_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooSetupSystemLocale" oor:op="fuse"><value>uk-UA</value></prop></item>
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooLocale" oor:op="fuse"><value>uk-UA</value></prop></item>
</oor:items>
"""


def uah(v: float | None) -> str:
    if v is None:
        return ""
    s = f"{abs(v):,.2f}".replace(",", " ").replace(".", ",")
    return ("−" if v < 0 else "") + s


def template_path(kind: str) -> Path:
    custom = config.settings.data_dir / "templates" / ("zvit.xls" if kind == "zvit" else "kosht.docx")
    if custom.exists():
        return custom
    return config.settings.templates_dir / ("zvit.xls" if kind == "zvit" else "kosht.docx")


# ------------------------------------------------------------------ LibreOffice
def _lo_profile() -> str:
    prof = config.settings.data_dir / "lo_profile"
    user = prof / "user"
    user.mkdir(parents=True, exist_ok=True)
    xcu = user / "registrymodifications.xcu"
    if not xcu.exists():
        xcu.write_text(LO_LOCALE_XCU, encoding="utf-8")
    return prof.resolve().as_uri()


def lo_convert(src: Path, fmt: str, outdir: Path | None = None) -> Path:
    outdir = outdir or src.parent
    exe = shutil.which(config.settings.libreoffice) or shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise RuntimeError("LibreOffice не знайдено — конвертація у PDF/XLS недоступна")
    filt = {"pdf": "pdf", "xls": "xls:MS Excel 97", "xlsx": "xlsx:Calc MS Excel 2007 XML", "docx": "docx"}[fmt]
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [exe, f"-env:UserInstallation={_lo_profile()}", "--headless", "--norestore", "--convert-to", filt,
               "--outdir", tmp, str(src)]
        res = subprocess.run(cmd, capture_output=True, timeout=240, env={**os.environ, "HOME": tmp})
        produced = list(Path(tmp).glob(f"{src.stem}.{fmt}"))
        if not produced:
            raise RuntimeError(f"LibreOffice не створив {fmt}: {res.stderr.decode(errors='ignore')[:400]}")
        dst = outdir / produced[0].name
        shutil.move(str(produced[0]), dst)
        return dst


def _xlsx_template() -> Path:
    src = template_path("zvit")
    if src.suffix.lower() == ".xlsx":
        return src
    digest = hashlib.sha256(src.read_bytes()).hexdigest()[:16]
    cache = config.settings.data_dir / "cache" / f"zvit_template_{digest}.xlsx"
    if cache.exists():
        return cache
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "zvit_template.xls"
        shutil.copy(src, t)
        out = lo_convert(t, "xlsx")
        shutil.move(str(out), cache)
    return cache


# ------------------------------------------------------------------ Звіт
ZVIT_ROWS = {  # стаття → рядок аркуша «Фінанси» (1-based)
    "1.01": 23, "1.01-a": 24, "1.02": 25, "1.03": 26, "1.04": 27, "passive": 28, "1.05": 29,
    "2.01": 33, "2.02": 34, "2.03": 35, "2.04": 36, "2.05": 37, "2.06": 38, "2.07": 39, "2.08": 40,
    "2.09": 41, "2.10": 42, "2.11": 43, "2.12": 44,
}
BALANCE_ASSET_ROWS = {"311": 19, "301": 18, "313": 20, "331": 21, "372": 22, "377": 23, "92": 38, "949": 39}
BALANCE_LIAB_ROWS = {"481": 10, "484": 11, "372": 8, "377": 9, "631": 12, "685": 25, "719/1": 27, "719/2": 28, "719/3": 29,
                     "719/4": 30, "732": 32}


def _strip_comments(ws) -> None:
    from openpyxl.cell.cell import MergedCell
    for row in ws.iter_rows():
        for c in row:
            if not isinstance(c, MergedCell) and c.comment is not None:
                c.comment = None


def render_zvit(data: dict, out_dir: Path, basename: str) -> dict[str, Path]:
    import openpyxl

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
    d = data.get("dues", {})

    from openpyxl.styles import Alignment

    def put(cell, value, fmt=num):
        ws[cell] = value
        if value is not None and fmt:
            ws[cell].number_format = fmt
            ws[cell].alignment = Alignment(horizontal="right", vertical="center", wrap_text=False)

    put("A13", d.get("total_amount"))
    put("M13", d.get("students_amount"))
    for col, key in (("C", "ppo_ratio"), ("E", "oblast_ratio"), ("J", "territorial_ratio")):
        if d.get(key) is not None:
            put(f"{col}13", round((d.get("total_amount") or 0) * d[key], 2))
            put(f"{col}14", d[key], "0%")
    put("A14", d.get("paid_ratio"), "0%")
    put("M14", d.get("students_ratio") if d.get("students_ratio") is not None else None, "0%")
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
            ws[f"B{r}"] = title.rstrip()  # хвостові пробіли в назвах статей бланка не потрібні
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
        for code, r in BALANCE_ASSET_ROWS.items():
            v = (sheet.get("assets") or {}).get(code)
            if v is not None:
                bs[f"D{r}"] = v
                bs[f"D{r}"].number_format = num
        for code, r in BALANCE_LIAB_ROWS.items():
            v = (sheet.get("liabilities") or {}).get(code)
            if v is not None:
                bs[f"H{r}"] = v
                bs[f"H{r}"].number_format = num
        sa = round(sum(v or 0 for v in (sheet.get("assets") or {}).values()), 2)
        sl = round(sum(v or 0 for v in (sheet.get("liabilities") or {}).values()), 2)
        bs["D40"] = sa
        bs["D40"].number_format = num
        bs["H40"] = sl
        bs["H40"].number_format = num
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx = out_dir / f"{basename}.xlsx"
    wb.save(xlsx)
    files = {"xlsx": xlsx}
    for fmt in ("xls", "pdf"):
        try:
            files[fmt] = lo_convert(xlsx, fmt, out_dir)
        except Exception as e:  # noqa: BLE001
            files[f"{fmt}_error"] = e  # type: ignore[assignment]
    return files


# ------------------------------------------------------------------ Кошторис
def _texts_between(body: etree._Element, cid: str) -> list[etree._Element]:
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


def render_kosht(data: dict, out_dir: Path, basename: str) -> dict[str, Path]:
    src = template_path("kosht")
    zin = zipfile.ZipFile(src)
    doc = etree.fromstring(zin.read("word/document.xml"))
    body = doc.find(W + "body")
    # ідентифікатори коментарів за їх змістом (стійко до перестановок)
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
            # перша згадана дата — для листопада–січня; «01.07…» першою = рядок залишку на початок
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
    # таблиці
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
                is_open = texts[2] == "" and "2,14" not in texts[2]
                if texts[2] == "2,14":
                    plan, fact = data["closing"].get("plan"), data["closing"].get("fact")
                    key = "_closing"
                elif is_open:
                    plan, fact = data["opening"].get("plan"), data["opening"].get("fact")
                    key = "_opening"
            elif texts[1].startswith("ДОХОДИ ВСЬОГО"):
                plan, fact, key = t.get("income_plan"), t.get("income_fact"), "_inc"
            elif texts[1].startswith("ВИТРАТИ ВСЬОГО"):
                plan, fact, key = t.get("expense_plan"), t.get("expense_fact"), "_exp"
            if key is None:
                continue
            if not key.startswith("_"):
                row = data["rows"].get(key, {})
                plan, fact = row.get("plan"), row.get("fact")
            _set_cell(tcs[3], uah(plan))
            _set_cell(tcs[4], uah(fact))
    # прибрати позначки коментарів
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
    files = {"docx": docx}
    try:
        files["pdf"] = lo_convert(docx, "pdf", out_dir)
    except Exception as e:  # noqa: BLE001
        files["pdf_error"] = e  # type: ignore[assignment]
    return files


# ------------------------------------------------------------------ збереження
def render(doc: dict, actor: str = "system") -> list[dict]:
    data = doc["data"]
    if doc["kind"] in ("compliance", "bcp"):
        from . import riskdocs
        base = f"{'Compliance' if doc['kind'] == 'compliance' else 'Bezperervnist'}_Q{data['q']}-{data['year']}_v{doc['version']}"
    else:
        p = f"{'I' * data['half']}-{data['year']}"
        base = f"{'Zvit' if doc['kind'] == 'zvit' else 'Koshtorys'}_{p}_v{doc['version']}"
    out_dir = config.settings.files_dir / f"doc_{doc['id']}"
    if out_dir.exists():
        for f in out_dir.glob(f"{base}.*"):
            f.unlink()
    if doc["kind"] in ("compliance", "bcp"):
        files = riskdocs.render(doc, out_dir, base)
    else:
        files = render_zvit(data, out_dir, base) if doc["kind"] == "zvit" else render_kosht(data, out_dir, base)
    db.ex("DELETE FROM doc_files WHERE doc_id=? AND role='generated'", doc["id"])
    out = []
    for fmt, path in files.items():
        if fmt.endswith("_error"):
            out.append({"fmt": fmt[:-6], "error": str(path)})
            continue
        raw = Path(path).read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        kup = kupyna256_hex(raw) if fmt == "pdf" else None
        fid = db.ex("INSERT INTO doc_files(doc_id,fmt,role,path,filename,sha256,kupyna,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                    doc["id"], fmt, "generated", str(path), Path(path).name, sha, kup, db.now_iso(), actor)
        out.append({"id": fid, "fmt": fmt, "filename": Path(path).name, "sha256": sha, "kupyna": kup})
    return out


def store_upload(doc_id: int, filename: str, content: bytes, role: str, actor: str) -> dict:
    safe = re.sub(r"[^\w.\-() ]+", "_", filename)[:120] or "file"
    out_dir = config.settings.files_dir / f"doc_{doc_id}" / role
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{db.now_iso()[:19].replace(':', '')}_{safe}"
    path.write_bytes(content)
    ext = Path(safe).suffix.lower().lstrip(".") or "bin"
    sha = hashlib.sha256(content).hexdigest()
    fid = db.ex("INSERT INTO doc_files(doc_id,fmt,role,path,filename,sha256,kupyna,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                doc_id, ext, role, str(path), safe, sha, kupyna256_hex(content) if ext == "pdf" else None, db.now_iso(), actor)
    return {"id": fid, "fmt": ext, "filename": safe, "sha256": sha}


def pdf_preview_png(pdf: Path, page: int = 1, dpi: int = 70) -> bytes:
    exe = shutil.which("pdftoppm")
    if not exe:
        raise RuntimeError("pdftoppm недоступний")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([exe, "-r", str(dpi), "-f", str(page), "-l", str(page), "-png", str(pdf), f"{tmp}/p"],
                       capture_output=True, timeout=60)
        pngs = sorted(Path(tmp).glob("p*.png"))
        if not pngs:
            raise RuntimeError("Не вдалося створити прев'ю")
        return pngs[0].read_bytes()
