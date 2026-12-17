"""Реєстрація документів і реєстраційні індекси за розділом 9 Інструкції.

* розпорядчі документи та протоколи — «№ 4/2026» (п. 9.6), окремо за видами й органами (п. 5.4–5.5);
  для комісій, що працюють за навчальним роком, — «№ 4/2025-2026»;
* вихідні — «04-12/125» (п. 9.4), вхідні — «125/04-11» (п. 9.3);
* заяви — «15-З», звернення — «7-Зв», матеріальна допомога — «3-МД» (п. 9.8);
* нумерація починається з 1 щоділоводного року (п. 9.12); один індекс — одному документу (п. 9.11).
"""
from __future__ import annotations

import json
import re
from datetime import date

from . import catalog, db, org


def scope(journal: str, on: date, unit: str | None = None) -> str:
    base = journal.split(":")[0]
    if base in ("proto", "rish") and unit:
        u = org.units().get(unit) or {}
        if str(u.get("academic_year", "")).lower() in ("1", "true", "так", "yes"):
            start = on.year if on.month >= 9 else on.year - 1
            return f"{start}-{start + 1}"
    return str(on.year)


def fmt(journal: str, seq: int, scope_: str, case: str) -> str:
    base = journal.split(":")[0]
    pattern = catalog.JOURNALS.get(base, ("", "{seq}/{year}"))[1]
    return pattern.format(seq=seq, year=scope_, case=case)


def peek(journal: str, on: date, unit: str | None = None, case: str = "") -> str:
    sc = scope(journal, on, unit)
    row = db.q1("SELECT MAX(seq) m FROM registry WHERE journal=? AND scope=?", journal, sc)
    return fmt(journal, (row["m"] or 0) + 1, sc, case)


def register(journal: str, on: date, *, direction: str, unit: str | None = None, case: str = "", doc_id: int | None = None,
             paperless_id: int | None = None, kind: str = "", summary: str = "", correspondent: str = "",
             executor: str = "", deadline: str | None = None, actor: str = "system", extra: dict | None = None,
             manual_number: str | None = None, seq: int | None = None) -> dict:
    sc = scope(journal, on, unit)
    with db.tx() as conn:
        if seq is not None and seq > 0:
            # документ, зареєстрований до SPILKA під відомим номером (імпорт архіву): номер займає своє місце
            # в послідовності, тож наступний автоматичний номер буде більшим за найбільший імпортований
            number = manual_number or fmt(journal, seq, sc, case)
            dup = conn.execute("SELECT reg_number FROM registry WHERE journal=? AND scope=? AND (seq=? OR reg_number=?) "
                               "AND canceled=0", (journal, sc, seq, number)).fetchone()
            if dup:
                raise ValueError(f"Номер {number} у журналі вже зайнято ({dup['reg_number']})")
        elif manual_number:
            # номер, присвоєний раніше вручну (напр. документ, складений до запуску SPILKA)
            dup = conn.execute("SELECT id FROM registry WHERE journal=? AND scope=? AND reg_number=? AND canceled=0",
                               (journal, sc, manual_number)).fetchone()
            if dup:
                raise ValueError(f"Індекс {manual_number} уже присвоєно іншому документу (п. 9.11 Інструкції)")
            seq_row = conn.execute("SELECT MIN(seq) m FROM registry WHERE journal=? AND scope=?", (journal, sc)).fetchone()
            seq = min(0, (seq_row["m"] or 0)) - 1  # окремий діапазон, не заважає автоматичній нумерації
            number = manual_number
        else:
            row = conn.execute("SELECT MAX(seq) m FROM registry WHERE journal=? AND scope=?", (journal, sc)).fetchone()
            seq = (row["m"] or 0) + 1
            number = fmt(journal, seq, sc, case)
        cur = conn.execute(
            "INSERT INTO registry(journal,scope,seq,reg_number,reg_date,direction,doc_id,paperless_id,kind,summary,correspondent,"
            "case_index,executor,deadline,extra,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (journal, sc, seq, number, on.isoformat(), direction, doc_id, paperless_id, kind, summary[:500], correspondent,
             case, executor, deadline, json.dumps(extra or {}, ensure_ascii=False),
             db.now_iso(), actor))
        rid = cur.lastrowid
        conn.execute("INSERT INTO registry_history(registry_id,ts,actor,action,changes) VALUES(?,?,?,?,?)",
                     (rid, db.now_iso(), actor, "create", json.dumps({"reg_number": number}, ensure_ascii=False)))
    db.audit(actor, "register", f"registry:{rid}", {"journal": journal, "number": number})
    return {"id": rid, "reg_number": number, "reg_date": on.isoformat(), "journal": journal, "scope": sc}


