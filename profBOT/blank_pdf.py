# blank_pdf.py
# ==========================================
# ЗАЯВИ ЗА ОФІЦІЙНИМИ БЛАНКАМИ → PDF (локально)
#
# Бойовий шлях: заяву формує SPILKA (op blank_pdf) — бланки Інструкції з діловодства живуть лише там,
# адресат — чинний Голова з «Посадових осіб», PDF робить LibreOffice.
# Цей модуль — для тестового режиму (REGISTRY_BACKEND=local) і запасний шлях, коли SPILKA недоступний:
#   * blanks/33, 36, 37, 38.docx — знімок тих самих бланків SPILKA (templates/blanks);
#   * поля заповнюються по тексту абзацу (а не «вся клітинка = текст»), тож нічого не з'їжджає між клітинками;
#   * PDF малює reportlab за розміткою самого бланка: поля сторінки, таблиця реквізитів, вирівнювання,
#     відступи, жирний/курсив, кегль. Шрифт — Times New Roman, якщо він є в системі (Windows), інакше
#     метрично сумісний Liberation Serif із fonts/ (ті самі ширини літер — ті самі переноси рядків).
# Файл на диск не пишеться: PDF повертається байтами й одразу йде в Telegram.
# ==========================================

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import config

BLANKS_DIR = config.BASE_DIR / "blanks"
FONTS_DIR = config.BASE_DIR / "fonts"

KINDS = {
    "zayava_vstup": ("33", "Заява на вступ до Профспілки"),
    "zayava_vyhid": ("36", "Заява на вихід із Профспілки"),
    "zayava_stypendia": ("37", "Заява про відрахування зі стипендії"),
    "zayava_vidmina_stypendia": ("38", "Заява про припинення відрахування зі стипендії"),
}

FACULTY_PHRASES = {
    "ФМЕ": "факультету міжнародної економіки",
    "ФЕУП": "факультету економіки та управління підприємництвом",
    "ФФБС": "факультету фінансів та банківської справи",
    "ФМОІТ": "факультету менеджменту, обліку та інформаційних технологій",
    "ЗФН": "Центру заочної форми навчання",
}

MONTHS_GEN = ("січня", "лютого", "березня", "квітня", "травня", "червня",
              "липня", "серпня", "вересня", "жовтня", "листопада", "грудня")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class BlankError(ValueError):
    pass


# ------------------------------------------
# Значення полів (як у SPILKA: Ім’я ПРІЗВИЩЕ, «25» листопада 2026 р., +380 50 111 22 99)
# ------------------------------------------

APOS = "’"
_NAME_RE = re.compile(r"^[А-ЯҐЄІЇ][а-яґєії’'\-]+(?:-[А-ЯҐЄІЇ][а-яґєії’']+)? [А-ЯҐЄІЇ’'\-]{2,}(?: [А-ЯҐЄІЇ’'\-]{2,})?$")
_SURNAME_END = re.compile(r"(енко|єнко|ко|чук|щук|юк|ук|ський|цький|зький|ська|цька|зька|ов|ев|єв|ова|ева|єва|ін|іна|ич|ян|як|ак|ець|ий)$", re.I)
_FIRST_NAMES = {"іван", "петро", "олег", "олена", "ольга", "марія", "анна", "ганна", "даніїл", "андрій", "павло", "олексій",
                "дмитро", "микола", "сергій", "юлія", "ірина", "наталія", "оксана", "тетяна", "софія", "максим", "богдан",
                "тарас", "владислав", "вікторія", "катерина", "анастасія", "дарина", "єлизавета", "василь", "михайло",
                "артем", "назар"}


def format_name(full: str) -> str:
    """«Сушков Іван Олегович» → «Іван СУШКОВ» (п. 6.10 Інструкції; та сама логіка, що в SPILKA names.format_name)."""
    s = " ".join((full or "").split()).replace("'", APOS).replace("`", APOS).replace("ʼ", APOS)
    if not s or _NAME_RE.match(s):
        return s
    parts = s.split(" ")
    upper = [p for p in parts if p.isupper() and len(p) > 1]
    if upper:
        surname = upper[0]
        rest = [p for p in parts if p != surname]
        first = rest[0] if rest else ""
    elif len(parts) >= 3:                 # Прізвище Ім'я По батькові
        surname, first = parts[0], parts[1]
    elif len(parts) == 2:
        a, b = parts
        a_sur = a.lower() not in _FIRST_NAMES and _SURNAME_END.search(a.lower())
        b_sur = b.lower() not in _FIRST_NAMES and _SURNAME_END.search(b.lower())
        surname, first = (a, b) if a_sur and not b_sur else (b, a)
    else:
        return s
    first = first[:1].upper() + first[1:].lower()
    return f"{first} {surname.upper()}".strip()


