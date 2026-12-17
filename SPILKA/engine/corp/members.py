"""Реєстр членів Профспілки (п. 18.6, 21.3.6 Інструкції: ведеться в електронній формі, актуалізується щомісяця).

* ПІБ, телефон, e-mail, Telegram ID, посилання на документи й примітки зберігаються лише зашифрованими
  (corp/crypto.py, AES-256-GCM); пошук і зіставлення — за «сліпими» індексами (HMAC-SHA256).
* Факультет, група, форма навчання, контракт/бюджет, статус і дати — відкриті (фільтри, звіт про особовий склад).
* У списку контакти замасковано; повне значення відкриває член профкому кнопкою «Показати» — кожен перегляд
  записується в журнал (member_events, audit).
* Джерела даних: Excel-реєстр (імпорт Голови або пакет import/…), Телеграм-бот profBOT (bot_upsert — підписаний
  запит, за бажанням зашифрований відкритим ключем рушія), ручне редагування.
* Заяви та інші документи членства з архіву Paperless-ngx прив'язуються до запису (link_document).
"""
from __future__ import annotations

import io
import json
import re
import secrets
from datetime import datetime
from typing import Any

from . import crypto, db

STATUSES = {"applied": "Заяву подано", "member": "Член Профспілки", "rejected": "Відхилено", "left": "Вибув(-ла)"}
STATUS_FROM_TEXT = {"схвалено": "member", "прийнято": "member", "член": "member", "відхилено": "rejected",
                    "на розгляді": "applied", "подано": "applied", "очікує": "applied", "вибув": "left", "вибула": "left",
                    "знято з обліку": "left"}
FACULTIES = {"ФМЕ": "11-fme", "ФЕУП": "11-feup", "ФФБС": "11-ffbs", "ФМОІТ": "11-fmoit"}
ENC_FIELDS = ("name", "tg", "phone", "email", "links", "note")
IDX_FIELDS = ("name", "tg", "phone", "email")
OPEN_FIELDS = ("faculty", "grp", "funding", "study_form", "status", "applied_at", "decided_at", "confirmed_by")
XLSX_HEAD = ["ID", "ФІО", "Номер тел", "Пошта", "Група", "Контракт/Бюджет", "Факультет", "Форма навчання", "Статус",
             "Дата подачі", "Посилання на документ 1", "Посилання на документ 2", "Хто підтвердив"]


class MemberError(ValueError):
    pass


# ------------------------------------------------------------------ нормалізація
def norm_phone(s: Any) -> str:
    raw = str(s or "").strip().lstrip("=")
    d = re.sub(r"\D", "", raw)
    if not d:
        return ""
    if len(d) == 10 and d.startswith("0"):
        d = "38" + d
    elif len(d) == 9:
        d = "380" + d
    return "+" + d if len(d) >= 11 else raw


def norm_email(s: Any) -> str:
    e = str(s or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e) else ""


def norm_tg(s: Any) -> str:
    d = re.sub(r"\D", "", str(s or "").split(".")[0])
    return d if 5 <= len(d) <= 15 else ""


def norm_faculty(s: Any, fallback: str = "") -> str:
    t = str(s or "").strip().upper().replace(" ", "")
    for f in FACULTIES:
        if f in t:
            return f
    return fallback


def norm_status(s: Any, default: str = "member") -> str:
    t = str(s or "").strip().lower()
    if not t:
        return default
    if t in STATUSES:
        return t
    for k, v in STATUS_FROM_TEXT.items():
        if k in t:
            return v
    return default


def norm_date(s: Any) -> str | None:
    if s in (None, ""):
        return None
    if isinstance(s, datetime):
        return s.isoformat(timespec="minutes")
    t = str(s).strip()
    for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(t, fmt)
            return d.date().isoformat() if fmt in ("%d.%m.%Y", "%Y-%m-%d") else d.isoformat(timespec="minutes")
        except ValueError:
            continue
    return None


