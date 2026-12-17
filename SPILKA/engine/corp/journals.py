"""«Діловодство → Журнали»: журнали реєстрації вхідних, вихідних і внутрішніх документів за формами бланків № 2, 3, 4
Інструкції з діловодства ППОС ОНЕУ.

Записи — таблиця `registry` (numbering.py). Їх вносять:
* **ШІ-діловод** — під час класифікації документів, що надходять в архів Paperless-ngx (classify.py): вхідні,
  звернення, а також вихідні й внутрішні документи ППОС, складені поза SPILKA; скан документа, уже зареєстрованого
  в SPILKA, прив'язується до наявного запису;
* SPILKA — під час реєстрації документа з бланка (docs.register), імпорт архіву (importer.py);
* профком — уручну: доповнює стовпці, яких ШІ не знає (резолюція, відмітка про виконання, спосіб відправлення…),
  виправляє, додає записи, скасовує помилкові. Кожна зміна — в історії запису (`registry_history`).

Журнали — реєстри документів із посиланнями: на файл в архіві Paperless-ngx і на документ SPILKA.
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import date

from . import catalog, db, numbering, org, words

log = logging.getLogger("corp.journals")


class JournalError(ValueError):
    pass


KINDS = {
    "in": {"title": "Журнал реєстрації вхідних документів", "short": "Вхідні", "blank": "2", "directions": ("in", "appeal")},
    "out": {"title": "Журнал реєстрації вихідних документів", "short": "Вихідні", "blank": "3", "directions": ("out",)},
    "int": {"title": "Журнал реєстрації внутрішніх документів", "short": "Внутрішні", "blank": "4", "directions": ("int",)},
}
# Стовпці 2–10 форм (бланки № 2, 3, 4); стовпець 1 — № з/п
COLUMNS = {
    "in": [("received", "Дата та час надходження"), ("reg_number", "Реєстраційний індекс"),
           ("correspondent", "Кореспондент (відправник)"), ("corr_ref", "Дата та індекс документа кореспондента"),
           ("summary", "Короткий зміст документа"), ("form", "Форма (електронна / паперова)"),
           ("resolution", "Резолюція, відповідальний виконавець"), ("deadline", "Строк виконання"),
           ("done", "Відмітка про виконання, індекс справи")],
    "out": [("reg_date", "Дата реєстрації"), ("reg_number", "Реєстраційний індекс"), ("correspondent", "Адресат"),
            ("summary", "Короткий зміст документа"), ("executor", "Виконавець (підрозділ, посадова особа)"),
            ("send_form", "Форма та спосіб відправлення"), ("sent_date", "Дата відправлення"),
            ("case_index", "Індекс справи, у якій зберігається примірник"), ("note", "Примітка")],
    "int": [("reg_date", "Дата реєстрації"), ("reg_number", "Реєстраційний індекс"), ("kind", "Вид документа"),
            ("summary", "Заголовок до тексту (короткий зміст)"),
            ("executor", "Підрозділ (посадова особа), що склав документ"), ("signed_by", "Ким підписано (затверджено)"),
            ("addressees", "Кому доведено"), ("deadline", "Строк виконання"), ("case_index", "Індекс справи")],
}
BASE_FIELDS = ("reg_date", "correspondent", "summary", "kind", "executor", "deadline", "case_index", "paperless_id")
EXTRA_FIELDS = ("received_at", "corr_date", "corr_index", "form", "resolution", "done", "done_date", "send_form",
                "sent_date", "note", "signed_by", "addressees")
DATE_FIELDS = {"reg_date", "deadline", "corr_date", "sent_date", "done_date"}
LABELS = {"reg_date": "дата реєстрації", "reg_number": "реєстраційний індекс", "correspondent": "кореспондент / адресат",
          "summary": "зміст", "kind": "вид", "executor": "виконавець", "deadline": "строк виконання", "case_index": "справа",
          "paperless_id": "документ в архіві", "received_at": "надійшов", "corr_date": "дата документа кореспондента",
          "corr_index": "індекс документа кореспондента", "form": "форма", "resolution": "резолюція",
          "done": "відмітка про виконання", "done_date": "дата виконання", "send_form": "спосіб відправлення",
          "sent_date": "дата відправлення", "note": "примітка", "signed_by": "підписав (затвердив)",
          "addressees": "кому доведено"}
CASES = {"in": "04-11", "zv": "05-02", "md": "05-03", "z": "04-13", "out": catalog.CASE_OUT}
SOURCES = {"classifier": "ШІ-діловод (класифікація документа в архіві)", "import": "імпорт архіву", "manual": "внесено вручну"}


# ------------------------------------------------------------------ довідники
def kind_of(direction: str) -> str:
    return "in" if direction in ("in", "appeal") else direction if direction in KINDS else "int"


def direction_of(key: str) -> str:
    base = key.split(":")[0]
    return {"in": "in", "zv": "appeal", "md": "appeal", "z": "appeal", "out": "out"}.get(base, "int")


def default_case(key: str) -> str:
    base, _, unit = key.partition(":")
    if base in CASES:
        return CASES[base]
    if key in catalog.INTERNAL_CASES:
        return catalog.INTERNAL_CASES[key]
    if unit in ("mandat", "lich"):
        return "01-01"
    return f"{org.unit_index(unit) or '04'}-01" if unit else catalog.INTERNAL_CASES["int"]


def choices(kind: str) -> list[dict]:
    """Журнали, у які можна внести запис уручну (для внутрішніх — окремо за видами й органами, пп. 5.4–5.5)."""
    if kind == "in":
        keys = ["in", "zv", "md", "z"]
    elif kind == "out":
        keys = ["out"]
    else:
        units = org.units()
        keys = ["post:01", "post:02", "rozp:03"]
        keys += [f"proto:{c}" for c in units if c != "03"] + ["proto:mandat", "proto:lich"]
        keys += [f"rish:{c}" for c in units if c not in ("01", "02", "03")] + ["int"]
    return [{"key": k, "label": numbering.journal_label(k), "case": default_case(k)} for k in keys]


def _order(kind: str, key: str) -> tuple:
    base, _, unit = key.partition(":")
    pri = {"in": 0, "zv": 1, "md": 2, "z": 3, "out": 0, "post": 0, "rozp": 1, "proto": 2, "rish": 3, "int": 4}
    return (pri.get(base, 9), (org.unit_index(unit) or "99") if unit not in ("mandat", "lich") else "01z", key)


# ------------------------------------------------------------------ записи
def _d(v) -> str:
    return words.date_numeric(v) if v else ""


def _source(r: dict, x: dict) -> str:
    if r.get("created_by") == "classifier" or x.get("source") == "classifier":
        return SOURCES["classifier"]
    if r.get("doc_id"):
        return "реєстрація документа SPILKA (бланк)"
    if x.get("source") in SOURCES:
        return SOURCES[x["source"]]
    return SOURCES["manual"] if "@" in (r.get("created_by") or "") else "SPILKA"


def row(r: dict) -> dict:
    x = db.jload(r.get("extra"), {}) or {}
    kind = kind_of(r["direction"])
    out = {k: r.get(k) for k in ("id", "journal", "scope", "seq", "reg_number", "reg_date", "direction", "doc_id",
                                 "paperless_id", "kind", "summary", "correspondent", "case_index", "executor", "deadline",
                                 "created_at", "created_by", "canceled")}
    out.update({k: x.get(k) for k in EXTRA_FIELDS})
    out["number_on_document"] = x.get("number_on_document")
    out["journal_label"] = numbering.journal_label(r["journal"])
    out["source"] = _source(r, x)
    out["provider"] = x.get("provider")
    today = date.today().isoformat()
    out["overdue"] = bool(r.get("deadline") and r["deadline"] < today and not x.get("done") and not r.get("canceled"))
    received = x.get("received_at") or r["reg_date"]
    rec = _d(received) + (f" {received[11:16]}" if received and len(received) >= 16 else "")
    cells = {
        "received": rec, "reg_date": _d(r["reg_date"]), "reg_number": r["reg_number"],
        "correspondent": r.get("correspondent") or "", "summary": r.get("summary") or "", "kind": r.get("kind") or "",
        "executor": r.get("executor") or "", "deadline": _d(r.get("deadline")), "case_index": r.get("case_index") or "",
        "corr_ref": " ".join(p for p in (_d(x.get("corr_date")), f"№ {x['corr_index']}" if x.get("corr_index") else "") if p),
        "form": x.get("form") or "",
        "resolution": "; ".join(p for p in (x.get("resolution") or "", r.get("executor") or "") if p),
        "done": "; ".join(p for p in ((x.get("done") or "") + (f" ({_d(x.get('done_date'))})" if x.get("done_date") else ""),
                                      r.get("case_index") or "") if p.strip()),
        "send_form": x.get("send_form") or "", "sent_date": _d(x.get("sent_date")), "note": x.get("note") or "",
        "signed_by": x.get("signed_by") or "", "addressees": x.get("addressees") or "",
    }
    out["cells"] = [cells[k] for k, _ in COLUMNS[kind]]
    return out


def _get(rid: int) -> dict:
    r = db.q1("SELECT * FROM registry WHERE id=?", rid)
    if not r:
        raise JournalError("Запис журналу не знайдено")
    return dict(r)


def get(rid: int) -> dict:
    r = row(_get(rid))
    r["history"] = [dict(h) for h in db.q("SELECT ts, actor, action, changes FROM registry_history WHERE registry_id=? "
                                          "ORDER BY id DESC LIMIT 50", rid)]
    return r


def years() -> list[str]:
    ys = {r["y"] for r in db.q("SELECT DISTINCT substr(reg_date,1,4) y FROM registry") if r["y"]}
    ys.add(str(date.today().year))
    return sorted(ys, reverse=True)


def view(kind: str, year: str | None = None, status: str = "active") -> dict:
    if kind not in KINDS:
        raise JournalError("Журнал: вхідні, вихідні або внутрішні")
    year = year or str(date.today().year)
    dirs = KINDS[kind]["directions"]
    sql = (f"SELECT * FROM registry WHERE direction IN ({','.join('?' * len(dirs))}) AND substr(reg_date,1,4)=?")
    rows = [dict(r) for r in db.q(sql, *dirs, year)]
    groups: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["reg_date"], r["seq"] if r["seq"] > 0 else 10 ** 9, r["id"])):
        groups.setdefault(r["journal"], []).append(r)
    out_groups = []
    tot = {"total": 0, "with_doc": 0, "without_doc": 0, "control": 0, "overdue": 0, "appeals": 0, "sent": 0, "canceled": 0}
    no_doc, overdue, gaps, no_corr = [], [], [], []
    for key in sorted(groups, key=lambda k: _order(kind, k)):
        items, n = [], 0
        for r in groups[key]:
            x = row(r)
            if r["canceled"]:
                tot["canceled"] += 1
                x["no"] = None
            else:
                n += 1
                x["no"] = n
                tot["total"] += 1
                has = bool(r["paperless_id"] or r["doc_id"])
                tot["with_doc" if has else "without_doc"] += 1
                if not has:
                    no_doc.append(r["reg_number"])
                if r["direction"] == "appeal":
                    tot["appeals"] += 1
                if r.get("deadline") and not x.get("done"):
                    tot["control"] += 1
                if x["overdue"]:
                    tot["overdue"] += 1
                    overdue.append(r["reg_number"])
                if x.get("sent_date"):
                    tot["sent"] += 1
                if kind in ("in", "out") and not (r.get("correspondent") or "").strip():
                    no_corr.append(r["reg_number"])
            if status == "all" or (status == "canceled" and r["canceled"]) or (status == "active" and not r["canceled"]):
                items.append(x)
        seqs = sorted({r["seq"] for r in groups[key] if not r["canceled"] and r["seq"] > 0})
        if seqs:
            missing = sorted(set(range(1, seqs[-1] + 1)) - set(seqs))
            if missing:
                gaps.append(f"{numbering.journal_label(key)}: № {', '.join(map(str, missing[:15]))}{' …' if len(missing) > 15 else ''}")
        if items or status != "active":
            out_groups.append({"key": key, "label": numbering.journal_label(key), "count": n, "rows": items})
    checks = [
        {"name": "Нумерація без пропусків (п. 9.12: з 1 щоділоводного року)", "ok": not gaps, "level": "warn", "items": gaps},
        {"name": "Кожен запис має посилання на документ (архів або SPILKA)", "ok": not no_doc, "level": "info", "items": no_doc[:40]},
        {"name": "Строки виконання не прострочено", "ok": not overdue, "level": "err", "items": overdue[:40]},
    ]
    if kind in ("in", "out"):
        checks.append({"name": "Зазначено " + ("кореспондента" if kind == "in" else "адресата"), "ok": not no_corr,
                       "level": "warn", "items": no_corr[:40]})
    return {"kind": kind, "title": KINDS[kind]["title"], "blank": KINDS[kind]["blank"], "year": year, "years": years(),
            "columns": [t for _, t in COLUMNS[kind]], "groups": out_groups, "totals": tot, "checks": checks,
            "choices": choices(kind), "labels": LABELS}


# ------------------------------------------------------------------ зміни
def _clean(fields: dict) -> dict:
    out = {}
    for k, v in (fields or {}).items():
        if k not in BASE_FIELDS and k not in EXTRA_FIELDS:
            continue
        if k == "paperless_id":
            v = str(v or "").strip().lstrip("#")
            if v and not v.isdigit():
                raise JournalError("Документ в архіві — номер документа Paperless-ngx (число)")
            out[k] = int(v) if v else None
            continue
        v = " ".join(str(v).split()) if v is not None else ""
        if k in DATE_FIELDS:
            if v:
                d = words.parse_date(v)
                if not d:
                    raise JournalError(f"{LABELS[k].capitalize()}: дата у форматі дд.мм.рррр")
                v = d.isoformat()
        elif k == "received_at" and v:
            m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}))?", v)
            if not m:
                d = words.parse_date(v)
                if not d:
                    raise JournalError("Дата надходження у форматі дд.мм.рррр гг:хх")
                v = d.isoformat()
            else:
                v = m.group(1) + (f"T{m.group(2)}" if m.group(2) else "")
        out[k] = v[:1000] or None
    if out.get("reg_date") is None and "reg_date" in out:
        raise JournalError("Дата реєстрації обов'язкова")
    return out


def update(rid: int, fields: dict, actor: str, director: bool = False) -> dict:
    r = _get(rid)
    if r["canceled"]:
        raise JournalError("Запис скасовано — спершу відновіть його")
    x = db.jload(r.get("extra"), {}) or {}
    new = _clean(fields)
    changes: dict[str, dict] = {}
    sets: dict = {}
    num = " ".join(str(fields.get("reg_number") or "").split())
    if num and num != r["reg_number"]:
        if not director:
            raise JournalError("Реєстраційний індекс змінює лише Голова (п. 9.11: один індекс — одному документу)")
        dup = db.q1("SELECT id FROM registry WHERE journal=? AND scope=? AND reg_number=? AND canceled=0 AND id!=?",
                    r["journal"], r["scope"], num, rid)
        if dup:
            raise JournalError(f"Індекс {num} уже присвоєно іншому запису цього журналу")
        sets["reg_number"] = num
        changes["reg_number"] = {"from": r["reg_number"], "to": num}
    for k, v in new.items():
        old = r.get(k) if k in BASE_FIELDS else x.get(k)
        if (old or None) == (v or None):
            continue
        changes[k] = {"from": old, "to": v}
        if k in BASE_FIELDS:
            sets[k] = v
        else:
            x[k] = v
    if not changes:
        return get(rid)
    if any(k in EXTRA_FIELDS for k in changes):
        sets["extra"] = json.dumps(x, ensure_ascii=False)
    db.ex(f"UPDATE registry SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", *sets.values(), rid)
    if "reg_number" in sets and r.get("doc_id"):
        db.ex("UPDATE docs SET reg_number=? WHERE id=?", sets["reg_number"], r["doc_id"])
    numbering.history(rid, actor, "edit", changes)
    db.audit(actor, "registry_edit", f"registry:{rid}", {k: v["to"] for k, v in changes.items()})
    pid = sets.get("paperless_id") or r.get("paperless_id")
    if pid and ("paperless_id" in changes or "reg_number" in changes):
        _paperless_index(pid, sets.get("reg_number") or r["reg_number"], sets.get("case_index") or r.get("case_index"))
    return get(rid)


def _paperless_index(pid: int, number: str, case: str | None) -> None:
    """Реєстраційний індекс і справа — у власних полях документа в архіві (якщо Paperless-ngx доступний)."""
    from . import paperless
    try:
        if paperless.configured():
            paperless.update_document(pid, custom={"Реєстраційний індекс": number, "Індекс справи": case})
    except Exception as e:  # noqa: BLE001
        log.info("paperless %s: %s", pid, e)


def add(kind: str, journal: str, fields: dict, actor: str, manual_number: str = "") -> dict:
    if journal not in {c["key"] for c in choices(kind)}:
        raise JournalError("Оберіть журнал")
    f = _clean(fields)
    if not (f.get("summary") or "").strip():
        raise JournalError("Короткий зміст обов'язковий")
    on = words.parse_date(f.get("reg_date")) or date.today()
    unit = journal.split(":", 1)[1] if ":" in journal else None
    unit = unit if unit in org.units() else None
    extra = {k: f[k] for k in EXTRA_FIELDS if f.get(k)}
    extra["source"] = "manual"
    kw = dict(direction=direction_of(journal), unit=unit, case=f.get("case_index") or default_case(journal),
              paperless_id=f.get("paperless_id"), kind=f.get("kind") or "", summary=f.get("summary") or "",
              correspondent=f.get("correspondent") or "", executor=f.get("executor") or "", deadline=f.get("deadline"),
              actor=actor, extra=extra)
    num = " ".join(str(manual_number or "").split())
    if num:
        seq = numbering.parse_seq(journal, num)
        reg = numbering.register(journal, on, seq=seq, manual_number=num, **kw) if seq else \
            numbering.register(journal, on, manual_number=num, **kw)
    else:
        reg = numbering.register(journal, on, **kw)
    if f.get("paperless_id"):
        _paperless_index(f["paperless_id"], reg["reg_number"], kw["case"])
    return get(reg["id"])


def cancel(rid: int, actor: str, reason: str = "") -> dict:
    r = _get(rid)
    if r["canceled"]:
        raise JournalError("Запис уже скасовано")
    numbering.cancel(rid, actor, " ".join(str(reason or "").split())[:300])
    return get(rid)


def restore(rid: int, actor: str) -> dict:
    numbering.restore(rid, actor)
    return get(rid)


# ------------------------------------------------------------------ форма журналу: бланк і Excel
def form_row(blank_no: str, e: dict) -> list[str]:
    """Стовпці 2–10 бланка № 2/3/4 для запису журналу (стовпець 1 — № з/п — нумерує сам бланк)."""
    kind = {"2": "in", "3": "out", "4": "int"}[blank_no]
    r = row(e)
    cells = dict(zip([k for k, _ in COLUMNS[kind]], r["cells"]))
    if kind == "in" and not cells["form"]:
        cells["form"] = "електронна"
    if kind == "out":
        cells["send_form"] = cells["send_form"] or "електронна, e-mail"
        cells["sent_date"] = cells["sent_date"] or cells["reg_date"]
    return [cells[k] for k, _ in COLUMNS[kind]]


def export_xlsx(kind: str, year: str | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    v = view(kind, year, "active")
    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="999999")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    for g in v["groups"] or [{"label": v["title"], "rows": []}]:
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", g["label"])[:31])
        ws.append([v["title"]])
        ws.append([f"{g['label']} · {v['year']} рік · Первинна профспілкова організація студентів ОНЕУ"])
        ws.append([])
        ws.append(["№ з/п", *v["columns"]])
        ws.append(list(range(1, len(v["columns"]) + 2)))
        for x in g["rows"]:
            ws.append([x["no"], *x["cells"]])
        ws["A1"].font = Font(bold=True, size=12)
        for rr in ws.iter_rows(min_row=4, max_row=ws.max_row):
            for c in rr:
                c.border = box
                c.alignment = Alignment(wrap_text=True, vertical="top")
        for c in ws[4]:
            c.font = Font(bold=True)
        widths = [6, 16, 16, 26, 20, 40, 16, 26, 14, 24]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=4, column=i).column_letter].width = w
        ws.freeze_panes = "A6"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.print_title_rows = "4:5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_document(kind: str, date_from: str, date_to: str, actor: str, user: dict) -> dict:
    """Журнал за період — документ SPILKA з бланка № 2/3/4 (заповнюється з журналу), далі — підпис і архів як завжди."""
    from . import docs
    if kind not in KINDS:
        raise JournalError("Журнал: вхідні, вихідні або внутрішні")
    d = docs.create(KINDS[kind]["blank"], actor, user)
    docs.fill_from(d["id"], "registry", {"from": date_from or None, "to": date_to or None}, actor)
    return {"doc_id": d["id"]}
