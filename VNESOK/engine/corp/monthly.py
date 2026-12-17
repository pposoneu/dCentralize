"""Витрати за статтями кошторису по місяцях — для Телеграм-бота profBOT («Витрати ППОС») і вікі («Фінанси Профспілки»).

Лише агреговані суми (як у вікі за півріччями): без операцій, контрагентів і персональних даних.
Текст для кожного завершеного місяця пише локальний ШІ (Ollama dcentralized) за тими самими правилами, що й
«обґрунтування»: лише надані числа (перевіряється — інакше тексту немає й бот/вікі показують таблицю), без ПІБ.
Генерація — у фоновому потоці, результат кешується (ai_cache) до зміни даних місяця.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections import defaultdict
from datetime import date

from . import ai, analytics, articles as A, db, ledger

log = logging.getLogger("corp.monthly")
MONTH_NOM = ["", "січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень",
             "жовтень", "листопад", "грудень"]
_lock = threading.Lock()

PROMPT = ("Напиши стислий текстовий звіт українською для студентів — членів профспілки — про витрати первинної "
          "профспілкової організації за {month}. Спершу одне речення із загальною сумою витрат, далі кожна стаття "
          "кошторису з її сумою, від найбільшої до найменшої, у форматі «Стаття — сума ₴», по одній на рядок. "
          "Використовуй ЛИШЕ назви й числа з даних, не округлюй, нічого не додавай від себе, без висновків і порад, "
          "без Markdown.\n\nДані (JSON):\n{facts}")


def label(month: str) -> str:
    return f"{MONTH_NOM[int(month[5:7])]} {month[:4]}"


def completed_months(n: int, today: date | None = None) -> list[str]:
    t = today or date.today()
    y, m, out = t.year, t.month, []
    for _ in range(max(0, n)):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y:04d}-{m:02d}")
    return out


def facts(month: str, es: list | None = None) -> dict:
    es = es if es is not None else ledger.entries()
    by: dict[str, float] = defaultdict(float)
    for e in es:
        if e.date[:7] != month:
            continue
        side = analytics._side(e)
        if side != "expense":
            continue
        by[e.article] += analytics._val(e, side)
    cats = []
    for key, v in by.items():
        if abs(v) < 0.005:
            continue
        a = A.BY_KEY.get(key)
        name = (a.title_kosht or a.title_zvit).strip() if a else "Не розподілено за статтями (перевіряється)"
        cats.append({"key": key, "code": a.code if a else "", "name": name, "amount": round(v, 2)})
    cats.sort(key=lambda c: -c["amount"])
    return {"month": month, "label": label(month), "total": round(sum(c["amount"] for c in cats), 2), "categories": cats}


def _key(f: dict) -> str:
    return "monthly:" + hashlib.sha256(json.dumps(f, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


_NUM = re.compile(r"\d+(?:[   ]\d{3})*(?:[.,]\d+)?")


def _nums(text: str) -> set[str]:
    out = set()
    for m in _NUM.findall(text or ""):
        n = re.sub(r"[   ]", "", m).replace(",", ".")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.add(n.lstrip("0") or "0")
    return out


def numbers_ok(text: str, f: dict) -> bool:
    allowed = _nums(json.dumps(f, ensure_ascii=False)) | {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"}
    return _nums(text) <= allowed


def cached_text(f: dict) -> str | None:
    r = db.q1("SELECT content FROM ai_cache WHERE key=?", _key(f))
    return r["content"] if r else None


def _generate(f: dict) -> str | None:
    if ai.provider() == "none" or not f["categories"]:
        return None
    payload = {"місяць": f["label"], "усього_витрат_грн": f["total"],
               "статті": [{"назва": c["name"], "сума_грн": c["amount"]} for c in f["categories"]]}
    try:
        text = ai.complete(PROMPT.format(month=f["label"], facts=json.dumps(payload, ensure_ascii=False, indent=1)),
                           max_tokens=700, temperature=0.2)
    except Exception as e:  # noqa: BLE001
        log.warning("ШІ (витрати за %s): %s", f["month"], e)
        return None
    text = re.sub(r"[*_#`]+", "", text or "").strip()
    if not text or len(text) > 2000 or not numbers_ok(text, payload):
        log.warning("ШІ (витрати за %s): відповідь відхилено (довжина або числа не з даних)", f["month"])
        return None
    db.ex("INSERT OR REPLACE INTO ai_cache(key,created_at,provider,content) VALUES(?,?,?,?)", _key(f), db.now_iso(),
          ai.provider(), text)
    return text


def _warm(months: list[dict]) -> None:
    if not _lock.acquire(blocking=False):
        return
    try:
        for f in months:
            if cached_text(f) is None:
                _generate(f)
    finally:
        _lock.release()


def export(months: list[str] | None = None, n: int = 6, today: date | None = None, background: bool = True) -> list[dict]:
    """[{month, label, total, categories, text}] — text = None, поки ШІ не підготував (генерація у фоні)."""
    es = ledger.entries()
    if not es:
        return []                                # банківських даних ще немає
    first = ledger.first_date(es)
    ms = [m for m in (months or completed_months(n, today)) if re.fullmatch(r"\d{4}-\d{2}", m)][:12]
    out = []
    for m in ms:
        if first and m < first[:7]:
            continue
        f = facts(m, es)
        out.append({**f, "text": cached_text(f)})
    missing = [{k: v for k, v in x.items() if k != "text"} for x in out if x["text"] is None and x["categories"]]
    if missing and ai.provider() != "none":
        if background:
            threading.Thread(target=_warm, args=(missing,), daemon=True).start()
        else:
            _warm(missing)
            out = [{**x, "text": x["text"] or cached_text({k: v for k, v in x.items() if k != "text"})} for x in out]
    return out