def name_key(full_name: str, order: str = "sfp") -> str:
    """Ключ зіставлення «прізвище ім'я» (по батькові не враховується). order: sfp — «Прізвище Ім'я По батькові»
    (реєстр), fps — «Ім'я По батькові ПРІЗВИЩЕ» (заява)."""
    t = [x for x in re.split(r"\s+", (full_name or "").strip()) if x]
    if not t:
        return ""
    if order == "fps":
        surname, first = t[-1], t[0]
    else:
        surname, first = t[0], (t[1] if len(t) > 1 else "")
    return crypto.norm(f"{surname} {first}")


def _aad(uid: str, field: str) -> str:
    return f"members:{uid}:{field}"


def _idx(field: str, value: str) -> str | None:
    if not value:
        return None
    if field == "name":
        return crypto.blind(name_key(value), "name")
    return crypto.blind(value, field)


# ------------------------------------------------------------------ маскування
def mask_phone(p: str | None) -> str:
    if not p:
        return ""
    d = re.sub(r"\D", "", p)
    return ("+" if p.startswith("+") else "") + "•" * max(0, len(d) - 2) + d[-2:]


def mask_email(e: str | None) -> str:
    if not e or "@" not in e:
        return ""
    user, dom = e.split("@", 1)
    return f"{user[:1]}•••@{dom}"


def mask_tg(t: str | None) -> str:
    return f"•••{t[-3:]}" if t else ""


# ------------------------------------------------------------------ читання
def _dec(r: dict, field: str) -> str | None:
    try:
        return crypto.decrypt(r.get(f"{field}_enc"), _aad(r["uid"], field))
    except crypto.CryptoError:
        return None
    except Exception:  # noqa: BLE001 — пошкоджене значення або інший ключ
        return None


def _public(r: dict, reveal: bool = False) -> dict:
    name = _dec(r, "name") or ""
    phone, email, tg = _dec(r, "phone"), _dec(r, "email"), _dec(r, "tg")
    out = {k: r.get(k) for k in ("id", "faculty", "grp", "funding", "study_form", "status", "applied_at", "decided_at",
                                 "confirmed_by", "source", "created_at", "updated_at")}
    out.update({"name": name, "status_label": STATUSES.get(r.get("status") or "", r.get("status")),
                "docs": json.loads(r.get("docs") or "[]"), "has_phone": bool(phone), "has_email": bool(email),
                "has_tg": bool(tg), "phone": mask_phone(phone), "email": mask_email(email), "tg": mask_tg(tg)})
    if reveal:
        links = _dec(r, "links")
        out.update({"phone": phone or "", "email": email or "", "tg": tg or "", "note": _dec(r, "note") or "",
                    "links": json.loads(links) if links else []})
    return out


def _row(member_id: int) -> dict:
    r = db.q1("SELECT * FROM members WHERE id=?", member_id)
    if not r:
        raise MemberError(f"Запис {member_id} у реєстрі не знайдено")
    return dict(r)


def get(member_id: int, reveal: bool = False, actor: str = "", reason: str = "") -> dict:
    r = _row(member_id)
    if reveal:
        event(member_id, actor, "reveal", {"reason": reason[:200]} if reason else None)
        db.audit(actor, "member_reveal", f"member:{member_id}")
    return _public(r, reveal)


def listing(q: str = "", faculty: str = "", status: str = "", limit: int = 5000) -> list[dict]:
    sql, args = "SELECT * FROM members WHERE 1=1", []
    if faculty:
        sql += " AND faculty=?"
        args.append(faculty)
    if status:
        sql += " AND status=?"
        args.append(status)
    raw = [dict(r) for r in db.q(sql + " LIMIT ?", *args, limit)]
    dups = {r["name_idx"] for r in db.q("SELECT name_idx FROM members WHERE name_idx IS NOT NULL GROUP BY name_idx "
                                        "HAVING COUNT(*) > 1")}
    rows = []
    for r in raw:
        p = _public(r)
        p["dup"] = r.get("name_idx") in dups
        rows.append(p)
    if q:
        nq = crypto.norm(q)
        rows = [r for r in rows if nq in crypto.norm(r["name"]) or nq in crypto.norm(r.get("grp") or "")]
    rows.sort(key=lambda r: (r.get("faculty") or "", crypto.norm(r["name"])))
    return rows


