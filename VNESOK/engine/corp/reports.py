"""«Звітність»: модель Звіту та Кошторису, взаємна кореляція, перевірки, редакції.

Кореляція документів:
  * Звіт(P).«За кошторисом»           ← Кошторис(P).«За кошторисом»
  * Звіт(P).«Залишок на початок»       ← Звіт(P−1).«Залишок на кінець» (якщо є), інакше — банк
  * Кошторис(P).«Залишок на початок»   ← Звіт(P−1).«Залишок на кінець» (якщо є), інакше — банк/прогноз
  * Кошторис(P).«Фактичне виконання»   ← Звіт(P).«Фактично» (коли Звіт за P складено)
Ручні правки зберігаються як overrides і переживають перерахунок.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import date
from typing import Any

from . import analytics, articles as A, db, ledger, org
from .periods import Period, Quarter, balance_dates, conference_date_text, kosht_period, zvit_period

KINDS = {"zvit": "Звіт", "kosht": "Кошторис", "compliance": "Комплаєнс", "bcp": "План безперервності"}
QUARTERLY = ("compliance", "bcp")   # half = номер кварталу (1–4)
STATUS_LABELS = {"draft": "Чернетка", "generated": "Сформовано", "signing": "На підписі",
                 "partially_signed": "Підписано частково", "signed": "Підписано (затверджено)",
                 "archived": "В архіві", "void": "Анульовано"}
LOCKED = ("signing", "partially_signed", "signed", "archived")
NAME_RE = re.compile(r"^[А-ЯІЇЄҐ][а-яіїєґ'’\-]+(?:-[А-ЯІЇЄҐ][а-яіїєґ'’]+)? [А-ЯІЇЄҐ'’\-]{2,}$")


def r2(x: float | None) -> float | None:
    return None if x is None else round(float(x) + 0.0, 2)


# ------------------------------------------------------------------ вибірка документів
def get_doc(doc_id: int) -> dict | None:
    r = db.q1("SELECT * FROM documents WHERE id=?", doc_id)
    if not r:
        return None
    d = dict(r)
    d["data"] = json.loads(d["data"])
    d["overrides"] = json.loads(d["overrides"] or "{}")
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    d["files"] = [dict(f) for f in db.q("SELECT id, fmt, role, filename, sha256, kupyna, created_at, created_by FROM doc_files WHERE doc_id=? ORDER BY id", doc_id)]
    d["signatures"] = [dict(s) for s in db.q("SELECT * FROM signatures WHERE doc_id=? ORDER BY id", doc_id)]
    return d


def best_doc(kind: str, p: Period, prefer_signed: bool = True) -> dict | None:
    rows = db.q("SELECT id, status FROM documents WHERE kind=? AND half=? AND year=? AND status<>'void' ORDER BY version DESC, id DESC",
                kind, p.half, p.year)
    if not rows:
        return None
    if prefer_signed:
        for r in rows:
            if r["status"] in ("signed", "archived"):
                return get_doc(r["id"])
    return get_doc(rows[0]["id"])


def list_docs(include_void: bool = False) -> list[dict]:
    sql = "SELECT id, kind, half, year, version, status, created_at, updated_at, created_by, legacy, data FROM documents"
    if not include_void:
        sql += " WHERE status<>'void'"
    sql += " ORDER BY year DESC, half DESC, kind, version DESC"
    out = []
    for r in db.q(sql):
        data = json.loads(r["data"])
        period = Quarter(r["half"], r["year"]).label if r["kind"] in QUARTERLY else Period(r["half"], r["year"]).label
        out.append({"id": r["id"], "kind": r["kind"], "kind_label": KINDS[r["kind"]], "half": r["half"], "year": r["year"],
                    "period": period, "quarterly": r["kind"] in QUARTERLY, "version": r["version"], "status": r["status"],
                    "status_label": STATUS_LABELS.get(r["status"], r["status"]), "created_at": r["created_at"],
                    "updated_at": r["updated_at"], "created_by": r["created_by"], "legacy": bool(r["legacy"]),
                    "totals": data.get("totals"), "warnings": len([c for c in data.get("checks", []) if not c.get("ok")])})
    return out


# ------------------------------------------------------------------ overrides
def _set_path(d: dict, path: str, value: Any) -> None:
    keys = path.split("|")
    cur = d
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    cur[keys[-1]] = value


def _get_path(d: dict, path: str) -> Any:
    cur = d
    for k in path.split("|"):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def apply_overrides(data: dict, overrides: dict) -> dict:
    for path, value in overrides.items():
        _set_path(data, path, value)
    return data


# ------------------------------------------------------------------ побудова моделі
def _rows_template() -> dict:
    return {a.key: {"plan": None, "fact": None} for a in A.ALL}


def _totals(data: dict) -> None:
    rows = data["rows"]

    def s(side, col):
        vals = [rows[a.key][col] for a in A.ALL if a.side == side and rows[a.key][col] is not None]
        return r2(sum(vals)) if vals else None

    t = {"income_plan": s("income", "plan"), "income_fact": s("income", "fact"),
         "expense_plan": s("expense", "plan"), "expense_fact": s("expense", "fact")}
    data["totals"] = t
    for col in ("plan", "fact"):
        o = data["opening"].get(col)
        if o is None and t[f"income_{col}"] is None:
            data["closing"][col] = None
            continue
        data["closing"][col] = r2((o or 0) + (t[f"income_{col}"] or 0) - (t[f"expense_{col}"] or 0))


def _signers(gen_date: date) -> dict:
    o = org.current()
    fd = org.finance_director()
    return {
        "director": {"title": "Голова", "name": o.get("director_display") or "", "email": org.director_email(),
                     "source": o.get("source")},
        "finance_director": {"title": "Головний бухгалтер", "name": org.format_name(fd.get("full_name") or "") if fd else "",
                             "email": (fd or {}).get("email", ""), "tin": (fd or {}).get("tin", "")},
    }


def _header(o: dict) -> dict:
    return {"org_name": o.get("name_short_doc") or "Первинна профспілкова організація студентів Одеського національного економічного університету",
            "address": o.get("address", ""), "phone": o.get("phone", ""), "iban": o.get("iban", ""), "bank": o.get("bank", ""),
            "members_working": int(db.kv_get("members_working", 0) or 0)}


def build_zvit(p: Period, gen_date: date, date_mode: str = "period") -> dict:
    es = ledger.entries()
    facts = analytics.period_facts(p, es)
    o = org.current()
    data: dict[str, Any] = {"kind": "zvit", "period": p.key, "half": p.half, "year": p.year, "label": p.label,
                            "generated_on": gen_date.isoformat(), "rows": _rows_template(), "opening": {}, "closing": {},
                            "sources": {}, "warnings": []}
    _, in_window = zvit_period(gen_date)
    data["in_window"] = in_window and zvit_period(gen_date)[0] == p
    opening_txt, closing_txt = balance_dates("zvit", p, gen_date, date_mode)
    data["dates"] = {"opening": opening_txt, "closing": closing_txt, "balance_sheet": closing_txt,
                     "title": f"за {p.roman} півріччя {p.year} року"}
    data["header"] = _header(o)
    # факт
    for a in A.ALL:
        data["rows"][a.key]["fact"] = r2(facts["by_article"].get(a.key, 0.0))
    if facts["unallocated_income"]:
        data["rows"]["1.05"]["fact"] = r2(data["rows"]["1.05"]["fact"] + facts["unallocated_income"])
        data["warnings"].append(f"Нерозподілені надходження {facts['unallocated_income']:.2f} грн тимчасово віднесено до «Інші доходи».")
    if facts["unallocated_expense"]:
        data["rows"]["2.12"]["fact"] = r2(data["rows"]["2.12"]["fact"] + facts["unallocated_expense"])
        data["warnings"].append(f"Нерозподілені витрати {facts['unallocated_expense']:.2f} грн тимчасово віднесено до «Інші витрати».")
    # план — з Кошторису за той самий період
    plan_doc = best_doc("kosht", p)
    if plan_doc:
        pdata = plan_doc["data"]
        for a in A.ALL:
            data["rows"][a.key]["plan"] = pdata["rows"].get(a.key, {}).get("plan")
        data["opening"]["plan"] = pdata.get("opening", {}).get("plan")
        data["sources"]["plan"] = {"doc_id": plan_doc["id"], "status": plan_doc["status"], "version": plan_doc["version"]}
    else:
        data["sources"]["plan"] = None
        data["warnings"].append(f"Кошторис на {p.label} не знайдено — стовпець «За кошторисом» порожній. Створіть або завантажте Кошторис.")
    # залишок на початок
    prev = best_doc("zvit", p.prev())
    ledger_open = facts["opening"]
    if prev and prev["data"].get("closing", {}).get("fact") is not None:
        data["opening"]["fact"] = prev["data"]["closing"]["fact"]
        data["sources"]["opening"] = {"doc_id": prev["id"], "from": "попередній Звіт"}
        if abs(prev["data"]["closing"]["fact"] - ledger_open) >= 0.01:
            data["warnings"].append(f"Залишок зі Звіту за {p.prev().label} ({prev['data']['closing']['fact']:.2f}) не збігається з "
                                    f"банківськими даними на {opening_txt} ({ledger_open:.2f}).")
    else:
        data["opening"]["fact"] = r2(ledger_open)
        data["sources"]["opening"] = {"doc_id": None, "from": "банківські дані (VNESOK)"}
    if data["opening"].get("plan") is None and plan_doc:
        data["opening"]["plan"] = data["opening"]["fact"]
    data["ledger"] = {"opening": r2(ledger_open), "closing": r2(facts["closing"]), "period_finished": p.end < date.today()}
    data["signers"] = _signers(gen_date)
    data["dues"] = _dues(facts, data)
    _totals(data)
    data["balance_sheet"] = {"assets": {"311": data["closing"]["fact"]}, "liabilities": {"481": data["closing"]["fact"]}}
    return data


def _dues(facts: dict, data: dict) -> dict:
    m = db.kv_get("members", {}) or {}
    shares = db.kv_get("dues_distribution", {}) or {}
    total = r2(sum(data["rows"][k]["fact"] or 0 for k in A.DUES_KEYS))
    students = data["rows"]["1.01-a"]["fact"] or 0
    total_members = int(m.get("total") or 0)
    paid = int(m.get("paid") or 0) or (facts.get("individual_dues_payers") if m.get("paid_auto") else 0)
    return {"total_amount": total, "students_amount": r2(students),
            "total_members": total_members, "paid_members": paid,
            "paid_ratio": (paid / total_members) if total_members else None,
            "students_ratio": (students / total) if total else None,
            "ppo_ratio": shares.get("ppo"), "oblast_ratio": shares.get("oblast"), "territorial_ratio": shares.get("territorial"),
            "individual_payers_detected": facts.get("individual_dues_payers")}


def build_kosht(p: Period, gen_date: date, date_mode: str = "period", conference: str | None = None) -> dict:
    o = org.current()
    data: dict[str, Any] = {"kind": "kosht", "period": p.key, "half": p.half, "year": p.year, "label": p.label,
                            "generated_on": gen_date.isoformat(), "rows": _rows_template(), "opening": {}, "closing": {},
                            "sources": {}, "warnings": []}
    data["in_window"] = kosht_period(gen_date)[1] and kosht_period(gen_date)[0] == p
    opening_txt, closing_txt = balance_dates("kosht", p, gen_date, date_mode)
    conf = date.fromisoformat(conference) if conference else None
    data["dates"] = {"opening": opening_txt, "closing": closing_txt, "title_half": p.roman, "title_year": str(p.year),
                     "table_year": str(p.year), "conference": conference, "conference_text": conference_date_text(conf)}
    data["header"] = _header(o)
    plan = analytics.forecast_plan(p)
    for a in A.ALL:
        data["rows"][a.key]["plan"] = r2(plan.get(a.key, 0.0))
    data["sources"]["plan"] = {"from": "прогноз за історією надходжень і витрат (ред. вручну)"}
    prev_zvit = best_doc("zvit", p.prev())
    es = ledger.entries()
    if prev_zvit and prev_zvit["data"].get("closing", {}).get("fact") is not None:
        data["opening"]["plan"] = prev_zvit["data"]["closing"]["fact"]
        data["sources"]["opening"] = {"doc_id": prev_zvit["id"], "from": f"Звіт за {p.prev().label}"}
    else:
        bal = ledger.balance_at(min(p.start, date.today()).isoformat(), es) if p.start <= date.today() else \
            round(sum(e.amount for e in es), 2)
        data["opening"]["plan"] = r2(bal)
        data["sources"]["opening"] = {"doc_id": None, "from": "банківський залишок (VNESOK)"}
        data["warnings"].append(f"Звіт за {p.prev().label} ще не складено — залишок на початок взято з банківських даних.")
    # фактичне виконання — зі Звіту за цей же період, якщо він є
    zv = best_doc("zvit", p)
    if zv:
        for a in A.ALL:
            data["rows"][a.key]["fact"] = zv["data"]["rows"].get(a.key, {}).get("fact")
        data["opening"]["fact"] = zv["data"].get("opening", {}).get("fact")
        data["sources"]["fact"] = {"doc_id": zv["id"]}
    data["signers"] = _signers(gen_date)
    _totals(data)
    _balance_plan(data)
    return data


def _balance_plan(data: dict) -> None:
    """Збалансування прогнозу: плановий залишок не може бути від'ємним. Пропорційно
    зменшуються статті витрат (крім зарплати й нарахувань)."""
    c = data["closing"].get("plan")
    if c is None or c >= 0:
        return
    flexible = [a.key for a in A.EXPENSE if a.key not in ("2.06", "2.07") and (data["rows"][a.key]["plan"] or 0) > 0]
    pool = sum(data["rows"][k]["plan"] for k in flexible)
    if pool <= 0:
        return
    k = max(0.0, (pool + c) / pool)
    for key in flexible:
        data["rows"][key]["plan"] = r2(int(data["rows"][key]["plan"] * k / 10) * 10)
    _totals(data)
    data["warnings"].append(f"Прогноз витрат зменшено пропорційно (×{k:.2f}), щоб плановий залишок не був від'ємним. Перевірте суми.")


# ------------------------------------------------------------------ перевірки
def checks(data: dict) -> list[dict]:
    out = []
    t = data["totals"]

    def add(name, ok, detail="", level="error"):
        out.append({"name": name, "ok": bool(ok), "detail": detail, "level": "ok" if ok else level})

    for col, label in (("plan", "За кошторисом"), ("fact", "Фактично")):
        o, c = data["opening"].get(col), data["closing"].get(col)
        if o is None and c is None:
            continue
        calc = r2((o or 0) + (t[f"income_{col}"] or 0) - (t[f"expense_{col}"] or 0))
        add(f"Баланс «{label}»: залишок на кінець = початок + доходи − витрати", c is not None and abs(calc - c) < 0.01,
            f"{o or 0:.2f} + {t[f'income_{col}'] or 0:.2f} − {t[f'expense_{col}'] or 0:.2f} = {calc:.2f}; у документі {c if c is not None else '—'}")
    if data["kind"] == "kosht":
        c = data["closing"].get("plan")
        add("Кошторис збалансований (плановий залишок ≥ 0)", c is not None and c >= 0, f"Плановий залишок {c}", "warn")
        add("Дата Конференції, що затвердила кошторис, заповнена", bool(data["dates"].get("conference")),
            data["dates"].get("conference_text") if data["dates"].get("conference") else
            "Заповніть плашку «Затверджено Конференцією» перед підписанням.", "warn")
    if data["kind"] == "zvit":
        add("Стовпець «За кошторисом» узято з Кошторису за той самий період", bool(data["sources"].get("plan")),
            "" if data["sources"].get("plan") else "Немає Кошторису на період", "warn")
        led = data.get("ledger", {})
        if led.get("period_finished") and data["closing"].get("fact") is not None:
            add("Залишок на кінець звірено з банком", abs((led.get("closing") or 0) - data["closing"]["fact"]) < 0.01,
                f"Банк: {led.get('closing')}, Звіт: {data['closing']['fact']}", "warn")
        bs = data.get("balance_sheet", {})
        sa = r2(sum(v or 0 for v in bs.get("assets", {}).values()))
        sl = r2(sum(v or 0 for v in bs.get("liabilities", {}).values()))
        add("Баланс: Актив = Пасив", abs((sa or 0) - (sl or 0)) < 0.01, f"Актив {sa}, Пасив {sl}")
    s = data.get("signers", {})
    for role, label in (("director", "Голова"), ("finance_director", "Головний бухгалтер")):
        nm = (s.get(role) or {}).get("name") or ""
        add(f"Підпис «{label}»: «Власне ім'я ПРІЗВИЩЕ» (ДСТУ 4163:2020, п. 5.22)", bool(NAME_RE.match(nm)),
            nm or "Не заповнено", "warn" if role == "finance_director" else "error")
    fd = s.get("finance_director") or {}
    add("Внесено e-mail Головного бухгалтера для надсилання на підпис", bool(fd.get("email")),
        fd.get("email") or "Голова вносить дані на вкладці «Підписанти».", "warn")
    h = data.get("header", {})
    add("Реквізити організації (назва, адреса) заповнені", bool(h.get("org_name")) and bool(h.get("address")), "")
    un = [w for w in data.get("warnings", []) if "Нерозподілені" in w]
    add("Усі операції періоду розподілено за статтями", not un, "; ".join(un), "warn")
    return out


# ------------------------------------------------------------------ створення / оновлення
def generate(kind: str, on: date | None = None, period_key: str | None = None, actor: str = "system",
             conference: str | None = None, force_new_version: bool = False) -> dict:
    on = on or date.today()
    if kind in QUARTERLY:
        from . import riskdocs
        key = period_key or riskdocs.suggested(on)[kind]["period"]
        return riskdocs.generate(kind, key, actor, on, force_new_version)
    date_mode = db.kv_get("date_mode", "period")
    if period_key:
        p = Period.parse(period_key)
    else:
        p = (zvit_period(on) if kind == "zvit" else kosht_period(on))[0]
    existing = db.q1("SELECT * FROM documents WHERE kind=? AND half=? AND year=? AND status<>'void' ORDER BY version DESC LIMIT 1",
                     kind, p.half, p.year)
    overrides: dict = {}
    if existing and existing["status"] not in LOCKED and not force_new_version:
        overrides = json.loads(existing["overrides"] or "{}")
        if conference is None:
            conference = json.loads(existing["data"]).get("dates", {}).get("conference")
    data = build_zvit(p, on, date_mode) if kind == "zvit" else build_kosht(p, on, date_mode, conference)
    data = apply_overrides(data, overrides)
    if overrides:
        _totals(data)
    if kind == "kosht" and data["dates"].get("conference"):
        data["dates"]["conference_text"] = conference_date_text(date.fromisoformat(data["dates"]["conference"]))
    data["checks"] = checks(data)
    now = db.now_iso()
    if existing and existing["status"] not in LOCKED and not force_new_version:
        db.ex("UPDATE documents SET data=?, updated_at=?, updated_by=?, status='draft' WHERE id=?",
              json.dumps(data, ensure_ascii=False), now, actor, existing["id"])
        doc_id = existing["id"]
        db.audit(actor, "regenerate", f"doc:{doc_id}", {"kind": kind, "period": p.key})
    else:
        version = (existing["version"] + 1) if existing else 1
        doc_id = db.ex("INSERT INTO documents(kind,half,year,version,status,data,overrides,created_at,updated_at,created_by,updated_by) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?)", kind, p.half, p.year, version, "draft",
                       json.dumps(data, ensure_ascii=False), json.dumps(overrides, ensure_ascii=False), now, now, actor, actor)
        db.audit(actor, "create", f"doc:{doc_id}", {"kind": kind, "period": p.key, "version": version})
    _propagate(kind, p, actor)
    return get_doc(doc_id)


def _propagate(kind: str, p: Period, actor: str) -> None:
    """Підтримує узгодженість пов'язаних чернеток після зміни документа."""
    if kind in QUARTERLY:
        return
    targets = []
    if kind == "kosht":
        targets.append(("zvit", p))           # план Звіту за той самий період
    else:
        targets.append(("kosht", p))          # факт у Кошторисі за той самий період
        targets.append(("kosht", p.next()))   # залишок на початок наступного Кошторису
        targets.append(("zvit", p.next()))    # залишок на початок наступного Звіту
    for k, per in targets:
        row = db.q1("SELECT id, status, overrides, data FROM documents WHERE kind=? AND half=? AND year=? AND status<>'void' "
                    "ORDER BY version DESC LIMIT 1", k, per.half, per.year)
        if row and row["status"] not in LOCKED:
            d = json.loads(row["data"])
            on = date.fromisoformat(d["generated_on"])
            new = build_zvit(per, on, db.kv_get("date_mode", "period")) if k == "zvit" else \
                build_kosht(per, on, db.kv_get("date_mode", "period"), d.get("dates", {}).get("conference"))
            new = apply_overrides(new, json.loads(row["overrides"] or "{}"))
            _totals(new)
            new["checks"] = checks(new)
            db.ex("UPDATE documents SET data=?, updated_at=?, updated_by=? WHERE id=?",
                  json.dumps(new, ensure_ascii=False), db.now_iso(), f"{actor} (автоузгодження)", row["id"])


