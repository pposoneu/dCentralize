"""Синхронізація: банк → стейджинг → Firefly III → дзеркало для аналітики."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, db
from . import firefly as ff
from .categorize import Txn, load_rules
from . import mono as monomod
from . import oschad as oschadmod

log = logging.getLogger("corp.sync")
KYIV = ZoneInfo("Europe/Kyiv")
_run_lock = threading.Lock()

ACCOUNT_TAGS = {"oschad": "Ощадбанк (архів)", "oschad_prev": "Ощадбанк (архів)", "mono": "monobank"}


def account_specs() -> dict[str, ff.AccountSpec]:
    mono_opening = db.kv_get("mono_opening_balance")
    return {
        "mono": ff.AccountSpec("mono", "monobank · ППОС ОНЕУ", config.settings.mono_iban,
                               opening_balance=(mono_opening or {}).get("amount"),
                               opening_date=(mono_opening or {}).get("date"),
                               notes="Поточний рахунок ППОС ОНЕУ в АТ «Універсал Банк» (monobank). Синхронізується автоматично раз на 6 днів."),
        "oschad": ff.AccountSpec("oschad", "Ощадбанк · ППОС ОНЕУ (закритий 25.10.2026)", "UA073288450000026008300337645",
                                 opening_balance=0.0, opening_date="2023-10-11",
                                 notes="Архів: рахунок закрито 23–25.10.2026, залишок переказано на monobank. Дані з виписки 11.10.2023–25.10.2026."),
        "oschad_prev": ff.AccountSpec("oschad_prev", "Ощадбанк · попередній рахунок (закритий 03.2024)", None,
                                      opening_balance=44301.56, opening_date="2023-10-10",
                                      notes="Технічний рахунок: залишок попереднього рахунку (44 301,56 грн), переказаний 25.03.2024 "
                                            "при його закритті. Рух коштів по ньому до 25.03.2024 в архіві відсутній — залишок "
                                            "відображено на початок періоду виписки."),
    }


def _tz_iso(ts: str) -> str:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KYIV)
    return dt.isoformat(timespec="seconds")


# ---------------------------------------------------------------- staging
def stage(txns: list[Txn]) -> dict:
    new = 0
    with db.tx() as c:
        for t in txns:
            row = c.execute("SELECT ext_id, category, kind FROM staging WHERE ext_id=?", (t.ext_id,)).fetchone()
            if row is None:
                c.execute("""INSERT INTO staging(ext_id,source,account_key,ts,amount,description,counterparty,counterparty_code,
                             counterparty_iban,mcc,category,kind,transfer_to,flags,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (t.ext_id, t.source, t.account_key, t.ts, t.amount, t.description, t.counterparty,
                           t.counterparty_code, t.counterparty_iban, t.mcc, t.category, t.kind, t.transfer_to,
                           json.dumps(t.flags, ensure_ascii=False), json.dumps(t.raw, ensure_ascii=False, default=str)))
                new += 1
    return {"new": new, "total": len(txns)}


def link_mirrored_transfers() -> int:
    """Зводить дзеркальні перекази між власними рахунками (напр. Ощад → mono 25.10.2026),
    щоб одна операція не потрапила у Firefly двічі."""
    linked = 0
    rows = db.q("SELECT * FROM staging WHERE kind='transfer' AND linked_to IS NULL ORDER BY ts")
    for r in rows:
        if r["linked_to"]:
            continue
        cand = db.q("""SELECT * FROM staging WHERE kind='transfer' AND linked_to IS NULL AND ext_id<>? AND account_key<>?
                       AND ABS(amount + ?) < 0.005 AND ABS(julianday(ts) - julianday(?)) <= 4""",
                    r["ext_id"], r["account_key"], r["amount"], r["ts"])
        for c in cand:
            if c["account_key"] == r["transfer_to"] or r["transfer_to"] in ("other_own", None):
                # другий бік вважається відображенням першого
                if c["ff_journal_id"] and not r["ff_journal_id"]:
                    keep, drop = c, r
                elif r["ff_journal_id"] and not c["ff_journal_id"]:
                    keep, drop = r, c
                else:
                    keep, drop = (r, c) if r["ts"] <= c["ts"] else (c, r)
                db.ex("UPDATE staging SET linked_to=? WHERE ext_id=?", keep["ext_id"], drop["ext_id"])
                if keep["transfer_to"] in ("other_own", None):
                    db.ex("UPDATE staging SET transfer_to=? WHERE ext_id=?", drop["account_key"], keep["ext_id"])
                linked += 1
                break
    return linked