def stats() -> dict:
    by: dict = {}
    for r in db.q("SELECT faculty, status, COUNT(*) n FROM members GROUP BY faculty, status"):
        f = r["faculty"] or "—"
        by.setdefault(f, {})[r["status"]] = r["n"]
    total = sum(sum(v.values()) for v in by.values())
    members = sum(v.get("member", 0) for v in by.values())
    last = db.q1("SELECT MAX(updated_at) m FROM members")
    dup = db.q1("SELECT COUNT(*) n FROM (SELECT name_idx FROM members WHERE name_idx IS NOT NULL GROUP BY name_idx "
                "HAVING COUNT(*) > 1)")
    return {"total": total, "members": members, "by_faculty": by, "updated_at": last["m"] if last else None,
            "duplicates": dup["n"] if dup else 0, "last_import": db.kv_get("members_last_import"),
            "statuses": STATUSES, "crypto": crypto.info()}


# ------------------------------------------------------------------ вікі ППОС ОНЕУ (лише читання, знеособлено)
def wiki_summary() -> dict:
    """Лічильник для публічної вікі: скільки членів (статус «член»), розподіл за факультетами, заяви на розгляді.
    Жодних імен чи контактів — лише кількості."""
    by: dict[str, int] = {}
    applied = rows = 0
    for r in db.q("SELECT faculty, status, COUNT(*) n FROM members GROUP BY faculty, status"):
        rows += r["n"]
        if r["status"] == "member":
            by[r["faculty"] or ""] = by.get(r["faculty"] or "", 0) + r["n"]
        elif r["status"] == "applied":
            applied += r["n"]
    bureaus = [{"bureau": f"Профбюро {f}", "code": f, "count": by[f]} for f in FACULTIES if by.get(f)]
    bureaus += [{"bureau": f or "Факультет не вказано", "code": f, "count": n} for f, n in by.items() if n and f not in FACULTIES]
    last = db.q1("SELECT MAX(updated_at) m FROM members")
    imp = db.kv_get("members_last_import") or {}
    return {"count": sum(by.values()) if rows else None, "source": "registry", "system": "SPILKA",
            "as_of": db.now_iso()[:10], "registry_at": (last["m"] if last else None) or imp.get("at"),
            "by_bureau": sorted(bureaus, key=lambda b: -b["count"]), "applied": applied}


def wiki_people(people: list[dict]) -> dict:
    """Факультет і група посадових осіб, яких вікі показує поіменно (лише вони). Зіставлення без розшифрування —
    за «сліпим» індексом «прізвище ім'я» в обох порядках запису (і з факультетом посади, якщо він відомий)."""
    out: dict = {}
    for p in people:
        name = (p.get("name") or "").strip()
        if not name or name in out:
            continue
        for order in ("fps", "sfp"):
            mid = find_by_key(name_key(name, order), p.get("faculty") or "")
            if mid:
                r = _row(mid)
                if r.get("status") == "member":
                    out[name] = {"faculty": r.get("faculty") or "", "group": r.get("grp") or ""}
                break
    return out


def find(*, tg: str = "", name: str = "", email: str = "", phone: str = "", faculty: str = "") -> int | None:
    """Зіставлення без розшифрування: Telegram ID → e-mail → телефон → «прізвище ім'я» (+ факультет)."""
    for field, val in (("tg", norm_tg(tg)), ("email", norm_email(email)), ("phone", norm_phone(phone))):
        if val:
            r = db.q1(f"SELECT id FROM members WHERE {field}_idx=?", crypto.blind(val, field))
            if r:
                return r["id"]
    if name:
        # однакові ПІБ на різних факультетах — різні записи (позначаються як можливі дублікати)
        rows = db.q("SELECT id, faculty FROM members WHERE name_idx=?", _idx("name", name))
        if faculty:
            rows = [r for r in rows if not r["faculty"] or r["faculty"] == faculty]
        if len(rows) == 1:
            return rows[0]["id"]
    return None