def edit(doc_id: int, changes: dict, actor: str) -> dict:
    """Ручне редагування: changes = {"rows|2.01|plan": 1200, "dates|opening": "01.07.2026", ...}
    Значення None видаляє ручну правку (повертає автоматичне)."""
    doc = get_doc(doc_id)
    if not doc:
        raise KeyError("Документ не знайдено")
    if doc["status"] in LOCKED:
        raise PermissionError("Документ на підписі або підписаний — створіть нову редакцію.")
    if doc["kind"] in QUARTERLY:
        from . import riskdocs
        return riskdocs.edit(doc, changes, actor)
    ov = doc["overrides"]
    data = doc["data"]
    for path, value in changes.items():
        if not re.fullmatch(r"[\w\-|.]+", path):
            raise ValueError(f"Некоректне поле: {path}")
        if value is None:
            ov.pop(path, None)
            continue
        if path.startswith(("rows|", "opening|", "closing|", "balance_sheet|")) and value != "":
            value = r2(float(str(value).replace(" ", "").replace(",", ".")))
        ov[path] = value
        _set_path(data, path, value)
    if any(v is None for v in changes.values()):
        p = Period(doc["half"], doc["year"])
        on = date.fromisoformat(data["generated_on"])
        data = build_zvit(p, on, db.kv_get("date_mode", "period")) if doc["kind"] == "zvit" else \
            build_kosht(p, on, db.kv_get("date_mode", "period"), data.get("dates", {}).get("conference"))
        data = apply_overrides(data, ov)
    # закриття не перераховуємо, якщо його задано вручну
    manual_closing = {k.split("|")[1] for k in ov if k.startswith("closing|")}
    saved = {c: data["closing"].get(c) for c in manual_closing}
    _totals(data)
    for c, v in saved.items():
        data["closing"][c] = v
    if doc["kind"] == "kosht" and data["dates"].get("conference"):
        try:
            data["dates"]["conference_text"] = conference_date_text(date.fromisoformat(data["dates"]["conference"]))
        except ValueError:
            pass
    data["checks"] = checks(data)
    db.ex("UPDATE documents SET data=?, overrides=?, updated_at=?, updated_by=?, status='draft' WHERE id=?",
          json.dumps(data, ensure_ascii=False), json.dumps(ov, ensure_ascii=False), db.now_iso(), actor, doc_id)
    db.audit(actor, "edit", f"doc:{doc_id}", changes)
    _propagate(doc["kind"], Period(doc["half"], doc["year"]), actor)
    return get_doc(doc_id)


