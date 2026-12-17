"""Низькорівневі операції з WordprocessingML: текст абзацу, заміна фрагментів без втрати
форматування, розбиття абзаців за переносами, колонтитули, нумерація сторінок."""
from __future__ import annotations

import copy
import re

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = "{%s}" % W_NS
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
PPOS = "{urn:ppos:corp}"  # службові позначки (прибираються перед збереженням)


def q(tag: str) -> str:
    return W + tag


def texts(el) -> list:
    """Усі w:t усередині елемента в порядку документа (лише в прогонах, не в полях)."""
    return [t for t in el.iter(W + "t")]


def text_of(el) -> str:
    return "".join(t.text or "" for t in el.iter(W + "t"))


def is_empty_p(el) -> bool:
    return el.tag == W + "p" and not text_of(el).strip()


def p_align(p) -> str | None:
    ppr = p.find(W + "pPr")
    jc = ppr.find(W + "jc") if ppr is not None else None
    return jc.get(W + "val") if jc is not None else None


def p_bold(p) -> bool:
    for r in p.iter(W + "r"):
        rpr = r.find(W + "rPr")
        if rpr is not None and rpr.find(W + "b") is not None and (r.find(W + "t") is not None and (r.find(W + "t").text or "").strip()):
            b = rpr.find(W + "b")
            return b.get(W + "val") not in ("0", "false")
    return False


def replace_spans(p, spans: list[tuple[int, int, str]]) -> None:
    """Замінює фрагменти тексту абзацу [start, end) на нові рядки. Форматування береться з
    прогону, у якому починається фрагмент. spans не повинні перетинатися."""
    ts = texts(p)
    if not ts:
        return
    for start, end, new in sorted(spans, key=lambda x: x[0], reverse=True):
        nodes = []
        pos = 0
        for t in ts:
            s = t.text or ""
            nodes.append((t, pos, pos + len(s)))
            pos += len(s)
        ins = next((n for n in nodes if n[1] <= start < n[2]), None)
        if ins is None:
            ins = next((n for n in reversed(nodes) if n[2] == start), nodes[-1])
        for t, a, b in nodes:
            s = t.text or ""
            if t is ins[0]:
                left = s[:max(0, start - a)]
                right = s[max(0, min(b, max(end, start)) - a):]
                t.text = left + new + right
                t.set(XML_SPACE, "preserve")
                continue
            lo, hi = max(a, start), min(b, end)
            if hi > lo:
                t.text = s[:lo - a] + s[hi - a:]
                t.set(XML_SPACE, "preserve")


def set_text(p, new: str) -> None:
    full = text_of(p)
    if not texts(p):
        r = etree.SubElement(p, W + "r")
        t = etree.SubElement(r, W + "t")
        t.text = new
        t.set(XML_SPACE, "preserve")
        return
    replace_spans(p, [(0, len(full), new)])


def keep_range(p, start: int, end: int) -> None:
    """Лишає в абзаці тільки текст [start, end)."""
    full = text_of(p)
    spans = []
    if end < len(full):
        spans.append((end, len(full), ""))
    if start > 0:
        spans.append((0, start, ""))
    replace_spans(p, spans)


def split_on_newlines(p) -> list:
    """Абзац із «\n» у тексті розбивається на кілька абзаців з тим самим оформленням."""
    full = text_of(p)
    if "\n" not in full:
        return [p]
    parent = p.getparent()
    idx = parent.index(p)
    pieces = []
    start = 0
    for m in re.finditer("\n", full):
        pieces.append((start, m.start()))
        start = m.end()
    pieces.append((start, len(full)))
    out = []
    for i, (a, b) in enumerate(pieces):
        np_ = copy.deepcopy(p)
        keep_range(np_, a, b)
        if i > 0:
            # продовження: без нумерації/відступу першого рядка лишаємо як є
            pass
        out.append(np_)
    parent.remove(p)
    for i, np_ in enumerate(out):
        parent.insert(idx + i, np_)
    return out


def strip_ppos(root) -> None:
    for el in root.iter():
        for k in list(el.attrib):
            if k.startswith(PPOS):
                del el.attrib[k]


def remove(el) -> None:
    par = el.getparent()
    if par is not None:
        par.remove(el)


def cells(tr) -> list:
    return [tc for tc in tr if tc.tag == W + "tc"]


def rows(tbl) -> list:
    return [tr for tr in tbl if tr.tag == W + "tr"]


def table_has_borders(tbl) -> bool:
    tblpr = tbl.find(W + "tblPr")
    if tblpr is None:
        return True
    b = tblpr.find(W + "tblBorders")
    if b is None:
        return tblpr.find(W + "tblStyle") is not None
    vals = [x.get(W + "val") for x in b]
    return any(v not in ("none", "nil", None) for v in vals)


def cell_paragraphs(tc) -> list:
    return [p for p in tc if p.tag == W + "p"]


# ------------------------------------------------------------------ колонтитули
HDR_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"
HDR_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"


def page_number_header_xml(font_pt: int = 14) -> bytes:
    """Колонтитул із номером сторінки посередині (п. 6.4 Інструкції)."""
    sz = font_pt * 2
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>
<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="{sz}"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r>
<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="{sz}"/></w:rPr><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="{sz}"/></w:rPr><w:fldChar w:fldCharType="separate"/></w:r>
<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="{sz}"/></w:rPr><w:t>2</w:t></w:r>
<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="{sz}"/></w:rPr><w:fldChar w:fldCharType="end"/></w:r>
</w:p></w:hdr>""".encode()


def empty_header_xml() -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:p/></w:hdr>""".encode()


def lines_header_xml(lines: list[str], font_pt: int = 10, align: str = "right", indent_left_twips: int = 0) -> bytes:
    """Колонтитул із кількох рядків (позначка додатка у правому верхньому куті)."""
    ps = []
    for ln in lines:
        esc = (ln.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        ind = f'<w:ind w:left="{indent_left_twips}"/>' if indent_left_twips else ""
        ps.append(f'<w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/>{ind}<w:jc w:val="{align}"/></w:pPr>'
                  f'<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/>'
                  f'<w:sz w:val="{font_pt * 2}"/></w:rPr><w:t xml:space="preserve">{esc}</w:t></w:r></w:p>')
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="{W_NS}" xmlns:r="{R_NS}">{''.join(ps)}</w:hdr>""".encode()
