"""Облік сплати членських внесків кожним членом і заборгованість («Борг»).

Джерело — банківські операції VNESOK за статтями членських внесків (1.01, 1.01-а):

* **особисті платежі** зіставляються з членом реєстру за ПІБ платника або за ПІБ у призначенні платежу
  (батьки, одногрупники платять «за» члена — тоді береться ім'я з призначення, навіть у родовому відмінку);
  неоднозначні й нерозпізнані платежі Головний бухгалтер призначає вручну;
* **відрахування зі стипендії** (перерахування ОНЕУ «… із соц. стип. за 01.24 …») не мають розбивки за
  особами: місяць вважається сплаченим для членів, яким позначено спосіб сплати «через стипендію»,
  якщо за цей місяць надійшло перерахування ОНЕУ.

Платіж покриває round(сума / внесок) місяців: названі в призначенні («за грудень», «вересень–лютий»), інакше —
найстаріші несплачені місяці від початку обліку, далі поточний і наступні (передоплата).

* **підписка monobank** (з 25.11.2026, profBOT): кожне успішне щомісячне списання бот передає сюди (таблиця
  dues_charges) — воно покриває місяць списання. На рахунок еквайринг надходить загальними сумами відшкодування
  за мінусом комісії, тож такі надходження не зіставляються з особами (налаштування «acquiring_pattern») і не
  потрапляють у «нерозпізнані».

Розмір внеску може змінюватися: історія («fee_history») зберігає, з якого місяця діє новий розмір, тож платежі за
попередні місяці рахуються за тодішнім розміром (зміна 20 → 40 грн не перетворює старі оплати на борг).

Борг = кількість місяців від початку обліку до поточного місяця включно, за які внесок не надійшов
(поточний місяць теж: «Немає» лише тоді, коли поточний місяць уже оплачено). Якщо банківські дані
ще не охоплюють поточний місяць, борг рахується станом на дату останніх даних банку.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import date

from . import articles as A, db, ledger

MONTH_STEMS = {
    1: ("січ", "январ", "янв"), 2: ("лют", "феврал", "фев"), 3: ("берез", "март"), 4: ("квіт", "квiт", "апрел"),
    5: ("трав", "мая", "май"), 6: ("черв", "июн"), 7: ("лип", "июл"), 8: ("серп", "август"),
    9: ("верес", "сентяб"), 10: ("жовт", "октяб"), 11: ("листоп", "ноябр"), 12: ("груд", "декабр"),
}
MONTH_NOM = ["", "січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень",
             "жовтень", "листопад", "грудень"]

DEFAULTS = {
    "fee": 20.0,                 # грн на місяць
    "since": None,               # "РРРР-ММ" — початок обліку боргу (за замовчуванням — вересень навчального року першого запуску)
    "expel_months": 3,           # з якого боргу формується справа про виключення
    "auto_expel": True,          # формувати й надсилати документи автоматично
    "mass_limit": 10,            # якщо за один прохід нових справ більше — надсилання утримується до підтвердження
    "notice_days": 14,           # строк для погашення в попередженні
    # Статут ППОНУ (2020): п. 18 — виключення за несплату внесків без поважних причин протягом 3 місяців; п. 19 — розгляд
    # у присутності члена, не менше 2/3 голосів присутніх; п. 20 — оскарження протягом місяця до вищого органу
    "statute_basis": "пунктів 18–19 Статуту Профспілки працівників освіти і науки України",
    "debt_w": [0.05, 0.25, 0.8],  # імовірність виходу/виключення боржника: 1 міс., 2 міс., 3+ міс. (для ризик-аналітики)
    "fee_history": [],           # [{"from": "РРРР-ММ", "fee": новий, "prev": попередній}] — заповнюється при зміні «fee»
    # надходження еквайрингу (підписка monobank): не зіставляються з особами — внески враховуються за списаннями з profBOT
    "acquiring_pattern": r"еквайр|acquir|відшкодуван|інтернет-платеж|monobank\s*pay|plata by mono|оплат[аи] карт",
}
METHODS = {"auto": "Визначати автоматично", "individual": "Особисто (банк)", "stipend": "Через стипендію (ОНЕУ)",
           "subscription": "Підписка monobank (profBOT)", "exempt": "Звільнений від сплати"}

_lock = threading.Lock()
_cache: dict = {}


# ------------------------------------------------------------------ налаштування
def settings() -> dict:
    s = dict(DEFAULTS)
    s.update(db.kv_get("dues_settings") or {})
    if not s.get("since"):
        t = date.today()
        y = t.year if t.month >= 9 else t.year - 1
        s["since"] = f"{y}-09"
        db.kv_set("dues_settings", {**(db.kv_get("dues_settings") or {}), "since": s["since"]})
    return s


def set_settings(changes: dict, actor: str) -> dict:
    cur = dict(db.kv_get("dues_settings") or {})
    old_fee = float(settings()["fee"])
    for k, v in changes.items():
        if k not in DEFAULTS or k == "fee_history":
            continue
        if k == "fee":
            v = float(str(v).replace(",", "."))
            if v <= 0:
                raise ValueError("Розмір внеску має бути більшим за нуль")
            if abs(v - old_fee) > 0.004:
                # новий розмір діє з місяця fee_from (за замовчуванням — поточного); попередні місяці — за старим
                frm = str(changes.get("fee_from") or "")[:7] or ym_key(ym(date.today().year, date.today().month))
                if not re.fullmatch(r"\d{4}-\d{2}", frm):
                    raise ValueError("Місяць нового розміру внеску — у форматі РРРР-ММ")
                hist = [h for h in (cur.get("fee_history") or []) if h.get("from") != frm]
                hist.append({"from": frm, "fee": v, "prev": old_fee, "set_by": actor, "set_at": db.now_iso()})
                cur["fee_history"] = sorted(hist, key=lambda h: h["from"])
        elif k == "acquiring_pattern":
            v = str(v or "").strip()[:300]
            try:
                re.compile(v)
            except re.error as e:
                raise ValueError(f"Шаблон еквайрингу: {e}") from e
        elif k in ("expel_months", "mass_limit", "notice_days"):
            v = int(v)
            if v < (1 if k != "mass_limit" else 0):
                raise ValueError("Неприпустиме значення")
        elif k == "auto_expel":
            v = bool(v) and str(v).lower() not in ("0", "false", "ні")
        elif k == "since":
            v = str(v)[:7]
            if not re.fullmatch(r"\d{4}-\d{2}", v):
                raise ValueError("Початок обліку — у форматі РРРР-ММ")
        elif k == "debt_w":
            v = [max(0.0, min(1.0, float(x))) for x in v][:3]
            if len(v) != 3:
                raise ValueError("Потрібно три значення")
        elif k == "statute_basis":
            v = str(v or "").strip()[:300]
        cur[k] = v
    db.kv_set("dues_settings", cur)
    db.audit(actor, "dues_settings", "dues", changes)
    invalidate()
    return settings()


# ------------------------------------------------------------------ місяці
def ym(y: int, m: int) -> int:
    return y * 12 + (m - 1)


def ym_of(iso: str) -> int:
    return ym(int(iso[:4]), int(iso[5:7]))


def ym_key(v: int) -> str:
    return f"{v // 12}-{v % 12 + 1:02d}"


def ym_label(v: int) -> str:
    return f"{MONTH_NOM[v % 12 + 1]} {v // 12}"


def fee_at(st: dict, v: int) -> float:
    """Розмір внеску для місяця v (з урахуванням історії змін)."""
    hist = sorted(st.get("fee_history") or [], key=lambda h: h["from"])
    if not hist:
        return float(st["fee"])
    if v < ym_of(hist[0]["from"] + "-01"):
        return float(hist[0].get("prev") or st["fee"])
    fee = float(hist[0]["fee"])
    for h in hist:
        if ym_of(h["from"] + "-01") <= v:
            fee = float(h["fee"])
    return fee


def plural_months(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        w = "місяць"
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        w = "місяці"
    else:
        w = "місяців"
    return f"{n} {w}"


def category(n: int | None, reliable: bool = True) -> dict:
    if n is None:
        return {"key": "na", "label": "—", "color": "grey"}
    if n <= 0:
        return {"key": "none", "label": "Немає", "color": "green"}
    return {"key": "3+" if n >= 3 else str(n), "label": plural_months(n) + ("" if reliable else " ?"),
            "color": "red" if n >= 3 else "yellow"}


# ------------------------------------------------------------------ імена
_LAT = str.maketrans({"i": "і", "a": "а", "o": "о", "e": "е", "c": "с", "p": "р", "x": "х", "y": "у", "k": "к",
                      "m": "м", "t": "т", "h": "н", "b": "в"})
_SKEL = str.maketrans({"ї": "і", "и": "і", "ы": "і", "й": "і", "є": "е", "э": "е", "ё": "е", "ґ": "г", "ъ": "", "ь": ""})
PATRONYMIC = re.compile(r"(ович|евич|євич|йович|івна|ївна|овна|евна|ична|інична|оглы|кизи)$")


def norm(s: str) -> str:
    s = (s or "").lower().translate(_LAT)
    s = re.sub(r"[’'`ʼ\"]", "", s)
    return re.sub(r"[^0-9а-яіїєґё]+", " ", s).strip()


def tokens(s: str) -> list[str]:
    return [t.translate(_SKEL) for t in norm(s).split() if len(t) >= 2]


def _tok_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    n = min(len(a), len(b))
    if n < 3:
        return False
    k = 0
    while k < n and a[k] == b[k]:
        k += 1
    # відмінки: «Вікторія/Вікторії», «Чебанова/Чебанову», «Анна/Анну», «Яна/Яни»
    if n >= 6:
        return k >= n - 2
    if n >= 4:
        return k >= max(3, n - 1)
    return k >= 2 and abs(len(a) - len(b)) <= 1


def name_keys(full_name: str) -> list[str]:
    """Значущі частини ПІБ для зіставлення (без по батькові)."""
    raw = [t for t in norm(full_name).split() if len(t) >= 2]
    if len(raw) >= 3:                       # по батькові — останнє слово з таким закінченням (прізвище «Гаврилович» лишається)
        for i in range(len(raw) - 1, 0, -1):
            if PATRONYMIC.search(raw[i]):
                raw.pop(i)
                break
    return [t.translate(_SKEL) for t in raw][:3]


def _matches(keys: list[str], text_tokens: list[str]) -> bool:
    if len(keys) < 2:
        return False
    hit = 0
    for k in keys:
        if any(_tok_eq(k, t) for t in text_tokens):
            hit += 1
    return hit >= 2 and hit >= min(len(keys), 2)


# ------------------------------------------------------------------ платежі
_MM_YY = re.compile(r"\bза\s*(\d{1,2})[./](\d{2,4})")


def _months_in(text: str, paid: str) -> list[int]:
    """Місяці, названі в призначенні платежу (рік — найближчий до дати платежу). «вересень–лютий», «з вересня по
    лютий» — діапазон; «грудень та січень» — перелік; «за 01.24» — місяць і рік."""
    raw = (text or "").lower().translate(_LAT)
    p = ym_of(paid)
    out: list[int] = []
    for m_, y_ in _MM_YY.findall(raw):
        m, y = int(m_), int(y_)
        if 1 <= m <= 12:
            out.append(ym(y + 2000 if y < 100 else y, m))
    if out:
        return sorted(set(out))
    found: list[tuple[int, int, int]] = []          # (початок, кінець, місяць)
    for w in re.finditer(r"[а-яіїєґё]+", raw):
        word = w.group(0)
        for m, stems in MONTH_STEMS.items():
            if any(word.startswith(st) for st in stems) and not (m == 5 and word in ("май", "мая") and len(found) == 0 and False):
                found.append((w.start(), w.end(), m))
                break
    if not found:
        return []

    def near(m: int) -> int:
        return min((ym(y, m) for y in (p // 12 - 1, p // 12, p // 12 + 1)), key=lambda v: abs(v - p))
    res: set[int] = set()
    i = 0
    while i < len(found):
        if i + 1 < len(found) and re.fullmatch(r"\s*([-–—]|по|до)\s*", raw[found[i][1]:found[i + 1][0]]):
            a, b = near(found[i][2]), near(found[i + 1][2])
            if b < a:
                b += 12
            if 0 <= b - a <= 11:
                res.update(range(a, b + 1))
                i += 2
                continue
        res.add(near(found[i][2]))
        i += 1
    return sorted(res)


def _is_acquiring(e, pattern: str) -> bool:
    if not pattern:
        return False
    text = f"{e.counterparty} {e.description}".lower()
    try:
        return bool(re.search(pattern, text))
    except re.error:
        return False


def _is_stipend(e) -> bool:
    cp, ds = norm(e.counterparty), norm(e.description)
    return ("стип" in ds) or cp in ("онеу",) or ("економічн" in cp and "університет" in cp and "одес" in cp)


def _sig() -> tuple:
    a = db.q1("SELECT COUNT(*) n, MAX(ts) t FROM staging")
    b = db.q1("SELECT COUNT(*) n, MAX(date) t FROM mirror")
    c = db.q1("SELECT COUNT(*) n, MAX(updated_at) t FROM members")
    d = db.q1("SELECT COUNT(*) n, MAX(updated_at) t FROM dues_assign")
    s = db.q1("SELECT COUNT(*) n, MAX(created_at) t FROM dues_charges")
    return (tuple(a), tuple(b), tuple(c), tuple(d), tuple(s), json.dumps(db.kv_get("dues_settings") or {}, sort_keys=True),
            json.dumps(db.kv_get("category_map") or {}, sort_keys=True), date.today().isoformat())


def invalidate() -> None:
    with _lock:
        _cache.clear()


def compute(today: date | None = None, es: list | None = None) -> dict:
    """Борг кожного чинного члена та зведення за профбюро (з кешем до зміни даних)."""
    sig = _sig() if today is None and es is None else None
    with _lock:
        if sig is not None and _cache.get("sig") == sig:
            return _cache["res"]
    res = _compute(today or date.today(), es if es is not None else ledger.entries())
    if sig is not None:
        with _lock:
            _cache.update(sig=sig, res=res)
    return res


def _compute(today: date, es: list) -> dict:
    from . import vault
    st = settings()
    fee = float(st["fee"])
    since = ym_of(st["since"] + "-01")
    dated = [e for e in es if e.kind != "opening"]
    if dated:
        first_data, last_data = min(e.date for e in dated), max(e.date for e in dated)
    else:
        first_data = last_data = None
    cur = ym(today.year, today.month)
    eval_m = min(cur, ym_of(last_data)) if last_data else cur
    stale = bool(last_data) and ym_of(last_data) < cur
    dues = [e for e in es if e.article in A.DUES_KEYS and e.amount > 0]

    mem = []
    for r in db.q("SELECT m.id, m.ext_id, m.full_name, m.bureau_id, m.course, m.grp, m.joined_on, m.left_on, m.pay_method, m.pay_note, "
                  "m.pay_hint, m.status FROM members m"):
        d = dict(r)
        d["name"] = vault.member_name(r)
        d["keys"] = name_keys(d["name"])
        mem.append(d)
    by_id = {m["id"]: m for m in mem}
    assign = {r["ext_id"]: r["member_id"] for r in db.q("SELECT ext_id, member_id FROM dues_assign")}

    subs: dict[str, list] = {}
    for r in db.q("SELECT member_ext, sub_id, amount, charged_at FROM dues_charges WHERE status='success' ORDER BY charged_at"):
        subs.setdefault(r["member_ext"], []).append(dict(r))
    acq_pattern = st.get("acquiring_pattern") or ""

    stipend_months: set[int] = set()
    pays: dict[int, list] = {}
    unmatched, ambiguous, pooled = [], [], []
    for e in dues:
        if e.ext_id in assign:
            mid = assign[e.ext_id]
            if mid is None or mid == 0:          # позначено «не внесок члена» (ігнорувати)
                continue
            if mid in by_id:
                pays.setdefault(mid, []).append((e, "manual"))
                continue
        if _is_stipend(e):
            ms = _months_in(e.description, e.date) or [ym_of(e.date) - 1]
            stipend_months.update(ms)
            continue
        if _is_acquiring(e, acq_pattern):            # відшкодування еквайрингу — сума підписок кількох членів
            pooled.append({"ext_id": e.ext_id, "date": e.date, "amount": round(e.amount, 2), "payer": e.counterparty})
            continue
        dt, ct = tokens(e.description), tokens(e.counterparty)
        hit_d = [m for m in mem if _matches(m["keys"], dt)]
        hit_c = [m for m in mem if _matches(m["keys"], ct)]
        hits = hit_d if len(hit_d) == 1 else (hit_c if len(hit_c) == 1 and not hit_d else (hit_d or hit_c))
        if len(hits) == 1:
            pays.setdefault(hits[0]["id"], []).append((e, "purpose" if hit_d else "payer"))
        else:
            item = {"ext_id": e.ext_id, "date": e.date, "amount": round(e.amount, 2), "payer": e.counterparty,
                    "purpose": e.description, "candidates": [{"id": m["id"], "name": m["name"]} for m in hits[:6]]}
            (ambiguous if hits else unmatched).append(item)

    out: dict[int, dict] = {}
    for m in mem:
        if m["left_on"] or (m["status"] and m["status"] != "member"):
            continue
        plist = sorted(pays.get(m["id"], []), key=lambda x: x[0].ts)
        slist = subs.get(m["ext_id"] or "", [])
        method_set = (m["pay_method"] or "auto")
        hint = m.get("pay_hint") if method_set == "auto" else None   # SPILKA: прив'язана заява про відрахування зі стипендії
        joined = ym_of(m["joined_on"]) if m["joined_on"] else None
        start = max(since, joined) if joined is not None else since
        method = method_set if method_set != "auto" else ("subscription" if slist else (hint or ("individual" if plist else "unknown")))
        covered: set[int] = set()
        paid_total = 0.0
        if method == "stipend":
            st_cov = {v for v in stipend_months if v >= start}
            covered |= st_cov
            paid_total += sum(fee_at(st, v) for v in st_cov)
        for ch in slist:                             # кожне успішне списання підписки — один місяць
            v = max(ym_of(ch["charged_at"][:10]), start)
            while v in covered:
                v += 1
            covered.add(v)
            paid_total += float(ch["amount"])
        for e, _src in plist:
            paid_total += e.amount
            fee_p = fee_at(st, ym_of(e.date))
            n = int(round(e.amount / fee_p)) if e.amount >= fee_p * 0.5 else 0
            if n <= 0:
                continue
            named = _months_in(e.description, e.date)
            pm = ym_of(e.date)
            if named:
                seq = list(named)
                v = max(named) + 1
                while len(seq) < n:
                    seq.append(v)
                    v += 1
                covered |= set(seq[:n])
                continue
            v = start if pm >= start else pm
            k = 0
            while k < n:
                if v not in covered:
                    covered.add(v)
                    k += 1
                v += 1
        if method == "exempt":
            debt_list: list[int] = []
        else:
            debt_list = [v for v in range(start, eval_m + 1) if v not in covered]
        paid_until = max(covered) if covered else None
        reliable = method in ("individual", "stipend", "exempt", "subscription") or (joined is not None and joined >= since)
        n_debt = len(debt_list)
        last = plist[-1][0] if plist else None
        last_sub = slist[-1] if slist else None
        if last_sub and (not last or last_sub["charged_at"][:10] >= last.date):
            last = None
            last_payment = {"date": last_sub["charged_at"][:10], "amount": round(float(last_sub["amount"]), 2)}
        else:
            last_payment = {"date": last.date, "amount": round(last.amount, 2)} if last else None
        plist_view = [{"date": p.date, "amount": round(p.amount, 2), "payer": p.counterparty, "purpose": p.description,
                       "ext_id": p.ext_id, "match": src} for p, src in plist]
        plist_view += [{"date": ch["charged_at"][:10], "amount": round(float(ch["amount"]), 2), "payer": "monobank (підписка)",
                        "purpose": "Членський внесок — щомісячне списання (profBOT)", "ext_id": f"sub:{ch['sub_id']}",
                        "match": "subscription"} for ch in slist]
        plist_view.sort(key=lambda x: x["date"])
        out[m["id"]] = {
            "member_id": m["id"], "bureau_id": m["bureau_id"], "method": method, "method_set": method_set, "method_hint": hint,
            "start": ym_key(start), "paid_until": ym_key(paid_until) if paid_until is not None else None,
            "debt_months": n_debt, "debt_list": [ym_key(x) for x in debt_list],
            "debt_amount": round(sum(fee_at(st, x) for x in debt_list), 2), "paid_total": round(paid_total, 2),
            "reliable": reliable, **{"category": category(n_debt, reliable)},
            "exempt": method == "exempt",
            "last_payment": last_payment,
            "payments": plist_view[-24:],
        }
    byb: dict = {}
    for d in out.values():
        b = byb.setdefault(d["bureau_id"], {"members": 0, "none": 0, "1": 0, "2": 0, "3+": 0, "amount": 0.0, "unreliable": 0})
        b["members"] += 1
        k = d["category"]["key"]
        b[k if k in ("none", "1", "2", "3+") else "none"] += 1
        b["amount"] = round(b["amount"] + d["debt_amount"], 2)
        if not d["reliable"]:
            b["unreliable"] += 1
    tot = {"members": len(out), **{k: sum(b[k] for b in byb.values()) for k in ("none", "1", "2", "3+", "unreliable")},
           "amount": round(sum(b["amount"] for b in byb.values()), 2)}
    return {"as_of": last_data, "first_data": first_data, "eval_month": ym_key(eval_m), "eval_label": ym_label(eval_m),
            "current_month": ym_key(cur), "stale": stale, "fee": fee, "since": ym_key(since), "settings": st,
            "members": out, "by_bureau": byb, "totals": tot, "stipend_months": sorted(ym_key(x) for x in stipend_months),
            "fee_now": fee_at(st, cur), "acquiring": sorted(pooled, key=lambda x: x["date"], reverse=True)[:100],
            "unmatched": sorted(unmatched, key=lambda x: x["date"], reverse=True),
            "ambiguous": sorted(ambiguous, key=lambda x: x["date"], reverse=True)}


# ------------------------------------------------------------------ ручні дії Головного бухгалтера
def assign(ext_id: str, member_id: int | None, actor: str) -> None:
    """Призначити платіж члену (member_id) або позначити «не внесок члена» (None)."""
    if member_id is not None and not db.q1("SELECT id FROM members WHERE id=?", member_id):
        raise KeyError("Члена не знайдено")
    db.ex("INSERT INTO dues_assign(ext_id, member_id, updated_at, updated_by) VALUES(?,?,?,?) "
          "ON CONFLICT(ext_id) DO UPDATE SET member_id=excluded.member_id, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
          ext_id, member_id or 0, db.now_iso(), actor)
    db.audit(actor, "dues_assign", f"txn:{ext_id}", {"member_id": member_id})
    invalidate()


def unassign(ext_id: str, actor: str) -> None:
    db.ex("DELETE FROM dues_assign WHERE ext_id=?", ext_id)
    db.audit(actor, "dues_unassign", f"txn:{ext_id}", {})
    invalidate()


def set_method(member_id: int, method: str, note: str | None, actor: str) -> None:
    if method not in METHODS:
        raise ValueError("Невідомий спосіб сплати")
    if not db.q1("SELECT id FROM members WHERE id=?", member_id):
        raise KeyError("Члена не знайдено")
    db.ex("UPDATE members SET pay_method=?, pay_note=?, updated_at=? WHERE id=?",
          None if method == "auto" else method, (note or "").strip()[:200] or None, db.now_iso(), member_id)
    db.audit(actor, "dues_method", f"member:{member_id}", {"method": method})
    invalidate()


# ------------------------------------------------------------------ profBOT: підписка monobank (corp/bot_link.py)
def add_charge(member_uid: str, sub_id: str, amount_kop: int, status: str, charged_at: str, purpose: str = "") -> dict:
    """Списання підписки від бота. Повтор того самого списання ігнорується."""
    if status not in ("success", "failed"):
        raise ValueError("Статус списання: success або failed")
    if not member_uid or not sub_id or not re.match(r"\d{4}-\d{2}-\d{2}", str(charged_at or "")):
        raise ValueError("Неповні дані списання")
    amount = round(int(amount_kop) / 100, 2)
    n = db.ex_count("INSERT OR IGNORE INTO dues_charges(member_ext,sub_id,amount,status,charged_at,purpose,created_at) "
                    "VALUES(?,?,?,?,?,?,?)", f"spilka:{member_uid}", str(sub_id), amount, status, str(charged_at),
                    (purpose or "")[:200], db.now_iso())
    if n:
        db.audit("profBOT", "dues_charge", f"spilka:{member_uid}", {"status": status, "amount": amount, "sub": str(sub_id)[-8:]})
        invalidate()
    return {"ok": True, "new": bool(n)}


def member_summary(member_uid: str) -> dict:
    """Для бота: скільки член сплатив за обліком VNESOK і чи є борг (без імен і операцій)."""
    r = db.q1("SELECT id FROM members WHERE ext_id=?", f"spilka:{member_uid}")
    if not r:
        return {"found": False}
    d = compute()["members"].get(r["id"])
    if not d:
        return {"found": False}
    pu = d.get("paid_until")
    note = (f"сплачено по {ym_label(ym_of(pu + '-01'))}" if pu else "оплат ще не зафіксовано")
    if d["debt_months"]:
        note += f"; несплачено: {plural_months(d['debt_months'])}"
    return {"found": True, "total_uah": d.get("paid_total") or 0.0, "paid_until": pu, "debt_months": d["debt_months"],
            "method": METHODS.get(d["method"], d["method"]), "note": note}
