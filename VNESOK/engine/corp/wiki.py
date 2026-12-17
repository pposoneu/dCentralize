"""Експорт для вікі ППОС ОНЕУ (PPOSwiki): фінанси за звітними періодами, кількість членів, Голова (ЄДР).

Лише читання. Звітний період — півріччя (як у Кошторисі та Звіті): І півріччя (січень–червень,
весняний семестр) і ІІ півріччя (липень–грудень, осінній семестр).

Фінанси за кожен період:
  * факт — з банківських даних VNESOK (ті самі суми, що потрапляють у Звіт), за статтями 1.01–2.12;
    операції без статті показано окремим рядком «не розподілено»;
  * план — з Кошторису на цей період; «затверджений» = підписаний / в архіві, інакше — проєкт;
  * виконання = факт / план; для витрат — відхилення від кошторису.

Персональні дані членів не експортуються: лише кількість (загалом і за профбюро) і, на запит
за іменами, факультет/група посадових осіб, які вже названі публічно на сайті ОНЕУ.
"""
from __future__ import annotations

import re
from datetime import date

from . import analytics, articles as A, db, ledger, org, reports
from .periods import Period

SEMESTER = {1: "весняний семестр", 2: "осінній семестр"}


def _r2(v):
    return None if v is None else round(float(v) + 0.0, 2)


def _period_of(d: date) -> Period:
    return Period(1 if d.month <= 6 else 2, d.year)


def _doc_info(kind: str, p: Period) -> dict | None:
    d = reports.best_doc(kind, p)
    if not d:
        return None
    return {"id": d["id"], "version": d.get("version"), "status": d["status"],
            "status_label": reports.STATUS_LABELS.get(d["status"], d["status"]),
            "approved": d["status"] in ("signed", "archived"), "updated_at": d.get("updated_at")}


def _plan(p: Period) -> tuple[dict, dict | None]:
    d = reports.best_doc("kosht", p)
    if not d:
        return {}, None
    rows = (d.get("data") or {}).get("rows") or {}
    return {k: v.get("plan") for k, v in rows.items() if isinstance(v, dict)}, _doc_info("kosht", p)


