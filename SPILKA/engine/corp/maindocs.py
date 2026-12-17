"""Основні документи ППОС ОНЕУ: Статут, Положення, Інструкція з діловодства.

Реєстр редакцій і статус чинності. Статус показують теги Paperless-ngx:
  * «Чинна редакція» — редакція, що діє зараз (для кожного виду документа — лише одна);
  * «Втратила чинність» — замінена або скасована редакція.

Правила:
  * теги застосовуються лише до документів основних типів («Статут», «Положення»,
    «Інструкція з діловодства»); на заявах, протоколах, листах тощо рушій їх знімає;
  * затверджує редакцію чинною і скасовує її лише Голова (сторінка «Основні документи»
    або тег у самому Paperless-ngx — тоді рушій перевіряє за журналом змін, хто поставив тег);
  * затвердження нової редакції автоматично переводить попередню у «Втратила чинність»;
  * чинна редакція Інструкції з діловодства одразу стає текстом сторінки «Інструкція»
    (і навпаки: заміна версії на сторінці «Інструкція» реєструється тут).

Вікі ППОС ОНЕУ (PPOSwiki) читає цей реєстр захищеним каналом (corp/wiki_link.py) і показує чинні редакції.
"""
from __future__ import annotations

import hashlib
import logging
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from . import config, db, paperless

log = logging.getLogger("corp.maindocs")

TAG_CURRENT = "Чинна редакція"
TAG_OBSOLETE = "Втратила чинність"
TAG_MAIN = "Основні документи"
STATUS_TAGS = (TAG_CURRENT, TAG_OBSOLETE)
TAG_COLORS = {TAG_CURRENT: "#1f9d55", TAG_OBSOLETE: "#8a8f98", TAG_MAIN: "#342067"}

TYPE_STATUT = "Статут"
TYPE_POLOZH = "Положення"
TYPE_INSTR = "Інструкція з діловодства"
MAIN_TYPES = (TYPE_STATUT, TYPE_POLOZH, TYPE_INSTR)

FIELD_KIND = "Вид основного документа"
FIELD_APPROVED_ON = "Дата затвердження"
FIELD_APPROVED_BY = "Затверджено (рішення)"
FIELD_OBSOLETE_ON = "Дата втрати чинності"
FIELDS = [(FIELD_KIND, "string"), (FIELD_APPROVED_ON, "date"), (FIELD_APPROVED_BY, "string"), (FIELD_OBSOLETE_ON, "date")]

STATUS_LABELS = {"draft": "Проєкт (не затверджено)", "current": "Чинна редакція", "obsolete": "Втратила чинність"}

