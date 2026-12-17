# finance.py
# ==========================================
# ФІНАНСИ ДЛЯ БОТА
#   VnesokFinance — бойовий: рушій VNESOK (corp-engine) через profbot_proto:
#                    витрати за статтями по місяцях, внески члена з обліку VNESOK
#   LocalFinance   — тестовий: test_data/finance.json
# Плюс тексти ШІ-агента: «Витрати ППОС» і «скільки я вже сплатив(-ла)».
# ==========================================

from __future__ import annotations

import json
import logging
from datetime import date, datetime

import config
import database as db
import ai_agent
from botapi import BotApiClient

log = logging.getLogger("profbot.finance")

MONTHS_NOM = ["січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень",
              "вересень", "жовтень", "листопад", "грудень"]


def plural_uk(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def month_label(ym: str) -> str:
    y, m = ym.split("-")[:2]
    return f"{MONTHS_NOM[int(m) - 1]} {y}"


def money(amount: float) -> str:
    """12345.5 → «12 345,50 ₴»; цілі — без копійок."""
    if abs(amount - round(amount)) < 0.005:
        s = f"{int(round(amount)):,}".replace(",", " ")
    else:
        s = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{s} ₴"


def last_completed_months(n: int, today: date | None = None) -> list[str]:
    today = today or date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y:04d}-{m:02d}")
    return out


class VnesokFinance:
    def __init__(self):
        self.api = BotApiClient(config.VNESOK_BOT_URL, config.PROFBOT_PAY_SECRET, channel="profbot->vnesok",
                                keys_dir=config.DATA_DIR / "keys", name="vnesok", pinned_pub=config.VNESOK_BOT_PUBKEY)

    async def monthly_expenses(self, months: list[str]) -> list[dict]:
        return (await self.api.call("expenses_monthly", months=months)).get("months", [])

    async def member_dues(self, member_id: str | None) -> dict | None:
        if not member_id:
            return None
        res = await self.api.call("member_dues", member_id=member_id)
        return res if res.get("found") else None

    async def report_charge(self, payload: dict) -> None:
        await self.api.call("dues_charge", **{k: v for k, v in payload.items()
                                              if k in ("member_id", "sub_id", "amount_kop", "charged_at", "status", "purpose")})


