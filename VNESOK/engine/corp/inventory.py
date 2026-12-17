"""«Інвентар»: Журнал обліку інвентаря ППОС ОНЕУ.

Журнал ведеться в базі рушія (позиції, групи-субрахунки, історія змін) і
формується у файл за шаблоном користувача «Журнал обліку інвентаря.xlsx»
(стовпці 1–11, підсумки «Всього за субрахунком», рядок «ВСЬОГО»).
Списані позиції лишаються в журналі з відміткою про вибуття, але не входять
до підсумків за субрахунками.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from copy import copy
from datetime import date, datetime
from pathlib import Path

from . import config, db

FIELDS = ("group_id", "received", "name", "unit", "qty", "price", "nomenclature", "location",
          "writeoff_date", "writeoff_basis", "note")
MONTHS_NOM = ["січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень",
              "вересень", "жовтень", "листопад", "грудень"]
MONTHS_GEN = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня",
              "вересня", "жовтня", "листопада", "грудня"]
PURCHASE_RE = re.compile(r"придба|покупк|закупів|обладнан|інвентар|техні|меблі|принтер|монітор|ноутбук|комп'ютер|"
                         r"стіл|стілець|шаф|стелаж|банер|прапор|м'яч|форм[аи]|футболк|стенд|скринь|сейф|колонк|проектор|"
                         r"маршрутизатор|роутер|картридж", re.I)


class InventoryError(ValueError):
    pass


# ------------------------------------------------------------------ допоміжне
def _num(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        raise InventoryError(f"Некоректне число: {v}")


def _date(v) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise InventoryError(f"Некоректна дата: {v} (очікується ДД.ММ.РРРР)")


def _nomen(v) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def fmt_date(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%d.%m.%Y") if iso else ""


def _clean(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if k not in FIELDS:
            continue
        if k in ("qty", "price"):
            out[k] = _num(v)
        elif k in ("received", "writeoff_date"):
            out[k] = _date(v)
        elif k == "group_id":
            out[k] = int(v)
        elif k == "nomenclature":
            out[k] = _nomen(v)
        else:
            out[k] = (str(v).strip() or None) if v is not None else None
    if "name" in out and not out["name"]:
        raise InventoryError("Найменування інвентаря обов'язкове")
    for k in ("qty", "price"):
        if out.get(k) is not None and out[k] < 0:
            raise InventoryError("Кількість і вартість не можуть бути від'ємними")
    return out


def _history(item_id: int, actor: str, action: str, changes: dict | None = None) -> None:
    db.ex("INSERT INTO inventory_history(item_id,ts,actor,action,changes) VALUES(?,?,?,?,?)", item_id, db.now_iso(), actor,
          action, json.dumps(changes or {}, ensure_ascii=False, default=str))


# ------------------------------------------------------------------ шапка журналу
def meta() -> dict:
    m = db.kv_get("inventory_meta") or {}
    return {"started": m.get("started"), "finished": m.get("finished"),
            "title": m.get("title") or "Первинної профспілкової організації студентів Одеського національного економічного університету"}


def set_meta(values: dict, actor: str) -> dict:
    m = meta()
    for k in ("started", "finished"):
        if k in values:
            m[k] = _date(values[k])
    if values.get("title"):
        m["title"] = str(values["title"]).strip()
    db.kv_set("inventory_meta", m)
    db.audit(actor, "inventory_meta", "inventory", m)
    return m


def date_phrase(iso: str | None) -> str:
    if not iso:
        return '"__" ________ 20__ р.'
    d = date.fromisoformat(iso)
    return f'"{d.day:02d}" {MONTHS_GEN[d.month - 1]} {d.year} р.'


# ------------------------------------------------------------------ групи
def groups() -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM inventory_groups ORDER BY ord, id")]


def add_group(name: str, code: str | None, actor: str) -> dict:
    name = (name or "").strip()
    if not name:
        raise InventoryError("Вкажіть назву групи (субрахунку)")
    ord_ = (db.q1("SELECT MAX(ord) m FROM inventory_groups")["m"] or 0) + 1
    gid = db.ex("INSERT INTO inventory_groups(ord,code,name) VALUES(?,?,?)", ord_, (code or "").strip() or None, name)
    db.audit(actor, "inventory_group_add", f"group:{gid}", {"name": name, "code": code})
    return dict(db.q1("SELECT * FROM inventory_groups WHERE id=?", gid))


def update_group(gid: int, values: dict, actor: str) -> dict:
    g = db.q1("SELECT * FROM inventory_groups WHERE id=?", gid)
    if not g:
        raise InventoryError("Групу не знайдено")
    name = (values.get("name") if "name" in values else g["name"]) or g["name"]
    code = values.get("code") if "code" in values else g["code"]
    ord_ = int(values["ord"]) if values.get("ord") not in (None, "") else g["ord"]
    db.ex("UPDATE inventory_groups SET name=?, code=?, ord=? WHERE id=?", name.strip(), (code or "").strip() or None, ord_, gid)
    db.audit(actor, "inventory_group_edit", f"group:{gid}", values)
    return dict(db.q1("SELECT * FROM inventory_groups WHERE id=?", gid))


def delete_group(gid: int, actor: str) -> None:
    n = db.q1("SELECT COUNT(*) n FROM inventory_items WHERE group_id=? AND deleted=0", gid)["n"]
    if n:
        raise InventoryError("У групі є позиції — спершу перенесіть їх до іншої групи")
    db.ex("DELETE FROM inventory_groups WHERE id=?", gid)
    db.audit(actor, "inventory_group_delete", f"group:{gid}")


# ------------------------------------------------------------------ позиції
def _items_rows(include_deleted: bool = False):
    sql = ("SELECT i.* FROM inventory_items i JOIN inventory_groups g ON g.id=i.group_id "
           + ("" if include_deleted else "WHERE i.deleted=0 ") + "ORDER BY g.ord, g.id, i.ord, i.id")
    return db.q(sql)


def journal() -> dict:
    gs = groups()
    by_group: dict[int, list] = {g["id"]: [] for g in gs}
    n = 0
    for r in _items_rows():
        n += 1
        it = dict(r)
        it["no"] = n
        it["total"] = round((it["qty"] or 0) * (it["price"] or 0), 2)
        it["written_off"] = bool(it["writeoff_date"] or it["writeoff_basis"])
        it["writeoff_text"] = ", ".join(x for x in (fmt_date(it["writeoff_date"]), it["writeoff_basis"] or "") if x)
        by_group.setdefault(it["group_id"], []).append(it)
    out_groups = []
    tot_active = tot_off = 0.0
    units = qty_active = 0
    for g in gs:
        items = by_group.get(g["id"], [])
        active = [i for i in items if not i["written_off"]]
        ga = round(sum(i["total"] for i in active), 2)
        go = round(sum(i["total"] for i in items if i["written_off"]), 2)
        tot_active += ga
        tot_off += go
        units += len(active)
        qty_active += sum(i["qty"] or 0 for i in active)
        out_groups.append({**g, "items": items, "total_active": ga, "total_written_off": go,
                           "count": len(items), "count_active": len(active)})
    all_items = [i for g in out_groups for i in g["items"]]
    return {
        "meta": meta(), "groups": out_groups,
        "totals": {"active": round(tot_active, 2), "written_off": round(tot_off, 2), "positions": len(all_items),
                   "positions_active": units, "quantity_active": qty_active},
        "units": sorted({i["unit"] for i in all_items if i["unit"]} | {"шт.", "пар.", "компл.", "м", "кг", "л", "упак."}),
        "locations": sorted({i["location"] for i in all_items if i["location"]}),
        "checks": checks(all_items),
    }


def get_item(item_id: int) -> dict:
    r = db.q1("SELECT * FROM inventory_items WHERE id=?", item_id)
    if not r:
        raise InventoryError("Позицію не знайдено")
    it = dict(r)
    it["history"] = [dict(h) for h in db.q("SELECT ts, actor, action, changes FROM inventory_history WHERE item_id=? ORDER BY id DESC", item_id)]
    return it


def add_item(fields: dict, actor: str, source: str = "manual") -> dict:
    f = _clean(fields)
    if not f.get("name"):
        raise InventoryError("Найменування інвентаря обов'язкове")
    if not f.get("group_id"):
        gs = groups()
        if not gs:
            f["group_id"] = add_group("Субрахунок 1", None, actor)["id"]
        else:
            f["group_id"] = gs[-1]["id"]
    if not db.q1("SELECT 1 FROM inventory_groups WHERE id=?", f["group_id"]):
        raise InventoryError("Групу не знайдено")
    ord_ = (db.q1("SELECT MAX(ord) m FROM inventory_items WHERE group_id=?", f["group_id"])["m"] or 0) + 1
    now = db.now_iso()
    cols = ["group_id", "ord", "source", "created_at", "updated_at", "created_by", "updated_by"] + [k for k in f if k != "group_id"]
    vals = [f["group_id"], ord_, source, now, now, actor, actor] + [f[k] for k in f if k != "group_id"]
    iid = db.ex(f"INSERT INTO inventory_items({','.join(cols)}) VALUES({','.join('?' * len(cols))})", *vals)
    _history(iid, actor, "create", f)
    return get_item(iid)


def update_item(item_id: int, fields: dict, actor: str) -> dict:
    return _update(item_id, fields, actor)[0]


def _update(item_id: int, fields: dict, actor: str) -> tuple[dict, bool]:
    cur = get_item(item_id)
    f = _clean(fields)
    changes = {k: {"from": cur.get(k), "to": v} for k, v in f.items() if cur.get(k) != v}
    if not changes:
        return cur, False
    if "group_id" in changes:
        f["ord"] = (db.q1("SELECT MAX(ord) m FROM inventory_items WHERE group_id=?", f["group_id"])["m"] or 0) + 1
    sets = ", ".join(f"{k}=?" for k in f) + ", updated_at=?, updated_by=?"
    db.ex(f"UPDATE inventory_items SET {sets} WHERE id=?", *f.values(), db.now_iso(), actor, item_id)
    _history(item_id, actor, "edit", changes)
    return get_item(item_id), True


def bulk_update(changes: dict[str, dict], actor: str) -> int:
    n = 0
    for iid, f in changes.items():
        n += int(_update(int(iid), f, actor)[1])
    return n


def write_off(item_id: int, when: str, basis: str, actor: str) -> dict:
    if not (basis or "").strip():
        raise InventoryError("Вкажіть підставу списання (акт, протокол, рішення)")
    d = _date(when) or date.today().isoformat()
    it = update_item(item_id, {"writeoff_date": d, "writeoff_basis": basis.strip()}, actor)
    _history(item_id, actor, "write_off", {"date": d, "basis": basis})
    return it


def restore(item_id: int, actor: str) -> dict:
    db.ex("UPDATE inventory_items SET writeoff_date=NULL, writeoff_basis=NULL, updated_at=?, updated_by=? WHERE id=?",
          db.now_iso(), actor, item_id)
    _history(item_id, actor, "restore")
    return get_item(item_id)


def delete_item(item_id: int, actor: str) -> None:
    """Видалення помилкового запису (не списання): запис ховається, історія лишається."""
    db.ex("UPDATE inventory_items SET deleted=1, updated_at=?, updated_by=? WHERE id=?", db.now_iso(), actor, item_id)
    _history(item_id, actor, "delete")


def move(item_id: int, direction: int, actor: str) -> None:
    it = get_item(item_id)
    rows = [dict(r) for r in db.q("SELECT id, ord FROM inventory_items WHERE group_id=? AND deleted=0 ORDER BY ord, id", it["group_id"])]
    ids = [r["id"] for r in rows]
    i = ids.index(item_id)
    j = i + (1 if direction > 0 else -1)
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
        for k, x in enumerate(ids, 1):
            db.ex("UPDATE inventory_items SET ord=? WHERE id=?", k, x)
        _history(item_id, actor, "move", {"direction": direction})


# ------------------------------------------------------------------ перевірки
def checks(items: list[dict]) -> list[dict]:
    out = []

    def add(name, bad, level="warn"):
        out.append({"name": name, "ok": not bad, "level": "ok" if not bad else level, "items": bad[:30]})

    add("Найменування заповнено", [i["no"] for i in items if not i["name"]], "error")
    add("Кількість більша за нуль", [i["no"] for i in items if not (i["qty"] or 0) > 0], "error")
    add("Вказано вартість за одиницю", [i["no"] for i in items if i["price"] is None])
    add("Вказано одиницю виміру", [i["no"] for i in items if not i["unit"]])
    seen: dict[str, int] = {}
    dup = []
    for i in items:
        if i["nomenclature"] and not i["written_off"]:
            if i["nomenclature"] in seen:
                dup.append(i["no"])
            seen.setdefault(i["nomenclature"], i["no"])
    add("Номенклатурні номери не повторюються", dup)
    add("Списання має підставу", [i["no"] for i in items if i["writeoff_date"] and not i["writeoff_basis"]])
    today = date.today().isoformat()
    add("Дати надходження не з майбутнього", [i["no"] for i in items if i["received"] and i["received"] > today])
    no_date = [i["no"] for i in items if not i["received"]]
    out.append({"name": f"Позицій без дати надходження: {len(no_date)} (історичні записи — за потреби заповніть)",
                "ok": True, "level": "info", "items": no_date[:30]})
    return out


# ------------------------------------------------------------------ імпорт із XLSX
def _parse_started(text: str) -> str | None:
    m = re.search(r'"?(\d{1,2})"?\s+([а-яіїєґ]+)\s+(\d{4})', text or "", re.I)
    if not m:
        return None
    word = m.group(2).lower()
    for arr in (MONTHS_NOM, MONTHS_GEN):
        if word in arr:
            return date(int(m.group(3)), arr.index(word) + 1, int(m.group(1))).isoformat()
    return None


def parse_xlsx(path: Path) -> dict:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb.worksheets[0]
    header_row = None
    for r in range(1, min(ws.max_row, 30) + 1):
        if any(isinstance(c.value, str) and "Найменування" in c.value for c in ws[r]):
            header_row = r
            break
    if header_row is None:
        raise InventoryError("У файлі не знайдено заголовок таблиці («Найменування інвентаря…»)")
    started = finished = None
    for r in range(1, header_row):
        for c in ws[r]:
            if isinstance(c.value, str) and "розпочато" in c.value.lower():
                started = _parse_started(c.value)
            if isinstance(c.value, str) and "закінчено" in c.value.lower():
                finished = _parse_started(c.value)
    groups_out: list[list[dict]] = [[]]
    for r in range(header_row + 1, ws.max_row + 1):
        a, b, cname, d, e, f, g, h, i, j, k = (ws.cell(r, col).value for col in range(1, 12))
        if isinstance(cname, str) and cname.strip().upper() == "ВСЬОГО":
            break
        if not isinstance(a, (int, float)) or not cname or isinstance(cname, (int, float)):
            continue  # порожні рядки та рядок нумерації стовпців «1 2 3 … 11»
        wo_date = wo_basis = None
        if j not in (None, ""):
            m = re.match(r"\s*(\d{2}\.\d{2}\.\d{2,4})\s*,?\s*(.*)", str(j))
            if m:
                wo_date, wo_basis = _date(m.group(1)), (m.group(2) or "").strip() or "—"
            else:
                wo_basis = str(j).strip()
        try:
            received = _date(b)
        except InventoryError:
            received = None
        groups_out[-1].append({"received": received, "name": str(cname).strip(), "unit": (str(d).strip() if d else None),
                               "qty": _num(e), "price": _num(f), "nomenclature": _nomen(h),
                               "location": (str(i).strip() if i else None), "writeoff_date": wo_date, "writeoff_basis": wo_basis})
        if k not in (None, ""):
            groups_out.append([])
    groups_out = [g for g in groups_out if g]
    return {"started": started, "finished": finished, "groups": groups_out}


def import_xlsx(path: Path, actor: str, replace: bool = False) -> dict:
    data = parse_xlsx(Path(path))
    has = db.q1("SELECT COUNT(*) n FROM inventory_items WHERE deleted=0")["n"]
    if has and not replace:
        raise InventoryError("Журнал уже заповнено. Для повної заміни підтвердьте імпорт із заміною.")
    with db.tx() as c:
        if replace:
            c.execute("UPDATE inventory_items SET deleted=1 WHERE deleted=0")
            c.execute("DELETE FROM inventory_groups WHERE id NOT IN (SELECT DISTINCT group_id FROM inventory_items)")
    existing = groups()
    n = 0
    for gi, items in enumerate(data["groups"], 1):
        g = existing[gi - 1] if gi - 1 < len(existing) else add_group(f"Субрахунок {gi}", None, actor)
        for it in items:
            add_item({**it, "group_id": g["id"]}, actor, source="import")
            n += 1
    m = meta()
    if data["started"]:
        m["started"] = data["started"]
    if data["finished"]:
        m["finished"] = data["finished"]
    db.kv_set("inventory_meta", m)
    db.audit(actor, "inventory_import", "inventory", {"items": n, "groups": len(data["groups"]), "replace": replace})
    return {"items": n, "groups": len(data["groups"]), "started": m.get("started")}


def import_initial() -> dict | None:
    if db.q1("SELECT COUNT(*) n FROM inventory_items")["n"]:
        return None
    folder = config.settings.import_dir / "inventory"
    files = sorted(folder.glob("*.xlsx")) if folder.exists() else []
    if not files:
        return None
    return import_xlsx(files[0], "system")


# ------------------------------------------------------------------ підказки з банку
def suggestions(min_amount: float = 300.0, limit: int = 30) -> list[dict]:
    from . import ledger
    linked = {r["source"][5:] for r in db.q("SELECT source FROM inventory_items WHERE source LIKE 'bank:%' AND deleted=0")}
    dismissed = set(db.kv_get("inventory_dismissed") or [])
    started = meta().get("started") or "2000-01-01"
    out = []
    for e in reversed(ledger.entries()):
        if e.kind != "out" or -e.amount < min_amount or e.date < started:
            continue
        if not e.ext_id or e.ext_id in linked or e.ext_id in dismissed:
            continue
        text = f"{e.description} {e.counterparty}"
        if not (PURCHASE_RE.search(text) or e.category in ("Господарські витрати", "Спортивна робота")):
            continue
        if re.search(r"комісі|обслуговуван|оренд|послуг|страхуван|матеріальн|виплат|винагород|під звіт", text, re.I):
            continue
        out.append({"ext_id": e.ext_id, "date": e.date, "amount": round(-e.amount, 2), "description": e.description[:200],
                    "counterparty": e.counterparty, "category": e.category})
        if len(out) >= limit:
            break
    return out


def dismiss(ext_id: str, actor: str) -> None:
    d = set(db.kv_get("inventory_dismissed") or [])
    d.add(ext_id)
    db.kv_set("inventory_dismissed", sorted(d))
    db.audit(actor, "inventory_dismiss", ext_id)


# ------------------------------------------------------------------ формування файлу
def template_path() -> Path:
    custom = config.settings.data_dir / "templates" / "inventory.xlsx"
    return custom if custom.exists() else config.settings.templates_dir / "inventory.xlsx"


def render_xlsx(out: Path) -> Path:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.worksheet.properties import PageSetupProperties

    j = journal()
    wb = openpyxl.load_workbook(template_path())
    ws = wb.worksheets[0]
    # стилі зразкових рядків шаблону: звичайна позиція (5) і остання в групі (з нижньою межею)
    first = 5
    proto = {c: copy(ws.cell(first, c)._style) for c in range(1, 12)}
    if ws.max_row >= first:
        ws.delete_rows(first, ws.max_row - first + 1)
    m = j["meta"]
    for r in range(1, first):
        for c in ws[r]:
            if isinstance(c.value, str) and "розпочато" in c.value.lower():
                c.value = f"розпочато: {date_phrase(m.get('started'))}"
            elif isinstance(c.value, str) and "закінчено" in c.value.lower():
                c.value = f"закінчено: {date_phrase(m.get('finished'))}"
    thin = Side(style="thin", color="808080")
    med = Side(style="medium", color="000000")
    grid = Border(left=thin, right=thin, top=thin, bottom=thin)
    r = first
    group_total_cells = []
    for g in j["groups"]:
        if not g["items"]:
            continue
        g_first = r
        for it in g["items"]:
            vals = [it["no"], datetime.fromisoformat(it["received"]) if it["received"] else None, it["name"], it["unit"],
                    it["qty"], it["price"], f"=F{r}*E{r}",
                    int(it["nomenclature"]) if (it["nomenclature"] or "").isdigit() and len(it["nomenclature"]) <= 15 else it["nomenclature"],
                    it["location"], it["writeoff_text"] or None, None]
            for c, v in enumerate(vals, 1):
                cell = ws.cell(r, c)
                cell._style = copy(proto[c])
                cell.value = v
                cell.border = grid
            for c in range(1, 12):
                ws.cell(r, c).alignment = Alignment(vertical="top")
            ws.cell(r, 1).alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(r, 4).alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(r, 8).alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(r, 2).number_format = "dd.mm.yyyy"
            ws.cell(r, 2).alignment = Alignment(horizontal="center", vertical="top")
            ws.cell(r, 3).alignment = Alignment(wrap_text=True, vertical="top")
            for c in (5, 6, 7, 11):
                ws.cell(r, c).alignment = Alignment(horizontal="right", vertical="top")
            for c in (6, 7, 11):
                ws.cell(r, c).number_format = "#,##0.00"
            for c in (9, 10):
                ws.cell(r, c).alignment = Alignment(wrap_text=True, vertical="top")
            if it["written_off"]:
                for c in range(1, 11):
                    ws.cell(r, c).font = Font(name="Arial", size=10, color="7F7F7F", strike=c in (3,))
            r += 1
        last = r - 1
        k = ws.cell(last, 11)
        k.value = f'=SUMPRODUCT((J{g_first}:J{last}="")*G{g_first}:G{last})'
        k.number_format = "#,##0.00"
        k.font = Font(name="Arial", size=10, bold=True)
        group_total_cells.append(f"K{last}")
        for c in range(1, 12):
            cell = ws.cell(last, c)
            cell.border = Border(left=thin, right=thin, top=thin, bottom=med)
        label = f"{g['code']} · {g['name']}" if g.get("code") else g["name"]
        ws.cell(g_first, 11).comment = None
        if g_first != last:
            ws.cell(g_first, 11).value = label
            ws.cell(g_first, 11).font = Font(name="Arial", size=8, italic=True, color="595959")
            ws.cell(g_first, 11).alignment = Alignment(wrap_text=True, vertical="top")
    ws.cell(r, 3).value = "ВСЬОГО"
    ws.cell(r, 3).font = Font(name="Arial", size=10, bold=True)
    ws.cell(r, 11).value = f"=SUM({','.join(group_total_cells)})" if group_total_cells else 0
    ws.cell(r, 11).number_format = "#,##0.00"
    ws.cell(r, 11).font = Font(name="Arial", size=10, bold=True)
    for c in range(1, 12):
        ws.cell(r, c).border = grid
    # назва журналу, заголовок таблиці — у сітку; параметри друку
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws["A1"].font = Font(name="Arial", size=12, bold=True)
    ws.row_dimensions[1].height = 54
    for row in ws.iter_rows(min_row=3, max_row=4, min_col=1, max_col=11):
        for cell in row:
            cell.border = grid
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    widths = {"A": 6, "B": 11, "C": 46, "D": 7, "E": 9, "F": 12, "G": 13, "H": 15, "I": 24, "J": 24, "K": 15}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "3:4"
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5
    ws.print_area = f"A1:K{r}"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def export(fmt: str) -> Path:
    from . import render
    out_dir = config.settings.files_dir / "inventory"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y-%m-%d")
    xlsx = render_xlsx(out_dir / f"Zhurnal_inventaria_{stamp}.xlsx")
    if fmt == "xlsx":
        return xlsx
    if fmt == "pdf":
        return render.lo_convert(xlsx, "pdf", out_dir)
    raise InventoryError("Формат: xlsx | pdf")


def save_template(content: bytes) -> Path:
    dst = config.settings.data_dir / "templates" / "inventory.xlsx"
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as t:
        t.write(content)
    parse_xlsx(Path(t.name))  # перевірка, що це журнал
    shutil.move(t.name, dst)
    return dst
