"""Агрегації для дашбордів і розрахунок фінансових показників організації."""
from __future__ import annotations

import calendar
import math
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import articles as A
from . import db, ledger
from .periods import Period

SIDE = {a.key: a.side for a in A.ALL}


def _side(e: ledger.Entry) -> str | None:
    if e.kind in ("transfer", "opening") or e.article == "excluded":
        return None
    s = SIDE.get(e.article)
    if s:
        return s
    return "income" if e.amount > 0 else "expense"


def _val(e: ledger.Entry, side: str) -> float:
    # дохідні статті: + надходження, − повернення; витратні: + витрата, − повернення
    return e.amount if side == "income" else -e.amount


def _bucket() -> dict:
    return {"income": 0.0, "expense": 0.0, "by_category": defaultdict(float), "technical": 0.0, "opening": 0.0,
            "transfers": 0.0, "count": 0}


def _add(b: dict, e: ledger.Entry) -> None:
    side = _side(e)
    if side is None:
        # рух залишку, який не є доходом чи витратою: вхідні залишки рахунків, перекази між рахунками
        # (видно, коли обрано один рахунок), технічні операції — щоб різниця залишків завжди сходилася
        if e.kind == "opening":
            b["opening"] += e.amount
        elif e.kind == "transfer":
            b["transfers"] += e.amount
        else:
            b["technical"] += e.amount
        return
    v = _val(e, side)
    b[side] += v
    b["by_category"][f"{'+' if side == 'income' else '−'} {e.category or 'Без категорії'}"] += v
    b["count"] += 1


