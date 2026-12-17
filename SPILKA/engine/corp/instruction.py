"""Інструкція з діловодства: версії, розбір тексту (без титульної сторінки й бланків), пошук
пунктів для перевірок ШІ.

Текст береться з PDF (pdftotext) або DOCX; титульна сторінка (гриф ПОГОДЖЕНО/ЗАТВЕРДЖЕНО,
назва, «м. Одеса, рік») і бланки-додатки відкидаються. Лишається текст розділів 1–22 з
нумерованими пунктами та перелік додатків (для посилань на вкладку «Бланки»)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config, db

SECTION_RE = re.compile(r"^(\d{1,2})\.\s+([А-ЯҐЄІЇ][^.;:]{2,120})$")
CLAUSE_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\.\s*(.*)$")
PAGE_NO_RE = re.compile(r"^\s*\d{1,3}\s*$")
APPX_ITEM_RE = re.compile(r"^(\d{1,2})\.\s+(.*)$")
GROUP_RE = re.compile(r"^([IVXLІХ]+)\.\s+(.*)$")


def default_pdf() -> Path:
    d = config.settings.templates_dir / "instruction"
    files = sorted(d.glob("*.pdf"))
    return files[0]


def _pdf_pages(pdf: Path) -> list[str]:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext недоступний")
    out = subprocess.run([exe, "-enc", "UTF-8", str(pdf), "-"], capture_output=True, timeout=120).stdout.decode("utf-8", "ignore")
    return out.split("\f")


def _docx_text(path: Path) -> list[str]:
    import zipfile
    from lxml import etree
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    z = zipfile.ZipFile(path)
    doc = etree.fromstring(z.read("word/document.xml"))
    pages, cur = [], []
    for p in doc.iter(W + "p"):
        if any(br.get(W + "type") == "page" for br in p.iter(W + "br")) or p.find(f"{W}pPr/{W}pageBreakBefore") is not None:
            pages.append("\n".join(cur))
            cur = []
        cur.append("".join(t.text or "" for t in p.iter(W + "t")))
    pages.append("\n".join(cur))
    return pages


def _is_title_page(text: str) -> bool:
    t = text.upper()
    return ("ІНСТРУКЦІЯ" in t and ("ЗАТВЕРДЖЕНО" in t or "ПОГОДЖЕНО" in t)) and len(text) < 2500


def _reflow(lines: list[str]) -> list[str]:
    """Склеює рядки PDF у абзаци: новий абзац починається з номера пункту, заголовка розділу
    або рядка після речення, що закінчилося."""
    paras: list[str] = []
    for raw in lines:
        ln = raw.strip()
        if not ln or PAGE_NO_RE.match(ln):
            continue
        starts_new = bool(CLAUSE_RE.match(ln) or SECTION_RE.match(ln) or APPX_ITEM_RE.match(ln) or GROUP_RE.match(ln)
                          or ln in ("Додатки:",))
        if paras and not starts_new:
            prev = paras[-1]
            if prev.endswith("-") and not prev.endswith(" -"):
                paras[-1] = prev[:-1] + ln
            elif prev.endswith((".", ":", ";")) and (ln[:1].isupper() or ln[:1] in "«(") and not prev.endswith("ст.") \
                    and not re.search(r"(№|п\.|пп\.|ст\.|р\.)$", prev) and len(ln) > 2 and not re.match(r"^\d", ln):
                paras.append(ln)
            else:
                paras[-1] = prev + " " + ln
        else:
            paras.append(ln)
    return paras


def parse_pages(pages: list[str]) -> dict:
    meta: dict = {}
    body_pages = []
    for i, pg in enumerate(pages):
        if i == 0 and _is_title_page(pg):
            m = re.search(r"від\s+(\d{2}\.\d{2}\.\d{4})\s*№\s*([\d/]+)", pg)
            if m:
                meta["approved"] = f"протокол засідання профспілкового комітету від {m.group(1)} № {m.group(2)}"
                meta["approved_date"] = m.group(1)
                meta["approved_number"] = m.group(2)
            continue
        body_pages.append(pg)
    lines = "\n".join(body_pages).split("\n")
    paras = _reflow(lines)
    sections: list[dict] = []
    appendix: list[dict] = []
    in_appx = False
    cur_group = None
    for k, p in enumerate(paras):
        if not in_appx and (p == "Додатки:" or p.startswith("Додатки: ")) and k + 1 < len(paras) and GROUP_RE.match(paras[k + 1]):
            in_appx = True
            continue
        if in_appx:
            g = GROUP_RE.match(p)
            if g:
                cur_group = {"group": g.group(1), "title": g.group(2), "items": []}
                appendix.append(cur_group)
                continue
            a = APPX_ITEM_RE.match(p)
            if a and cur_group is not None:
                title = re.sub(r"\s+на \d+ арк\..*$", "", a.group(2)).strip()
                cur_group["items"].append({"no": a.group(1), "title": title})
                continue
            if cur_group is not None and cur_group["items"] and not re.match(r"^(Голова|Директор|/Ім)", p):
                last = cur_group["items"][-1]
                last["title"] = re.sub(r"\s+на \d+ арк\..*$", "", (last["title"] + " " + p).strip())
            # підписний блок або початок бланків — далі не читаємо
            if re.match(r"^(Голова|Директор|/Ім’я)", p):
                break
            continue
        s = SECTION_RE.match(p)
        if s and (not sections or int(s.group(1)) == int(sections[-1]["num"]) + 1):
            sections.append({"num": s.group(1), "title": s.group(2).strip(), "items": []})
            continue
        if not sections:
            continue
        c = CLAUSE_RE.match(p)
        if c and c.group(1).split(".")[0] == sections[-1]["num"]:
            num = c.group(1)
            sections[-1]["items"].append({"num": num, "level": num.count("."), "text": c.group(2).strip()})
        elif sections[-1]["items"]:
            sections[-1]["items"][-1].setdefault("extra", []).append(p)
        else:
            sections[-1].setdefault("intro", []).append(p)
    plain_parts = []
    for sec in sections:
        plain_parts.append(f"{sec['num']}. {sec['title']}")
        for it in sec["items"]:
            plain_parts.append(f"{it['num']}. {it['text']}")
            for ex in it.get("extra", []):
                plain_parts.append(ex)
    return {"meta": meta, "sections": sections, "appendix": appendix, "plain": "\n".join(plain_parts)}


def parse_file(path: Path) -> dict:
    ext = path.suffix.lower()
    if ext == ".pdf":
        pages = _pdf_pages(path)
    elif ext in (".docx",):
        pages = _docx_text(path)
    else:
        from .render import lo_convert
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / path.name
            shutil.copy(path, p)
            pdf = lo_convert(p, "pdf", Path(tmp))
            pages = _pdf_pages(pdf)
    data = parse_pages(pages)
    if len(data["sections"]) < 3:
        raise ValueError("Не вдалося розпізнати структуру Інструкції (розділи «1. …», «2. …»). Перевірте файл.")
    return data


# ------------------------------------------------------------------ версії
def _store_dir(vid: int) -> Path:
    d = config.settings.data_dir / "instruction" / str(vid)
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_version(src: Path, file_name: str, actor: str, label: str | None = None, note: str = "", activate: bool = True,
                sync_maindocs: bool = True) -> dict:
    raw = src.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    dup = db.q1("SELECT id FROM instruction_versions WHERE sha256=?", sha)
    if dup:
        if activate:
            set_active(dup["id"], actor, sync_maindocs=sync_maindocs)
        return get_version(dup["id"])
    tmp_parse = parse_file(src)
    vid = db.ex("INSERT INTO instruction_versions(label,file_name,sha256,uploaded_at,uploaded_by,active,note) VALUES(?,?,?,?,?,0,?)",
                label or tmp_parse["meta"].get("approved") or file_name, file_name, sha, db.now_iso(), actor, note)
    d = _store_dir(vid)
    fpath = d / ("instruction" + src.suffix.lower())
    fpath.write_bytes(raw)
    pdf_path = fpath
    if src.suffix.lower() != ".pdf":
        from .render import lo_convert
        pdf_path = lo_convert(fpath, "pdf", d)
    pages = 0
    try:
        from pypdf import PdfReader
        pages = len(PdfReader(str(pdf_path)).pages)
    except Exception:  # noqa: BLE001
        pass
    (d / "parsed.json").write_text(json.dumps(tmp_parse, ensure_ascii=False), encoding="utf-8")
    db.ex("UPDATE instruction_versions SET file_path=?, data_path=?, pages=? WHERE id=?", str(pdf_path), str(d / "parsed.json"), pages, vid)
    db.audit(actor, "instruction_upload", f"instruction:{vid}", {"file": file_name, "sha256": sha})
    if activate:
        set_active(vid, actor, sync_maindocs=sync_maindocs)
    return get_version(vid)


def set_active(vid: int, actor: str, sync_maindocs: bool = True) -> None:
    with db.tx() as conn:
        conn.execute("UPDATE instruction_versions SET active=0")
        conn.execute("UPDATE instruction_versions SET active=1 WHERE id=?", (vid,))
    db.audit(actor, "instruction_activate", f"instruction:{vid}")
    _cache.clear()
    if sync_maindocs:
        # чинна версія сторінки «Інструкція» = чинна редакція в реєстрі основних документів
        try:
            from . import maindocs
            maindocs.from_instruction(vid, actor)
        except Exception as e:  # noqa: BLE001
            import logging
            logging.getLogger("corp.instruction").warning("maindocs sync: %s", e)


def ensure_default() -> None:
    if not db.q1("SELECT id FROM instruction_versions LIMIT 1"):
        p = default_pdf()
        add_version(p, p.name, "system", note="Версія, затверджена протоколом від 08.02.2026 № 3/2026 (з комплекту збірки)")


def versions() -> list[dict]:
    return [dict(r) for r in db.q("SELECT id,label,file_name,sha256,pages,uploaded_at,uploaded_by,active,paperless_id,note "
                                  "FROM instruction_versions ORDER BY id DESC")]


def get_version(vid: int) -> dict:
    r = db.q1("SELECT * FROM instruction_versions WHERE id=?", vid)
    if not r:
        raise KeyError(vid)
    return dict(r)


_cache: dict = {}


def active() -> dict:
    ensure_default()
    r = db.q1("SELECT * FROM instruction_versions WHERE active=1 ORDER BY id DESC LIMIT 1") or \
        db.q1("SELECT * FROM instruction_versions ORDER BY id DESC LIMIT 1")
    v = dict(r)
    key = (v["id"], v["sha256"])
    if _cache.get("key") != key:
        _cache["key"] = key
        _cache["data"] = json.loads(Path(v["data_path"]).read_text(encoding="utf-8"))
    v["data"] = _cache["data"]
    return v


# ------------------------------------------------------------------ пошук пунктів
# «конференції» = «конференція» = «конференцію»: закінчення відкидаються, основа однакова
_STEM = re.compile(r"(ами|ями|ові|еві|ого|ому|ими|ах|ях|ам|ям|ою|ею|ів|ей|ий|ій|ої|ою|а|я|у|ю|і|ї|и|о|е|ь)$")


def _terms(text: str) -> list[str]:
    ws = re.findall(r"[А-Яа-яҐґЄєІіЇї’']{4,}", text.lower())
    return [_STEM.sub("", w) for w in ws]


def clauses() -> list[dict]:
    d = active()["data"]
    out = []
    for sec in d["sections"]:
        for it in sec["items"]:
            txt = it["text"] + (" " + " ".join(it["extra"]) if it.get("extra") else "")
            out.append({"num": it["num"], "section": f"{sec['num']}. {sec['title']}", "text": txt})
    return out


def search(query: str, limit: int = 12, must_sections: list[str] | None = None) -> list[dict]:
    qs = set(_terms(query))
    res = []
    for c in clauses():
        terms = _terms(c["text"] + " " + c["section"])
        score = sum(1 for t in terms if t in qs)
        if must_sections and c["num"].split(".")[0] in must_sections:
            score += 3
        if score:
            res.append((score, c))
    res.sort(key=lambda x: -x[0])
    return [c for _, c in res[:limit]]


def excerpt(nums: list[str]) -> list[dict]:
    want = set(nums)
    return [c for c in clauses() if c["num"] in want or any(c["num"].startswith(n + ".") for n in want)]