class LocalFinance:
    def __init__(self, path=None):
        self.path = path or (config.BASE_DIR / "test_data" / "finance.json")

    def _data(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    async def monthly_expenses(self, months: list[str]) -> list[dict]:
        by_month = {m["month"]: m for m in self._data().get("months", [])}
        return [by_month[m] for m in months if m in by_month]

    async def member_dues(self, member_id: str | None) -> dict | None:
        return None

    async def report_charge(self, payload: dict) -> None:
        log.info("[тест] списання внеску (у VNESOK не передається): %s", payload.get("charged_at"))


_finance = None


def finance():
    global _finance
    if _finance is None:
        _finance = VnesokFinance() if config.FINANCE_BACKEND == "vnesok" else LocalFinance()
    return _finance


# ------------------------------------------
# «Витрати ППОС»: текст по категоріях за кожен минулий місяць
# ------------------------------------------

def expenses_fallback(month: dict) -> str:
    cats = sorted(month.get("categories", []), key=lambda c: -float(c.get("amount", 0)))
    total = float(month.get("total") or sum(float(c.get("amount", 0)) for c in cats))
    lines = [f"Усього — {money(total)}"]
    lines += [f"{c['name']} — {money(float(c['amount']))}" for c in cats if float(c.get("amount", 0))]
    return "\n".join(lines)


def expenses_facts(month: dict) -> dict:
    cats = sorted(month.get("categories", []), key=lambda c: -float(c.get("amount", 0)))
    return {"місяць": month_label(month["month"]),
            "усього_грн": month.get("total") or round(sum(float(c.get("amount", 0)) for c in cats), 2),
            "категорії": [{"назва": c["name"], "сума_грн": c["amount"]} for c in cats]}


async def expenses_text(max_chars: int = 3500) -> str | None:
    """HTML-текст для розділу «Витрати ППОС». None — даних немає."""
    months = await finance().monthly_expenses(last_completed_months(config.EXPENSES_MONTHS))
    if not months:
        return None
    blocks = []
    for m in sorted(months, key=lambda x: x["month"], reverse=True):
        if m.get("text"):                      # готовий текст ШІ VNESOK
            body = m["text"]
        else:
            facts = expenses_facts(m)
            body = ai_agent.cached_or_fallback(f"expenses:{m['month']}", facts, expenses_fallback(m),
                                               ai_agent.SYSTEM_EXPENSES)
        blocks.append(f"<b>{ai_agent.esc(month_label(m['month']).capitalize())}</b>\n{ai_agent.esc(body)}")
    text = ""
    for b in blocks:
        if len(text) + len(b) + 2 > max_chars:
            break
        text += ("\n\n" if text else "") + b
    return text


async def warm_expenses_cache() -> None:
    """Фонова підготовка текстів ШІ (раз на добу й після старту)."""
    if not config.AI_ENABLED:
        return
    try:
        months = await finance().monthly_expenses(last_completed_months(config.EXPENSES_MONTHS))
    except Exception as e:
        log.warning("Витрати: VNESOK недоступний: %s", e)
        return
    for m in months:
        if not m.get("text"):
            facts = expenses_facts(m)
            if not db.ai_cache_get(f"expenses:{m['month']}", db.facts_hash(facts)):
                ai_agent.schedule(f"expenses:{m['month']}", facts, expenses_fallback(m), ai_agent.SYSTEM_EXPENSES)


# ------------------------------------------
# «Сплата внесків»: скільки студент уже сплатив
# ------------------------------------------

def _fmt_date(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%d.%m.%Y")
    except Exception:
        return iso[:10]


def dues_facts(user_id, extra: dict | None, legacy_uah: float, sub: dict | None) -> dict:
    ok = [c for c in db.charges(user_id) if c["status"] == "success"]
    failed = [c for c in db.charges(user_id) if c["status"] == "failed"]
    paid_months = sorted({c["charged_at"][:7] for c in ok})
    facts = {
        "внесок_на_місяць_грн": config.DUES_MONTHLY_UAH,
        "сплачено_підпискою_грн": round(sum(c["amount_kop"] for c in ok) / 100, 2),
        "кількість_списань": len(ok),
        "місяці_сплати": [month_label(m) for m in paid_months],
        "останнє_списання": _fmt_date(ok[-1]["charged_at"]) if ok else None,
        "наступне_списання": _fmt_date(sub["next_charge_date"]) if sub and sub.get("next_charge_date") else None,
        "підписка": {"active": "активна", "pending": "очікує оплати"}.get(sub["status"], "немає") if sub else "немає",
        "останнє_списання_не_пройшло": bool(failed and (not ok or failed[-1]["charged_at"] > ok[-1]["charged_at"])),
    }
    if legacy_uah:
        facts["раніше_сплачено_квартальними_внесками_грн"] = legacy_uah
    if extra:
        facts["за_обліком_VNESOK_грн"] = extra.get("total_uah")
        if extra.get("note"):
            facts["примітка_VNESOK"] = extra["note"]
    return facts


def dues_fallback(f: dict) -> str:
    parts = []
    total = f["сплачено_підпискою_грн"] + f.get("раніше_сплачено_квартальними_внесками_грн", 0)
    if f.get("за_обліком_VNESOK_грн") is not None:
        parts.append(f"За обліком ППОС ти вже сплатив(-ла) {money(float(f['за_обліком_VNESOK_грн']))}.")
    elif total:
        s = f"Ти вже сплатив(-ла) {money(total)}"
        if f["кількість_списань"]:
            n = f["кількість_списань"]
            s += f": {n} {plural_uk(n, 'місячний внесок', 'місячні внески', 'місячних внесків')}"
            s += f" ({', '.join(f['місяці_сплати'])})"
        if f.get("раніше_сплачено_квартальними_внесками_грн"):
            s += f", з них {money(f['раніше_сплачено_квартальними_внесками_грн'])} — квартальними внесками раніше"
        parts.append(s + ".")
    else:
        parts.append("Поки що внесків від тебе не надходило.")
    if f["останнє_списання_не_пройшло"]:
        parts.append("Останнє списання не пройшло — перевір, чи активна картка і чи достатньо коштів.")
    if f.get("наступне_списання"):
        parts.append(f"Наступне списання — {f['наступне_списання']}.")
    return " ".join(parts)


async def legacy_paid_uah(user_id) -> float:
    """Квартальні внески, підтверджені раніше через скріншоти (аркуш «Оплата внесків»)."""
    if not config.SHEETS_ENABLED:
        return 0.0
    try:
        import sheets
        return await sheets.legacy_dues_total(user_id)
    except Exception as e:
        log.warning("Не вдалося прочитати старі оплати: %s", e)
        return 0.0


async def dues_text(user_id, member_id: str | None, sub: dict | None) -> str:
    extra = None
    try:
        extra = await finance().member_dues(member_id)
    except Exception as e:
        log.warning("VNESOK: внески члена недоступні: %s", e)
    facts = dues_facts(user_id, extra, await legacy_paid_uah(user_id), sub)
    return ai_agent.cached_or_fallback(f"dues:{user_id}", facts, dues_fallback(facts), ai_agent.SYSTEM_DUES)


async def refresh_dues_text(user_id, member_id: str | None, sub: dict | None) -> None:
    """Після нового списання — одразу готуємо текст ШІ у фоні."""
    await dues_text(user_id, member_id, sub)