def today() -> date:
    """Сьогодні за Києвом (на Windows без пакета tzdata — за годинником комп'ютера)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Kyiv")).date()
    except Exception:  # noqa: BLE001 — ZoneInfoNotFoundError на Windows
        return datetime.now().date()


def date_blank(d: date) -> str:
    """«25» листопада 2026 р. — з нерозривними пробілами, щоб дата не розривалася між рядками."""
    return f"«{d.day:02d}»\u00a0{MONTHS_GEN[d.month - 1]}\u00a0{d.year}\u00a0р."


def phone_blank(phone: str) -> str:
    """Те, що стоїть після «+380» у бланку: 50 111 22 99."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("380"):
        digits = digits[3:]
    elif digits.startswith("0") and len(digits) == 10:
        digits = digits[1:]
    if len(digits) == 9:
        return f"{digits[:2]} {digits[2:5]} {digits[5:7]} {digits[7:]}"
    return digits


def faculty_phrase(code: str) -> str:
    code = " ".join((code or "").split())
    return FACULTY_PHRASES.get(code.upper(), code)


def values(student: dict, *, director_dat: str = "", doc_date: date | None = None,
           from_date: date | None = None) -> dict:
    fio = " ".join(str(student.get("fio") or "").split())
    if not fio:
        raise BlankError("Бракує ПІБ заявника")
    d = doc_date or today()
    return {
        "applicant": format_name(fio),
        "director_dat": " ".join((director_dat or "").split()),
        "group": " ".join(str(student.get("group") or "").split())[:20],
        "faculty": faculty_phrase(str(student.get("faculty") or "")),
        "phone": phone_blank(str(student.get("phone") or "")),
        "email": " ".join(str(student.get("email") or "").split())[:120],
        "doc_date": date_blank(d),
        "from_date": date_blank(from_date or d),
    }


def filename_for(kind: str, applicant: str) -> str:
    title = KINDS[kind][1]
    return re.sub(r"[\\/:*?\"<>|]+", "-", f"{title} — {applicant}".strip(" —")) + ".pdf"


# ------------------------------------------
# Читання бланка DOCX → проста модель (абзаци з фрагментами, таблиці)
# ------------------------------------------

def _get(el, tag, attr="val"):
    x = el.find(W + tag) if el is not None else None
    return None if x is None else x.get(W + attr)


def _onoff(el, tag):
    if el is None:
        return None
    x = el.find(W + tag)
    if x is None:
        return None
    return (x.get(W + "val") or "1").lower() not in ("0", "false", "off", "none")


def _rpr(el) -> dict:
    d = {}
    if el is None:
        return d
    sz = _get(el, "sz")
    if sz and sz.isdigit():
        d["sz"] = int(sz) / 2
    for tag in ("b", "i", "caps"):
        v = _onoff(el, tag)
        if v is not None:
            d[tag] = v
    u = _get(el, "u")
    if u is not None:
        d["u"] = u not in ("none", "0")
    return d


def _ppr(el) -> dict:
    d = {}
    if el is None:
        return d
    jc = _get(el, "jc")
    if jc:
        d["jc"] = jc
    ind = el.find(W + "ind")
    if ind is not None:
        for a, k in (("left", "left"), ("start", "left"), ("right", "right"), ("end", "right"),
                     ("firstLine", "first"), ("hanging", "hanging")):
            v = ind.get(W + a)
            if v is not None and v.lstrip("-").isdigit():
                d[k] = int(v)
    sp = el.find(W + "spacing")
    if sp is not None:
        for a in ("before", "after", "line"):
            v = sp.get(W + a)
            if v is not None and v.lstrip("-").isdigit():
                d[a] = int(v)
        if sp.get(W + "lineRule"):
            d["lineRule"] = sp.get(W + "lineRule")
    return d