def recategorize_staging(only_unpushed: bool = False) -> int:
    from .categorize import categorize as cat
    rules = load_rules()
    n = 0
    for r in db.q("SELECT * FROM staging" + (" WHERE ff_journal_id IS NULL" if only_unpushed else "")):
        t = Txn(ext_id=r["ext_id"], source=r["source"], account_key=r["account_key"], ts=r["ts"], amount=r["amount"],
                description=r["description"] or "", counterparty=r["counterparty"] or "",
                counterparty_code=r["counterparty_code"] or "", counterparty_iban=r["counterparty_iban"] or "", mcc=r["mcc"])
        cat(t, rules)
        if t.category != r["category"] or t.kind != r["kind"]:
            db.ex("UPDATE staging SET category=?, kind=?, flags=? WHERE ext_id=?", t.category, t.kind,
                  json.dumps(t.flags, ensure_ascii=False), r["ext_id"])
            n += 1
    return n


# ---------------------------------------------------------------- push
def push_to_firefly(client: ff.FireflyAPI | None = None) -> dict:
    client = client or ff.get_client()
    client.ensure_currency_uah()
    specs = account_specs()
    acc_ids: dict[str, str] = {}

    def acc(key: str) -> str:
        if key not in acc_ids:
            acc_ids[key] = client.ensure_asset_account(specs[key])
        return acc_ids[key]

    ob = db.kv_get("mono_opening_balance")
    if ob and not db.kv_get("mono_opening_applied"):
        try:
            client.set_opening_balance(acc("mono"), float(ob["amount"]), ob["date"])
            db.kv_set("mono_opening_applied", ob)
        except ff.FireflyError as e:
            log.warning("opening balance: %s", e)

    pushed = dup = failed = 0
    errors: list[str] = []
    rows = db.q("SELECT * FROM staging WHERE ff_journal_id IS NULL AND linked_to IS NULL ORDER BY ts")
    for r in rows:
        if r["account_key"] not in specs:
            continue
        flags = json.loads(r["flags"] or "[]")
        notes = [f"Джерело: {'Ощадбанк (архівна виписка)' if r['source'] == 'oschad' else 'monobank API'}"]
        if r["counterparty"]:
            notes.append(f"Контрагент: {r['counterparty']}" + (f", код {r['counterparty_code']}" if r["counterparty_code"] else ""))
        if r["counterparty_iban"]:
            notes.append(f"Рахунок контрагента: {r['counterparty_iban']}")
        if flags:
            notes.append("До перевірки: " + "; ".join(flags))
        payload = {"date": _tz_iso(r["ts"]), "amount": f"{abs(r['amount']):.2f}", "currency_code": "UAH",
                   "description": (r["description"] or "Без призначення")[:1000], "external_id": r["ext_id"],
                   "notes": "\n".join(notes), "tags": [ACCOUNT_TAGS.get(r["account_key"], r["source"])]}
        if r["kind"] == "transfer":
            other = r["transfer_to"] if r["transfer_to"] in specs else None
            if other is None:
                # переказ на невідомий власний рахунок — фіксуємо як витрату/дохід без статті
                payload.update({"type": "withdrawal" if r["amount"] < 0 else "deposit"})
                if r["amount"] < 0:
                    payload.update({"source_id": acc(r["account_key"]), "destination_name": r["counterparty"] or "Власний рахунок"})
                else:
                    payload.update({"destination_id": acc(r["account_key"]), "source_name": r["counterparty"] or "Власний рахунок"})
                payload["category_name"] = "Не розподілено (перевірити)"
            elif r["amount"] < 0:
                payload.update({"type": "transfer", "source_id": acc(r["account_key"]), "destination_id": acc(other)})
            else:
                payload.update({"type": "transfer", "source_id": acc(other), "destination_id": acc(r["account_key"])})
        elif r["amount"] > 0:
            payload.update({"type": "deposit", "destination_id": acc(r["account_key"]),
                            "source_name": (r["counterparty"] or "Невідомий платник")[:255]})
        else:
            payload.update({"type": "withdrawal", "source_id": acc(r["account_key"]),
                            "destination_name": (r["counterparty"] or "Невідомий отримувач")[:255]})
        if r["category"] and r["kind"] != "transfer":
            client.ensure_category(r["category"])
            payload["category_name"] = r["category"]
        try:
            gid = client.create_transaction(payload)
            pushed += 1
        except ff.DuplicateTransaction:
            gid = client.find_by_external_id(r["ext_id"]) or "duplicate"
            dup += 1
        except ff.FireflyError as e:
            failed += 1
            errors.append(f"{r['ext_id']}: {e}")
            if failed > 20:
                break
            continue
        db.ex("UPDATE staging SET ff_journal_id=?, pushed_at=? WHERE ext_id=?", gid, db.now_iso(), r["ext_id"])
    return {"pushed": pushed, "duplicates": dup, "failed": failed, "errors": errors[:10]}