def find_by_key(key: str, faculty: str = "") -> int | None:
    """Зіставлення за готовим ключем «прізвище ім'я» (див. name_key)."""
    rows = db.q("SELECT id, faculty FROM members WHERE name_idx=?", crypto.blind(crypto.norm(key), "name"))
    if faculty:
        rows = [r for r in rows if not r["faculty"] or r["faculty"] == faculty]
    return rows[0]["id"] if len(rows) == 1 else None


# ------------------------------------------------------------------ запис
def event(member_id: int | None, actor: str, action: str, details: Any = None) -> None:
    db.ex("INSERT INTO member_events(member_id,ts,actor,action,details) VALUES(?,?,?,?,?)", member_id, db.now_iso(),
          actor or "system", action, json.dumps(details, ensure_ascii=False) if details is not None else None)


def _clean(data: dict) -> dict:
    out: dict = {}
    for k, v in data.items():
        if v is None:
            continue
        if k == "phone":
            v = norm_phone(v)
        elif k == "email":
            v = norm_email(v)
        elif k == "tg":
            v = norm_tg(v)
        elif k == "faculty":
            v = norm_faculty(v, str(v).strip())
        elif k == "status":
            v = norm_status(v)
        elif k in ("applied_at", "decided_at"):
            v = norm_date(v) or (str(v).strip() or None)
        elif k == "links":
            v = [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x or "").strip()]
        elif isinstance(v, str):
            v = " ".join(v.split()) if k == "name" else v.strip()
        out[k] = v
    return out


def _apply(uid: str, data: dict, sets: dict) -> None:
    for k, v in data.items():
        if k in ENC_FIELDS:
            plain = json.dumps(v, ensure_ascii=False) if k == "links" else v
            sets[f"{k}_enc"] = crypto.encrypt(plain or None, _aad(uid, k))
            if k in IDX_FIELDS:
                sets[f"{k}_idx"] = _idx(k, v) if v else None
        elif k in OPEN_FIELDS:
            sets[k] = v if v != "" else None


def create(data: dict, actor: str, source: str = "manual") -> int:
    data = _clean(data)
    if not data.get("name"):
        raise MemberError("Зазначте прізвище та ім'я")
    uid = secrets.token_hex(12)
    sets: dict = {"uid": uid, "source": source, "created_at": db.now_iso(), "updated_at": db.now_iso(),
                  "updated_by": actor, "status": data.get("status") or "member"}
    _apply(uid, data, sets)
    cols = ",".join(sets)
    mid = db.ex(f"INSERT INTO members({cols}) VALUES({','.join('?' * len(sets))})", *sets.values())
    event(mid, actor, "create", {"source": source, "fields": sorted(data)})
    return mid


def update(member_id: int, data: dict, actor: str, *, only_empty: bool = False, source: str = "") -> list[str]:
    """Оновити запис. only_empty — заповнити лише порожні поля (імпорт не перезаписує ручні виправлення)."""
    r = _row(member_id)
    data = _clean(data)
    changed: dict = {}
    for k, v in data.items():
        cur = _dec(r, k) if k in ENC_FIELDS else r.get(k)
        if k == "links":
            cur_l = json.loads(cur) if cur else []
            new_l = cur_l + [x for x in v if x not in cur_l]
            if new_l != cur_l:
                changed[k] = new_l
            continue
        if v in (None, "") or v == cur:
            continue
        if only_empty and cur not in (None, ""):
            continue
        changed[k] = v
    if not changed:
        return []
    sets: dict = {"updated_at": db.now_iso(), "updated_by": actor}
    _apply(r["uid"], changed, sets)
    db.ex(f"UPDATE members SET {','.join(f'{k}=?' for k in sets)} WHERE id=?", *sets.values(), member_id)
    event(member_id, actor, "update", {"fields": sorted(changed), **({"source": source} if source else {})})
    return sorted(changed)


def delete(member_id: int, actor: str) -> None:
    _row(member_id)
    db.ex("DELETE FROM members WHERE id=?", member_id)
    event(member_id, actor, "delete")
    db.audit(actor, "member_delete", f"member:{member_id}")