# Види основних документів. note — назва сторінки у вікі ППОС ОНЕУ.
DEFAULT_KINDS: list[dict] = [
    {"key": "statut", "type": TYPE_STATUT, "short": "Статут ППОНУ", "note": "Статут ППОНУ (витяг)",
     "title": "Статут Профспілки працівників освіти і науки України",
     "match": ["статут"]},
    {"key": "polozhennia-ppos", "type": TYPE_POLOZH, "short": "Положення про ППОС ОНЕУ", "note": "Положення про ППОС ОНЕУ",
     "title": "Положення про Первинну профспілкову організацію студентів ОНЕУ",
     "match": ["положення про ппос", "положення ппос", "про первинну профспілкову", "положення про профспілку"]},
    {"key": "polozhennia-kmz", "type": TYPE_POLOZH, "short": "Положення про КМЗ", "note": "Положення про КМЗ",
     "title": "Положення про комісію масових заходів", "match": ["кмз", "масових заходів"]},
    {"key": "polozhennia-kmk", "type": TYPE_POLOZH, "short": "Положення про КМК", "note": "",
     "title": "Положення про комісію масових комунікацій", "match": ["кмк", "масових комунікацій"]},
    {"key": "polozhennia-kzps", "type": TYPE_POLOZH, "short": "Положення про КЗПС", "note": "Положення про КЗПС",
     "title": "Положення про комісію захисту прав студентів", "match": ["кзпс", "захисту прав"]},
    {"key": "polozhennia-fek", "type": TYPE_POLOZH, "short": "Положення про ФЕК", "note": "",
     "title": "Положення про фінансово-економічну комісію", "match": ["фек", "фінансово-економічн", "економічну комісію"]},
    {"key": "polozhennia-rk", "type": TYPE_POLOZH, "short": "Положення про ревізійну комісію", "note": "",
     "title": "Положення про ревізійну комісію", "match": ["ревізійн"]},
    {"key": "polozhennia-vyplaty", "type": TYPE_POLOZH, "short": "Положення про виплати", "note": "Положення про виплати",
     "title": "Положення про порядок та умови надання профспілкової виплати", "match": ["виплат"]},
    {"key": "instruktsiia", "type": TYPE_INSTR, "short": "Інструкція з діловодства", "note": "Інструкція з діловодства",
     "title": "Інструкція з діловодства ППОС ОНЕУ", "match": ["інструкці"]},
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS main_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    paperless_id INTEGER,
    title TEXT, edition TEXT,
    approved_on TEXT, approved_by TEXT,
    status TEXT NOT NULL DEFAULT 'draft',      -- draft | current | obsolete
    effective_from TEXT, obsolete_on TEXT, obsolete_reason TEXT,
    file_name TEXT, mime TEXT, sha256 TEXT, local_path TEXT,
    instruction_version INTEGER,
    created_at TEXT, created_by TEXT, updated_at TEXT, updated_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS main_docs_pid ON main_docs(paperless_id) WHERE paperless_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS main_docs_kind ON main_docs(kind, status);
"""


class MainDocError(ValueError):
    pass


def _schema() -> None:
    db.connect().executescript(SCHEMA)


# ------------------------------------------------------------------ види
def kinds() -> list[dict]:
    custom = db.kv_get("main_doc_kinds") or []
    keys = {k["key"] for k in DEFAULT_KINDS}
    return [dict(k) for k in DEFAULT_KINDS] + [dict(k) for k in custom if k.get("key") not in keys]


def kind(key: str) -> dict:
    for k in kinds():
        if k["key"] == key:
            return k
    raise MainDocError(f"Невідомий вид основного документа: {key}")


def add_kind(fields: dict, actor: str) -> dict:
    """Новий вид (напр. Положення про нову комісію) — Голова."""
    short = re.sub(r"\s+", " ", str(fields.get("short") or "").strip())
    if not short:
        raise MainDocError("Вкажіть назву, напр. «Положення про юридичну комісію»")
    typ = fields.get("type") or TYPE_POLOZH
    if typ not in MAIN_TYPES:
        raise MainDocError("Тип — Статут, Положення або Інструкція з діловодства")
    key = "custom-" + hashlib.sha1(short.lower().encode()).hexdigest()[:8]
    if any(k["key"] == key or k["short"].lower() == short.lower() for k in kinds()):
        raise MainDocError("Такий вид уже є в реєстрі")
    k = {"key": key, "type": typ, "short": short, "title": str(fields.get("title") or short).strip(),
         "note": str(fields.get("note") or "").strip(), "match": [short.lower()]}
    custom = db.kv_get("main_doc_kinds") or []
    custom.append(k)
    db.kv_set("main_doc_kinds", custom)
    db.audit(actor, "maindoc_kind_add", f"maindoc-kind:{key}", k)
    return k


def guess_kind(title: str, doc_type: str | None = None, field_value: str | None = None) -> str | None:
    """Вид за полем «Вид основного документа», інакше — за назвою документа."""
    ks = kinds()
    if field_value:
        fv = field_value.strip().lower()
        for k in ks:
            if fv in (k["key"], k["short"].lower(), k["title"].lower()):
                return k["key"]
    t = (title or "").lower().replace("’", "'")
    if doc_type == TYPE_INSTR or (doc_type is None and "інструкці" in t and "діловод" in t):
        return "instruktsiia"
    if doc_type == TYPE_STATUT:
        return "statut"
    best = None
    for k in ks:
        if doc_type and k["type"] != doc_type:
            continue
        if k["key"] == "polozhennia-ppos":
            continue  # загальне Положення — останнім, щоб «Положення ППОС про КМЗ» не потрапило сюди
        for m in k.get("match") or []:
            if m in t and (best is None or len(m) > best[1]):
                best = (k["key"], len(m))
    if best:
        return best[0]
    if doc_type == TYPE_POLOZH or "положення" in t:
        for m in kind("polozhennia-ppos")["match"]:
            if m in t:
                return "polozhennia-ppos"
    return None


# ------------------------------------------------------------------ таксономія Paperless
def taxonomy() -> dict:
    """Теги, типи й поля основних документів (створюються за потреби) → {tags, types, fields}."""
    tax = db.kv_get("maindocs_taxonomy") or {}
    if tax.get("v") == 1:
        return tax
    tags = {n: paperless._ensure("/api/tags/", n, {"color": TAG_COLORS[n]}) for n in (TAG_CURRENT, TAG_OBSOLETE, TAG_MAIN)}
    types = {t: paperless.type_id(t) for t in MAIN_TYPES}
    fields = {}
    for name, dt in FIELDS:
        found = paperless.get("/api/custom_fields/", name__iexact=name).get("results", [])
        fields[name] = found[0]["id"] if found else paperless.post("/api/custom_fields/", {"name": name, "data_type": dt})["id"]
    tax = {"v": 1, "tags": tags, "types": types, "fields": fields}
    db.kv_set("maindocs_taxonomy", tax)
    return tax


def _type_name(tax: dict, type_id: int | None) -> str | None:
    for name, tid in tax["types"].items():
        if tid == type_id:
            return name
    return None


def _field(doc: dict, tax: dict, name: str) -> Any:
    fid = tax["fields"].get(name)
    for cf in doc.get("custom_fields") or []:
        if cf.get("field") == fid:
            return cf.get("value")
    return None


def _set_doc(pid: int, tax: dict, *, add: tuple = (), remove: tuple = (), fields: dict | None = None,
             doc_type: str | None = None, doc: dict | None = None) -> dict:
    d = doc or paperless.document(pid)
    tags = set(d.get("tags") or [])
    tags |= {tax["tags"][t] for t in add}
    tags -= {tax["tags"][t] for t in remove}
    body: dict[str, Any] = {"tags": sorted(tags)}
    if doc_type:
        body["document_type"] = tax["types"][doc_type]
    if fields:
        cur = {cf["field"]: cf.get("value") for cf in d.get("custom_fields") or []}
        for k, v in fields.items():
            if k in tax["fields"]:
                if v in (None, ""):
                    cur.pop(tax["fields"][k], None)
                else:
                    cur[tax["fields"][k]] = v
        body["custom_fields"] = [{"field": f, "value": v} for f, v in cur.items()]
    return paperless.patch(f"/api/documents/{pid}/", body)


# ------------------------------------------------------------------ реєстр
def _row(r) -> dict:
    d = dict(r)
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    return d


def get(row_id: int) -> dict:
    _schema()
    r = db.q1("SELECT * FROM main_docs WHERE id=?", row_id)
    if not r:
        raise MainDocError("Редакцію не знайдено в реєстрі основних документів")
    return _row(r)


def by_paperless(pid: int) -> dict | None:
    _schema()
    r = db.q1("SELECT * FROM main_docs WHERE paperless_id=?", pid)
    return _row(r) if r else None


def editions(kind_key: str | None = None) -> list[dict]:
    _schema()
    sql = "SELECT * FROM main_docs" + (" WHERE kind=?" if kind_key else "") + \
          " ORDER BY kind, CASE status WHEN 'current' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END, COALESCE(approved_on,'') DESC, id DESC"
    return [_row(r) for r in (db.q(sql, kind_key) if kind_key else db.q(sql))]


def current(kind_key: str) -> dict | None:
    _schema()
    r = db.q1("SELECT * FROM main_docs WHERE kind=? AND status='current' ORDER BY id DESC LIMIT 1", kind_key)
    return _row(r) if r else None


def overview() -> list[dict]:
    eds = editions()
    out = []
    for k in kinds():
        mine = [e for e in eds if e["kind"] == k["key"]]
        out.append({**k, "current": next((e for e in mine if e["status"] == "current"), None), "editions": mine})
    return out


def _date(v: Any, what: str, required: bool = False) -> str | None:
    s = str(v or "").strip()
    if not s:
        if required:
            raise MainDocError(f"Вкажіть {what}")
        return None
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})$", s)
    if m:
        s = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    try:
        date.fromisoformat(s[:10])
    except ValueError:
        raise MainDocError(f"Некоректна дата ({what}): {v}")
    return s[:10]


def _check_main(doc: dict, tax: dict, kind_key: str) -> str:
    """Тип документа має бути основним; якщо тип не задано — задаємо за видом."""
    tname = _type_name(tax, doc.get("document_type"))
    want = kind(kind_key)["type"]
    if doc.get("document_type") and not tname:
        tn = ""
        try:
            tn = paperless.get(f"/api/document_types/{doc['document_type']}/").get("name", "")
        except Exception:  # noqa: BLE001
            pass
        raise MainDocError(f"Документ «{doc.get('title')}» має тип «{tn or doc['document_type']}». Статус чинності "
                           f"застосовується лише до основних документів: Статут, Положення, Інструкція з діловодства.")
    if tname and tname != want:
        raise MainDocError(f"Тип документа «{tname}» не відповідає виду «{kind(kind_key)['short']}» (очікується «{want}»)")
    return want


def register(pid: int, kind_key: str, actor: str, edition: str = "", approved_on: str | None = None,
             approved_by: str = "") -> dict:
    """Додає документ з архіву Paperless-ngx до реєстру як редакцію (проєкт)."""
    _schema()
    kind(kind_key)
    ex = by_paperless(pid)
    if ex:
        if ex["kind"] != kind_key:
            raise MainDocError(f"Документ уже в реєстрі як «{kind(ex['kind'])['short']}»")
        return ex
    tax = taxonomy()
    doc = paperless.document(pid)
    want = _check_main(doc, tax, kind_key)
    approved_on = _date(approved_on or _field(doc, tax, FIELD_APPROVED_ON), "дату затвердження")
    approved_by = approved_by or _field(doc, tax, FIELD_APPROVED_BY) or ""
    _set_doc(pid, tax, add=(TAG_MAIN,), doc_type=None if doc.get("document_type") else want, doc=doc,
             fields={FIELD_KIND: kind(kind_key)["short"], FIELD_APPROVED_ON: approved_on, FIELD_APPROVED_BY: approved_by})
    now = db.now_iso()
    rid = db.ex("INSERT INTO main_docs(kind,paperless_id,title,edition,approved_on,approved_by,status,file_name,mime,"
                "created_at,created_by,updated_at,updated_by) VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?)",
                kind_key, pid, doc.get("title"), edition or "", approved_on, approved_by,
                doc.get("original_file_name") or "", doc.get("mime_type") or "", now, actor, now, actor)
    db.audit(actor, "maindoc_register", f"maindoc:{rid}", {"paperless_id": pid, "kind": kind_key})
    return get(rid)


def upload(content: bytes, filename: str, kind_key: str, actor: str, *, edition: str = "", approved_on: str | None = None,
           approved_by: str = "", make_current: bool = False, effective_from: str | None = None) -> dict:
    """Завантажує нову редакцію в архів Paperless-ngx і реєструє її (за потреби — одразу чинною)."""
    k = kind(kind_key)
    approved_on = _date(approved_on, "дату затвердження", required=make_current)
    tax = taxonomy()
    suffix = Path(filename).suffix.lower() or ".pdf"
    title = f"{k['short']}" + (f" (редакція {edition})" if edition else (f" (редакція від {_dmy(approved_on)})" if approved_on else ""))
    fields = {FIELD_KIND: k["short"], FIELD_APPROVED_ON: approved_on, FIELD_APPROVED_BY: approved_by,
              "Строк зберігання": "До припинення діяльності", "Індекс справи": "04-01" if kind_key == "instruktsiia" else "02-02"}
    pid = _upload_any(content, filename, suffix, title=title, created=approved_on, doc_type=k["type"],
                      tags=[TAG_MAIN, "Організаційні документи"], fields=fields)
    if not pid:
        raise MainDocError("Paperless-ngx ще обробляє файл. Оновіть сторінку за хвилину й додайте документ з архіву.")
    row = register(pid, kind_key, actor, edition, approved_on, approved_by)
    db.ex("UPDATE main_docs SET sha256=?, file_name=? WHERE id=?", hashlib.sha256(content).hexdigest(), filename, row["id"])
    if make_current:
        row = approve(row["id"], actor, approved_on=approved_on, approved_by=approved_by, effective_from=effective_from)
    return get(row["id"])


def _upload_any(content: bytes, filename: str, suffix: str, *, title: str, created: str | None, doc_type: str,
                tags: list[str], fields: dict) -> int | None:
    mime = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".doc": "application/msword", ".odt": "application/vnd.oasis.opendocument.text"}.get(suffix, "application/octet-stream")
    if suffix == ".pdf":
        return paperless.upload(content, filename, title=title, created=created, tags=tags, doc_type=doc_type, custom=fields)
    # Paperless-ngx приймає DOCX/ODT (через Tika/Gotenberg); upload() шле як PDF — тут шлемо з правильним типом
    import json as _json
    import time
    tax_main = paperless.taxonomy()
    data = [("title", title[:120]), ("document_type", str(paperless.type_id(doc_type))),
            ("storage_path", str(tax_main["storage_path"]))]
    if created:
        data.append(("created", created[:10]))
    for t in paperless.tag_ids(tags):
        data.append(("tags", str(t)))
    data.append(("custom_fields", _json.dumps(paperless.field_values(fields), ensure_ascii=False)))
    with paperless._client() as c:
        r = c.post("/api/documents/post_document/", data=data, files={"document": (filename, content, mime)})
    if r.status_code >= 400:
        raise paperless.PaperlessError(f"Paperless: не вдалося завантажити документ: HTTP {r.status_code} {r.text[:300]}")
    task_id = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text.strip('"')
    if isinstance(task_id, dict):
        task_id = task_id.get("task_id") or task_id.get("id")
    deadline = time.time() + 240
    while time.time() < deadline:
        time.sleep(2)
        try:
            t = paperless.get("/api/tasks/", task_id=task_id)
        except paperless.PaperlessError:
            continue
        items = t if isinstance(t, list) else t.get("results", [])
        if items and items[0].get("status") == "SUCCESS":
            rd = items[0].get("related_document")
            return int(rd) if rd else None
        if items and items[0].get("status") in ("FAILURE", "REVOKED"):
            raise paperless.PaperlessError(f"Paperless відхилив документ: {items[0].get('result')}")
    return None


def _dmy(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso else ""


def approve(row_id: int, actor: str, *, approved_on: str | None = None, approved_by: str | None = None,
            effective_from: str | None = None, from_instruction: bool = False) -> dict:
    """Затверджує редакцію чинною; попередня чинна редакція того ж виду — «Втратила чинність»."""
    row = get(row_id)
    approved_on = _date(approved_on or row.get("approved_on"), "дату затвердження", required=True)
    approved_by = (approved_by if approved_by is not None else row.get("approved_by")) or ""
    if not approved_by.strip():
        raise MainDocError("Вкажіть рішення, яким затверджено редакцію (напр. «постанова профкому від 20.10.2025 № 22»)")
    effective_from = _date(effective_from, "дату набрання чинності") or approved_on
    prev = current(row["kind"])
    now = db.now_iso()
    with db.tx() as c:
        if prev and prev["id"] != row_id:
            c.execute("UPDATE main_docs SET status='obsolete', obsolete_on=?, obsolete_reason=?, updated_at=?, updated_by=? WHERE id=?",
                      (effective_from, f"замінено редакцією, затвердженою {approved_by}", now, actor, prev["id"]))
        c.execute("UPDATE main_docs SET status='current', approved_on=?, approved_by=?, effective_from=?, obsolete_on=NULL, "
                  "obsolete_reason=NULL, updated_at=?, updated_by=? WHERE id=?",
                  (approved_on, approved_by, effective_from, now, actor, row_id))
    db.audit(actor, "maindoc_approve", f"maindoc:{row_id}", {"kind": row["kind"], "approved_by": approved_by,
                                                             "replaced": prev["id"] if prev and prev["id"] != row_id else None})
    # теги в архіві
    if paperless.configured():
        try:
            tax = taxonomy()
            if row.get("paperless_id"):
                _set_doc(row["paperless_id"], tax, add=(TAG_CURRENT, TAG_MAIN), remove=(TAG_OBSOLETE,),
                         fields={FIELD_APPROVED_ON: approved_on, FIELD_APPROVED_BY: approved_by, FIELD_OBSOLETE_ON: None})
                paperless.add_note(row["paperless_id"], f"SPILKA: затверджено чинною редакцією ({approved_by}). Дія: {actor}.")
            if prev and prev["id"] != row_id and prev.get("paperless_id"):
                _set_doc(prev["paperless_id"], tax, add=(TAG_OBSOLETE,), remove=(TAG_CURRENT,),
                         fields={FIELD_OBSOLETE_ON: effective_from})
                paperless.add_note(prev["paperless_id"], f"SPILKA: втратила чинність з {_dmy(effective_from)} — замінено новою редакцією ({approved_by}).")
        except Exception as e:  # noqa: BLE001
            log.warning("maindocs approve → paperless: %s", e)
    if row["kind"] == "instruktsiia" and not from_instruction:
        _to_instruction(row_id, actor)
    return get(row_id)


def revoke(row_id: int, actor: str, *, obsolete_on: str | None = None, reason: str = "") -> dict:
    """Скасовує чинність без заміни (напр. Положення про комісію, яку ліквідовано)."""
    row = get(row_id)
    if row["status"] == "obsolete":
        return row
    obsolete_on = _date(obsolete_on, "дату втрати чинності") or date.today().isoformat()
    reason = reason.strip() or "визнано таким, що втратило чинність"
    db.ex("UPDATE main_docs SET status='obsolete', obsolete_on=?, obsolete_reason=?, updated_at=?, updated_by=? WHERE id=?",
          obsolete_on, reason, db.now_iso(), actor, row_id)
    db.audit(actor, "maindoc_revoke", f"maindoc:{row_id}", {"reason": reason})
    if row.get("paperless_id") and paperless.configured():
        try:
            tax = taxonomy()
            _set_doc(row["paperless_id"], tax, add=(TAG_OBSOLETE,), remove=(TAG_CURRENT,), fields={FIELD_OBSOLETE_ON: obsolete_on})
            paperless.add_note(row["paperless_id"], f"SPILKA: втратила чинність з {_dmy(obsolete_on)} — {reason}. Дія: {actor}.")
        except Exception as e:  # noqa: BLE001
            log.warning("maindocs revoke → paperless: %s", e)
    return get(row_id)


def edit(row_id: int, fields: dict, actor: str) -> dict:
    row = get(row_id)
    sets, args = [], []
    if "edition" in fields:
        sets.append("edition=?")
        args.append(str(fields["edition"] or "").strip())
    if "approved_on" in fields:
        sets.append("approved_on=?")
        args.append(_date(fields["approved_on"], "дату затвердження", required=row["status"] == "current"))
    if "approved_by" in fields:
        v = str(fields["approved_by"] or "").strip()
        if row["status"] == "current" and not v:
            raise MainDocError("У чинної редакції має бути зазначено рішення про затвердження")
        sets.append("approved_by=?")
        args.append(v)
    if not sets:
        return row
    db.ex(f"UPDATE main_docs SET {', '.join(sets)}, updated_at=?, updated_by=? WHERE id=?", *args, db.now_iso(), actor, row_id)
    db.audit(actor, "maindoc_edit", f"maindoc:{row_id}", fields)
    row = get(row_id)
    if row.get("paperless_id") and paperless.configured():
        try:
            _set_doc(row["paperless_id"], taxonomy(), fields={FIELD_APPROVED_ON: row["approved_on"], FIELD_APPROVED_BY: row["approved_by"]})
        except Exception as e:  # noqa: BLE001
            log.warning("maindocs edit → paperless: %s", e)
    return row


def unregister(row_id: int, actor: str) -> None:
    row = get(row_id)
    if row["status"] == "current":
        raise MainDocError("Чинну редакцію не можна прибрати з реєстру — спершу затвердьте іншу або скасуйте чинність")
    db.ex("DELETE FROM main_docs WHERE id=?", row_id)
    db.audit(actor, "maindoc_unregister", f"maindoc:{row_id}", {"paperless_id": row.get("paperless_id")})
    if row.get("paperless_id") and paperless.configured():
        try:
            _set_doc(row["paperless_id"], taxonomy(), remove=(TAG_CURRENT, TAG_OBSOLETE, TAG_MAIN), fields={FIELD_KIND: None})
        except Exception as e:  # noqa: BLE001
            log.warning("maindocs unregister → paperless: %s", e)


# ------------------------------------------------------------------ файли
def file(row_id: int, original: bool = True) -> tuple[bytes, str, str]:
    """(вміст, ім'я файлу, mime) редакції — з архіву Paperless або зі сховища Інструкції."""
    row = get(row_id)
    if row.get("paperless_id") and paperless.configured():
        doc = paperless.document(row["paperless_id"])
        content = paperless.download(row["paperless_id"], original=original)
        if original:
            name = doc.get("original_file_name") or row.get("file_name") or f"{row['title']}.pdf"
            mime = doc.get("mime_type") or row.get("mime") or "application/octet-stream"
        else:
            name = doc.get("archived_file_name") or (Path(doc.get("original_file_name") or row["title"]).stem + ".pdf")
            mime = "application/pdf"
        return content, name, mime
    if row.get("local_path") and Path(row["local_path"]).exists():
        p = Path(row["local_path"])
        mime = "application/pdf" if p.suffix.lower() == ".pdf" else "application/octet-stream"
        return p.read_bytes(), row.get("file_name") or p.name, mime
    raise MainDocError("Файл редакції недоступний (немає ні в архіві Paperless-ngx, ні в сховищі SPILKA)")


# ------------------------------------------------------------------ Інструкція з діловодства
def _to_instruction(row_id: int, actor: str) -> None:
    """Чинна редакція Інструкції → версія сторінки «Інструкція» (розбір тексту)."""
    from . import instruction
    row = get(row_id)
    if row.get("instruction_version"):
        try:
            instruction.set_active(row["instruction_version"], actor, sync_maindocs=False)
            return
        except Exception as e:  # noqa: BLE001
            log.warning("instruction activate: %s", e)
    try:
        content, name, _mime = file(row_id, original=True)
    except Exception as e:  # noqa: BLE001
        log.warning("instruction file: %s", e)
        return
    suffix = Path(name).suffix.lower() or ".pdf"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / f"instruction{suffix}"
            p.write_bytes(content)
            v = instruction.add_version(p, name, actor, label=row.get("approved_by") or None,
                                        note=f"Чинна редакція з реєстру основних документів (#{row_id})", activate=True,
                                        sync_maindocs=False)
        db.ex("UPDATE main_docs SET instruction_version=NULL WHERE instruction_version=? AND id<>?", v["id"], row_id)
        db.ex("UPDATE main_docs SET instruction_version=? WHERE id=?", v["id"], row_id)
        if row.get("paperless_id"):
            db.ex("UPDATE instruction_versions SET paperless_id=? WHERE id=?", row["paperless_id"], v["id"])
    except Exception as e:  # noqa: BLE001
        log.warning("instruction import: %s", e)
        db.kv_set("maindocs_instruction_error", {"at": db.now_iso(), "row": row_id, "error": str(e)})


def from_instruction(vid: int, actor: str) -> dict | None:
    """Версію Інструкції зроблено чинною на сторінці «Інструкція» → реєстр основних документів."""
    from . import instruction
    _schema()
    v = instruction.get_version(vid)
    r = db.q1("SELECT * FROM main_docs WHERE instruction_version=?", vid)
    if not r and v.get("paperless_id"):
        r = db.q1("SELECT * FROM main_docs WHERE paperless_id=?", v["paperless_id"])
    meta = {}
    try:
        import json
        meta = json.loads(Path(v["data_path"]).read_text(encoding="utf-8")).get("meta") or {}
    except Exception:  # noqa: BLE001
        pass
    approved_on = None
    if meta.get("approved_date"):
        d, m, y = meta["approved_date"].split(".")
        approved_on = f"{y}-{m}-{d}"
    approved_by = meta.get("approved") or v.get("label") or ""
    if not r:
        now = db.now_iso()
        rid = db.ex("INSERT INTO main_docs(kind,paperless_id,title,edition,approved_on,approved_by,status,file_name,mime,sha256,"
                    "local_path,instruction_version,created_at,created_by,updated_at,updated_by) "
                    "VALUES('instruktsiia',?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?)",
                    v.get("paperless_id"), "Інструкція з діловодства ППОС ОНЕУ", "", approved_on, approved_by,
                    v.get("file_name"), "application/pdf", v.get("sha256"), v.get("file_path"), vid, now, actor, now, actor)
    else:
        rid = r["id"]
        db.ex("UPDATE main_docs SET instruction_version=?, local_path=COALESCE(local_path, ?) WHERE id=?", vid, v.get("file_path"), rid)
    row = get(rid)
    if row["status"] == "current":
        return row
    try:
        return approve(rid, actor, approved_on=row.get("approved_on") or approved_on or date.today().isoformat(),
                       approved_by=row.get("approved_by") or approved_by or v.get("label") or "рішення профспілкового комітету",
                       from_instruction=True)
    except MainDocError as e:
        log.warning("from_instruction: %s", e)
        return row


def attach_paperless(vid: int, pid: int, actor: str) -> None:
    """Копію версії Інструкції завантажено в архів → редакція в реєстрі отримує документ архіву і теги."""
    _schema()
    r = db.q1("SELECT * FROM main_docs WHERE instruction_version=?", vid)
    if not r:
        return
    if r["paperless_id"] and r["paperless_id"] != pid:
        return
    if db.q1("SELECT id FROM main_docs WHERE paperless_id=? AND id<>?", pid, r["id"]):
        return
    db.ex("UPDATE main_docs SET paperless_id=?, updated_at=?, updated_by=? WHERE id=?", pid, db.now_iso(), actor, r["id"])
    row = get(r["id"])
    try:
        tax = taxonomy()
        add = (TAG_MAIN, TAG_CURRENT) if row["status"] == "current" else (TAG_MAIN, TAG_OBSOLETE) if row["status"] == "obsolete" else (TAG_MAIN,)
        _set_doc(pid, tax, add=add, fields={FIELD_KIND: kind("instruktsiia")["short"], FIELD_APPROVED_ON: row.get("approved_on"),
                                            FIELD_APPROVED_BY: row.get("approved_by")})
    except Exception as e:  # noqa: BLE001
        log.warning("attach_paperless: %s", e)


def ensure_seed() -> None:
    """Перший запуск: чинна Інструкція (з комплекту збірки) потрапляє до реєстру."""
    _schema()
    if db.q1("SELECT id FROM main_docs WHERE kind='instruktsiia' LIMIT 1"):
        return
    from . import instruction
    try:
        act = instruction.active()
    except Exception as e:  # noqa: BLE001
        log.warning("maindocs seed: %s", e)
        return
    from_instruction(act["id"], "system")


# ------------------------------------------------------------------ звірка з тегами Paperless
def _tag_actor(pid: int, tag_name: str) -> dict | None:
    """Хто останнім додав тег (журнал змін Paperless-ngx): {username, superuser} або None, якщо журнал недоступний."""
    try:
        hist = paperless.get(f"/api/documents/{pid}/history/")
    except Exception:  # noqa: BLE001
        return None
    items = hist if isinstance(hist, list) else hist.get("results", [])
    items = sorted(items, key=lambda h: h.get("timestamp") or "", reverse=True)
    for h in items:
        ch = (h.get("changes") or {}).get("tags")
        if not isinstance(ch, dict):
            continue
        objs = [str(o) for o in (ch.get("objects") or [])]
        if ch.get("operation") == "add" and (tag_name in objs or not objs):
            act = h.get("actor") or {}
            sup = False
            if act.get("id"):
                try:
                    sup = bool(paperless.get(f"/api/users/{act['id']}/").get("is_superuser"))
                except Exception:  # noqa: BLE001
                    sup = False
            return {"username": act.get("username") or "", "superuser": sup}
    return None


def _is_director(actor: dict | None) -> bool:
    if not actor:
        return False
    return actor.get("superuser") or (actor.get("username") or "").lower() in (config.settings.director_email.split("@")[0],
                                                                                 config.settings.director_email)


def reconcile(actor: str = "schedule") -> dict:
    """Звіряє теги «Чинна редакція» / «Втратила чинність» в архіві з реєстром:
       * знімає теги з документів неосновних типів (заяви, протоколи, листи…);
       * приймає тег, поставлений у Paperless Головою (за журналом змін), і відхиляє — іншими користувачами;
       * повертає теги зареєстрованим редакціям, якщо їх змінено в обхід правил."""
    _schema()
    if not paperless.configured():
        return {"ok": False, "error": "немає з'єднання з Paperless-ngx"}
    tax = taxonomy()
    main_type_ids = set(tax["types"].values())
    t_cur, t_obs = tax["tags"][TAG_CURRENT], tax["tags"][TAG_OBSOLETE]
    docs = {d["id"]: d for d in paperless.all_items("/api/documents/", tags__id__in=f"{t_cur},{t_obs}")}
    for r in db.q("SELECT paperless_id FROM main_docs WHERE paperless_id IS NOT NULL AND status<>'draft'"):
        if r["paperless_id"] not in docs:
            try:
                docs[r["paperless_id"]] = paperless.document(r["paperless_id"])
            except Exception:  # noqa: BLE001
                continue
    res = {"stripped": [], "accepted": [], "rejected": [], "restored": []}
    for pid, d in docs.items():
        tags = set(d.get("tags") or [])
        has_cur, has_obs = t_cur in tags, t_obs in tags
        row = by_paperless(pid)
        # 1) неосновні документи
        if d.get("document_type") not in main_type_ids and not row:
            if has_cur or has_obs:
                _set_doc(pid, tax, remove=STATUS_TAGS, doc=d)
                paperless.add_note(pid, "SPILKA: теги «Чинна редакція» / «Втратила чинність» застосовуються лише до основних "
                                        "документів (Статут, Положення, Інструкція з діловодства) — їх знято.")
                res["stripped"].append(pid)
            continue
        if not row:
            # 2) новий документ з тегом у Paperless
            if not (has_cur or has_obs):
                continue
            who = _tag_actor(pid, TAG_CURRENT if has_cur else TAG_OBSOLETE)
            tname = _type_name(tax, d.get("document_type"))
            k = guess_kind(d.get("title") or "", tname, _field(d, tax, FIELD_KIND))
            if not _is_director(who) or not k:
                _set_doc(pid, tax, remove=STATUS_TAGS, doc=d)
                why = ("статус чинності встановлює лише Голова" if not _is_director(who)
                       else "не вдалося визначити вид документа — зареєструйте його на сторінці «Основні документи»")
                paperless.add_note(pid, f"SPILKA: тег знято — {why}.")
                res["rejected"].append(pid)
                continue
            try:
                row = register(pid, k, f"paperless:{who.get('username')}")
                if has_cur:
                    approve(row["id"], f"paperless:{who.get('username')}",
                            approved_on=_field(d, tax, FIELD_APPROVED_ON) or (d.get("created_date") or d.get("created") or "")[:10],
                            approved_by=_field(d, tax, FIELD_APPROVED_BY) or "рішення зазначено в документі")
                else:
                    revoke(row["id"], f"paperless:{who.get('username')}", obsolete_on=_field(d, tax, FIELD_OBSOLETE_ON))
                res["accepted"].append(pid)
            except MainDocError as e:
                _set_doc(pid, tax, remove=STATUS_TAGS)
                paperless.add_note(pid, f"SPILKA: тег знято — {e}")
                res["rejected"].append(pid)
            continue
        # 3) зареєстрована редакція: теги мають відповідати реєстру
        want_cur, want_obs = row["status"] == "current", row["status"] == "obsolete"
        if (has_cur, has_obs) == (want_cur, want_obs):
            continue
        changed_tag = TAG_CURRENT if has_cur and not want_cur else TAG_OBSOLETE if has_obs and not want_obs else None
        who = _tag_actor(pid, changed_tag) if changed_tag else None
        if changed_tag and _is_director(who):
            by = f"paperless:{who.get('username')}"
            try:
                if changed_tag == TAG_CURRENT:
                    approve(row["id"], by, approved_on=row.get("approved_on") or _field(d, tax, FIELD_APPROVED_ON),
                            approved_by=row.get("approved_by") or _field(d, tax, FIELD_APPROVED_BY) or "рішення зазначено в документі")
                else:
                    revoke(row["id"], by, obsolete_on=_field(d, tax, FIELD_OBSOLETE_ON))
                res["accepted"].append(pid)
                continue
            except MainDocError as e:
                paperless.add_note(pid, f"SPILKA: зміну статусу не прийнято — {e}")
        add = tuple(t for t, w in ((TAG_CURRENT, want_cur), (TAG_OBSOLETE, want_obs)) if w)
        rem = tuple(t for t, w in ((TAG_CURRENT, want_cur), (TAG_OBSOLETE, want_obs)) if not w)
        _set_doc(pid, tax, add=add, remove=rem)
        paperless.add_note(pid, f"SPILKA: статус повернуто до «{STATUS_LABELS[row['status']]}» — змінює лише Голова "
                                "(сторінка «Основні документи» або тег від імені Голови).")
        res["restored"].append(pid)
    db.kv_set("maindocs_reconciled", {"at": db.now_iso(), "by": actor, **{k: len(v) for k, v in res.items()}})
    if any(res.values()):
        db.audit(actor, "maindocs_reconcile", "maindocs", res)
    return {"ok": True, **res}


def candidates(kind_key: str | None = None, q: str = "") -> list[dict]:
    """Документи архіву основних типів (або без типу), ще не внесені до реєстру — для вибору."""
    _schema()
    tax = taxonomy()
    params: dict[str, Any] = {"ordering": "-created"}
    if q:
        params["title__icontains"] = q
    if kind_key:
        params["document_type__id__in"] = str(tax["types"][kind(kind_key)["type"]])
    else:
        params["document_type__id__in"] = ",".join(str(i) for i in tax["types"].values())
    res = paperless.get("/api/documents/", page_size=40, **params).get("results", [])
    if q and not res:
        res = paperless.get("/api/documents/", page_size=40, ordering="-created", title__icontains=q,
                            document_type__isnull="true").get("results", [])
    taken = {r["paperless_id"] for r in db.q("SELECT paperless_id FROM main_docs WHERE paperless_id IS NOT NULL")}
    out = []
    for d in res:
        if d["id"] in taken:
            continue
        tname = _type_name(tax, d.get("document_type"))
        out.append({"id": d["id"], "title": d.get("title"), "created": (d.get("created_date") or d.get("created") or "")[:10],
                    "type": tname, "file": d.get("original_file_name"),
                    "kind": guess_kind(d.get("title") or "", tname, _field(d, tax, FIELD_KIND))})
    return out


# ------------------------------------------------------------------ експорт для вікі
def export() -> list[dict]:
    """Стан реєстру для вікі ППОС ОНЕУ (без службових полів)."""
    keep = ("id", "kind", "title", "edition", "approved_on", "approved_by", "status", "status_label", "effective_from",
            "obsolete_on", "obsolete_reason", "file_name", "mime", "sha256", "paperless_id", "updated_at")
    out = []
    for k in overview():
        eds = [{f: e.get(f) for f in keep} for e in k["editions"] if e["status"] != "draft"]
        cur = next((e for e in eds if e["status"] == "current"), None)
        out.append({"key": k["key"], "type": k["type"], "short": k["short"], "title": k["title"], "note": k.get("note") or "",
                    "current": cur, "history": [e for e in eds if e["status"] == "obsolete"]})
    return out
