"""Нова чинна редакція (DOCX) → текст нотатки у вікі.

Коли SPILKA затверджує нову редакцію основного документа, wiki-sync завантажує її файл.
Для DOCX цей модуль переписує текст нотатки:
  * титульну сторінку відкидає (текст починається з «1. Загальні положення» або першого розділу);
  * кожен пункт отримує якір блоку (^p2-15-7 для Положень, ^i9-7-5 для Інструкції) — старі посилання
    з інших сторінок на ці пункти продовжують працювати;
  * посилання на пункти інших документів («п. 2.16 Положення про Профспілку», «додаток 13 до Інструкції»)
    перетворюються на вікі-посилання, якщо такі якорі є у сховищі;
  * попередній текст нотатки зберігається в «Вікі/Документи/Архів редакцій/».
Вступ нотатки (властивості, логотип, блок статусу, виноски перед першим розділом) лишається.
PDF (скани) текстом не оновлюються — у блоці статусу з'являється позначка «текст за попередньою редакцією».
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

LAW = {
    "Про професійні спілки, їх права та гарантії діяльності": "https://zakon.rada.gov.ua/laws/show/1045-14",
    "Про вищу освіту": "https://zakon.rada.gov.ua/laws/show/1556-18",
    "Про звернення громадян": "https://zakon.rada.gov.ua/laws/show/393/96-%D0%B2%D1%80",
    "Про захист персональних даних": "https://zakon.rada.gov.ua/laws/show/2297-17",
}
CONST_URL = "https://zakon.rada.gov.ua/laws/show/254%D0%BA/96-%D0%B2%D1%80"
DOCS = {"pol": ("Положення про ППОС ОНЕУ", "p"), "stat": ("Статут ППОНУ (витяг)", "s"),
        "instr": ("Інструкція з діловодства", "i"), "vypl": ("Положення про виплати", "p")}
KW = r"(?:пп?\.|п\.п\.|пункт(?:у|ом|ами|ах|и|ів)?|підпункт(?:у|ом|ами|ах|и|ів)?)"
NUM = r"\d+(?:\.\d+)*"
NUMS = NUM + r"(?:\s*(?:,|—|–|та|і)\s*" + NUM + r")*"
DOCNAME = r"(Положення про Профспілку|Положення про виплати|Інструкції з діловодства|Інструкції|Статуту|Положенням|Положення(?!\s+про))"
REF_RE = re.compile(r"(?P<kw>" + KW + r")\s+(?P<nums>" + NUMS + r")\s+(?P<doc>" + DOCNAME + r")")
APP_RE = re.compile(r"(?P<w>додат(?:ок|ку|ки|ках|ків|ком))\s+(?P<n>\d+)\s+до\s+Інструкції(?:\s+з\s+діловодства)?")


def docx_blocks(path: Path) -> list[tuple]:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(path))
    out, started = [], False
    for ch in d.element.body.iterchildren():
        if ch.tag == qn("w:p"):
            t = Paragraph(ch, d).text.replace("\xa0", " ").strip()
            if not t:
                continue
            if not started:
                if re.match(r"^1\.\s+[А-ЯІЇЄҐ]", t):
                    started = True
                else:
                    continue
            out.append(("p", t))
        elif ch.tag == qn("w:tbl") and started:
            rows = []
            for r in Table(ch, d).rows:
                cells, prev = [], None
                for c in r.cells:
                    if prev is not None and c._tc is prev:
                        continue
                    prev = c._tc
                    cells.append(" ".join(p.text.strip() for p in c.paragraphs if p.text.strip()))
                rows.append(cells)
            out.append(("table", rows))
    return out


def body_md(blocks: list[tuple], prefix: str) -> str:
    out, ids, seen, appx = [], set(), {}, False
    for b in blocks:
        if b[0] == "table":
            rows = [r for r in b[1] if any(x.strip() for x in r)]
            if not rows:
                continue
            if len(rows) <= 2 and all(len(r) <= 2 for r in rows) and any(re.search(r"Директор|Голова", r[0]) for r in rows):
                out += ["*" + " – ".join(x for x in r if x.strip()) + "*" for r in rows if r[0].strip()] + [""]
                if appx:
                    break
                continue
            n = max(len(r) for r in rows)
            rows = [r + [""] * (n - len(r)) for r in rows]
            cell = lambda s: s.replace("|", "\\|").replace("\n", " ")  # noqa: E731
            out += ["| " + " | ".join(cell(x) for x in rows[0]) + " |", "|" + "---|" * n]
            out += ["| " + " | ".join(cell(x) for x in r) + " |" for r in rows[1:]] + [""]
            continue
        t = b[1]
        if re.match(r"^Додатки?:?$", t):
            appx = True
            out += ["## Додатки", ""]
            continue
        m = re.match(r"^(\d+)\. ([А-ЯІЇЄҐA-Z].*)$", t)
        if m and len(t) < 160 and not appx and not t.endswith(";"):
            out += ["## " + t, ""]
            continue
        if appx:
            m2 = re.match(r"^(\d+)\. (.*)$", t)
            if m2:
                out.append(f"{m2.group(1)}. {m2.group(2)} ^d{m2.group(1)}")
                continue
            out += [t, ""]
            continue
        m = re.match(r"^(\d+(?:\.\d+)+)\.\s*(.*)$", t)
        if m:
            num = m.group(1)
            bid = prefix + num.replace(".", "-")
            if bid in ids:
                seen[bid] = seen.get(bid, 0) + 1
                bid += "b" * seen[bid]
            ids.add(bid)
            out += [f"**{num}.** {m.group(2)} ^{bid}", ""]
            continue
        if re.match(r"^[-–—]\s+", t):
            out.append("- " + re.sub(r"^[-–—]\s+", "", t))
            continue
        out += [t, ""]
    md = "\n".join(out)
    md = re.sub(r"\n(- [^\n]*)\n\n(?=- )", r"\n\1\n", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"


def vault_ids(vault: Path) -> dict[str, set]:
    """Якорі блоків у документах сховища: {ключ: {p1-2, …}}."""
    res = {}
    for key, (name, _) in DOCS.items():
        p = vault / "Вікі" / "Документи" / f"{name}.md"
        res[key] = set(re.findall(r"\^([a-z]+[\d-]+b*)", p.read_text(encoding="utf-8"))) if p.exists() else set()
    return res


def autolink(md: str, self_key: str | None, self_name: str, ids: dict) -> str:
    names = dict(DOCS)
    if self_key:
        names[self_key] = (self_name, names.get(self_key, (self_name, "p"))[1])

    def doc_key(word: str) -> str | None:
        if word == "Положення про Профспілку":
            return "pol"
        if word == "Положення про виплати":
            return "vypl"
        if word.startswith("Інструкції"):
            return "instr"
        if word == "Статуту":
            return "stat"
        return self_key

    def link(n: str, key: str) -> str | None:
        name, pref = names[key]
        parts = n.split(".")
        while parts:
            bid = pref + "-".join(parts)
            if bid in ids.get(key, set()):
                return f"[[{name}#^{bid}|{n}]]"
            parts = parts[:-1]
        return None

    def repl(m):
        key = doc_key(m.group("doc"))
        if not key:
            return m.group(0)
        nums = re.sub(NUM, lambda mm: link(mm.group(0), key) or mm.group(0), m.group("nums"))
        return f"{m.group('kw')} {nums} {m.group('doc')}"

    out = []
    for line in md.split("\n"):
        if line.startswith("## ") or not line.strip():
            out.append(line)
            continue
        m = re.match(r"^(\*\*[\d.]+\*\* )?(.*?)( \^[\w-]+)?$", line)
        body = REF_RE.sub(repl, m.group(2))
        if self_key != "instr":
            body = APP_RE.sub(lambda a: (f"[[Інструкція з діловодства#^d{a.group('n')}|{a.group('w')} {a.group('n')}]] до Інструкції з діловодства"
                                         if f"d{a.group('n')}" in ids.get("instr", set()) else a.group(0)), body)
        for title, url in LAW.items():
            if f"«{title}»" in body and url not in body:
                body = body.replace(f"«{title}»", f"[«{title}»]({url})", 1)
        if "Конституції України" in body and CONST_URL not in body:
            body = body.replace("Конституції України", f"[Конституції України]({CONST_URL})", 1)
        out.append((m.group(1) or "") + body + (m.group(3) or ""))
    return "\n".join(out)


SELF_KEY = {"Положення про ППОС ОНЕУ": "pol", "Положення про виплати": "vypl", "Інструкція з діловодства": "instr"}


def regenerate(vault: Path, note: str, docx_path: Path, edition_label: str) -> Path | None:
    """Переписує текст нотатки за новою редакцією; повертає шлях архівної копії попереднього тексту."""
    p = vault / "Вікі" / "Документи" / f"{note}.md"
    if not p.exists():
        return None
    src = p.read_text(encoding="utf-8")
    pref_m = re.search(r"\^([pi])\d", src)
    prefix = pref_m.group(1) if pref_m else ("i" if "Інструкція" in note else "p")
    blocks = docx_blocks(docx_path)
    if len([b for b in blocks if b[0] == "p"]) < 5:
        raise ValueError("не вдалося розпізнати текст документа (немає розділу «1. …»)")
    md = autolink(body_md(blocks, prefix), SELF_KEY.get(note), note, vault_ids(vault))
    # вступ (до першого розділу або першого пункту) лишаємо
    cut = re.search(r"^(## \d+\.|\*\*\d+\.\d+\.\*\*)", src, re.M)
    head = src[:cut.start()] if cut else src
    # примітки до попередньої редакції (реквізити, зауваження) — лишаються в архівній копії; статус показує блок doc-status
    head = re.sub(r"^> \[!(?:info|warning)\][^\n]*(?:Затвердження|Зауваження до редакції)[^\n]*\n(?:>[^\n]*\n)*\n?", "", head, flags=re.M)
    arch_dir = vault / "Вікі" / "Документи" / "Архів редакцій"
    arch_dir.mkdir(parents=True, exist_ok=True)
    arch = arch_dir / f"{note} (до {date.today().strftime('%d.%m.%Y')}).md"
    old = re.sub(r"^title: .*$", f"title: {arch.stem}", src, count=1, flags=re.M)
    old = re.sub(r"^aliases: .*$", "aliases: []", old, count=1, flags=re.M)
    arch.write_text(f"> [!warning] Попередня редакція\n> Текст, що діяв до затвердження редакції «{edition_label}». Чинний текст – [[{note}]].\n\n"
                    + re.sub(r"^---\n.*?\n---\n", "", old, count=1, flags=re.S), encoding="utf-8")
    p.write_text(head.rstrip() + "\n\n" + md, encoding="utf-8")
    return arch