def link_document(member_id: int, paperless_id: int, kind: str, title: str, restricted: bool = False) -> None:
    r = _row(member_id)
    docs = json.loads(r.get("docs") or "[]")
    if any(d.get("id") == paperless_id for d in docs):
        return
    docs.append({"id": paperless_id, "kind": kind, "title": title, "restricted": restricted})
    db.ex("UPDATE members SET docs=?, updated_at=? WHERE id=?", json.dumps(docs, ensure_ascii=False), db.now_iso(), member_id)


def upsert(data: dict, actor: str, source: str, *, only_empty: bool = True) -> tuple[int, str]:
    d = _clean(data)
    mid = find(tg=d.get("tg", ""), email=d.get("email", ""), phone=d.get("phone", ""), name=d.get("name", ""),
               faculty=d.get("faculty", ""))
    if mid:
        ch = update(mid, d, actor, only_empty=only_empty, source=source)
        return mid, "updated" if ch else "same"
    return create(d, actor, source), "created"


# ------------------------------------------------------------------ Excel
def _sheet_rows(ws) -> list[dict]:
    rows = list(ws.iter_rows(values_only=True))
    head_i = next((i for i, r in enumerate(rows[:10]) if r and any(str(c or "").strip() in ("ФІО", "ПІБ") for c in r)), None)
    if head_i is None:
        return []
    head = [str(c or "").strip() for c in rows[head_i]]
    col = {h: i for i, h in enumerate(head) if h}

    def g(r, *names):
        for n in names:
            i = col.get(n)
            if i is not None and i < len(r) and r[i] not in (None, ""):
                return r[i]
        return None
    out = []
    fac_default = norm_faculty(ws.title)
    for r in rows[head_i + 1:]:
        name = g(r, "ФІО", "ПІБ")
        if not name or not str(name).strip():
            continue
        status_raw = g(r, "Статус")
        out.append({
            "name": str(name), "tg": g(r, "ID", "Telegram ID"), "phone": g(r, "Номер тел", "Телефон"),
            "email": g(r, "Пошта", "E-mail", "Email"), "grp": str(g(r, "Група") or "").strip() or None,
            "funding": g(r, "Контракт/Бюджет"), "faculty": norm_faculty(g(r, "Факультет"), fac_default) or None,
            "study_form": g(r, "Форма навчання"), "status": norm_status(status_raw, "member"),
            "applied_at": g(r, "Дата подачі"), "confirmed_by": g(r, "Хто підтвердив"),
            "links": [x for x in (g(r, "Посилання на документ 1"), g(r, "Посилання на документ 2")) if x],
        })
    return out


def import_xlsx(data: bytes, actor: str, source: str = "xlsx") -> dict:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise MemberError(f"Не вдалося прочитати Excel-файл: {e}") from e
    res = {"created": 0, "updated": 0, "same": 0, "sheets": {}}
    for ws in wb.worksheets:
        rows = _sheet_rows(ws)
        res["sheets"][ws.title] = len(rows)
        for row in rows:
            _, how = upsert(row, actor, source)
            res[how] += 1
    wb.close()
    if not any(res["sheets"].values()):
        raise MemberError("У файлі не знайдено аркушів реєстру (потрібен стовпець «ФІО»)")
    db.audit(actor, "members_import", source, {k: v for k, v in res.items() if k != "sheets"})
    db.kv_set("members_last_import", {"at": db.now_iso(), "by": actor, "source": source,
                                      **{k: res[k] for k in ("created", "updated", "same")}})
    return res


