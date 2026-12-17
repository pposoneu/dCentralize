"""Єдиний журнал операцій для аналітики та звітності.

Джерело — дзеркало Firefly III (враховує ручні правки). Якщо Firefly III ще не
підключено, використовується стейджинг рушія (ті самі дані з банків).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import articles as A
from . import db
from .sync import account_specs


@dataclass
class Entry:
    date: str
    ts: str
    amount: float          # зі знаком для організації: + надходження, − витрата
    kind: str              # in | out | transfer | opening
    category: str | None
    article: str           # ключ статті | unallocated | excluded | transfer | opening
    account: str
    counterparty: str = ""
    description: str = ""
    ext_id: str = ""
    flags: list[str] = field(default_factory=list)


def category_map() -> dict[str, str]:
    custom = db.kv_get("category_map") or {}
    m = dict(A.DEFAULT_CATEGORY_MAP)
    m.update(custom)
    return m


def source() -> str:
    n = db.q1("SELECT COUNT(*) AS n FROM mirror")["n"]
    return "firefly" if n else "staging"


# Службові рахунки Firefly III для вхідних залишків і звірок. Тип у API завжди англійською;
# назва — мовою користувача («Початковий баланс для …», «Initial balance for …», «… reconciliation (UAH)»).
_SERVICE_TYPES = ("initial balance account", "reconciliation account")
_SERVICE_WORDS = ("initial balance", "reconciliation", "початков", "звірк", "звiрк", "начальн", "сверк")


def _asset_is_destination(r, own: set[str]) -> bool:
    """Чи є отримувач операції «opening balance / reconciliation» рахунком організації."""
    st, dt = (r["source_type"] or "").lower(), (r["destination_type"] or "").lower()
    if st or dt:
        if dt in _SERVICE_TYPES:
            return False
        if st in _SERVICE_TYPES:
            return True
    src, dst = r["source_name"] or "", r["destination_name"] or ""
    if dst in own and src not in own:
        return True
    if src in own and dst not in own:
        return False
    # дані без типів (до оновлення дзеркала) і невідомі назви — за словами в назві службового рахунку
    if any(w in src.lower() for w in _SERVICE_WORDS):
        return True
    if any(w in dst.lower() for w in _SERVICE_WORDS):
        return False
    return True


def _own_accounts(rows) -> set[str]:
    own = {s.name for s in account_specs().values()}
    for r in rows:
        if r["type"] == "deposit" and r["destination_name"]:
            own.add(r["destination_name"])
        elif r["type"] == "withdrawal" and r["source_name"]:
            own.add(r["source_name"])
        elif r["type"] == "transfer":
            own.update(n for n in (r["source_name"], r["destination_name"]) if n)
    return own


def entries() -> list[Entry]:
    cmap = category_map()
    out: list[Entry] = []
    if source() == "firefly":
        rows = db.q("SELECT * FROM mirror ORDER BY date")
        own = _own_accounts(rows)
        for r in rows:
            d = r["date"][:10]
            t = r["type"]
            if t == "deposit":
                out.append(Entry(d, r["date"], r["amount"], "in", r["category"], A.article_for_category(r["category"], cmap),
                                 r["destination_name"] or "", r["source_name"] or "", r["description"] or "", r["external_id"] or ""))
            elif t == "withdrawal":
                out.append(Entry(d, r["date"], -r["amount"], "out", r["category"], A.article_for_category(r["category"], cmap),
                                 r["source_name"] or "", r["destination_name"] or "", r["description"] or "", r["external_id"] or ""))
            elif t == "transfer":
                out.append(Entry(d, r["date"], -r["amount"], "transfer", None, "transfer", r["source_name"] or "",
                                 r["destination_name"] or "", r["description"] or "", r["external_id"] or ""))
                out.append(Entry(d, r["date"], r["amount"], "transfer", None, "transfer", r["destination_name"] or "",
                                 r["source_name"] or "", r["description"] or "", r["external_id"] or ""))
            elif t in ("opening balance", "reconciliation"):
                # актив — отримувач (додатний залишок / звірка в плюс) або джерело (від'ємний)
                is_dest_asset = _asset_is_destination(r, own)
                acc = r["destination_name"] if is_dest_asset else r["source_name"]
                amt = r["amount"] if is_dest_asset else -r["amount"]
                out.append(Entry(d, r["date"], amt, "opening", None, "opening", acc or "", "", r["description"] or ""))
        return out
    specs = account_specs()
    for key, s in specs.items():
        if s.opening_balance:
            out.append(Entry(s.opening_date, s.opening_date + "T00:00:00", s.opening_balance, "opening", None, "opening", s.name))
    import json
    for r in db.q("SELECT * FROM staging WHERE linked_to IS NULL ORDER BY ts"):
        acc = specs[r["account_key"]].name if r["account_key"] in specs else r["account_key"]
        flags = json.loads(r["flags"] or "[]")
        if r["kind"] == "transfer" and r["transfer_to"] in specs:
            other = specs[r["transfer_to"]].name
            out.append(Entry(r["ts"][:10], r["ts"], r["amount"], "transfer", None, "transfer", acc, other, r["description"] or "", r["ext_id"]))
            out.append(Entry(r["ts"][:10], r["ts"], -r["amount"], "transfer", None, "transfer", other, acc, r["description"] or "", r["ext_id"]))
            continue
        cat = r["category"] if r["kind"] != "transfer" else A.CATEGORY_UNALLOCATED
        out.append(Entry(r["ts"][:10], r["ts"], r["amount"], "in" if r["amount"] > 0 else "out", cat,
                         A.article_for_category(cat, cmap), acc, r["counterparty"] or "", r["description"] or "", r["ext_id"], flags))
    out.sort(key=lambda e: e.ts)
    return out


def balance_at(day: str, es: list[Entry] | None = None, account: str | None = None) -> float:
    """Залишок на початок дня `day` (не включаючи операції цього дня)."""
    es = es if es is not None else entries()
    return round(sum(e.amount for e in es if e.date < day and (account is None or e.account == account)
                     and e.article != "excluded_never"), 2)


def first_date(es: list[Entry] | None = None) -> str:
    es = es if es is not None else entries()
    return min((e.date for e in es), default=date.today().isoformat())