class _Styles:
    def __init__(self, xml: bytes | None):
        self.by_id: dict[str, ET.Element] = {}
        self.def_p = self.def_r = {}
        self.default_para = None
        if not xml:
            return
        root = ET.fromstring(xml)
        dd = root.find(W + "docDefaults")
        if dd is not None:
            self.def_r = _rpr(dd.find(f"{W}rPrDefault/{W}rPr"))
            self.def_p = _ppr(dd.find(f"{W}pPrDefault/{W}pPr"))
        for st in root.findall(W + "style"):
            sid = st.get(W + "styleId")
            self.by_id[sid] = st
            if st.get(W + "type") == "paragraph" and st.get(W + "default") in ("1", "true"):
                self.default_para = sid

    def _chain(self, sid):
        out, seen = [], set()
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            st = self.by_id[sid]
            out.append(st)
            sid = _get(st, "basedOn")
        return list(reversed(out))

    def para(self, sid):
        p, r = dict(self.def_p), dict(self.def_r)
        for st in self._chain(sid or self.default_para):
            p.update(_ppr(st.find(W + "pPr")))
            r.update(_rpr(st.find(W + "rPr")))
        return p, r

    def run(self, sid):
        r = {}
        for st in self._chain(sid):
            r.update(_rpr(st.find(W + "rPr")))
        return r


def _runs(p, styles: _Styles, base_r: dict) -> list[dict]:
    out = []

    def walk(el):
        for ch in el:
            tag = ch.tag
            if tag == W + "r":
                rpr = ch.find(W + "rPr")
                fmt = dict(base_r)
                fmt.update(styles.run(_get(rpr, "rStyle")))
                fmt.update(_rpr(rpr))
                text = []
                for x in ch:
                    if x.tag == W + "t":
                        text.append(x.text or "")
                    elif x.tag == W + "tab":
                        text.append("\t")
                    elif x.tag in (W + "br", W + "cr"):
                        text.append("\n")
                    elif x.tag == W + "noBreakHyphen":
                        text.append("-")
                if text:
                    t = "".join(text)
                    if fmt.get("caps"):
                        t = t.upper()
                    out.append({"text": t, "b": bool(fmt.get("b")), "i": bool(fmt.get("i")),
                                "u": bool(fmt.get("u")), "sz": fmt.get("sz", 11.0)})
            elif tag in (W + "hyperlink", W + "ins", W + "smartTag", W + "sdt", W + "sdtContent", W + "fldSimple",
                         W + "customXml"):
                walk(ch)
    walk(p)
    return out


def _paragraph(p, styles: _Styles) -> dict:
    ppr = p.find(W + "pPr")
    props, base_r = styles.para(_get(ppr, "pStyle"))
    props.update(_ppr(ppr))
    mark = dict(base_r)
    mark.update(_rpr(ppr.find(W + "rPr") if ppr is not None else None))
    return {"t": "p", "props": props, "runs": _runs(p, styles, base_r), "mark_sz": mark.get("sz", 11.0)}


def _table(tbl, styles: _Styles) -> dict:
    tblpr = tbl.find(W + "tblPr")
    cols = [int(g.get(W + "w") or 0) for g in tbl.findall(f"{W}tblGrid/{W}gridCol")]
    mar = {"left": 108, "right": 108, "top": 0, "bottom": 0}
    cm = tblpr.find(W + "tblCellMar") if tblpr is not None else None
    if cm is not None:
        for side in list(mar):
            v = _get(cm, side, "w") or _get(cm, {"left": "start", "right": "end"}.get(side, side), "w")
            if v and v.isdigit():
                mar[side] = int(v)
    borders = False
    tb = tblpr.find(W + "tblBorders") if tblpr is not None else None
    if tb is not None:
        borders = any((b.get(W + "val") or "none") not in ("none", "nil") for b in tb)
    rows = []
    for tr in tbl.findall(W + "tr"):
        row = []
        for tc in tr.findall(W + "tc"):
            tcpr = tc.find(W + "tcPr")
            span = _get(tcpr, "gridSpan")
            row.append({"span": int(span) if span and span.isdigit() else 1, "valign": _get(tcpr, "vAlign") or "top",
                        "blocks": _blocks(tc, styles)})
        rows.append(row)
    return {"t": "tbl", "cols": cols, "rows": rows, "mar": mar, "borders": borders}