def set_status(doc_id: int, status: str, actor: str) -> None:
    db.ex("UPDATE documents SET status=?, updated_at=?, updated_by=? WHERE id=?", status, db.now_iso(), actor, doc_id)
    db.audit(actor, "status", f"doc:{doc_id}", {"status": status})


def new_version(doc_id: int, actor: str) -> dict:
    doc = get_doc(doc_id)
    data = deepcopy(doc["data"])
    vid = db.ex("INSERT INTO documents(kind,half,year,version,status,data,overrides,created_at,updated_at,created_by,updated_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", doc["kind"], doc["half"], doc["year"], doc["version"] + 1, "draft",
                json.dumps(data, ensure_ascii=False), json.dumps(doc["overrides"], ensure_ascii=False), db.now_iso(), db.now_iso(), actor, actor)
    db.audit(actor, "new_version", f"doc:{vid}", {"from": doc_id})
    return get_doc(vid)


def suggested_periods(on: date | None = None) -> dict:
    on = on or date.today()
    zp, zin = zvit_period(on)
    kp, kin = kosht_period(on)
    from . import riskdocs
    rq = riskdocs.suggested(on)
    return {"today": on.isoformat(), "zvit": {"period": zp.key, "label": zp.label, "in_window": zin},
            "kosht": {"period": kp.key, "label": kp.label, "in_window": kin},
            "compliance": rq["compliance"], "bcp": rq["bcp"], "quarters": rq["quarters"],
            "windows": "Звіт: квітень–липень (І півріччя), листопад–січень (ІІ півріччя). "
                       "Кошторис: квітень–липень (на ІІ півріччя), листопад–січень (на І півріччя)."}
