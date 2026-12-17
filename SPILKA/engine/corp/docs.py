"""Документи за бланками: створення з автозаповненням, редагування, формування файлів
(DOCX → PDF), додатки з позначкою в колонтитулі, пакет на підпис, реєстрація, архівування."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import catalog, config, db, numbering, org, render, words
from .blanks import names, template
from .catalog import BY_NO, Blank

STATUS_LABELS = {"draft": "Чернетка", "ready": "Готовий до підпису", "signing": "На підписі",
                 "partially_signed": "Частково підписано", "review": "На розгляді", "signed": "Підписано",
                 "archived": "В архіві", "void": "Анульовано"}
LOCKED = ("signing", "partially_signed", "review", "signed", "archived", "void")   # review — заява з profBOT до рішення
AUTO_ROLES = ("director", "chief_secretary", "finance_director", "legal_director", "hr_officer", "records_officer",
              "unit_dir", "unit_secretary", "rector")


class DocError(ValueError):
    pass


# ------------------------------------------------------------------ шаблони
def template_path(b: Blank) -> Path:
    custom = config.settings.data_dir / "templates" / "blanks" / b.file
    return custom if custom.exists() else config.settings.templates_dir / "blanks" / b.file


def blank(no: str) -> Blank:
    b = BY_NO.get(str(no))
    if not b:
        raise DocError(f"Бланк {no} не знайдено")
    return b


@lru_cache(maxsize=256)
def _analyze_cached(path: str, sha: str, number: int) -> dict:
    return template.analyze(Path(path), number)


def model(b: Blank) -> dict:
    if b.kind in ("zvit", "kosht"):
        return {"fields": {}, "layout": [], "groups": {}, "expected_attachments": [], "signers": [], "has_unit": False}
    p = template_path(b)
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    return _analyze_cached(str(p), sha, b.number)


def catalog_view() -> dict:
    cats = []
    for code, title in catalog.CATEGORIES:
        items = []
        for b in catalog.BLANKS:
            if b.cat != code:
                continue
            m = model(b) if b.kind not in ("zvit", "kosht") else None
            items.append({"no": b.no, "title": b.title, "kind": b.kind, "journal": b.journal,
                          "journal_label": numbering.journal_label(b.journal.replace("{u}", "x")) if b.journal else None,
                          "case": b.case, "needs_unit": b.needs_unit or bool(m and m["has_unit"]),
                          "signers": [s["role"] for s in (m or {}).get("signers", [])] if m else ["director", "finance_director"],
                          "fields": len((m or {}).get("fields", {})) if m else None, "approve": b.approve,
                          "custom_template": (config.settings.data_dir / "templates" / "blanks" / b.file).exists() if b.file else False,
                          "expected_attachments": [e for e in (m or {}).get("expected_attachments", []) if not e.get("generic")],
                          "linked": list(b.linked), "note": b.note,
                          "vnesok_only": catalog.vnesok_only(b)})
        cats.append({"code": code, "title": title, "tag": catalog.CATEGORY_TAG[code], "blanks": items})
    return {"categories": cats, "units": org.units()}


# ------------------------------------------------------------------ значення за замовчуванням
def defaults(b: Blank, m: dict, unit: str | None, user: dict) -> dict:
    today = date.today()
    v: dict[str, Any] = {}
    f = m["fields"]
    o = org.current()
    if "doc_date" in f:
        v["doc_date"] = today.isoformat()
    if m.get("has_unit") or b.needs_unit:
        v["unit"] = unit or b.unit_default or ""
    unit = v.get("unit") or unit or b.unit_default
    for key, spec in f.items():
        if not key.startswith("role:"):
            continue
        role = key.split(":", 1)[1]
        base = role.split(":")[0]
        if base in AUTO_ROLES or role.startswith("unit_dir:"):
            pinfo = org.person(role, unit)
            if pinfo.get("name"):
                v[key] = pinfo["name"]
        elif role in ("executor", "author") and user.get("name") and names.is_valid(names.format_name(user["name"])):
            v[key] = names.format_name(user["name"])
        elif role in ("applicant", "representative") and user.get("guest") and user.get("name") \
                and names.is_valid(names.format_name(user["name"])):
            v[key] = names.format_name(user["name"])            # гість складає заяву від себе
        elif role == "chair":
            v[key] = org.person("director")["name"]
    if user.get("guest") and user.get("email") and "applicant_email" in f:
        v["applicant_email"] = user["email"]
    if "role:executor" in f and "executor_phone" in f:
        ph = (org.people().get("director") or {}).get("phone") if v.get("role:executor") == org.person("director")["name"] else ""
        if ph:
            v["executor_phone"] = ph
    # протокол того ж засідання (постанови зборів/профкому): підстава — протокол від тієї ж дати
    if "basis_date" in f and b.no in ("10", "11", "12"):
        v["basis_date"] = v.get("doc_date")
    for key, spec in f.items():
        k = spec.get("kind")
        ctx = (spec.get("context") or "").lower()
        if k == "ayear":
            v[key] = words.academic_year(today)
        elif k == "year":
            if b.no == "7":
                v[key] = str(today.year + 1 if today.month >= 11 else today.year)
            elif "заведених" in ctx or b.no == "8":
                v[key] = str(today.year)
        elif k == "text" and "єдрпоу" in (spec.get("label") or "").lower():
            v[key] = o.get("edrpou") or config.settings.edrpou
        elif k == "phone" and key not in ("applicant_phone", "executor_phone") and "тел.: +380" in ctx and "вул." in ctx:
            v[key] = o.get("phone", "")
        elif k == "email" and key != "applicant_email" and "код єдрпоу" in ctx:
            v[key] = o.get("email") or "comitee@pposoneu.org"
    # семестр / півріччя
    for key, spec in f.items():
        lbl = (spec.get("label") or "").lower()
        if spec.get("kind") == "text" and spec.get("short") and ("семестр" in lbl or "півріччя" in lbl):
            v[key] = words.semester(today)
    return v


# ------------------------------------------------------------------ CRUD
def _row(doc_id: int) -> dict:
    r = db.q1("SELECT * FROM docs WHERE id=?", doc_id)
    if not r:
        raise DocError("Документ не знайдено")
    d = dict(r)
    d["values"] = db.jload(d.pop("vals"), {})
    d["checks"] = db.jload(d.get("checks"), [])
    d["ai_review"] = db.jload(d.get("ai_review"), None)
    return d


def create(no: str, actor: str, user: dict, unit: str | None = None, values: dict | None = None,
           parent_id: int | None = None) -> dict:
    b = blank(no)
    if b.kind == "reference":
        raise DocError("Це зразок (схема реквізитів) — його можна переглянути й завантажити, але не заповнювати.")
    if catalog.vnesok_only(b):
        raise DocError(catalog.VNESOK_ONLY_MSG)
    m = model(b)
    if b.kind in ("zvit", "kosht"):
        from . import finance
        vals = finance.new_values(b.kind)
    else:
        vals = defaults(b, m, unit, user)
    if values:
        vals.update(values)
    now = db.now_iso()
    did = db.ex("INSERT INTO docs(blank_no,kind,title,unit,status,vals,doc_date,parent_id,created_at,updated_at,created_by,updated_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", b.no, b.kind, b.title, vals.get("unit") or unit or b.unit_default or None,
                "draft", json.dumps(vals, ensure_ascii=False), vals.get("doc_date"), parent_id, now, now, actor, actor)
    # очікувані додатки з бланка
    for i, e in enumerate(m.get("expected_attachments", [])):
        if e.get("generic") or not e.get("name"):
            continue
        db.ex("INSERT INTO attachments(doc_id,ord,name,copies,source,created_at,created_by) VALUES(?,?,?,?,?,?,?)",
              did, i + 1, _clean_att_name(e["name"]), 1, "expected", now, actor)
    db.audit(actor, "doc_create", f"doc:{did}", {"blank": b.no})
    return get(did)


def _clean_att_name(name: str) -> str:
    n = re.sub(r"\s*/[^/]+/\s*", " ", name)
    n = re.sub(r"\s+від «_+».*$", "", n)
    n = re.sub(r"«_+»", "«…»", n)
    return " ".join(n.split()).strip(" ,")


def get(doc_id: int) -> dict:
    d = _row(doc_id)
    b = blank(d["blank_no"])
    d["blank"] = {"no": b.no, "title": b.title, "kind": b.kind, "cat": b.cat, "journal": b.journal, "approve": b.approve,
                  "linked": list(b.linked), "gen": b.gen, "needs_unit": b.needs_unit}
    d["model"] = model(b)
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    d["attachments"] = attachments(doc_id)
    d["signatures"] = [dict(r) for r in db.q("SELECT id,ord,role,position,name,email,method,status,sent_at,signed_at,"
                                                 "signature_name,comment,deeplink FROM signatures WHERE doc_id=? ORDER BY ord,id", doc_id)]
    d["files"] = [dict(r) for r in db.q("SELECT id,role,fmt,filename,sha256,pages,created_at FROM doc_files WHERE doc_id=? ORDER BY id", doc_id)]
    d["audit"] = [dict(r) for r in db.q("SELECT ts,actor,action,details FROM audit WHERE object=? ORDER BY id DESC LIMIT 40", f"doc:{doc_id}")]
    d["children"] = [dict(r) for r in db.q("SELECT id,blank_no,title,status FROM docs WHERE parent_id=?", doc_id)]
    d["journal_preview"] = None
    jk = catalog.journal_key(b, d.get("unit"))
    if jk and not d.get("reg_number"):
        try:
            d["journal_preview"] = numbering.peek(jk, words.parse_date(d["values"].get("doc_date")) or date.today(),
                                                  d.get("unit"), catalog.case_index(b, d.get("unit")))
        except Exception:  # noqa: BLE001
            pass
    d["file_stem"] = file_stem(d, b)
    return d


def list_docs(status: str | None = None, q: str | None = None, mine: str | None = None) -> list[dict]:
    sql = "SELECT id,blank_no,kind,title,unit,status,doc_date,reg_number,reg_date,paperless_id,parent_id,updated_at,created_by,vals FROM docs"
    where, args = [], []
    if status == "work":
        where.append("status IN ('draft','ready')")
    elif status == "signing":
        where.append("status IN ('signing','partially_signed','review')")
    elif status == "archive":
        where.append("status IN ('signed','archived')")
    elif status and status != "all":
        where.append("status=?")
        args.append(status)
    if mine:
        where.append("created_by=?")
        args.append(mine)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC LIMIT 500"
    out = []
    for r in db.q(sql, *args):
        d = dict(r)
        vals = db.jload(d.pop("vals"), {})
        d["subject"] = subject(d, vals)
        d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
        if q and q.lower() not in (f"{d['title']} {d['subject']} {d.get('reg_number') or ''}").lower():
            continue
        out.append(d)
    return out


def subject(d: dict, vals: dict) -> str:
    """Короткий зміст: заголовок «Про …» або перше текстове поле."""
    for k in ("f1", "f2"):
        v = vals.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:160]
    qs = vals.get("questions")
    if qs:
        return "; ".join(q.get("title", "") for q in qs if q.get("title"))[:160]
    for k in ("role:applicant", "role:representative"):
        if vals.get(k):
            return f"Заявник: {vals[k]}"
    if d.get("kind") in ("zvit", "kosht"):
        from . import finance
        return finance.subject(vals)
    return ""


def update(doc_id: int, changes: dict, actor: str) -> dict:
    d = _row(doc_id)
    if d["status"] in LOCKED:
        raise DocError("Документ уже надіслано на підпис або підписано — створіть нову редакцію.")
    vals = d["values"]
    for k, v in changes.items():
        if v is None:
            vals.pop(k, None)
        else:
            vals[k] = v
    unit = vals.get("unit") or d.get("unit")
    if "unit" in changes and changes["unit"]:
        # нові значення ролей підрозділу (голова/секретар комісії)
        b = blank(d["blank_no"])
        m = model(b)
        for key in m["fields"]:
            if key in ("role:unit_dir", "role:unit_secretary") and key not in changes:
                p = org.person(key.split(":", 1)[1], unit)
                vals[key] = p.get("name") or ""
    db.ex("UPDATE docs SET vals=?, unit=?, doc_date=?, status=CASE WHEN status='ready' THEN 'draft' ELSE status END, "
          "updated_at=?, updated_by=? WHERE id=?", json.dumps(vals, ensure_ascii=False), unit, vals.get("doc_date"),
          db.now_iso(), actor, doc_id)
    db.audit(actor, "doc_edit", f"doc:{doc_id}", {"fields": list(changes)[:30]})
    return get(doc_id)


def new_version(doc_id: int, actor: str) -> dict:
    d = _row(doc_id)
    nid = db.ex("INSERT INTO docs(blank_no,kind,title,unit,status,vals,doc_date,version,parent_id,created_at,updated_at,created_by,updated_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", d["blank_no"], d["kind"], d["title"], d["unit"], "draft",
                json.dumps({k: v for k, v in d["values"].items() if k not in ("reg_number", "reg_date")}, ensure_ascii=False),
                d["doc_date"], d["version"] + 1, d["parent_id"], db.now_iso(), db.now_iso(), actor, actor)
    for a in attachments(doc_id):
        db.ex("INSERT INTO attachments(doc_id,ord,name,copies,source,orig_path,orig_name,linked_doc_id,pdf_path,pages,stapled,created_at,created_by) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", nid, a["ord"], a["name"], a["copies"], a["source"], a.get("orig_path"),
              a.get("orig_name"), a.get("linked_doc_id"), None, a.get("pages"), a.get("stapled", 0), db.now_iso(), actor)
    db.audit(actor, "doc_new_version", f"doc:{doc_id}", {"new": nid})
    db.audit(actor, "doc_create", f"doc:{nid}", {"from": doc_id})
    return get(nid)


def void(doc_id: int, actor: str, reason: str = "") -> None:
    d = _row(doc_id)
    if d["status"] in ("signed", "archived"):
        raise DocError("Підписаний документ не анулюється: зміни вносяться новим документом (п. 5.10 Інструкції).")
    db.ex("UPDATE docs SET status='void', updated_at=?, updated_by=? WHERE id=?", db.now_iso(), actor, doc_id)
    db.ex("UPDATE signatures SET status='canceled', updated_at=? WHERE doc_id=? AND status IN ('pending','sent')", db.now_iso(), doc_id)
    db.audit(actor, "doc_void", f"doc:{doc_id}", {"reason": reason})


def delete_draft(doc_id: int, actor: str) -> None:
    d = _row(doc_id)
    if d["status"] not in ("draft", "ready") or d.get("reg_number"):
        raise DocError("Видалити можна лише незареєстровану чернетку; інакше — анулюйте документ.")
    db.ex("DELETE FROM attachments WHERE doc_id=?", doc_id)
    db.ex("DELETE FROM doc_files WHERE doc_id=?", doc_id)
    db.ex("DELETE FROM docs WHERE id=?", doc_id)
    shutil.rmtree(config.settings.files_dir / f"doc_{doc_id}", ignore_errors=True)
    db.audit(actor, "doc_delete", f"doc:{doc_id}")


# ------------------------------------------------------------------ додатки
def attachments(doc_id: int) -> list[dict]:
    out = []
    for r in db.q("SELECT * FROM attachments WHERE doc_id=? ORDER BY ord, id", doc_id):
        a = dict(r)
        if a["source"] == "doc" and a.get("linked_doc_id"):
            ld = db.q1("SELECT id,blank_no,status,reg_number FROM docs WHERE id=?", a["linked_doc_id"])
            a["linked"] = dict(ld) if ld else None
        out.append(a)
    return out


def _att_dir(doc_id: int) -> Path:
    d = config.settings.files_dir / f"doc_{doc_id}" / "attachments"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_attachment(doc_id: int, name: str, filename: str, content: bytes, actor: str, att_id: int | None = None,
                   copies: int = 1, stapled: bool = False) -> dict:
    d = _row(doc_id)
    if d["status"] in LOCKED:
        raise DocError("Документ на підписі або підписаний — додатки змінювати не можна.")
    safe = re.sub(r"[^\w.\-() ]+", "_", filename)[:120] or "file"
    pdf = render.bytes_to_pdf(content, filename)
    pages = render.page_count(pdf)
    ddir = _att_dir(doc_id)
    stamp = db.now_iso()[:19].replace(":", "")
    orig = ddir / f"{stamp}_{safe}"
    orig.write_bytes(content)
    pdfp = ddir / f"{stamp}_{Path(safe).stem}.pdf"
    pdfp.write_bytes(pdf)
    name = (name or Path(filename).stem).strip()
    if att_id:
        db.ex("UPDATE attachments SET name=?, source='file', orig_path=?, orig_name=?, pdf_path=?, pages=?, copies=?, stapled=? "
              "WHERE id=? AND doc_id=?", name, str(orig), filename, str(pdfp), pages, copies, 1 if stapled else 0, att_id, doc_id)
        aid = att_id
    else:
        mx = db.q1("SELECT MAX(ord) m FROM attachments WHERE doc_id=?", doc_id)["m"] or 0
        aid = db.ex("INSERT INTO attachments(doc_id,ord,name,copies,source,orig_path,orig_name,pdf_path,pages,stapled,created_at,created_by) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", doc_id, mx + 1, name, copies, "file", str(orig), filename, str(pdfp), pages,
                    1 if stapled else 0, db.now_iso(), actor)
    db.audit(actor, "attachment_add", f"doc:{doc_id}", {"name": name, "pages": pages})
    return dict(db.q1("SELECT * FROM attachments WHERE id=?", aid))


def link_attachment(doc_id: int, linked_doc_id: int, name: str, actor: str, att_id: int | None = None) -> dict:
    d = _row(doc_id)
    if d["status"] in LOCKED:
        raise DocError("Документ на підписі або підписаний — додатки змінювати не можна.")
    ld = _row(linked_doc_id)
    lb = blank(ld["blank_no"])
    name = name or lb.title
    if att_id:
        db.ex("UPDATE attachments SET source='doc', linked_doc_id=?, name=? WHERE id=? AND doc_id=?", linked_doc_id, name, att_id, doc_id)
        aid = att_id
    else:
        mx = db.q1("SELECT MAX(ord) m FROM attachments WHERE doc_id=?", doc_id)["m"] or 0
        aid = db.ex("INSERT INTO attachments(doc_id,ord,name,copies,source,linked_doc_id,created_at,created_by) VALUES(?,?,?,?,?,?,?,?)",
                    doc_id, mx + 1, name, 1, "doc", linked_doc_id, db.now_iso(), actor)
    db.ex("UPDATE docs SET parent_id=? WHERE id=?", doc_id, linked_doc_id)
    db.audit(actor, "attachment_link", f"doc:{doc_id}", {"linked": linked_doc_id})
    return dict(db.q1("SELECT * FROM attachments WHERE id=?", aid))


def edit_attachment(doc_id: int, att_id: int, changes: dict, actor: str) -> None:
    d = _row(doc_id)
    if d["status"] in LOCKED:
        raise DocError("Документ на підписі або підписаний — додатки змінювати не можна.")
    sets, args = [], []
    for k in ("name", "copies", "stapled", "ord"):
        if k in changes:
            sets.append(f"{k}=?")
            v = changes[k]
            args.append(int(v) if k in ("copies", "stapled", "ord") else str(v).strip())
    if sets:
        db.ex(f"UPDATE attachments SET {', '.join(sets)} WHERE id=? AND doc_id=?", *args, att_id, doc_id)
        db.audit(actor, "attachment_edit", f"doc:{doc_id}", {"id": att_id, **changes})


def reorder_attachments(doc_id: int, order: list[int], actor: str) -> None:
    for i, aid in enumerate(order, 1):
        db.ex("UPDATE attachments SET ord=? WHERE id=? AND doc_id=?", i, aid, doc_id)


def delete_attachment(doc_id: int, att_id: int, actor: str) -> None:
    d = _row(doc_id)
    if d["status"] in LOCKED:
        raise DocError("Документ на підписі або підписаний — додатки змінювати не можна.")
    a = db.q1("SELECT * FROM attachments WHERE id=? AND doc_id=?", att_id, doc_id)
    if a and a["linked_doc_id"]:
        db.ex("UPDATE docs SET parent_id=NULL WHERE id=?", a["linked_doc_id"])
    db.ex("DELETE FROM attachments WHERE id=? AND doc_id=?", att_id, doc_id)
    db.audit(actor, "attachment_delete", f"doc:{doc_id}", {"id": att_id})


def ready_attachments(doc_id: int) -> list[dict]:
    """Додатки, що мають файл (завантажені або пов'язані документи з PDF)."""
    out = []
    for a in attachments(doc_id):
        if a["source"] == "file" and a.get("pdf_path") and Path(a["pdf_path"]).exists():
            out.append(a)
        elif a["source"] == "doc" and a.get("linked_doc_id"):
            out.append(a)
    return out


def attachment_note(doc_id: int) -> list[str]:
    """Відмітка про наявність додатків (п. 10.3–10.5 Інструкції)."""
    atts = ready_attachments(doc_id)

    def one(a, numbered: bool, n: int) -> str:
        pages = a.get("pages")
        if a["source"] == "doc" and a.get("linked_doc_id"):
            f = db.q1("SELECT pages FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='pdf' ORDER BY id DESC LIMIT 1",
                      a["linked_doc_id"])
            pages = f["pages"] if f else pages
        sheets = "" if a.get("stapled") else f" на {pages or 1} арк."
        txt = f"{a['name']}{sheets} в {a.get('copies') or 1} прим."
        return f"{n}. {txt}" if numbered else txt

    if not atts:
        return []
    if len(atts) == 1:
        return ["Додаток: " + one(atts[0], False, 1)]
    return ["Додатки:"] + [one(a, True, i) for i, a in enumerate(atts, 1)]


def doc_title_gen(d: dict, b: Blank) -> str:
    return catalog.gen_title(b, d.get("unit"))


def attachment_header(d: dict, b: Blank, n: int) -> list[str]:
    """Позначка на додатку (п. 10.6): «Додаток N», «до <вид документа> <організація>», «від дд.мм.рррр № …»."""
    vals = d["values"]
    dd = words.date_numeric(vals.get("doc_date") or d.get("doc_date")) or "__.__.____"
    num = d.get("reg_number") or vals.get("doc_number") or vals.get("reg_number") or "____"
    gen = doc_title_gen(d, b)
    tail = f"від {dd} № {num}"
    return [f"Додаток {n}", f"{gen} {template.ORG_GEN}", tail]


def file_stem(d: dict, b: Blank) -> str:
    """Найменування файлу: вид документа_реєстраційний індекс_дата (п. 6.13)."""
    num = d.get("reg_number") or d["values"].get("doc_number") or ""
    dd = words.date_numeric(d["values"].get("doc_date") or d.get("doc_date"))
    parts = [b.kind_file]
    if num:
        parts.append(num.replace("/", "-"))
    if dd:
        parts.append(dd)
    stem = "_".join(parts)
    return re.sub(r"[\\/:*?\"<>|]+", "-", stem)


# ------------------------------------------------------------------ формування файлів
def _doc_dir(doc_id: int) -> Path:
    d = config.settings.files_dir / f"doc_{doc_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _store(doc_id: int, role: str, fmt: str, path: Path, actor: str, pages: int | None = None) -> dict:
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    fid = db.ex("INSERT INTO doc_files(doc_id,role,fmt,path,filename,sha256,pages,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                doc_id, role, fmt, str(path), path.name, sha, pages, db.now_iso(), actor)
    return {"id": fid, "role": role, "fmt": fmt, "filename": path.name, "sha256": sha, "pages": pages}


def _values_for_render(d: dict) -> dict:
    vals = dict(d["values"])
    if d.get("reg_number"):
        b = blank(d["blank_no"])
        m = model(b)
        if "doc_number" in m["fields"]:
            vals["doc_number"] = d["reg_number"]
        if "reg_number" in m["fields"]:
            vals["reg_number"] = d["reg_number"]
            vals.setdefault("reg_date", d.get("reg_date"))
    return vals


def build_docx(d: dict, first_header: list[str] | None = None) -> bytes:
    b = blank(d["blank_no"])
    vals = _values_for_render(d)
    # «розглянуто профспілковим бюро …» замість «… комітетом», якщо заяву розглядало профбюро (applications)
    mark = {"профспілковим комітетом": vals["mark_body"]} if vals.get("mark_body") else None
    out = template.render(template_path(b), vals, attachments_note=attachment_note(d["id"]), units=org.units(),
                          blank_no=b.number, mark_replace=mark)
    if first_header:
        out = _set_first_header(out, first_header)
    return out


def _set_first_header(docx: bytes, lines: list[str]) -> bytes:
    """Позначка додатка в колонтитулі першої сторінки пов'язаного документа (п. 10.6)."""
    import io
    import zipfile
    from .blanks.docx_ops import lines_header_xml
    zin = zipfile.ZipFile(io.BytesIO(docx))
    files = {n: zin.read(n) for n in zin.namelist()}
    if "word/header_first.xml" not in files:
        return docx
    files["word/header_first.xml"] = lines_header_xml(lines, 10, "right", indent_left_twips=4200)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            z.writestr(n, data)
    return out.getvalue()


def render_doc(doc_id: int, actor: str) -> dict:
    """Формує DOCX і PDF документа, а також пакет «документ + додатки» (PDF) для підпису."""
    d = get(doc_id)
    b = blank(d["blank_no"])
    out_dir = _doc_dir(doc_id)
    stem = d["file_stem"]
    for f in db.q("SELECT path FROM doc_files WHERE doc_id=? AND role IN ('generated','package')", doc_id):
        try:
            Path(f["path"]).unlink()
        except OSError:
            pass
    db.ex("DELETE FROM doc_files WHERE doc_id=? AND role IN ('generated','package')", doc_id)
    files = []
    errors = []
    if b.kind in ("zvit", "kosht"):
        from . import finance
        produced = finance.render(d, out_dir, stem)
        for fmt, p in produced.items():
            if fmt.endswith("_error"):
                errors.append(f"{fmt[:-6]}: {p}")
                continue
            pages = render.page_count(Path(p).read_bytes()) if fmt == "pdf" else None
            files.append(_store(doc_id, "generated", fmt, Path(p), actor, pages))
        main_pdf = Path(produced["pdf"]).read_bytes() if "pdf" in produced and not isinstance(produced.get("pdf"), Exception) else None
    else:
        header = None
        if d.get("parent_id"):
            parent = _row(d["parent_id"])
            pa = [a for a in ready_attachments(parent["id"]) if a.get("linked_doc_id") == doc_id]
            if pa:
                n = [a["id"] for a in ready_attachments(parent["id"])].index(pa[0]["id"]) + 1
                header = attachment_header(parent, blank(parent["blank_no"]), n)
        docx = build_docx(d, first_header=header)
        p_docx = out_dir / f"{stem}.docx"
        p_docx.write_bytes(docx)
        files.append(_store(doc_id, "generated", "docx", p_docx, actor))
        main_pdf = None
        try:
            p_pdf = render.lo_convert(p_docx, "pdf", out_dir)
            main_pdf = p_pdf.read_bytes()
            files.append(_store(doc_id, "generated", "pdf", p_pdf, actor, render.page_count(main_pdf)))
        except Exception as e:  # noqa: BLE001
            errors.append(f"pdf: {e}")
    # пакет із додатками
    atts = ready_attachments(doc_id)
    if main_pdf and atts:
        parts = [main_pdf]
        for n, a in enumerate(atts, 1):
            lines = attachment_header(d, b, n)
            if a["source"] == "doc":
                child = render_doc(a["linked_doc_id"], actor) if not _child_pdf(a["linked_doc_id"]) else None
                pdf = _child_pdf(a["linked_doc_id"])
                if pdf is None:
                    errors.append(f"додаток {n}: не вдалося сформувати пов'язаний документ")
                    continue
                parts.append(pdf)
            else:
                stamped, _ = render.stamp_attachment(Path(a["pdf_path"]).read_bytes(), lines)
                parts.append(stamped)
                ap = out_dir / f"Додаток {n} — {re.sub(r'[^\w .()-]+', '_', a['name'])[:80]}.pdf"
                ap.write_bytes(stamped)
                files.append(_store(doc_id, "package", "pdf", ap, actor, render.page_count(stamped)))
        pkg = render.merge_pdfs(parts)
        pp = out_dir / f"{stem}_з додатками.pdf"
        pp.write_bytes(pkg)
        files.append(_store(doc_id, "package", "pdf", pp, actor, render.page_count(pkg)))
    if d["status"] == "draft":
        db.ex("UPDATE docs SET status='ready', updated_at=? WHERE id=?", db.now_iso(), doc_id)
    db.audit(actor, "doc_render", f"doc:{doc_id}", {"files": [f["filename"] for f in files], "errors": errors})
    return {"files": files, "errors": errors}


def _child_pdf(child_id: int) -> bytes | None:
    r = db.q1("SELECT path FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='pdf' ORDER BY id DESC LIMIT 1", child_id)
    if r and Path(r["path"]).exists():
        return Path(r["path"]).read_bytes()
    return None


def signing_pdf(doc_id: int) -> tuple[bytes, str] | None:
    """PDF, що надсилається на підпис: пакет з додатками (п. 14.7 — підпис на документ разом із додатками)."""
    r = db.q1("SELECT path, filename FROM doc_files WHERE doc_id=? AND role='package' AND filename LIKE '%з додатками.pdf' "
              "ORDER BY id DESC LIMIT 1", doc_id) or \
        db.q1("SELECT path, filename FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='pdf' ORDER BY id DESC LIMIT 1", doc_id)
    if r and Path(r["path"]).exists():
        return Path(r["path"]).read_bytes(), r["filename"]
    return None


def file_path(doc_id: int, file_id: int) -> tuple[Path, str]:
    r = db.q1("SELECT path, filename FROM doc_files WHERE id=? AND doc_id=?", file_id, doc_id)
    if not r or not Path(r["path"]).exists():
        raise DocError("Файл не знайдено")
    return Path(r["path"]), r["filename"]


# ------------------------------------------------------------------ реєстрація
def register(doc_id: int, actor: str, manual_number: str | None = None) -> dict:
    d = _row(doc_id)
    if d.get("reg_number"):
        return {"reg_number": d["reg_number"], "reg_date": d["reg_date"]}
    b = blank(d["blank_no"])
    jk = catalog.journal_key(b, d.get("unit"))
    if not jk and not manual_number:
        return {"reg_number": None}
    on = words.parse_date(d["values"].get("doc_date") or d.get("doc_date")) or date.today()
    if b.direction == "appeal":
        on = words.parse_date(d["values"].get("reg_date")) or date.today()
    case = catalog.case_index(b, d.get("unit"))
    deadline = None
    if b.direction == "appeal":
        deadline = (on + timedelta(days=30)).isoformat()  # п. 16.3.4: не більше одного місяця
    res = numbering.register(jk or "manual", on, direction=b.direction, unit=d.get("unit"), case=case, doc_id=doc_id,
                             kind=b.title, summary=subject(d, d["values"]), actor=actor, deadline=deadline,
                             correspondent=d["values"].get("role:applicant") or d["values"].get("f4") or "",
                             executor=d["values"].get("role:executor") or "", manual_number=manual_number)
    vals = d["values"]
    if b.direction == "appeal":
        vals.setdefault("reg_date", on.isoformat())
        if deadline:
            vals.setdefault("review_deadline", deadline)
    db.ex("UPDATE docs SET reg_number=?, reg_date=?, journal=?, vals=?, updated_at=? WHERE id=?", res["reg_number"], res["reg_date"],
          jk, json.dumps(vals, ensure_ascii=False), db.now_iso(), doc_id)
    db.audit(actor, "doc_register", f"doc:{doc_id}", res)
    return res


# ------------------------------------------------------------------ дані для автозаповнення з інших документів
def related_choices(kind: str, owner: str | None = None) -> list[dict]:
    """Документи для полів «до протоколу від … № …», «Підстава: протокол …» тощо (owner — лише власні, для гостей)."""
    if kind == "protocol":
        blanks = ("15", "16", "17", "19", "20")
    elif kind == "order":
        blanks = ("10", "11", "12", "13")
    else:
        blanks = tuple(b.no for b in catalog.BLANKS)
    rows = db.q(f"SELECT id,blank_no,unit,doc_date,reg_number,status,vals FROM docs WHERE blank_no IN ({','.join('?' * len(blanks))}) "
                "AND status!='void'" + (" AND lower(created_by)=?" if owner else "") + " ORDER BY id DESC LIMIT 200",
                *blanks, *([owner.lower()] if owner else []))
    out = []
    for r in rows:
        d = dict(r)
        vals = db.jload(d.pop("vals"), {})
        b = blank(d["blank_no"])
        out.append({"id": d["id"], "blank_no": d["blank_no"], "title": b.title, "kind_gen": catalog.gen_title(b, d.get("unit"))[3:],
                    "date": vals.get("doc_date") or d.get("doc_date"), "number": d.get("reg_number") or vals.get("doc_number"),
                    "status": d["status"], "subject": subject(d, vals), "present": vals.get("present")})
    return out


def fill_from(doc_id: int, source: str, params: dict, actor: str) -> dict:
    """Автозаповнення таблиць з даних SPILKA: журнали з реєстру, реєстр присутніх з протоколу,
    статистика звернень."""
    d = get(doc_id)
    b = blank(d["blank_no"])
    m = d["model"]
    vals = d["values"]
    rows_key = next((k for k, g in m["groups"].items() if g.get("type") == "rows"), None)
    changes: dict[str, Any] = {}
    df, dt = params.get("from"), params.get("to")
    if source == "registry" and rows_key:
        direction = {"2": "in", "3": "out", "4": "int", "5": "appeal"}.get(b.no)
        ents = numbering.entries(direction=direction, date_from=df, date_to=dt)
        rows = []
        from . import journals
        for e in ents:
            dd = words.date_numeric(e["reg_date"])
            if b.no in ("2", "3", "4"):
                # стовпці 2–10 — як на сторінці «Журнали» (резолюція, відмітка про виконання, спосіб відправлення…)
                rows.append(journals.form_row(b.no, e))
            elif b.no == "5":
                kind = "скарга" if "Скарга" in (e.get("kind") or "") else "заява" if "Заява" in (e.get("kind") or "") else "звернення"
                rows.append([dd, e["reg_number"], e.get("correspondent") or "", "", kind, "письмова", e.get("summary") or "",
                             "", words.date_numeric(e.get("deadline")) if e.get("deadline") else "", "", ""])
        changes[rows_key] = rows
    elif source == "protocol" and rows_key:
        src = _row(int(params["doc_id"]))
        people = [p.strip() for p in re.split(r",|\n|;", src["values"].get("present") or "") if p.strip()]
        changes[rows_key] = [[p, "", "", ""] for p in people]
        if "base_date" in m["fields"]:
            changes["base_date"] = src["values"].get("doc_date")
        if "base_number" in m["fields"]:
            changes["base_number"] = src.get("reg_number") or src["values"].get("doc_number")
    elif source == "related":
        src = _row(int(params["doc_id"]))
        sb = blank(src["blank_no"])
        prefix = params.get("prefix", "base")
        changes[f"{prefix}_date"] = src["values"].get("doc_date")
        changes[f"{prefix}_number"] = src.get("reg_number") or src["values"].get("doc_number")
        if prefix == "base" and "base_kind" in m["fields"]:
            changes["base_kind"] = catalog.gen_title(sb, src.get("unit"))[3:].replace(f" {template.ORG_GEN}", "")
    elif source == "nomenclature" and rows_key is None:
        key = next((k for k, g in m["groups"].items() if g.get("type") == "extra_rows"), None)
        if key:
            nom = nomenclature()
            changes[key] = [[c, t, "1", r, ""] for c, t, r in nom]
    elif source == "appeals_stats":
        ents = numbering.entries(direction="appeal", date_from=df, date_to=dt)
        cnt = {"Пропозиції": 0, "Заяви": 0, "МД": 0, "Скарги": 0}
        for e in ents:
            k = e.get("kind") or ""
            if "матеріальної допомоги" in k:
                cnt["МД"] += 1
                cnt["Заяви"] += 1
            elif "Скарга" in k:
                cnt["Скарги"] += 1
            elif "Заява" in k:
                cnt["Заяви"] += 1
            else:
                cnt["Пропозиції"] += 1
        for key, spec in m["fields"].items():
            if spec.get("kind") == "cell" and (spec.get("col") or "").startswith("Надійшло"):
                row = (spec.get("row") or "").lower()
                if row.startswith("пропозиції"):
                    changes[key] = str(cnt["Пропозиції"])
                elif "матеріальної допомоги" in row:
                    changes[key] = str(cnt["МД"])
                elif row.startswith("заяви"):
                    changes[key] = str(cnt["Заяви"])
                elif row.startswith("скарги"):
                    changes[key] = str(cnt["Скарги"])
    if not changes:
        raise DocError("Немає даних для автозаповнення за цими параметрами.")
    return update(doc_id, changes, actor)


def nomenclature() -> list[tuple[str, str, str]]:
    custom = db.kv_get("nomenclature")
    if custom:
        return [tuple(x) for x in custom]
    return list(catalog.NOMENCLATURE)


def retention(case: str) -> str:
    for c, t, r in nomenclature():
        if c == case:
            return r
    return ""
