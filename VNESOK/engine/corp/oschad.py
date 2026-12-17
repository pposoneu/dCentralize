"""Імпорт архівної виписки Ощадбанку (закритий рахунок UA07…7645).

Підтримує формати з архіву «Усі формати»: .xlsx (основний) і .txt (резервний),
а також сам .rar/.zip-архів (розпаковується у тимчасову теку).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .categorize import OWN_EDRPOU, Txn, categorize

DATE_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2}:\d{2})")


@dataclass
class StatementMeta:
    client: str = ""
    code: str = ""
    account: str = ""
    period: str = ""
    opening: float = 0.0
    closing: float = 0.0
    turnover_debit: float = 0.0
    turnover_credit: float = 0.0


def _iso(dmy_hms: str) -> str:
    return datetime.strptime(dmy_hms, "%d.%m.%Y %H:%M:%S").isoformat()


def find_statement(path: Path) -> Path:
    """Повертає шлях до .xlsx-виписки: з теки, архіву чи напряму."""
    path = Path(path)
    if path.is_dir():
        cands = sorted(p for p in path.rglob("*") if p.suffix.lower() == ".xlsx")
        if cands:
            return cands[0]
        archives = sorted(p for p in path.rglob("*") if p.suffix.lower() in (".rar", ".zip", ".7z"))
        if archives:
            return find_statement(archives[0])
        raise FileNotFoundError(f"У {path} немає виписки (.xlsx або архіву)")
    if path.suffix.lower() in (".rar", ".zip", ".7z"):
        out = Path(tempfile.mkdtemp(prefix="oschad_"))
        for cmd in (["unar", "-q", "-o", str(out), str(path)], ["7z", "x", "-y", f"-o{out}", str(path)],
                    ["bsdtar", "-xf", str(path), "-C", str(out)]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, capture_output=True, timeout=300)
                found = sorted(p for p in out.rglob("*") if p.suffix.lower() == ".xlsx")
                if found:
                    return found[0]
        raise RuntimeError("Не вдалося розпакувати архів виписки (потрібен unar/7z/bsdtar)")
    return path


def parse_xlsx(path: Path) -> tuple[StatementMeta, list[dict]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    meta = StatementMeta()
    recs: list[dict] = []
    for i, r in enumerate(rows):
        label = r[0] if r else None
        if isinstance(label, str):
            val = next((c for c in r[1:] if c not in (None, "")), None)
            if label.startswith("Назва Клієнта"):
                meta.client = str(val or "")
            elif label.startswith("Код Клієнта"):
                meta.code = str(val or "")
            elif label.startswith("Рахунок Клієнта"):
                meta.account = str(val or "").split("(")[0].strip()
            elif label.startswith("Період виписки"):
                meta.period = str(val or "")
            elif label.startswith("Початковий залишок"):
                meta.opening = float(val or 0)
            elif label.startswith("Вихідний залишок"):
                meta.closing = float(val or 0)
            elif label.startswith("Оборотів за ДТ"):
                meta.turnover_debit = float(val or 0)
            elif label.startswith("Оборотів за КТ"):
                meta.turnover_credit = float(val or 0)
        b = r[1] if len(r) > 1 else None
        if not (isinstance(b, str) and b.startswith("отримання/")):
            continue
        m = DATE_RE.search(b)
        executed = None
        if i + 1 < len(rows) and isinstance(rows[i + 1][1], str):
            m2 = DATE_RE.search(rows[i + 1][1])
            executed = m2 and f"{m2.group(1)} {m2.group(2)}"
        cp = str(r[10] or "").split("\n")
        acc = str(r[12] or "").split("\n")
        recs.append({
            "doc": None if r[0] is None else str(r[0]),
            "received": f"{m.group(1)} {m.group(2)}",
            "executed": executed,
            "debit": float(r[3]) if r[3] not in (None, "") else None,
            "credit": float(r[5]) if r[5] not in (None, "") else None,
            "purpose": str(r[7] or "").strip(),
            "cp_name": cp[0].strip() if cp else "",
            "cp_code": cp[1].strip() if len(cp) > 1 else "",
            "cp_iban": acc[0].strip() if acc else "",
            "cp_mfo": acc[1].strip() if len(acc) > 1 else "",
            "uetr": str(r[15] or "").strip() or None,
        })
    return meta, recs


def to_txns(recs: list[dict], rules=None) -> list[Txn]:
    out: list[Txn] = []
    for i, r in enumerate(recs):
        amount = r["credit"] if r["credit"] else -(r["debit"] or 0)
        ts = _iso(r["executed"] or r["received"])
        ext = f"oschad:{r['uetr'] or (r['doc'] or '') + '@' + ts + '#' + str(i)}"
        t = Txn(ext_id=ext, source="oschad", account_key="oschad", ts=ts, amount=round(float(amount), 2),
                description=r["purpose"], counterparty=r["cp_name"], counterparty_code=r["cp_code"],
                counterparty_iban=r["cp_iban"], raw=r)
        categorize(t, rules)
        if t.kind == "transfer":
            # Переказ між власними рахунками: куди/звідки
            purpose = (r["purpose"] or "").lower()
            if t.amount < 0:
                t.transfer_to = "mono" if ("monobank" in purpose or r["cp_mfo"] == "322001") else "other_own"
            else:
                t.transfer_to = "oschad_prev"   # надходження з попереднього (закритого) рахунку
        out.append(t)
    return out


def load(path: Path, rules=None) -> tuple[StatementMeta, list[Txn]]:
    stmt = find_statement(Path(path))
    meta, recs = parse_xlsx(stmt)
    txns = to_txns(recs, rules)
    return meta, txns


def verify(meta: StatementMeta, txns: list[Txn]) -> dict:
    debit = round(sum(-t.amount for t in txns if t.amount < 0), 2)
    credit = round(sum(t.amount for t in txns if t.amount > 0), 2)
    ok = abs(debit - meta.turnover_debit) < 0.005 and abs(credit - meta.turnover_credit) < 0.005
    closing = round(meta.opening + credit - debit, 2)
    return {"operations": len(txns), "debit": debit, "credit": credit,
            "expected_debit": meta.turnover_debit, "expected_credit": meta.turnover_credit,
            "closing_calc": closing, "closing_stmt": meta.closing, "ok": ok and abs(closing - meta.closing) < 0.005}