def period(p: Period, es: list | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    es = es if es is not None else ledger.entries()
    f = analytics.period_facts(p, es)
    plan, kosht = _plan(p)
    zvit = _doc_info("zvit", p)
    rows = []
    for a in A.EXPENSE + A.INCOME:
        fact = _r2(f["by_article"].get(a.key, 0.0))
        pl = _r2(plan.get(a.key))
        if not fact and not pl:
            continue
        pct = round(fact / pl * 100, 1) if pl else None
        rows.append({"key": a.key, "code": a.code or "", "title": (a.title_kosht or a.title_zvit).strip(), "side": a.side,
                     "program": a.program, "plan": pl, "fact": fact, "pct": pct,
                     "diff": _r2((fact or 0) - (pl or 0)) if pl is not None else None,
                     "over": bool(a.side == "expense" and pl is not None and fact > pl + 0.005)})
    if f["unallocated_expense"]:
        rows.append({"key": "unallocated-expense", "code": "", "title": "Не розподілено за статтями (перевіряється)", "side": "expense",
                     "program": False, "plan": None, "fact": _r2(f["unallocated_expense"]), "pct": None, "diff": None, "over": False})
    if f["unallocated_income"]:
        rows.append({"key": "unallocated-income", "code": "", "title": "Не розподілено за статтями (перевіряється)", "side": "income",
                     "program": False, "plan": None, "fact": _r2(f["unallocated_income"]), "pct": None, "diff": None, "over": False})
    exp_plan = _r2(sum(v for k, v in plan.items() if v and analytics.SIDE.get(k) == "expense")) if plan else None
    inc_plan = _r2(sum(v for k, v in plan.items() if v and analytics.SIDE.get(k) == "income")) if plan else None
    program = sum(r["fact"] or 0 for r in rows if r["side"] == "expense" and r["program"])
    status = "current" if p.start <= today <= p.end else ("closed" if p.end < today else "future")
    return {"period": p.key, "label": p.label, "semester": SEMESTER[p.half], "start": f["start"], "end": f["end"],
            "status": status, "as_of": min(today, p.end).isoformat(),
            "opening": f["opening"], "closing": f["closing"] if status != "future" else None,
            "income": {"fact": f["income"], "plan": inc_plan}, "expense": {"fact": f["expense"], "plan": exp_plan},
            "program_share": round(program / f["expense"] * 100, 1) if f["expense"] else None,
            "monthly_expense": {k: round(v, 2) for k, v in sorted(f["monthly_expense"].items())},
            "monthly_income": {k: round(v, 2) for k, v in sorted(f["monthly_income"].items())},
            "kosht": kosht, "zvit": zvit, "rows": rows}


def finance(today: date | None = None) -> dict:
    today = today or date.today()
    es = ledger.entries()
    cur = _period_of(today)
    first = ledger.first_date(es)
    p = Period(1 if int(first[5:7]) <= 6 else 2, int(first[:4]))
    periods = []
    while (p.year, p.half) <= (cur.year, cur.half):
        periods.append(period(p, es, today))
        p = p.next()
    periods.reverse()
    return {"current": cur.key, "periods": periods, "currency": "UAH",
            "articles": [{"key": a.key, "code": a.code, "title": (a.title_kosht or a.title_zvit).strip(), "side": a.side,
                          "program": a.program} for a in A.ALL],
            "ledger_source": ledger.source(), "mirror_refreshed_at": db.kv_get("mirror_refreshed_at")}


def members(today: date | None = None) -> dict:
    """Кількість членів: з Реєстру (ризик-аналітика) або з налаштувань Звіту; інакше — невідомо."""
    today_s = (today or date.today()).isoformat()
    try:
        rows = db.q("SELECT m.bureau_id, b.name AS bureau, b.code, m.joined_on, m.left_on FROM members m "
                    "LEFT JOIN bureaus b ON b.id=m.bureau_id")
    except Exception:  # noqa: BLE001 — таблиці ризик-аналітики ще немає
        rows = []
    if rows:
        act = [r for r in rows if (not r["left_on"] or r["left_on"] > today_s) and (not r["joined_on"] or r["joined_on"] <= today_s)]
        by = {}
        for r in act:
            k = r["bureau"] or "Без профбюро"
            by.setdefault(k, {"bureau": k, "code": r["code"] or "", "count": 0})["count"] += 1
        reg = db.kv_get("registry_imported") or {}
        return {"count": len(act), "source": "registry", "as_of": today_s, "registry_at": reg.get("at"),
                "by_bureau": sorted(by.values(), key=lambda x: -x["count"])}
    m = db.kv_get("members") or {}
    if m.get("total"):
        return {"count": int(m["total"]), "source": "settings", "as_of": today_s, "registry_at": None, "by_bureau": []}
    return {"count": None, "source": None, "as_of": today_s, "registry_at": None, "by_bureau": []}


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'").replace("ё", "е")
    return re.sub(r"\s+", " ", s).strip()


_PATRONYMIC = re.compile(r"(ович|евич|євич|йович|ич|івна|ївна|овна|евна|євна|інічна)$")


def _key(name: str) -> frozenset:
    """Ім'я + прізвище без по батькові й регістру: «Гордієнко Даніїл Олегович» = «Даніїл ГОРДІЄНКО»."""
    return frozenset(w for w in _norm(name).split(" ") if len(w) > 1 and not _PATRONYMIC.search(w))


def people(names: list[str]) -> dict:
    """Факультет (профбюро), група, курс — для посадових осіб, переданих вікі (лише збіги за ім'ям і прізвищем)."""
    want = {n: _key(n) for n in names if n and len(n) < 120}
    if not want:
        return {}
    try:
        from . import vault
        rows = [dict(r) | {"full_name": vault.member_name(r)} for r in
                db.q("SELECT m.ext_id, m.full_name, m.grp, m.course, m.level, m.position, m.left_on, b.name AS bureau, b.code "
                     "FROM members m LEFT JOIN bureaus b ON b.id=m.bureau_id")]
    except Exception:  # noqa: BLE001
        return {}
    idx: dict[frozenset, dict] = {}
    for r in rows:
        k = _key(r["full_name"])
        if k and (k not in idx or not r["left_on"]):      # чинний член має перевагу над вибулим тезкою
            idx[k] = dict(r)
    out = {}
    for orig, k in want.items():
        r = idx.get(k)
        if r:
            out[orig] = {"faculty": r.get("code") or r.get("bureau") or "", "bureau": r.get("bureau") or "",
                         "group": r.get("grp") or "", "course": r.get("course"), "level": r.get("level") or "",
                         "position": r.get("position") or "", "active": not r.get("left_on")}
    return out


def staff() -> list[dict]:
    """Посади профбюро з ризик-аналітики (кадровий облік): профбюро, посада, хто обіймає."""
    try:
        rows = db.q("SELECT b.name AS bureau, b.code, p.title AS position, p.ord, s.holder FROM staff s "
                    "JOIN positions p ON p.id=s.position_id JOIN bureaus b ON b.id=s.bureau_id WHERE b.active=1 "
                    "ORDER BY b.ord, b.name, p.ord")
    except Exception:  # noqa: BLE001
        return []
    return [{"bureau": r["bureau"], "code": r["code"] or "", "position": r["position"], "holder": r["holder"] or ""} for r in rows]


def export(names: list[str] | None = None, today: date | None = None) -> dict:
    o = org.current()
    return {"source": "VNESOK", "generated_at": db.now_iso(),
            "org": {"edrpou": o.get("edrpou"), "director": o.get("director_display"), "director_raw": o.get("head_raw"),
                    "director_role": o.get("head_role"), "director_since": o.get("head_since"), "source": o.get("source"),
                    "checked_at": o.get("checked_at")},
            "members": members(today), "finance": finance(today), "monthly": _monthly(today), "bureau_staff": staff(),
            "people": people(names or [])}


def _monthly(today: date | None = None) -> list[dict]:
    """Витрати за статтями по останніх 6 завершених місяцях + текст ШІ (corp/monthly.py) — для «Фінансів Профспілки»."""
    from . import monthly
    try:
        return [{k: v for k, v in m.items() if k != "categories"} | {"categories": [{"name": c["name"], "code": c["code"],
                "amount": c["amount"]} for c in m["categories"]]} for m in monthly.export(n=6, today=today)]
    except Exception:  # noqa: BLE001 — помісячні дані не повинні ламати решту експорту
        return []