def export_xlsx(actor: str) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    rows = [dict(r) for r in db.q("SELECT * FROM members")]
    facs = sorted({r["faculty"] or "Інші" for r in rows}, key=lambda f: (f not in FACULTIES, f))
    for fac in facs or ["ФМЕ"]:
        ws = wb.create_sheet(f"Кадри — {fac}"[:31])
        ws.append(XLSX_HEAD)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical="top")
        sel = sorted((r for r in rows if (r["faculty"] or "Інші") == fac), key=lambda r: crypto.norm(_dec(r, "name") or ""))
        for r in sel:
            links = json.loads(_dec(r, "links") or "[]")
            ws.append([_dec(r, "tg") or "", _dec(r, "name") or "", _dec(r, "phone") or "", _dec(r, "email") or "",
                       r["grp"] or "", r["funding"] or "", r["faculty"] or "", r["study_form"] or "",
                       STATUSES.get(r["status"], r["status"]), r["applied_at"] or "", *(links + ["", ""])[:2],
                       r["confirmed_by"] or ""])
        for i, w in enumerate([12, 34, 16, 28, 9, 12, 9, 12, 16, 16, 30, 30, 16], 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        ws.freeze_panes = "C2"
    buf = io.BytesIO()
    wb.save(buf)
    db.audit(actor, "members_export", "xlsx", {"rows": len(rows)})
    event(None, actor, "export", {"rows": len(rows)})
    return buf.getvalue()


# ------------------------------------------------------------------ profBOT
BOT_FIELDS = {"tg_id": "tg", "telegram_id": "tg", "tg": "tg", "full_name": "name", "name": "name", "phone": "phone",
              "email": "email", "group": "grp", "grp": "grp", "faculty": "faculty", "funding": "funding",
              "study_form": "study_form", "status": "status", "applied_at": "applied_at", "decided_at": "decided_at",
              "confirmed_by": "confirmed_by", "links": "links", "note": "note"}


def bot_upsert(payload: dict, actor: str = "profBOT") -> dict:
    """Запис із Телеграм-бота: зіставлення за Telegram ID (далі e-mail/телефон/ПІБ), бот є джерелом істини для
    своїх полів (перезаписує їх)."""
    data = {BOT_FIELDS[k]: v for k, v in (payload or {}).items() if k in BOT_FIELDS}
    if not data.get("tg") and not data.get("name"):
        raise MemberError("Потрібні tg_id або full_name")
    mid, how = upsert(data, actor, "profBOT", only_empty=False)
    return {"id": mid, "result": how}


def rewrap(actor: str) -> dict:
    """Переписати всі зашифровані поля й індекси поточним ключем (після ротації CORP_DATA_KEY)."""
    n = 0
    for r in [dict(x) for x in db.q("SELECT * FROM members")]:
        plain = {f: _dec(r, f) for f in ENC_FIELDS}
        sets: dict = {}
        for f, v in plain.items():
            sets[f"{f}_enc"] = crypto.encrypt(v, _aad(r["uid"], f)) if v else None
            if f in IDX_FIELDS:
                sets[f"{f}_idx"] = _idx(f, v) if v else None
        db.ex(f"UPDATE members SET {','.join(f'{k}=?' for k in sets)} WHERE id=?", *sets.values(), r["id"])
        n += 1
    db.audit(actor, "members_rewrap", "", {"rows": n, "kid": crypto.keys()["kid"]})
    return {"rows": n, "kid": crypto.keys()["kid"]}


# ------------------------------------------------------------------ profBOT (канал link v1, corp/bot_link.py)
# Ідентифікатор запису для бота — uid (випадковий, не порядковий), як і для VNESOK («spilka:<uid>»).
BOT_STATUS_NOTE = {"member": "прийнято", "left": "вибув(-ла)", "rejected": "відхилено", "applied": "заяву подано"}


def by_uid(uid: str) -> int | None:
    r = db.q1("SELECT id FROM members WHERE uid=?", str(uid or ""))
    return r["id"] if r else None


def _uid_row(uid: str) -> dict:
    mid = by_uid(uid)
    if not mid:
        raise MemberError("Запис реєстру не знайдено")
    return _row(mid)


def bot_view(r: dict, contacts: bool) -> dict:
    """Що бачить бот: службові поля завжди; ПІБ і контакти — лише коли особу підтверджено (Telegram або номер,
    яким людина поділилася в Telegram)."""
    out = {"member_id": r["uid"], "status": r.get("status"), "faculty": r.get("faculty") or "", "group": r.get("grp") or "",
           "form": r.get("funding") or "", "study_type": r.get("study_form") or "", "tg_bound": bool(r.get("tg_idx"))}
    if contacts:
        out.update(fio=_dec(r, "name") or "", phone=_dec(r, "phone") or "", email=_dec(r, "email") or "")
    return out


def bot_find(q: dict) -> dict | None:
    """Пошук для бота: Telegram ID → телефон (лише підтверджений Telegram) → «прізвище ім'я» у межах факультету
    (+ група, якщо дає однозначність). За ПІБ контакти не віддаються: прив'язку підтверджує профбюро."""
    tg, phone = norm_tg(q.get("tg_id")), norm_phone(q.get("phone"))
    if tg:
        r = db.q1("SELECT * FROM members WHERE tg_idx=?", crypto.blind(tg, "tg"))
        if r:
            return {**bot_view(dict(r), True), "match": "tg"}
    if phone.startswith("+"):
        rows = [dict(x) for x in db.q("SELECT * FROM members WHERE phone_idx=? ORDER BY updated_at DESC",
                                      crypto.blind(phone, "phone"))]
        if rows:
            return {**bot_view(rows[0], True), "match": "phone"}
    name, faculty = str(q.get("name") or "").strip(), norm_faculty(q.get("faculty"), str(q.get("faculty") or ""))
    if name and faculty:
        rows = [dict(x) for x in db.q("SELECT * FROM members WHERE name_idx=?", _idx("name", name))]
        rows = [r for r in rows if not r.get("faculty") or r["faculty"] == faculty]
        grp = re.sub(r"\s+", "", str(q.get("group") or "")).lower()
        if grp and len(rows) > 1:
            rows = [r for r in rows if re.sub(r"\s+", "", r.get("grp") or "").lower() == grp] or rows
        if len(rows) == 1:
            return {**bot_view(rows[0], False), "match": "name"}
    return None


def bot_save(q: dict, actor: str = "profBOT") -> dict:
    """Нова заява або оновлення власного запису з бота. Новий запис створюється, якщо не знайдено запис із цим
    Telegram ID: за телефоном чи ПІБ, які людина ввела сама, чужий запис не перезаписується (можливий дублікат
    позначається в реєстрі)."""
    data = {"name": q.get("fio"), "tg": q.get("tg_id"), "phone": q.get("phone"), "email": q.get("email"),
            "faculty": q.get("faculty"), "grp": q.get("group"), "funding": q.get("form"),
            "study_form": q.get("study_type"), "status": q.get("status") or "applied"}
    data = {k: v for k, v in data.items() if v not in (None, "")}
    mid = by_uid(q["member_id"]) if q.get("member_id") else None
    if not mid and data.get("tg"):
        r = db.q1("SELECT id FROM members WHERE tg_idx=?", crypto.blind(norm_tg(data["tg"]), "tg"))
        mid = r["id"] if r else None
    if data.get("status") == "applied":
        data.setdefault("applied_at", db.now_iso()[:16])
    if mid:
        update(mid, data, actor, source="profBOT")
    else:
        if not data.get("name"):
            raise MemberError("Зазначте прізвище та ім'я")
        mid = create(data, actor, "profBOT")
    r = _row(mid)
    return {"member_id": r["uid"], "status": r["status"]}


def bot_status(uid: str, status: str, actor: str, note: str = "") -> dict:
    if status not in STATUSES:
        raise MemberError("Невідомий статус")
    r = _uid_row(uid)
    data: dict = {"status": status}
    if status == "member" and r.get("status") != "member":
        data.update(decided_at=db.now_iso()[:16], confirmed_by=actor[:120])
    changed = update(r["id"], data, actor, source="profBOT")
    if note:
        event(r["id"], actor, "bot_note", {"note": note[:300], "status": status})
    return {"member_id": uid, "status": status, "changed": changed}


def bot_bind_tg(uid: str, tg: str, actor: str) -> dict:
    r = _uid_row(uid)
    tg = norm_tg(tg)
    if not tg:
        raise MemberError("Некоректний Telegram ID")
    cur = _dec(r, "tg")
    if cur and cur != tg:
        raise MemberError("Запис уже прив'язано до іншого Telegram — змінити може Голова в реєстрі")
    other = db.q1("SELECT id FROM members WHERE tg_idx=? AND id<>?", crypto.blind(tg, "tg"), r["id"])
    if other:
        raise MemberError("Цей Telegram уже прив'язано до іншого запису реєстру")
    update(r["id"], {"tg": tg}, actor, source="profBOT")
    return {"member_id": uid, "tg_bound": True}