def _blocks(parent, styles: _Styles) -> list[dict]:
    out = []
    for el in parent:
        if el.tag == W + "p":
            out.append(_paragraph(el, styles))
        elif el.tag == W + "tbl":
            out.append(_table(el, styles))
        elif el.tag == W + "sdt":
            c = el.find(W + "sdtContent")
            if c is not None:
                out.extend(_blocks(c, styles))
    return out


def load_blank(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        doc = ET.fromstring(z.read("word/document.xml"))
        styles = _Styles(z.read("word/styles.xml") if "word/styles.xml" in z.namelist() else None)
    body = doc.find(W + "body")
    sect = body.find(W + "sectPr")
    page = {"w": 11906, "h": 16838, "top": 1134, "bottom": 1134, "left": 1701, "right": 567}
    if sect is not None:
        for tag, keys in (("pgSz", ("w", "h")), ("pgMar", ("top", "bottom", "left", "right"))):
            el = sect.find(W + tag)
            if el is not None:
                for k in keys:
                    v = el.get(W + k)
                    if v and v.lstrip("-").isdigit():
                        page[k] = abs(int(v))
    return {"page": page, "blocks": _blocks(body, styles)}


# ------------------------------------------
# Заповнення полів у тексті абзаців
# ------------------------------------------

NAME_HINT = re.compile(r"/Ім[’']я ПРІЗВИЩЕ/")
GROUP = re.compile(r"_{3,}(?=\s*групи)")
FACULTY = re.compile(r"_{3,}(\s*факультету)")
PHONE = re.compile(r"(тел\.:\s*\+380)\s*_{3,}")
EMAIL = re.compile(r"(email:\s*)_{3,}")
DATE = re.compile(r"«_{2,}»\s*_{3,}\s*20_{2,}\s*р\.")
REG_MARK = re.compile(r"^\s*/?Відмітка (про реєстрацію|відповідального)", re.S)
SIGLINE = re.compile(r"_{6,}[ \u00a0]*(?=/Ім[’']я ПРІЗВИЩЕ/)")


def _sub(runs: list[dict], pattern: re.Pattern, repl) -> int:
    """re.sub по тексту абзацу зі збереженням оформлення: вставка бере формат фрагмента, де почався збіг."""
    full = "".join(r["text"] for r in runs)
    matches = list(pattern.finditer(full))
    if not matches:
        return 0
    owner = []
    for i, r in enumerate(runs):
        owner.extend([i] * len(r["text"]))
    pieces: list[tuple[str, int]] = []
    pos = 0
    for m in matches:
        pieces.extend((full[k], owner[k]) for k in range(pos, m.start()))
        new = repl(m) if callable(repl) else m.expand(repl)
        pieces.extend((ch, owner[m.start()]) for ch in new)
        pos = m.end()
    pieces.extend((full[k], owner[k]) for k in range(pos, len(full)))
    merged: list[dict] = []
    for ch, idx in pieces:
        if merged and merged[-1]["_i"] == idx:
            merged[-1]["text"] += ch
        else:
            merged.append({**runs[idx], "text": ch, "_i": idx})
    for r in merged:
        r.pop("_i", None)
    runs[:] = merged
    return len(matches)


def _text(p: dict) -> str:
    return "".join(r["text"] for r in p["runs"])


def _fill_paragraph(p: dict, v: dict, *, addressee: bool, after_from: bool, in_table: bool) -> None:
    runs = p["runs"]
    _sub(runs, SIGLINE, "")                 # лінія для підпису не друкується
    if addressee and not after_from and v.get("director_dat"):
        _sub(runs, NAME_HINT, lambda _m: v["director_dat"])
    elif v.get("applicant") and not (addressee and not after_from):
        _sub(runs, NAME_HINT, lambda _m: v["applicant"])
    if v.get("group"):
        _sub(runs, GROUP, lambda _m: v["group"])
    if v.get("faculty"):
        fac = v["faculty"]
        full = bool(re.match(r"(факультет|центр|інститут|коледж)", fac, re.I))
        _sub(runs, FACULTY, lambda mm: fac if full else fac + mm.group(1))
    if v.get("phone"):
        _sub(runs, PHONE, lambda mm: f"{mm.group(1)} {v['phone']}")
    if v.get("email"):
        _sub(runs, EMAIL, lambda mm: mm.group(1) + v["email"])
    _sub(runs, DATE, lambda _m: v["doc_date"] if in_table else v["from_date"])


def _is_empty(block: dict) -> bool:
    return block["t"] == "p" and not _text(block).strip()


def _drop_notes(blocks: list[dict]) -> list[dict]:
    """Примітки бланка («Примітка. …», «/Заява подається через …/») і службова «Відмітка про реєстрацію…»
    не друкуються — як у SPILKA (prepare() і render(drop_marks=True))."""
    out: list[dict] = []
    for i, b in enumerate(blocks):
        t = _text(b).strip() if b["t"] == "p" else ""
        if t.startswith(("Примітка.", "Примітка:", "/Заява подається через")) or REG_MARK.match(t):
            nxt = blocks[i + 1] if i + 1 < len(blocks) else None
            if out and _is_empty(out[-1]) and (nxt is None or _is_empty(nxt)):
                out.pop()
            continue
        out.append(b)
    return out


def fill(model: dict, v: dict) -> dict:
    model["blocks"] = _drop_notes(model["blocks"])
    first_table = True
    for block in model["blocks"]:
        if block["t"] == "p":
            _fill_paragraph(block, v, addressee=False, after_from=True, in_table=False)
            continue
        addressee = first_table
        first_table = False
        for row in block["rows"]:
            for cell in row:
                after_from = False
                for p in cell["blocks"]:
                    if p["t"] != "p":
                        continue
                    t = _text(p).strip().lower()
                    if t.startswith(("студент", "від ")):
                        after_from = True
                    _fill_paragraph(p, v, addressee=addressee, after_from=after_from, in_table=True)
    return model


# ------------------------------------------
# Малювання PDF
# ------------------------------------------

_FONT = None
_FONT_SETS = (
    ("Times New Roman", [Path("C:/Windows/Fonts") / f for f in ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf")]),
    ("Times New Roman", [Path("/usr/share/fonts/truetype/msttcorefonts") / f for f in
                         ("Times_New_Roman.ttf", "Times_New_Roman_Bold.ttf", "Times_New_Roman_Italic.ttf",
                          "Times_New_Roman_Bold_Italic.ttf")]),
    ("Liberation Serif", [FONTS_DIR / f for f in ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf",
                                                  "LiberationSerif-Italic.ttf", "LiberationSerif-BoldItalic.ttf")]),
)


def font_family() -> str:
    """Реєструє шрифт один раз: Times New Roman із системи або Liberation Serif з fonts/."""
    global _FONT
    if _FONT:
        return _FONT
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for label, files in _FONT_SETS:
        if all(f.exists() for f in files):
            names = ("PPOS-Serif", "PPOS-Serif-Bold", "PPOS-Serif-Italic", "PPOS-Serif-BoldItalic")
            for n, f in zip(names, files):
                pdfmetrics.registerFont(TTFont(n, str(f)))
            addMapping("PPOS-Serif", 0, 0, names[0])
            addMapping("PPOS-Serif", 1, 0, names[1])
            addMapping("PPOS-Serif", 0, 1, names[2])
            addMapping("PPOS-Serif", 1, 1, names[3])
            _FONT = "PPOS-Serif"
            config_log(f"шрифт заяв: {label}")
            return _FONT
    raise BlankError("Не знайдено шрифт для PDF (Times New Roman або fonts/LiberationSerif-*.ttf)")


def config_log(msg: str) -> None:
    import logging
    logging.getLogger("profbot.blank_pdf").info(msg)


TW = 20.0           # twips у пункті
LINE_K = 1.15       # «одинарний» інтервал Word для Times New Roman ≈ 1,15 кегля


def _leading(props: dict, size: float) -> float:
    line, rule = props.get("line"), props.get("lineRule", "auto")
    if line is None:
        return size * LINE_K
    if rule == "exact":
        return line / TW
    if rule == "atLeast":
        return max(line / TW, size * LINE_K)
    return size * LINE_K * line / 240.0


def _markup(runs: list[dict], base: float) -> str:
    out = []
    for r in runs:
        t = escape(r["text"]).replace("\t", "    ").replace("\n", "<br/>")
        t = re.sub(r"  +", lambda m: "&nbsp;" * (len(m.group()) - 1) + " ", t)
        if r["u"]:
            t = f"<u>{t}</u>"
        if r["i"]:
            t = f"<i>{t}</i>"
        if r["b"]:
            t = f"<b>{t}</b>"
        if abs(r["sz"] - base) > 0.01:
            t = f'<font size="{r["sz"]:g}">{t}</font>'
        out.append(t)
    return "".join(out)


def _flow_paragraph(p: dict, font: str, n: list[int]):
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Spacer
    props = p["props"]
    before, after = props.get("before", 0) / TW, props.get("after", 0) / TW
    visible = [r for r in p["runs"] if r["text"].strip()]
    if not visible:
        return Spacer(1, _leading(props, p["mark_sz"]) + before + after)
    size = max(r["sz"] for r in p["runs"] if r["text"])
    first = props.get("first", 0) - props.get("hanging", 0)
    n[0] += 1
    style = ParagraphStyle(
        f"p{n[0]}", fontName=font, fontSize=size, leading=_leading(props, size),
        alignment={"center": TA_CENTER, "right": TA_RIGHT, "end": TA_RIGHT, "both": TA_JUSTIFY,
                   "distribute": TA_JUSTIFY}.get(props.get("jc"), TA_LEFT),
        leftIndent=props.get("left", 0) / TW, rightIndent=props.get("right", 0) / TW, firstLineIndent=first / TW,
        spaceBefore=before, spaceAfter=after, splitLongWords=True, allowWidows=1, allowOrphans=1)
    return Paragraph(_markup(p["runs"], size), style)


def _flow_table(t: dict, font: str, n: list[int]):
    from reportlab.platypus import Table, TableStyle
    cols = [w / TW for w in t["cols"]] or None
    data, styles = [], [
        ("LEFTPADDING", (0, 0), (-1, -1), t["mar"]["left"] / TW),
        ("RIGHTPADDING", (0, 0), (-1, -1), t["mar"]["right"] / TW),
        ("TOPPADDING", (0, 0), (-1, -1), t["mar"]["top"] / TW),
        ("BOTTOMPADDING", (0, 0), (-1, -1), t["mar"]["bottom"] / TW),
    ]
    for ri, row in enumerate(t["rows"]):
        line, ci = [], 0
        for cell in row:
            line.append([_flow(b, font, n) for b in cell["blocks"]])
            styles.append(("VALIGN", (ci, ri), (ci, ri), {"center": "MIDDLE", "bottom": "BOTTOM"}.get(cell["valign"], "TOP")))
            if cell["span"] > 1:
                styles.append(("SPAN", (ci, ri), (ci + cell["span"] - 1, ri)))
                line.extend([""] * (cell["span"] - 1))
            ci += cell["span"]
        data.append(line)
    if t["borders"]:
        styles += [("GRID", (0, 0), (-1, -1), 0.5, "black")]
    tbl = Table(data, colWidths=cols, hAlign="LEFT")
    tbl.setStyle(TableStyle(styles))
    return tbl


def _flow(block: dict, font: str, n: list[int]):
    return _flow_paragraph(block, font, n) if block["t"] == "p" else _flow_table(block, font, n)


def draw(model: dict, title: str = "") -> bytes:
    from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate
    font = font_family()
    pg = model["page"]
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=(pg["w"] / TW, pg["h"] / TW), leftMargin=pg["left"] / TW,
                          rightMargin=pg["right"] / TW, topMargin=pg["top"] / TW, bottomMargin=pg["bottom"] / TW,
                          title=title, author="ППОС ОНЕУ", creator="profBOT", subject=title)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="body",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    n = [0]
    doc.build([_flow(b, font, n) for b in model["blocks"]])
    return buf.getvalue()


# ------------------------------------------
# Головна функція
# ------------------------------------------

def render(kind: str, student: dict, *, director_dat: str = "", doc_date: date | None = None,
           from_date: date | None = None) -> tuple[bytes, str]:
    """(PDF, ім'я файлу) заяви виду kind для студента (поля fio, group, faculty, phone, email)."""
    if kind not in KINDS:
        raise BlankError("Невідомий вид заяви")
    no, title = KINDS[kind]
    path = BLANKS_DIR / f"{no}.docx"
    if not path.exists():
        raise BlankError(f"Немає бланка {path.name} у теці blanks/")
    v = values(student, director_dat=director_dat, doc_date=doc_date, from_date=from_date)
    model = fill(load_blank(path), v)
    return draw(model, title), filename_for(kind, v["applicant"])