def history(reg_id: int, actor: str, action: str, changes: dict | None = None) -> None:
    db.ex("INSERT INTO registry_history(registry_id,ts,actor,action,changes) VALUES(?,?,?,?,?)", reg_id, db.now_iso(),
          actor or "system", action, json.dumps(changes or {}, ensure_ascii=False))


def cancel(reg_id: int, actor: str, reason: str = "") -> None:
    db.ex("UPDATE registry SET canceled=1 WHERE id=?", reg_id)
    history(reg_id, actor, "cancel", {"reason": reason} if reason else None)
    db.audit(actor, "register_cancel", f"registry:{reg_id}")


def restore(reg_id: int, actor: str) -> None:
    r = db.q1("SELECT * FROM registry WHERE id=?", reg_id)
    if not r:
        raise ValueError("Запис не знайдено")
    dup = db.q1("SELECT reg_number FROM registry WHERE journal=? AND scope=? AND (seq=? OR reg_number=?) AND canceled=0 AND id!=?",
                r["journal"], r["scope"], r["seq"], r["reg_number"], reg_id)
    if dup:
        raise ValueError(f"Номер {r['reg_number']} уже зайнято іншим записом — відновити не можна")
    db.ex("UPDATE registry SET canceled=0 WHERE id=?", reg_id)
    history(reg_id, actor, "restore")
    db.audit(actor, "register_restore", f"registry:{reg_id}")


def find(journal: str, reg_number: str, on: date, unit: str | None = None) -> dict | None:
    """Чинний запис журналу з таким реєстраційним індексом (у тому самому році чи навчальному році)."""
    num = " ".join(str(reg_number or "").split())
    if not num:
        return None
    r = db.q1("SELECT * FROM registry WHERE journal=? AND scope=? AND reg_number=? AND canceled=0", journal,
              scope(journal, on, unit), num)
    return dict(r) if r else None


def parse_seq(journal: str, number: str) -> int | None:
    """Порядковий номер із реєстраційного індексу за форматом журналу: «4/2026» → 4, «04-12/125» → 125, «15-З» → 15."""
    base = journal.split(":")[0]
    pattern = catalog.JOURNALS.get(base, ("", "{seq}/{year}"))[1]
    n = str(number or "").strip()
    m = re.search(r"(\d+)\s*$", n) if pattern.endswith("{seq}") else re.match(r"\s*(\d+)", n)
    return int(m.group(1)) if m and 0 < int(m.group(1)) < 100000 else None


def entries(direction: str | None = None, date_from: str | None = None, date_to: str | None = None,
            journal: str | None = None, limit: int = 2000) -> list[dict]:
    sql = "SELECT * FROM registry WHERE canceled=0"
    args: list = []
    if direction:
        sql += " AND direction=?"
        args.append(direction)
    if journal:
        sql += " AND (journal=? OR journal LIKE ?)"
        args += [journal, journal + ":%"]
    if date_from:
        sql += " AND reg_date>=?"
        args.append(date_from)
    if date_to:
        sql += " AND reg_date<=?"
        args.append(date_to)
    sql += " ORDER BY reg_date, journal, seq LIMIT ?"
    args.append(limit)
    return [dict(r) for r in db.q(sql, *args)]


def journal_label(journal: str) -> str:
    base, _, rest = journal.partition(":")
    name = catalog.JOURNALS.get(base, (journal, ""))[0]
    if rest:
        u = org.units().get(rest)
        if u:
            name += f" — {u.get('short') or u['nom']}"
        elif rest == "mandat":
            name += " — мандатна комісія"
        elif rest == "lich":
            name += " — лічильна комісія"
    return name