# ---------------------------------------------------------------- mirror
def refresh_mirror(client: ff.FireflyAPI | None = None) -> int:
    client = client or ff.get_client()
    tomorrow = (datetime.now(KYIV) + timedelta(days=1)).date().isoformat()
    rows = list(client.iter_transactions("2000-01-01", tomorrow))
    with db.tx() as c:
        c.execute("DELETE FROM mirror")
        for j in rows:
            c.execute("""INSERT OR REPLACE INTO mirror(ff_id,group_id,date,type,amount,source_name,destination_name,source_id,
                         destination_id,category,description,external_id,tags,source_type,destination_type)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (j["ff_id"], j["group_id"], j["date"], j["type"], j["amount"], j["source_name"], j["destination_name"],
                       j["source_id"], j["destination_id"], j["category"], j["description"], j["external_id"], j["tags"],
                       j.get("source_type"), j.get("destination_type")))
    db.kv_set("mirror_refreshed_at", db.now_iso())
    return len(rows)


# ---------------------------------------------------------------- runs
def _start_run(kind: str, trigger: str) -> int:
    return db.ex("INSERT INTO sync_runs(kind,trigger,started_at,status) VALUES(?,?,?,?)", kind, trigger, db.now_iso(), "running")


def _finish_run(run_id: int, status: str, message: str = "", stats: dict | None = None) -> None:
    db.ex("UPDATE sync_runs SET finished_at=?, status=?, message=?, stats=? WHERE id=?", db.now_iso(), status, message,
          json.dumps(stats or {}, ensure_ascii=False), run_id)


def import_oschad(path: Path | None = None, trigger: str = "manual") -> dict:
    path = Path(path or config.settings.import_dir / "oschad")
    run = _start_run("oschad", trigger)
    try:
        meta, txns = oschadmod.load(path, load_rules())
        check = oschadmod.verify(meta, txns)
        st = stage(txns)
        linked = link_mirrored_transfers()
        stats = {"verify": check, "staged": st, "linked": linked, "account": meta.account, "period": meta.period}
        db.kv_set("oschad_import", stats)
        _finish_run(run, "ok", f"Імпортовано {st['new']} нових із {st['total']} операцій", stats)
        return stats
    except Exception as e:  # noqa: BLE001
        _finish_run(run, "error", str(e))
        raise


def sync_mono(trigger: str = "manual", client: monomod.MonoClient | None = None) -> dict:
    if not _run_lock.acquire(blocking=False):
        return {"status": "busy", "message": "Синхронізація вже виконується"}
    run = _start_run("mono", trigger)
    try:
        mc = client or monomod.MonoClient()
        accounts = mc.accounts()
        target = [a for a in accounts if (a.get("iban") or "").replace(" ", "") == config.settings.mono_iban] or \
                 [a for a in accounts if str(a.get("currency")) in ("980", "UAH")]
        if not target:
            raise monomod.MonoError("У monobank не знайдено гривневого рахунку ППОС ОНЕУ")
        account = target[0]
        last = db.kv_get("mono_last_item_ts")
        if last:
            since = datetime.fromtimestamp(int(last), tz=timezone.utc) - timedelta(days=3)
        else:
            since = datetime.fromisoformat(config.settings.mono_backfill_from).replace(tzinfo=KYIV)
        items = list(mc.statement(account, since))
        rules = load_rules()
        txns = [t for t in (monomod.to_txn(i, rules) for i in items) if t is not None]
        st = stage(txns)
        linked = link_mirrored_transfers()
        if items:
            db.kv_set("mono_last_item_ts", max(i["time"] for i in items))
        db.kv_set("mono_account", {"iban": account.get("iban"), "balance": account.get("balance"), "mode": mc.mode,
                                   "checked_at": db.now_iso()})
        push = {}
        try:
            push = push_to_firefly()
            refresh_mirror()
            reconcile_mono_balance(account.get("balance"))
        except ff.FireflyError as e:
            push = {"error": str(e)}
        stats = {"fetched": len(items), "staged": st, "linked": linked, "push": push, "mode": mc.mode,
                 "balance": account.get("balance")}
        db.kv_set("mono_last_sync", {"at": db.now_iso(), "trigger": trigger, "stats": stats})
        _finish_run(run, "ok" if "error" not in push else "partial", f"Отримано {len(items)} операцій, нових {st['new']}", stats)
        return {"status": "ok", **stats}
    except Exception as e:  # noqa: BLE001
        log.exception("mono sync")
        _finish_run(run, "error", str(e))
        return {"status": "error", "message": str(e)}
    finally:
        _run_lock.release()


def reconcile_mono_balance(bank_balance: float | None) -> dict | None:
    """Звірка залишку monobank у Firefly III з банком. Під час першої синхронізації
    різницю (історія до початку вивантаження) оформлює як вхідний залишок рахунку;
    надалі — лише попереджає про розбіжність."""
    if bank_balance is None:
        return None
    from . import ledger
    name = account_specs()["mono"].name
    es = [e for e in ledger.entries() if e.account == name]
    have = round(sum(e.amount for e in es), 2)
    diff = round(float(bank_balance) - have, 2)
    if abs(diff) < 0.01:
        db.kv_set("mono_balance_diff", None)
        return {"diff": 0.0}
    if not db.kv_get("mono_opening_applied"):
        prev = (db.kv_get("mono_opening_balance") or {}).get("amount") or 0.0
        first = min((e.date for e in es if e.kind != "opening"), default=datetime.now(KYIV).date().isoformat())
        od = (datetime.fromisoformat(first) - timedelta(days=1)).date().isoformat()
        ob = {"amount": round(prev + diff, 2), "date": od}
        db.kv_set("mono_opening_balance", ob)
        push_to_firefly()
        refresh_mirror()
        db.audit("system", "mono_opening_balance", "mono", ob)
        return {"opening": ob}
    info = {"diff": diff, "bank": bank_balance, "firefly": have, "at": db.now_iso()}
    db.kv_set("mono_balance_diff", info)
    return info


def next_mono_sync() -> str | None:
    last = db.kv_get("mono_last_sync")
    if not last:
        return None
    at = datetime.fromisoformat(last["at"])
    return (at + timedelta(days=config.settings.mono_sync_days)).isoformat(timespec="minutes")


def mono_due() -> bool:
    last = db.kv_get("mono_last_sync")
    if not last:
        return True
    at = datetime.fromisoformat(last["at"])
    return datetime.now(at.tzinfo) - at >= timedelta(days=config.settings.mono_sync_days)


def last_runs(limit: int = 20) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?", limit)]