def _fin(b: dict, balance_end: float | None = None) -> dict:
    return {"income": round(b["income"], 2), "expense": round(b["expense"], 2),
            "net": round(b["income"] - b["expense"], 2), "technical": round(b["technical"], 2),
            "opening": round(b["opening"], 2), "transfers": round(b["transfers"], 2),
            "change": round(b["income"] - b["expense"] + b["technical"] + b["opening"] + b["transfers"], 2),
            "count": b["count"], "balance_end": None if balance_end is None else round(balance_end, 2) + 0.0,
            "by_category": {k: round(v, 2) for k, v in sorted(b["by_category"].items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.005}}


def _filter(es: list[ledger.Entry], account: str | None) -> list[ledger.Entry]:
    if not account or account == "all":
        return es
    return [e for e in es if e.account == account]


def dashboard(account: str | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    es = _filter(ledger.entries(), account)
    accounts = sorted({e.account for e in ledger.entries() if e.account})
    months: dict[str, dict] = defaultdict(_bucket)
    running = 0.0
    month_end_balance: dict[str, float] = {}
    for e in es:
        m = e.date[:7]
        _add(months[m], e)
        running += e.amount
        month_end_balance[m] = running
    first = min(months) if months else today.strftime("%Y-%m")
    out_months = []
    y, mo = int(first[:4]), int(first[5:7])
    bal = 0.0
    while (y, mo) <= (today.year, today.month):
        key = f"{y:04d}-{mo:02d}"
        bal = month_end_balance.get(key, bal)
        out_months.append({"month": key, **_fin(months.get(key, _bucket()), bal)})
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    cats_in = sorted({c for m in out_months for c in m["by_category"] if c.startswith("+")})
    cats_out = sorted({c for m in out_months for c in m["by_category"] if c.startswith("−")})
    total = _bucket()
    for e in es:
        _add(total, e)
    acc_bal = defaultdict(float)
    for e in ledger.entries():
        acc_bal[e.account] += e.amount
    unalloc = [e for e in es if e.article == "unallocated"]
    return {
        "source": ledger.source(), "refreshed_at": db.kv_get("mirror_refreshed_at"),
        "today": today.isoformat(), "account": account or "all", "accounts": accounts,
        "balances": [{"account": a, "balance": round(v, 2) + 0.0} for a, v in sorted(acc_bal.items()) if a],
        "balance_now": round(sum(e.amount for e in es), 2) + 0.0,
        "totals": _fin(total),
        "categories": {"income": cats_in, "expense": cats_out},
        "months": out_months,
        "current_month": month_detail(today.strftime("%Y-%m"), account, es=es),
        "unallocated": [{"date": e.date, "amount": e.amount, "counterparty": e.counterparty, "description": e.description[:200],
                         "ext_id": e.ext_id} for e in unalloc[-50:]],
        "last_sync": db.kv_get("mono_last_sync"),
    }


def month_detail(month: str, account: str | None = None, es: list[ledger.Entry] | None = None) -> dict:
    es = es if es is not None else _filter(ledger.entries(), account)
    y, m = int(month[:4]), int(month[5:7])
    ndays = calendar.monthrange(y, m)[1]
    first = f"{month}-01"
    opening = sum(e.amount for e in es if e.date < first)
    days = {f"{month}-{d:02d}": _bucket() for d in range(1, ndays + 1)}
    ops = defaultdict(list)
    for e in es:
        if e.date[:7] == month:
            _add(days[e.date], e)
            ops[e.date].append({"time": e.ts[11:16], "amount": round(e.amount, 2), "category": e.category or (
                "Переказ між рахунками" if e.kind == "transfer" else "Початковий залишок" if e.kind == "opening" else ""),
                "counterparty": e.counterparty, "description": e.description[:180], "account": e.account, "kind": e.kind})
    bal = opening
    out = []
    for d in sorted(days):
        bal += sum(o["amount"] for o in ops.get(d, []))
        out.append({"date": d, **_fin(days[d], bal), "operations": ops.get(d, [])})
    tot = _bucket()
    for e in es:
        if e.date[:7] == month:
            _add(tot, e)
    return {"month": month, "opening": round(opening, 2), "days": out, "totals": _fin(tot, bal)}


# ------------------------------------------------------------------ показники
def period_facts(p: Period, es: list[ledger.Entry] | None = None) -> dict:
    es = es if es is not None else ledger.entries()
    s, e_ = p.start.isoformat(), p.end.isoformat()
    by_article = defaultdict(float)
    unalloc_in = unalloc_out = 0.0
    monthly_in = defaultdict(float)
    monthly_out = defaultdict(float)
    dues_payers = set()
    aid_count = 0
    for e in es:
        if not (s <= e.date <= e_):
            continue
        side = _side(e)
        if side is None:
            continue
        v = _val(e, side)
        if e.article == "unallocated":
            if side == "income":
                unalloc_in += v
            else:
                unalloc_out += v
        else:
            by_article[e.article] += v
        (monthly_in if side == "income" else monthly_out)[e.date[:7]] += v
        if e.article in A.DUES_KEYS and e.amount > 0 and len(e.counterparty) > 3 and "ОНЕУ" not in e.counterparty:
            dues_payers.add(e.counterparty.strip().upper())
        if e.article == "2.11" and e.amount < 0:
            aid_count += 1
    opening = ledger.balance_at(s, es)
    closing = ledger.balance_at(p.next_start.isoformat(), es)
    income = sum(v for k, v in by_article.items() if SIDE.get(k) == "income") + unalloc_in
    expense = sum(v for k, v in by_article.items() if SIDE.get(k) == "expense") + unalloc_out
    return {"period": p.key, "label": p.label, "start": s, "end": e_, "opening": round(opening, 2), "closing": round(closing, 2),
            "by_article": {k: round(v, 2) for k, v in by_article.items()}, "unallocated_income": round(unalloc_in, 2),
            "unallocated_expense": round(unalloc_out, 2), "income": round(income, 2), "expense": round(expense, 2),
            "monthly_income": dict(monthly_in), "monthly_expense": dict(monthly_out),
            "individual_dues_payers": len(dues_payers), "material_aid_payments": aid_count}


def _ratio(a: float, b: float) -> float | None:
    return None if not b else a / b


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def indicators(p: Period, plan: dict | None = None, members: dict | None = None, today: date | None = None) -> dict:
    """Розрахунок формул управління фінансами громадської (профспілкової) організації."""
    today = today or date.today()
    es = ledger.entries()
    f = period_facts(p, es)
    prev = period_facts(p.prev(), es)
    yoy = period_facts(Period(p.half, p.year - 1), es)
    inc, exp = f["income"], f["expense"]
    art = f["by_article"]
    dues = art.get("1.01", 0) + art.get("1.01-a", 0)
    program = sum(art.get(a.key, 0) for a in A.EXPENSE if a.program)
    admin = exp - program - f["unallocated_expense"]
    # ефективна тривалість періоду для середньомісячних величин
    end = min(p.end, today)
    months_elapsed = max(1.0, ((end - p.start).days + 1) / 30.4375)
    monthly_exp = exp / months_elapsed if exp else 0.0
    shares = [v / inc for k, v in art.items() if SIDE.get(k) == "income" and inc > 0 and v > 0]
    hhi = sum(s * s for s in shares) if shares else None
    mi = [f["monthly_income"].get(m, 0.0) for m in _months(p, today)]
    cv = (statistics.pstdev(mi) / statistics.mean(mi)) if len(mi) > 1 and statistics.mean(mi) > 0 else None
    bank = sum(e.amount for e in es if p.start.isoformat() <= e.date <= p.end.isoformat() and e.category == A.CATEGORY_BANK)
    total_members = (members or {}).get("total") or 0
    paid_members = (members or {}).get("paid") or 0

    K = []

    def add(key, name, value, formula, fmt="pct", norm=None, status=None, note=""):
        K.append({"key": key, "name": name, "value": None if value is None else round(value, 4), "formula": formula,
                  "format": fmt, "norm": norm, "status": status, "note": note})

    cov = _ratio(inc, exp)
    add("coverage", "Коефіцієнт покриття витрат доходами", cov, "Кп = Доходи / Витрати", "x", "≥ 1,0",
        None if cov is None else ("ok" if cov >= 1 else "warn" if cov >= 0.85 else "bad"))
    add("surplus", "Профіцит (+) / дефіцит (−) бюджету", inc - exp, "С = Доходи − Витрати", "uah", "≥ 0",
        "ok" if inc - exp >= 0 else "warn")
    sr = _ratio(inc - exp, inc)
    add("saving_rate", "Норма збереження коштів", sr, "Нз = (Д − В) / Д", "pct", "0–20%")
    dd = _ratio(dues, inc)
    add("dues_dependency", "Залежність від членських внесків", dd, "Кв = Членські внески / Доходи", "pct", "40–80%",
        None if dd is None else ("ok" if 0.4 <= dd <= 0.8 else "warn"),
        "Висока частка робить бюджет стійким до разових надходжень, низька — залежним від сторонніх джерел.")
    add("hhi", "Концентрація джерел доходу (індекс Герфіндаля–Гіршмана)", hhi, "HHI = Σ sᵢ², sᵢ — частка статті в доходах",
        "x", "< 0,5", None if hhi is None else ("ok" if hhi < 0.5 else "warn"),
        "1 − HHI показує диверсифікацію доходів.")
    per = _ratio(program, exp)
    add("program_ratio", "Частка статутних (програмних) витрат", per,
        "Кс = (2.01+2.02+2.03+2.04+2.05+2.11) / Витрати", "pct", "≥ 65%",
        None if per is None else ("ok" if per >= 0.65 else "warn"),
        "Орієнтир міжнародної практики НКО; для профспілки — витрати на захист і підтримку членів.")
    ar = _ratio(admin, exp)
    add("admin_ratio", "Частка адміністративно-господарських витрат", ar,
        "Ка = (2.06+2.07+2.08+2.09+2.10+2.12) / Витрати", "pct", "≤ 35%",
        None if ar is None else ("ok" if ar <= 0.35 else "warn"))
    add("bank_share", "Частка банківського обслуговування у витратах", _ratio(-bank, exp), "Кб = Банківські витрати / Витрати",
        "pct", "≤ 5%", None if not exp else ("ok" if -bank / exp <= 0.05 else "warn"))
    reserve = _ratio(f["closing"], monthly_exp)
    add("reserve_months", "Резерв ліквідності (місяців витрат)", reserve, "Рл = Залишок / Середньомісячні витрати", "months",
        "3–6 міс.", None if reserve is None else ("ok" if reserve >= 3 else "warn" if reserve >= 1 else "bad"))
    net_month = (inc - exp) / months_elapsed
    runway = (f["closing"] / -net_month) if net_month < 0 else None
    add("runway", "Запас фінансової міцності при поточному дефіциті", runway, "Т = Залишок / |середньомісячне сальдо|",
        "months", "—", None if runway is None else ("ok" if runway > 12 else "warn"),
        "Розраховується лише за від'ємного сальдо.")
    add("cv_income", "Нерівномірність надходжень (коефіцієнт варіації)", cv, "V = σ(місячні доходи) / μ", "pct", "≤ 50%",
        None if cv is None else ("ok" if cv <= 0.5 else "warn"))
    g_inc = _ratio(inc - yoy["income"], yoy["income"])
    g_exp = _ratio(exp - yoy["expense"], yoy["expense"])
    add("growth_income", "Темп зміни доходів до аналогічного півріччя", g_inc, "Тд = (Дₜ − Дₜ₋₁) / Дₜ₋₁", "pct")
    add("growth_expense", "Темп зміни витрат до аналогічного півріччя", g_exp, "Тв = (Вₜ − Вₜ₋₁) / Вₜ₋₁", "pct")
    add("chain_income", "Ланцюговий темп доходів (до попереднього півріччя)", _ratio(inc - prev["income"], prev["income"]),
        "Тл = (Дₜ − Дₜ₋₁) / Дₜ₋₁", "pct")
    if total_members:
        add("dues_rate", "Рівень сплати внесків", _ratio(paid_members, total_members),
            "Рс = Члени, що сплатили / Загальна кількість членів", "pct", "≥ 90%",
            "ok" if paid_members / total_members >= 0.9 else "warn")
        add("dues_per_member", "Внески на одного члена за період", dues / total_members, "Вч = Внески / Кількість членів", "uah")
    if f["material_aid_payments"]:
        add("avg_aid", "Середній розмір матеріальної допомоги", art.get("2.11", 0) / f["material_aid_payments"],
            "Мд = Матеріальна допомога / Кількість виплат", "uah")
    if plan:
        pi = sum(v for k, v in plan.items() if SIDE.get(k) == "income")
        pe = sum(v for k, v in plan.items() if SIDE.get(k) == "expense")
        ei = _ratio(inc, pi)
        ee = _ratio(exp, pe)
        add("exec_income", "Виконання кошторису за доходами", ei, "Вд = Факт доходів / План доходів", "pct", "90–110%",
            None if ei is None else ("ok" if 0.9 <= ei <= 1.1 else "warn"))
        add("exec_expense", "Виконання кошторису за витратами", ee, "Вв = Факт витрат / План витрат", "pct", "≤ 100%",
            None if ee is None else ("ok" if ee <= 1.0 else "bad" if ee > 1.1 else "warn"))
    deviations = []
    if plan:
        for a in A.ALL:
            pv, fv = plan.get(a.key, 0.0) or 0.0, art.get(a.key, 0.0)
            if pv or fv:
                d = fv - pv
                rel = _ratio(d, pv)
                deviations.append({"article": a.key, "code": a.code, "title": a.title_kosht, "plan": round(pv, 2), "fact": round(fv, 2),
                                   "abs": round(d, 2), "rel": None if rel is None else round(rel, 4),
                                   "flag": bool(rel is not None and abs(rel) > 0.1 and abs(d) > 500) or (not pv and abs(fv) > 500)})
    risks = compliance_risks(p, es)
    return {"period": p.key, "label": p.label, "facts": f, "previous": {"label": p.prev().label, "income": prev["income"],
            "expense": prev["expense"]}, "indicators": K, "deviations": deviations, "risks": risks,
            "structure": {"income": {A.BY_KEY[k].title_kosht: v for k, v in art.items() if SIDE.get(k) == "income"},
                          "expense": {A.BY_KEY[k].title_kosht: v for k, v in art.items() if SIDE.get(k) == "expense"}}}


def _months(p: Period, today: date) -> list[str]:
    out = []
    d = p.start
    while d <= min(p.end, today):
        out.append(d.strftime("%Y-%m"))
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def _g(v: float) -> str:
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def compliance_risks(p: Period, es: list[ledger.Entry]) -> list[dict]:
    """Ознаки ризиків для статусу неприбутковості (п. 133.4 ПКУ) та якості обліку."""
    s, e_ = p.start.isoformat(), p.end.isoformat()
    risks = []
    services = [e for e in es if s <= e.date <= e_ and e.amount > 0 and "послуг" in (e.description or "").lower()]
    if services:
        risks.append({"level": "warn", "title": "Надходження з призначенням «за послуги»",
                      "detail": f"{len(services)} оп. на {_g(sum(e.amount for e in services))} грн. Неприбуткова організація "
                                "не може отримувати дохід від комерційної діяльності поза статутом (п. 133.4.1 ПКУ) — уточніть підставу "
                                "та за потреби оформіть як цільовий внесок."})
    un = [e for e in es if s <= e.date <= e_ and e.article == "unallocated"]
    if un:
        risks.append({"level": "warn", "title": "Нерозподілені операції",
                      "detail": f"{len(un)} оп. на {_g(sum(abs(e.amount) for e in un))} грн без статті кошторису — "
                                "призначте категорію у VNESOK до складання Звіту."})
    other = [e for e in es if s <= e.date <= e_ and e.article in ("2.12",)]
    if other:
        risks.append({"level": "info", "title": "Витрати за статтею «Інші витрати»",
                      "detail": f"{len(other)} оп. на {_g(sum(-e.amount for e in other))} грн — перевірте, що це статутні цілі."})
    cash_adv = [e for e in es if s <= e.date <= e_ and e.amount < 0 and "під звіт" in (e.description or "").lower()]
    if cash_adv:
        risks.append({"level": "info", "title": "Видачі під звіт",
                      "detail": f"{len(cash_adv)} оп. на {_g(sum(-e.amount for e in cash_adv))} грн — переконайтеся, що є авансові звіти "
                                "(рахунок 372) і повернення невикористаних залишків."})
    return risks


def forecast_plan(p: Period, today: date | None = None) -> dict:
    """Пропозиція планових сум для Кошторису: середнє за аналогічні півріччя та останнє
    завершене півріччя з урахуванням тренду; округлення до 10 грн."""
    today = today or date.today()
    es = ledger.entries()
    same = [period_facts(Period(p.half, p.year - k), es)["by_article"] for k in (1, 2)]
    last = period_facts(p.prev(), es)
    last_complete = last["end"] < today.isoformat()
    out = {}
    for a in A.ALL:
        vals = [s.get(a.key, 0.0) for s in same if s]
        base = statistics.mean(vals) if vals else 0.0
        recent = last["by_article"].get(a.key, 0.0)
        if not last_complete:
            # незавершене півріччя — масштабуємо до повного
            elapsed = max(1, (today - date.fromisoformat(last["start"])).days)
            recent = recent * 182.5 / elapsed
        v = 0.5 * base + 0.5 * recent if vals else recent
        v = max(0.0, v)
        out[a.key] = float(math.ceil(v / 10.0) * 10) if v else 0.0
    return out
