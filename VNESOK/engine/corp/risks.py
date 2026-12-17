"""Ризик-аналітика ППОС ОНЕУ — за ДСТУ ISO 31000:2018 «Менеджмент ризиків. Принципи та настанови».

Модель трьох ліній:
  * перша лінія — профбюро факультетів та їхній актив: носії ризиків, виконують заходи;
  * друга лінія — Головний бухгалтер: методика, реєстр, моніторинг, комплаєнс;
  * третя лінія — ревізійна комісія: незалежна перевірка.

Оцінка: ймовірність (1–5) × вплив (1–5) = бал (1–25) → рівень (низький / помірний / високий / критичний).

Автоматичні ризики (перераховуються з даних при кожному відкритті реєстру):
  * вихід членів за власним бажанням — ймовірність за часткою виходів у попередніх кварталах,
    вплив — річні членські внески тих, хто ймовірно вийде (внески розподілено між профбюро пропорційно членам);
  * вихід у зв'язку із закінченням навчання — 4 курс з ймовірністю «1 − частка вступу до магістратури», 6 курс — 100 %;
  * порушення законодавства (податкового, стандартів звітності) і несвоєчасне подання документів — за комплаєнс-календарем
    (прострочення, найближчі строки, частка запізнень за рік, штрафи п. 120.1 ПКУ);
  * дефіцит кадрів на посадах профбюро — вакансії та очікувані вакансії (випуск, вихід) з урахуванням кадрового резерву.
Інші ризики вносить вручну Головний бухгалтер.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import analytics, db, ledger, org
from .periods import MONTHS_GEN, Period, Quarter

# ------------------------------------------------------------------ довідники
LEVELS = [  # (максимальний бал, ключ, назва, колір)
    (4, "low", "Низький", "#2e9e5b"),
    (9, "medium", "Помірний", "#d6a800"),
    (16, "high", "Високий", "#e8730c"),
    (25, "critical", "Критичний", "#d0342c"),
]
CATEGORIES = {
    "membership": "Членство",
    "legal": "Законодавство і документи",
    "staffing": "Кадри профбюро",
    "financial": "Фінансові",
    "operational": "Операційні",
    "reputational": "Репутаційні",
    "other": "Інші",
}
RESPONSES = {"reduce": "Зниження", "avoid": "Уникнення", "transfer": "Передача", "accept": "Прийняття"}
STATUSES = {"open": "Відкритий", "monitoring": "Моніторинг", "closed": "Закритий"}
LEAVE_REASONS = {"voluntary": "за власним бажанням", "graduation": "закінчення навчання", "other": "інше"}
MONTHS_NOM = ["", "січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень",
              "жовтень", "листопад", "грудень"]

DUES_ARTICLES = ("1.01", "1.01-a")              # членські профвнески
PAYOUT_ARTICLES = ("2.05", "2.06", "2.11")      # виплати фізособам → Податковий розрахунок

DEFAULT_SETTINGS: dict[str, Any] = {
    # квартальна частка виходів за власним бажанням → ймовірність 1…5 (межі включно)
    "p_rate": [0.01, 0.03, 0.06, 0.10],
    # частка річних членських внесків, яку можна втратити → вплив 1…5
    "impact_share": [0.01, 0.03, 0.07, 0.15],
    # частка випускників 4 курсу, які вступають до магістратури й лишаються в профспілці
    "continue_to_master": 0.4,
    # дата випуску (місяць-день), коли виходять 4 і 6 курси
    "graduation_md": "06-30",
    # частка очікуваних вакансій серед обов'язкових посад → ймовірність 1…5
    "staff_share": [0.0, 0.10, 0.25, 0.50],
    # частка запізнень/прострочень серед строків за рік → ймовірність 1…5
    "late_share": [0.0, 0.10, 0.25, 0.50],
    # штрафи за неподання / несвоєчасне подання податкової звітності (п. 120.1 ПКУ)
    "fine_first": 340.0,
    "fine_repeat": 1020.0,
}

DEFAULT_POSITIONS = [  # (назва, критична, синоніми)
    ("Голова профбюро", 1, "голова|голова профбюро|голова профспілкового бюро"),
    ("Заступник голови профбюро", 0, "заступник|заступник голови|заст. голови"),
    ("Секретар профбюро", 0, "секретар"),
]


def _today(today: date | None) -> date:
    return today or date.today()


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    return float(str(v).replace(" ", "").replace(" ", "").replace(",", "."))


def _int(v: Any) -> int | None:
    n = _num(v)
    return None if n is None else int(round(n))


# ------------------------------------------------------------------ налаштування методики
def settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    s.update(db.kv_get("risk_settings") or {})
    return s


def set_settings(values: dict, actor: str) -> dict:
    cur = settings()
    out = {}
    for k, default in DEFAULT_SETTINGS.items():
        if k not in values:
            continue
        v = values[k]
        if isinstance(default, list):
            arr = [float(_num(x)) for x in (v if isinstance(v, list) else str(v).split(";"))]
            if len(arr) != len(default) or arr != sorted(arr) or any(x < 0 for x in arr):
                raise ValueError(f"{k}: потрібно {len(default)} зростаючих невід'ємних меж")
            out[k] = arr
        elif k == "graduation_md":
            if not re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", str(v)):
                raise ValueError("Дата випуску у форматі ММ-ДД, напр. 06-30")
            out[k] = str(v)
        else:
            n = _num(v)
            if n is None or n < 0 or (k == "continue_to_master" and n > 1):
                raise ValueError(f"{k}: некоректне значення")
            out[k] = n
    cur.update(out)
    db.kv_set("risk_settings", {k: cur[k] for k in DEFAULT_SETTINGS})
    db.audit(actor, "risk_settings", "risk", out)
    return settings()


def band(x: float, thresholds: list[float]) -> int:
    for i, t in enumerate(thresholds):
        if x <= t + 1e-12:
            return i + 1
    return 5


def level(score: int | None) -> dict | None:
    if not score:
        return None
    for top, key, label, color in LEVELS:
        if score <= top:
            return {"key": key, "label": label, "color": color}
    return None


# ------------------------------------------------------------------ профбюро
def _abbr(name: str) -> str:
    stop = {"та", "і", "й", "з", "із", "до", "в", "у", "на", "of", "and"}
    words = [w for w in re.split(r"[\s,\-–—()«»\"']+", name) if w and w.lower() not in stop]
    letters = "".join(w[0].upper() for w in words if len(w) > 2)
    return letters[:8] or name[:8]


def bureaus(active_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM bureaus" + (" WHERE active=1" if active_only else "") + " ORDER BY ord, name"
    return [dict(r) for r in db.q(sql)]


def bureau_name(bid: int | None) -> str:
    if not bid:
        return "ППОС ОНЕУ (загалом)"
    r = db.q1("SELECT name, code FROM bureaus WHERE id=?", bid)
    return r["name"] if r else f"Профбюро #{bid}"


def ensure_bureau(name: str, code: str | None = None) -> int:
    name = re.sub(r"\s+", " ", (name or "").strip())
    if not name:
        raise ValueError("Порожня назва профбюро")
    r = db.q1("SELECT id FROM bureaus WHERE lower(name)=lower(?) OR (code IS NOT NULL AND lower(code)=lower(?))", name, name)
    if r:
        return r["id"]
    ordn = (db.q1("SELECT COALESCE(MAX(ord),0)+1 AS n FROM bureaus")["n"])
    if not code and len(name) <= 8 and " " not in name:      # «ФЕУП», «ФМЕ» — це вже абревіатура
        code = name
    return db.ex("INSERT INTO bureaus(code,name,ord,active) VALUES(?,?,?,1)", code or _abbr(name), name, ordn)


def save_bureau(fields: dict, actor: str, bid: int | None = None) -> dict:
    name = re.sub(r"\s+", " ", str(fields.get("name") or "").strip())
    code = str(fields.get("code") or "").strip() or (_abbr(name) if name else None)
    if bid is None:
        bid = ensure_bureau(name, code)
    else:
        if not db.q1("SELECT id FROM bureaus WHERE id=?", bid):
            raise KeyError("Профбюро не знайдено")
        sets, args = [], []
        for k in ("name", "code", "note"):
            if k in fields:
                sets.append(f"{k}=?")
                args.append(str(fields[k]).strip() or None)
        if "ord" in fields:
            sets.append("ord=?")
            args.append(_int(fields["ord"]) or 0)
        if "active" in fields:
            sets.append("active=?")
            args.append(1 if fields["active"] in (1, True, "1", "true") else 0)
        if sets:
            db.ex(f"UPDATE bureaus SET {', '.join(sets)} WHERE id=?", *args, bid)
    db.audit(actor, "bureau_save", f"bureau:{bid}", fields)
    return dict(db.q1("SELECT * FROM bureaus WHERE id=?", bid))


# ------------------------------------------------------------------ посади й кадровий резерв
def positions() -> list[dict]:
    if not db.q1("SELECT id FROM positions LIMIT 1"):
        for i, (t, crit, al) in enumerate(DEFAULT_POSITIONS):
            db.ex("INSERT INTO positions(title,critical,ord,aliases) VALUES(?,?,?,?)", t, crit, i + 1, al)
    return [dict(r) for r in db.q("SELECT * FROM positions ORDER BY ord, id")]


def save_position(fields: dict, actor: str, pid: int | None = None) -> dict:
    title = str(fields.get("title") or "").strip()
    if pid is None:
        if not title:
            raise ValueError("Вкажіть назву посади")
        ordn = db.q1("SELECT COALESCE(MAX(ord),0)+1 AS n FROM positions")["n"]
        pid = db.ex("INSERT INTO positions(title,critical,ord,aliases) VALUES(?,?,?,?)", title,
                    1 if fields.get("critical") in (1, True, "1", "true") else 0, ordn, str(fields.get("aliases") or ""))
    else:
        sets, args = [], []
        if "title" in fields and title:
            sets.append("title=?")
            args.append(title)
        if "critical" in fields:
            sets.append("critical=?")
            args.append(1 if fields["critical"] in (1, True, "1", "true") else 0)
        if "aliases" in fields:
            sets.append("aliases=?")
            args.append(str(fields["aliases"] or ""))
        if "ord" in fields:
            sets.append("ord=?")
            args.append(_int(fields["ord"]) or 0)
        if sets:
            db.ex(f"UPDATE positions SET {', '.join(sets)} WHERE id=?", *args, pid)
    db.audit(actor, "position_save", f"position:{pid}", fields)
    return dict(db.q1("SELECT * FROM positions WHERE id=?", pid))


def delete_position(pid: int, actor: str) -> None:
    db.ex("DELETE FROM staff WHERE position_id=?", pid)
    db.ex("DELETE FROM positions WHERE id=?", pid)
    db.audit(actor, "position_delete", f"position:{pid}")


def match_position(title: str) -> int | None:
    t = re.sub(r"\s+", " ", (title or "").strip().lower())
    if not t:
        return None
    best = None
    for p in positions():
        names = [p["title"].lower()] + [a.strip().lower() for a in (p["aliases"] or "").split("|") if a.strip()]
        for n in names:
            if t == n:
                return p["id"]
            if n and (t.startswith(n) or n in t) and (best is None or len(n) > best[1]):
                best = (p["id"], len(n))
    return best[0] if best else None


def staff(bureau_id: int | None = None) -> list[dict]:
    sql = ("SELECT s.*, p.title AS position, p.critical FROM staff s JOIN positions p ON p.id=s.position_id"
           + (" WHERE s.bureau_id=?" if bureau_id else "") + " ORDER BY s.bureau_id, p.ord, s.id")
    return [dict(r) for r in (db.q(sql, bureau_id) if bureau_id else db.q(sql))]


def save_staff(fields: dict, actor: str, sid: int | None = None) -> dict:
    vals = {
        "bureau_id": _int(fields.get("bureau_id")),
        "position_id": _int(fields.get("position_id")),
        "holder": (str(fields.get("holder") or "").strip() or None),
        "course": _int(fields.get("course")),
        "reserve": (str(fields.get("reserve") or "").strip() or None),
    }
    if vals["course"] is not None and not 1 <= vals["course"] <= 6:
        raise ValueError("Курс — від 1 до 6")
    if sid is None:
        if not vals["bureau_id"] or not vals["position_id"]:
            raise ValueError("Оберіть профбюро і посаду")
        sid = db.ex("INSERT INTO staff(bureau_id,position_id,holder,course,reserve,source,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?)",
                    vals["bureau_id"], vals["position_id"], vals["holder"], vals["course"], vals["reserve"], "manual",
                    db.now_iso(), actor)
    else:
        sets = [f"{k}=?" for k in vals if k in fields]
        args = [vals[k] for k in vals if k in fields]
        if sets:
            db.ex(f"UPDATE staff SET {', '.join(sets)}, updated_at=?, updated_by=? WHERE id=?", *args, db.now_iso(), actor, sid)
    db.audit(actor, "staff_save", f"staff:{sid}", fields)
    return dict(db.q1("SELECT * FROM staff WHERE id=?", sid))


def delete_staff(sid: int, actor: str) -> None:
    db.ex("DELETE FROM staff WHERE id=?", sid)
    db.audit(actor, "staff_delete", f"staff:{sid}")


# ------------------------------------------------------------------ реєстр членів
COLS = {
    "full_name": ("піб", "прізвище, ім'я", "прізвище ім'я", "прізвище", "фіо", "фио", "член профспілки", "ім'я"),
    "bureau": ("профбюро", "факультет", "інститут", "структурний підрозділ", "підрозділ", "faculty"),
    "course": ("курс",),
    "level": ("освітній рівень", "освітній ступінь", "рівень", "ступінь"),
    "grp": ("група", "academic group"),
    "joined_on": ("дата вступу", "вступ", "дата заяви на вступ", "дата прийому", "прийнято"),
    "left_on": ("дата виходу", "дата вибуття", "вибув", "вихід", "дата виключення"),
    "leave_reason": ("причина виходу", "підстава виходу", "причина вибуття", "підстава вибуття", "причина"),
    "position": ("посада", "посада в профбюро", "профактив", "посада у профбюро"),
    "ext_id": ("№ квитка", "номер квитка", "профквиток", "номер профквитка", "id", "№"),
}


def _col_map(header: list[str]) -> dict[str, int]:
    norm = [re.sub(r"\s+", " ", str(h or "").strip().lower().replace("’", "'")) for h in header]
    out: dict[str, int] = {}
    for key, syns in COLS.items():
        for i, h in enumerate(norm):
            if i in out.values() or not h:
                continue
            if any(h == s or h.startswith(s) for s in syns):
                out[key] = i
                break
    return out


def _date(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        return date(y, mo, d).isoformat()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2}).*", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    return None


def _course(v: Any, level: str | None) -> int | None:
    if v is None or v == "":
        return None
    s = str(v).strip().lower()
    roman = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6}
    m = re.match(r"(\d+)", s)
    n = int(m.group(1)) if m else roman.get(s.split()[0].replace("і", "i")) if s else None
    if n is None:
        return None
    mag = "м" in s.replace("курс", "") or (level and "магіст" in level.lower())
    if mag and n <= 2:
        n += 4
    return n if 1 <= n <= 6 else None


def _reason(v: Any) -> str | None:
    s = str(v or "").strip().lower()
    if not s:
        return None
    if "бажан" in s or "власн" in s or "заяв" in s:
        return "voluntary"
    if "закінч" in s or "випуск" in s or "заверш" in s or "диплом" in s:
        return "graduation"
    return "other"


def parse_registry(path: Path) -> dict:
    """Читає реєстр членів (xlsx/csv): один член — один рядок. Повертає {members, warnings, columns}."""
    rows: list[list[Any]] = []
    if path.suffix.lower() in (".csv", ".txt"):
        import csv
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("utf-8", errors="replace")
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
        rows = [list(r) for r in csv.reader(text.splitlines(), dialect)]
    else:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
    head_i, cmap = None, {}
    for i, r in enumerate(rows[:30]):
        m = _col_map(r)
        if "bureau" in m and ("full_name" in m or "course" in m):
            head_i, cmap = i, m
            break
    if head_i is None:
        raise ValueError("Не знайдено рядок заголовків: потрібні щонайменше стовпці «Факультет»/«Профбюро» і «ПІБ» або «Курс».")
    members, warnings = [], []
    for n, r in enumerate(rows[head_i + 1:], start=head_i + 2):
        if not any(c not in (None, "") for c in r):
            continue
        get = lambda k: r[cmap[k]] if k in cmap and cmap[k] < len(r) else None  # noqa: E731
        bureau = str(get("bureau") or "").strip()
        if not bureau:
            warnings.append(f"рядок {n}: не вказано факультет/профбюро — пропущено")
            continue
        lvl = str(get("level") or "").strip() or None
        m = {
            "ext_id": (str(get("ext_id")).strip() if get("ext_id") not in (None, "") else None),
            "full_name": (str(get("full_name") or "").strip() or None),
            "bureau": bureau, "level": lvl, "course": _course(get("course"), lvl),
            "grp": (str(get("grp") or "").strip() or None),
            "joined_on": _date(get("joined_on")), "left_on": _date(get("left_on")),
            "leave_reason": _reason(get("leave_reason")),
            "position": (str(get("position") or "").strip() or None),
        }
        if m["left_on"] and not m["leave_reason"]:
            m["leave_reason"] = "other"
        if get("course") not in (None, "") and m["course"] is None:
            warnings.append(f"рядок {n}: не вдалося розпізнати курс «{get('course')}»")
        members.append(m)
    return {"members": members, "warnings": warnings, "columns": sorted(cmap)}


def _stable_ext_id(m: dict) -> str:
    """Стабільний ідентифікатор запису файлового реєстру без № квитка (сліпий індекс ПІБ + факультет)."""
    from . import vault
    name = re.sub(r"\s+", " ", (m.get("full_name") or "").strip().lower())
    key = f"{name}|{(m.get('bureau') or '').strip().lower()}"
    return "file:" + vault.blind(key, "member")[:20]


def upsert_members(records: list[dict], source: str, actor: str, replace: bool = True) -> dict:
    """Записує членів у реєстр VNESOK (ПІБ — лише зашифровано). Ідентифікатори записів стабільні, тож ручні
    позначки Головного бухгалтера (спосіб сплати, справи про виключення) переживають повторні синхронізації.
    replace=True — записи цього джерела, яких більше немає у вхідних даних, видаляються."""
    from . import vault
    seen: set[str] = set()
    created = updated = 0
    for m in records:
        if not (m.get("bureau") or "").strip():
            continue
        ext = (m.get("ext_id") or "").strip() or _stable_ext_id(m)
        if source == "import" and not ext.startswith(("file:", "import:")):
            ext = "import:" + ext
        if ext in seen:
            continue
        seen.add(ext)
        bid = ensure_bureau(m["bureau"])
        name = vault.enc((m.get("full_name") or "").strip() or None, vault.member_aad(ext))
        vals = (name, bid, m.get("course"), m.get("level"), m.get("grp"), m.get("joined_on"), m.get("left_on"),
                m.get("leave_reason"), m.get("position"), m.get("status"), m.get("pay_hint"))
        old = db.q1("SELECT id FROM members WHERE ext_id=? AND source=?", ext, source)
        if old:
            db.ex("UPDATE members SET full_name=?,bureau_id=?,course=?,level=?,grp=?,joined_on=?,left_on=?,leave_reason=?,position=?,"
                  "status=?,pay_hint=?,updated_at=? WHERE id=?", *vals, db.now_iso(), old["id"])
            updated += 1
        else:
            db.ex("INSERT INTO members(ext_id,full_name,bureau_id,course,level,grp,joined_on,left_on,leave_reason,position,status,pay_hint,"
                  "source,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", ext, *vals, source, db.now_iso())
            created += 1
    removed = 0
    if replace:
        for r in db.q("SELECT id, ext_id FROM members WHERE source=?", source):
            if r["ext_id"] not in seen:
                db.ex("DELETE FROM members WHERE id=?", r["id"])
                removed += 1
    staff_n = rebuild_registry_staff(actor)
    return {"created": created, "updated": updated, "removed": removed, "staff": staff_n}


def rebuild_registry_staff(actor: str) -> int:
    """Актив профбюро з поля «Посада» реєстру (ручні записи активу не чіпаються)."""
    from . import vault
    db.ex("DELETE FROM staff WHERE source='registry'")
    n = 0
    for r in db.q("SELECT id, ext_id, full_name, bureau_id, course, position FROM members "
                  "WHERE position IS NOT NULL AND position<>'' AND left_on IS NULL"):
        pid = match_position(r["position"])
        if pid is None:
            pid = save_position({"title": r["position"][:80]}, actor)["id"]
        db.ex("INSERT INTO staff(bureau_id,position_id,holder,course,member_id,source,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?)",
              r["bureau_id"], pid, vault.member_name(r), r["course"], r["id"], "registry", db.now_iso(), actor)
        n += 1
    return n


def import_registry(path: Path, actor: str, replace: bool = True) -> dict:
    """Імпорт реєстру з файлу (XLSX/CSV) — резервний шлях, коли зв'язок із SPILKA не налаштовано."""
    parsed = parse_registry(path)
    res = upsert_members(parsed["members"], "import", actor, replace)
    db.kv_set("registry_imported", {"at": db.now_iso(), "by": actor, "file": path.name, "count": len(parsed["members"]), "source": "file"})
    db.audit(actor, "registry_import", "risk", {"file": path.name, "members": len(parsed["members"]), "replace": replace})
    return {"members": len(parsed["members"]), "staff": res["staff"], "bureaus": len(bureaus()),
            "warnings": parsed["warnings"][:50], "columns": parsed["columns"]}


def registry_template(out: Path) -> Path:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Реєстр членів"
    head = ["№ квитка", "ПІБ", "Факультет", "Курс", "Освітній рівень", "Група", "Дата вступу", "Дата виходу",
            "Причина виходу", "Посада в профбюро"]
    ws.append(head)
    ws.append(["000123", "Олена КОВАЛЬ", "Факультет економіки, управління та права", 2, "бакалавр", "38П", "01.09.2025", "", "", ""])
    ws.append(["000124", "Петро МЕЛЬНИК", "Факультет економіки, управління та права", 4, "бакалавр", "41Е", "05.09.2023", "", "",
               "Голова профбюро"])
    ws.append(["000125", "Ірина БОНДАР", "Факультет економіки, управління та права", 3, "бакалавр", "21Ф", "02.09.2024", "10.10.2026",
               "за власним бажанням", ""])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E8E0F5")
    for col, w in zip("ABCDEFGHIJ", (12, 28, 42, 7, 16, 9, 13, 13, 22, 24)):
        ws.column_dimensions[col].width = w
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def members_list() -> list[dict]:
    """Реєстр із розшифрованими ПІБ — лише для Голови й Головного бухгалтера (перевіряє API)."""
    from . import vault
    out = []
    for r in db.q("SELECT m.*, b.name AS bureau, b.code AS bureau_code, b.ord AS bureau_ord FROM members m "
                  "LEFT JOIN bureaus b ON b.id=m.bureau_id"):
        d = dict(r)
        d["full_name"] = vault.member_name(r)
        out.append(d)
    out.sort(key=lambda d: (d.get("bureau_ord") or 0, d.get("bureau") or "", d.get("course") or 0, d["full_name"].lower()))
    return out


# ------------------------------------------------------------------ рух членства
def _members_by_bureau() -> dict[int, list]:
    out: dict[int, list] = {}
    for r in db.q("SELECT bureau_id, course, joined_on, left_on, leave_reason FROM members"):
        out.setdefault(r["bureau_id"], []).append(r)
    return out


def _has_exit_data() -> bool:
    return bool(db.q1("SELECT 1 FROM members WHERE left_on IS NOT NULL LIMIT 1"))


def _moves_from_members(rows: list, q: Quarter) -> dict:
    s, e = q.start.isoformat(), q.end.isoformat()
    active_at = lambda r, d: (not r["joined_on"] or r["joined_on"] < d) and (not r["left_on"] or r["left_on"] >= d)  # noqa: E731
    start = [r for r in rows if active_at(r, s)]
    courses: dict[str, int] = {}
    for r in start:
        if r["course"]:
            courses[str(r["course"])] = courses.get(str(r["course"]), 0) + 1
    left = [r for r in rows if r["left_on"] and s <= r["left_on"] <= e]
    return {
        "start_count": len(start),
        "joined": len([r for r in rows if r["joined_on"] and s <= r["joined_on"] <= e]),
        "left_voluntary": len([r for r in left if r["leave_reason"] == "voluntary"]),
        "left_graduation": len([r for r in left if r["leave_reason"] == "graduation"]),
        "left_other": len([r for r in left if r["leave_reason"] not in ("voluntary", "graduation")]),
        "courses": courses,
    }


def quarter_moves(bureau_id: int, q: Quarter, by_bureau: dict | None = None, exit_data: bool | None = None) -> dict:
    """Рух членства профбюро за квартал: з реєстру, уточнений ручними даними (вони мають пріоритет)."""
    by_bureau = _members_by_bureau() if by_bureau is None else by_bureau
    exit_data = _has_exit_data() if exit_data is None else exit_data
    rows = by_bureau.get(bureau_id, [])
    out = {"start_count": None, "joined": None, "left_voluntary": None, "left_graduation": None, "left_other": None,
           "courses": {}, "source": None, "exits_known": False}
    if rows:
        out.update(_moves_from_members(rows, q))
        out["source"] = "registry"
        out["exits_known"] = exit_data
        if not exit_data:
            for k in ("left_voluntary", "left_graduation", "left_other"):
                out[k] = None
    man = db.q1("SELECT * FROM membership_moves WHERE bureau_id=? AND quarter=?", bureau_id, q.key)
    if man:
        for k in ("start_count", "joined", "left_voluntary", "left_graduation", "left_other"):
            if man[k] is not None:
                out[k] = man[k]
        if man["courses"]:
            c = json.loads(man["courses"])
            if any(v for v in c.values()):
                out["courses"] = c
        out["source"] = "manual" if not rows else "registry+manual"
        if man["left_voluntary"] is not None:
            out["exits_known"] = True
        out["updated_at"], out["updated_by"] = man["updated_at"], man["updated_by"]
    return out


def set_moves(bureau_id: int, quarter: str, values: dict, actor: str) -> dict:
    Quarter.parse(quarter)
    cur = db.q1("SELECT * FROM membership_moves WHERE bureau_id=? AND quarter=?", bureau_id, quarter)
    vals = {k: (_int(values[k]) if k in values else (cur[k] if cur else None))
            for k in ("start_count", "joined", "left_voluntary", "left_graduation", "left_other")}
    for k, v in vals.items():
        if v is not None and v < 0:
            raise ValueError("Кількість не може бути від'ємною")
    courses = values.get("courses")
    if courses is not None:
        courses = {str(k): _int(v) or 0 for k, v in courses.items() if str(k) in {"1", "2", "3", "4", "5", "6"}}
    elif cur and cur["courses"]:
        courses = json.loads(cur["courses"])
    db.ex("INSERT OR REPLACE INTO membership_moves(bureau_id,quarter,start_count,joined,left_voluntary,left_graduation,left_other,"
          "courses,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?)", bureau_id, quarter, vals["start_count"], vals["joined"],
          vals["left_voluntary"], vals["left_graduation"], vals["left_other"], json.dumps(courses or {}), db.now_iso(), actor)
    db.audit(actor, "moves_save", f"bureau:{bureau_id}", {"quarter": quarter, **vals})
    return quarter_moves(bureau_id, Quarter.parse(quarter))


def bureau_now(bureau_id: int, today: date, by_bureau: dict | None = None) -> dict:
    """Поточна чисельність і розподіл за курсами."""
    by_bureau = _members_by_bureau() if by_bureau is None else by_bureau
    rows = by_bureau.get(bureau_id, [])
    t = today.isoformat()
    if rows:
        act = [r for r in rows if (not r["joined_on"] or r["joined_on"] <= t) and (not r["left_on"] or r["left_on"] > t)]
        courses: dict[str, int] = {}
        for r in act:
            if r["course"]:
                courses[str(r["course"])] = courses.get(str(r["course"]), 0) + 1
        return {"active": len(act), "courses": courses, "source": "registry"}
    q = Quarter.of(today)
    for _ in range(4):
        m = quarter_moves(bureau_id, q, by_bureau)
        if m["start_count"] is not None:
            active = m["start_count"] + (m["joined"] or 0) - sum(m[k] or 0 for k in ("left_voluntary", "left_graduation", "left_other"))
            return {"active": max(active, 0), "courses": m["courses"] or {}, "source": "manual"}
        q = q.prev()
    return {"active": 0, "courses": {}, "source": None}


def moves_table(today: date | None = None, quarters: int = 4) -> dict:
    today = _today(today)
    qs = []
    q = Quarter.of(today)
    for _ in range(quarters + 1):
        qs.append(q)
        q = q.prev()
    qs.reverse()
    byb, exit_data = _members_by_bureau(), _has_exit_data()
    rows = []
    for b in bureaus():
        rows.append({"bureau": b, "now": bureau_now(b["id"], today, byb),
                     "quarters": {x.key: quarter_moves(b["id"], x, byb, exit_data) for x in qs}})
    return {"quarters": [{"key": x.key, "label": x.short, "current": x == Quarter.of(today)} for x in qs], "rows": rows,
            "registry": db.kv_get("registry_imported"), "exit_data": exit_data}


# ------------------------------------------------------------------ фінансова база (внески)
def dues_base(today: date | None = None, es: list | None = None) -> dict:
    today = _today(today)
    es = ledger.entries() if es is None else es
    cur = Quarter.of(today)
    qs = [cur.prev()]
    for _ in range(3):
        qs.append(qs[-1].prev())
    by_q = {x.key: 0.0 for x in qs}
    for e in es:
        if e.article not in DUES_ARTICLES:
            continue
        d = date.fromisoformat(e.date)
        k = Quarter.of(d).key
        if k in by_q:
            by_q[k] += analytics._val(e, "income")
    year = sum(by_q.values())
    last = by_q[qs[0].key]
    byb = _members_by_bureau()
    members_now = sum(bureau_now(b["id"], today, byb)["active"] for b in bureaus())
    start_last = sum((quarter_moves(b["id"], qs[0], byb)["start_count"] or 0) for b in bureaus())
    base_members = start_last or members_now
    per_q = (last / base_members) if base_members and last else ((year / 4 / members_now) if members_now and year else 0.0)
    return {"year": round(year, 2), "last_quarter": round(last, 2), "last_quarter_key": qs[0].key,
            "by_quarter": {k: round(v, 2) for k, v in by_q.items()}, "members": members_now,
            "per_member_quarter": round(per_q, 2), "per_member_year": round(per_q * 4, 2)}


# ------------------------------------------------------------------ комплаєнс-календар
DEFAULT_ITEMS = [
    {"code": "tax_npo_report", "title": "Звіт про використання доходів (прибутків) неприбуткової організації з річною фінансовою звітністю",
     "basis": "пп. 133.4.6, п. 46.2, пп. 49.18.3 ПКУ — протягом 60 днів після закінчення року; штраф — п. 120.1 ПКУ",
     "authority": "ДПС", "group_key": "tax", "recurrence": "annual", "rule": {"type": "after_year", "days": 60},
     "fine": 340, "severity": 5, "responsible": "Головний бухгалтер", "condition": "", "auto": ""},
    {"code": "stat_fin_report", "title": "Річна фінансова звітність до органів державної статистики",
     "basis": "Порядок подання фінансової звітності (постанова КМУ № 419), п. 5 — не пізніше 28 лютого",
     "authority": "Держстат", "group_key": "standards", "recurrence": "annual", "rule": {"type": "annual_md", "month": 2, "day": 28},
     "fine": None, "severity": 3, "responsible": "Головний бухгалтер", "condition": "", "auto": ""},
    {"code": "tax_payroll_calc", "title": "Податковий розрахунок сум доходу, ПДФО, військового збору та ЄСВ",
     "basis": "пп. 49.18.1, п. 51.1 ПКУ; Закон № 2464-VI — юрособи щомісяця протягом 20 днів після звітного місяця; штраф — п. 120.1 ПКУ",
     "authority": "ДПС", "group_key": "tax", "recurrence": "monthly", "rule": {"type": "after_month", "days": 20},
     "fine": 340, "severity": 3, "responsible": "Головний бухгалтер",
     "condition": "Лише за місяці з виплатами фізособам (матеріальна допомога, профспілкові виплати, зарплата)", "auto": "payments"},
    {"code": "int_zvit", "title": "Затвердження Звіту про виконання кошторису за півріччя",
     "basis": "Внутрішній строк ППОС (вікно подання з приміток до бланка Звіту)",
     "authority": "ППОС", "group_key": "internal", "recurrence": "halfyear", "rule": {"type": "zvit"},
     "fine": None, "severity": 3, "responsible": "Голова, Головний бухгалтер", "condition": "", "auto": "zvit"},
    {"code": "int_kosht", "title": "Затвердження Кошторису на наступне півріччя",
     "basis": "Внутрішній строк ППОС (вікно подання з приміток до бланка Кошторису)",
     "authority": "ППОС", "group_key": "internal", "recurrence": "halfyear", "rule": {"type": "kosht"},
     "fine": None, "severity": 3, "responsible": "Голова, Головний бухгалтер", "condition": "", "auto": "kosht"},
    {"code": "int_compliance", "title": "Квартальний «Комплаєнс»",
     "basis": "Внутрішній строк ППОС: протягом 15 днів після закінчення кварталу",
     "authority": "ППОС", "group_key": "internal", "recurrence": "quarterly", "rule": {"type": "after_quarter", "days": 15},
     "fine": None, "severity": 2, "responsible": "Головний бухгалтер", "condition": "", "auto": "compliance"},
    {"code": "int_bcp", "title": "«План безперервності» на квартал",
     "basis": "Внутрішній строк ППОС: до початку кварталу, на який складено план",
     "authority": "ППОС", "group_key": "internal", "recurrence": "quarterly", "rule": {"type": "before_quarter"},
     "fine": None, "severity": 2, "responsible": "Головний бухгалтер", "condition": "", "auto": "bcp"},
    {"code": "bureau_moves", "title": "Звіт профбюро про рух членства за квартал (вступ, вихід, курси)",
     "basis": "Внутрішній строк ППОС: протягом 10 днів після закінчення кварталу (змініть за потреби)",
     "authority": "Профбюро", "group_key": "bureau", "recurrence": "quarterly", "rule": {"type": "after_quarter", "days": 10},
     "fine": None, "severity": 2, "responsible": "Голова профбюро", "condition": "", "auto": "moves"},
]
GROUP_LABELS = {"tax": "Податкове законодавство", "standards": "Стандарти й інша звітність",
                "internal": "Внутрішні документи ППОС", "bureau": "Документи профбюро"}
SHIFT_AUTHORITIES = ("ДПС", "Держстат")  # перенесення з вихідного на наступний робочий день (п. 49.20 ПКУ)


def compliance_items(active_only: bool = False) -> list[dict]:
    if not db.q1("SELECT id FROM compliance_items LIMIT 1"):
        for i, it in enumerate(DEFAULT_ITEMS):
            db.ex("INSERT INTO compliance_items(code,title,basis,authority,group_key,recurrence,rule,fine,severity,responsible,"
                  "condition,auto,builtin,active,ord) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,1,?)", it["code"], it["title"], it["basis"],
                  it["authority"], it["group_key"], it["recurrence"], json.dumps(it["rule"]), it["fine"], it["severity"],
                  it["responsible"], it["condition"], it["auto"], i + 1)
    rows = db.q("SELECT * FROM compliance_items" + (" WHERE active=1" if active_only else "") + " ORDER BY ord, id")
    out = []
    for r in rows:
        d = dict(r)
        d["rule"] = json.loads(d["rule"] or "{}")
        d["group_label"] = GROUP_LABELS.get(d["group_key"], d["group_key"])
        out.append(d)
    return out


def save_item(fields: dict, actor: str, iid: int | None = None) -> dict:
    allowed_rec = ("annual", "quarterly", "monthly", "halfyear", "once")
    vals: dict[str, Any] = {}
    for k in ("title", "basis", "authority", "responsible", "condition"):
        if k in fields:
            vals[k] = str(fields[k] or "").strip() or None
    if "group_key" in fields:
        if fields["group_key"] not in GROUP_LABELS:
            raise ValueError("Група: tax | standards | internal | bureau")
        vals["group_key"] = fields["group_key"]
    if "fine" in fields:
        vals["fine"] = _num(fields["fine"])
    if "severity" in fields:
        sev = _int(fields["severity"])
        if not sev or not 1 <= sev <= 5:
            raise ValueError("Вплив — від 1 до 5")
        vals["severity"] = sev
    if "active" in fields:
        vals["active"] = 1 if fields["active"] in (1, True, "1", "true") else 0
    if "recurrence" in fields or "rule" in fields:
        rec = fields.get("recurrence")
        rule = fields.get("rule") or {}
        if rec is not None:
            if rec not in allowed_rec:
                raise ValueError("Періодичність: annual | quarterly | monthly | halfyear | once")
            vals["recurrence"] = rec
        if rule:
            if rule.get("type") == "date":
                date.fromisoformat(rule["date"])
            elif rule.get("type") in ("after_year", "after_month", "after_quarter"):
                rule["days"] = int(rule.get("days") or 0)
            elif rule.get("type") == "annual_md":
                date(2001, int(rule["month"]), int(rule["day"]))
            vals["rule"] = json.dumps(rule)
    if iid is None:
        if not vals.get("title"):
            raise ValueError("Вкажіть назву зобов'язання")
        vals.setdefault("group_key", "standards")
        vals.setdefault("recurrence", "once")
        vals.setdefault("rule", json.dumps({"type": "date", "date": date.today().isoformat()}))
        vals.setdefault("severity", 3)
        code = "custom_" + db.now_iso().replace(":", "").replace("-", "")[:15]
        ordn = db.q1("SELECT COALESCE(MAX(ord),0)+1 AS n FROM compliance_items")["n"]
        cols = ["code", "builtin", "active", "ord"] + list(vals)
        iid = db.ex(f"INSERT INTO compliance_items({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                    code, 0, vals.pop("active", 1), ordn, *vals.values())
    elif vals:
        db.ex(f"UPDATE compliance_items SET {', '.join(k + '=?' for k in vals)} WHERE id=?", *vals.values(), iid)
    db.audit(actor, "compliance_item", f"citem:{iid}", fields)
    return next(i for i in compliance_items() if i["id"] == iid)


def delete_item(iid: int, actor: str) -> None:
    r = db.q1("SELECT builtin FROM compliance_items WHERE id=?", iid)
    if not r:
        raise KeyError("Зобов'язання не знайдено")
    if r["builtin"]:
        db.ex("UPDATE compliance_items SET active=0 WHERE id=?", iid)
    else:
        db.ex("DELETE FROM compliance_events WHERE item_id=?", iid)
        db.ex("DELETE FROM compliance_items WHERE id=?", iid)
    db.audit(actor, "compliance_item_delete", f"citem:{iid}")


def _shift(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _occurrences(item: dict, frm: date, to: date) -> list[tuple[str, str, date]]:
    """(ключ періоду, назва періоду, строк) для зобов'язання у вікні [frm, to] за строком."""
    rule, rec = item["rule"], item["recurrence"]
    out: list[tuple[str, str, date]] = []
    t = rule.get("type")
    if t == "date":
        d = date.fromisoformat(rule["date"])
        out.append((f"D{d.isoformat()}", "разово", d))
    elif t in ("after_year", "annual_md"):
        for y in range(frm.year - 2, to.year + 1):
            due = date(y, 12, 31) + timedelta(days=rule.get("days", 0)) if t == "after_year" else \
                date(y + 1, int(rule["month"]), int(rule["day"]))
            out.append((f"Y{y}", f"{y} рік", due))
    elif t == "after_month":
        y, m = frm.year, frm.month
        y, m = (y - 1, m + 11) if m <= 2 else (y, m - 2)
        while date(y, m, 1) <= to:
            last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
            out.append((f"M{y}-{m:02d}", f"{MONTHS_NOM[m]} {y}", last + timedelta(days=rule.get("days", 0))))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    elif t in ("after_quarter", "before_quarter"):
        q = Quarter.of(frm).prev().prev()
        while q.start <= to + timedelta(days=100):
            due = q.end + timedelta(days=rule.get("days", 0)) if t == "after_quarter" else q.start - timedelta(days=1)
            out.append((q.key, q.label, due))
            q = q.next()
    elif t in ("zvit", "kosht"):
        for y in range(frm.year - 1, to.year + 2):
            for h in (1, 2):
                p = Period(h, y)
                if t == "zvit":   # Звіт за І півріччя — до 31.07, за ІІ — до 31.01 наступного року
                    due = date(y, 7, 31) if h == 1 else date(y + 1, 1, 31)
                else:             # Кошторис на І півріччя — до 31.01, на ІІ — до 31.07
                    due = date(y, 1, 31) if h == 1 else date(y, 7, 31)
                out.append((p.key, p.label, due))
    res = []
    for key, label, due in out:
        if item["authority"] in SHIFT_AUTHORITIES:
            due = _shift(due)
        if frm <= due <= to:
            res.append((key, label, due))
    return res


def _doc_filed(kind: str, half_or_q: int, year: int) -> str | None:
    r = db.q1("SELECT id, updated_at FROM documents WHERE kind=? AND half=? AND year=? AND status IN ('signed','archived') "
              "ORDER BY version DESC LIMIT 1", kind, half_or_q, year)
    if not r:
        return None
    a = db.q1("SELECT ts FROM audit WHERE object=? AND action IN ('approved','approve_paper','approved_paper') ORDER BY id LIMIT 1",
              f"doc:{r['id']}")
    return (a["ts"] if a else r["updated_at"] or "")[:10] or None


def _payout_months(es: list) -> set[str]:
    out = set()
    for e in es:
        if e.article in PAYOUT_ARTICLES and e.amount < 0:
            out.add(e.date[:7])
    return out


def compliance_since(today: date | None = None) -> str:
    """Дата початку обліку строків у VNESOK. Раніші строки, не відмічені вручну, мають статус «до початку обліку»
    і не впливають на оцінку ризику (їх виконання до впровадження системи невідоме)."""
    since = db.kv_get("compliance_since")
    if not since:
        since = _today(today).isoformat()
        db.kv_set("compliance_since", since)
    return since


def set_compliance_since(value: str, actor: str) -> str:
    date.fromisoformat(value)
    db.kv_set("compliance_since", value)
    db.audit(actor, "compliance_since", "risk", {"since": value})
    return value


def events(today: date | None = None, es: list | None = None, back_days: int = 400, ahead_days: int = 200) -> list[dict]:
    today = _today(today)
    since = compliance_since(today)
    frm, to = today - timedelta(days=back_days), today + timedelta(days=ahead_days)
    es = ledger.entries() if es is None else es
    payouts = _payout_months(es)
    reg = db.kv_get("registry_imported") or {}
    out = []
    items = compliance_items(active_only=True)
    blist = bureaus()
    for it in items:
        scopes = [b["id"] for b in blist] if it["group_key"] == "bureau" else [0]
        for key, label, due in _occurrences(it, frm, to):
            for bid in scopes:
                row = db.q1("SELECT * FROM compliance_events WHERE item_id=? AND bureau_id=? AND period=?", it["id"], bid, key)
                if not row:
                    eid = db.ex("INSERT INTO compliance_events(item_id,bureau_id,period,due,status,updated_by) VALUES(?,?,?,?,?,?)",
                                it["id"], bid, key, due.isoformat(), "pending", "auto")
                    row = db.q1("SELECT * FROM compliance_events WHERE id=?", eid)
                elif row["due"] != due.isoformat():
                    db.ex("UPDATE compliance_events SET due=? WHERE id=?", due.isoformat(), row["id"])
                ev = dict(row)
                ev["due"] = due.isoformat()
                manual = ev["updated_by"] not in (None, "auto")
                auto_note = ""
                if not manual and not it["auto"]:
                    st = "untracked" if ev["due"] < since else "pending"
                    if st != ev["status"]:
                        db.ex("UPDATE compliance_events SET status=?, filed_on=NULL WHERE id=?", st, ev["id"])
                    ev["status"], ev["filed_on"] = st, None
                if not manual and it["auto"]:
                    st, filed = "pending", None
                    if it["auto"] in ("zvit", "kosht"):
                        p = Period.parse(key)
                        filed = _doc_filed(it["auto"], p.half, p.year)
                    elif it["auto"] in ("compliance", "bcp"):
                        q = Quarter.parse(key)
                        filed = _doc_filed(it["auto"], q.q, q.year)
                    elif it["auto"] == "payments":
                        month = key[1:]
                        if month not in payouts:
                            st = "na"
                            auto_note = "виплат фізособам не було" if month < today.isoformat()[:7] else "виплат поки немає"
                    elif it["auto"] == "moves":
                        q = Quarter.parse(key)
                        m = db.q1("SELECT updated_at FROM membership_moves WHERE bureau_id=? AND quarter=?", bid, key)
                        if m:
                            filed = m["updated_at"][:10]
                        elif reg.get("at") and reg["at"][:10] > q.end.isoformat():
                            filed = reg["at"][:10]
                        # повторний імпорт реєстру не «пересуває» дату вже зарахованого подання
                        if ev["status"] == "filed" and ev["filed_on"] and (not filed or ev["filed_on"] < filed):
                            filed = ev["filed_on"]
                    if filed:
                        st = "filed"
                    if ev["due"] < since and st != "na" and (not filed or filed > ev["due"]):
                        st, filed = "untracked", None     # до початку обліку зараховуємо лише підтверджене вчасне подання
                    if st != ev["status"] or filed != ev["filed_on"]:
                        db.ex("UPDATE compliance_events SET status=?, filed_on=? WHERE id=?", st, filed, ev["id"])
                    ev["status"], ev["filed_on"] = st, filed
                ev.update({
                    "item_id": it["id"], "code": it["code"], "title": it["title"], "basis": it["basis"], "authority": it["authority"],
                    "group_key": it["group_key"], "group_label": it["group_label"], "severity": it["severity"], "fine": it["fine"],
                    "responsible": it["responsible"], "condition": it["condition"], "period_label": label,
                    "bureau_name": bureau_name(bid) if bid else "", "manual": manual, "auto_note": auto_note,
                })
                ev["late"] = bool(ev["status"] == "filed" and ev["filed_on"] and ev["filed_on"] > ev["due"])
                ev["overdue"] = bool(ev["status"] == "pending" and ev["due"] < today.isoformat())
                ev["days_left"] = (date.fromisoformat(ev["due"]) - today).days
                out.append(ev)
    out.sort(key=lambda e: (e["due"], e["title"], e["bureau_name"]))
    return out


def set_event(eid: int, fields: dict, actor: str) -> dict:
    r = db.q1("SELECT * FROM compliance_events WHERE id=?", eid)
    if not r:
        raise KeyError("Строк не знайдено")
    status = fields.get("status", r["status"])
    if status not in ("pending", "filed", "na", "untracked", "auto"):
        raise ValueError("Статус: pending | filed | na | untracked | auto")
    if status == "auto":   # повернути автоматичне визначення
        db.ex("UPDATE compliance_events SET updated_by='auto', updated_at=? WHERE id=?", db.now_iso(), eid)
        db.audit(actor, "compliance_event_auto", f"cevent:{eid}")
        return dict(db.q1("SELECT * FROM compliance_events WHERE id=?", eid))
    filed = fields.get("filed_on", r["filed_on"])
    if status == "filed":
        filed = (filed or date.today().isoformat())[:10]
        date.fromisoformat(filed)
    else:
        filed = None
    db.ex("UPDATE compliance_events SET status=?, filed_on=?, fined=?, note=?, updated_at=?, updated_by=? WHERE id=?",
          status, filed, 1 if fields.get("fined", r["fined"]) in (1, True, "1", "true") else 0,
          fields.get("note", r["note"]), db.now_iso(), actor, eid)
    db.audit(actor, "compliance_event", f"cevent:{eid}", fields)
    return dict(db.q1("SELECT * FROM compliance_events WHERE id=?", eid))


# ------------------------------------------------------------------ автоматичні ризики
def _owner_for(bid: int | None) -> str:
    if not bid:
        fd = org.finance_director()
        return f"Головний бухгалтер{(' ' + org.format_name(fd['full_name'])) if fd.get('full_name') else ''}"
    head = db.q1("SELECT s.holder FROM staff s JOIN positions p ON p.id=s.position_id WHERE s.bureau_id=? AND p.critical=1 "
                 "AND s.holder IS NOT NULL ORDER BY p.ord LIMIT 1", bid)
    return f"Голова профбюро{(' ' + head['holder']) if head else ''}"


def _next_graduation(today: date, md: str) -> date:
    m, d = (int(x) for x in md.split("-"))
    g = date(today.year, m, d)
    return g if g >= today else date(today.year + 1, m, d)


def _legal(evts: list[dict], today: date, st: dict) -> tuple[int, int, float, dict]:
    t = today.isoformat()
    rel = [e for e in evts if e["status"] not in ("na", "untracked")]
    year_ago = (today - timedelta(days=365)).isoformat()
    past = [e for e in rel if year_ago <= e["due"] <= t]
    overdue = [e for e in rel if e["overdue"]]
    late = [e for e in past if e["late"]]
    soon = [e for e in rel if e["status"] == "pending" and t <= e["due"] <= (today + timedelta(days=30)).isoformat()]
    share = (len(late) + len([e for e in overdue if e in past])) / len(past) if past else 0.0
    p = 5 if overdue else band(share, st["late_share"])
    if not overdue and any(e["days_left"] <= 14 for e in soon):
        p = min(5, p + 1)
    hit = overdue + soon + late
    i = max([e["severity"] for e in hit], default=1)
    repeat = any(e["fined"] or e["late"] for e in past)
    fine = st["fine_repeat"] if repeat else st["fine_first"]
    fin = sum(fine for e in overdue + soon if e["fine"])
    return p, i, fin, {
        "строків за рік": len(past), "прострочено зараз": len(overdue), "подано із запізненням": len(late),
        "частка порушень строків": round(share, 3), "строки в найближчі 30 днів": len(soon),
        "потенційні штрафи, грн": round(fin, 2), "ставка штрафу": fine,
        "перелік": [f"{e['title']} — {e['period_label']}{(' (' + e['bureau_name'] + ')') if e['bureau_name'] else ''}: "
                    f"строк {e['due']}{', прострочено' if e['overdue'] else ''}" for e in (overdue + soon)[:8]],
    }


def compute_auto(today: date | None = None) -> list[dict]:
    today = _today(today)
    st = settings()
    es = ledger.entries()
    dues = dues_base(today, es)
    d_q, d_year = dues["per_member_quarter"], dues["year"]
    byb, exit_data = _members_by_bureau(), _has_exit_data()
    cur = Quarter.of(today)
    out: list[dict] = []
    p4 = 1.0 - float(st["continue_to_master"])
    grad = _next_graduation(today, st["graduation_md"])
    impact = lambda fin: band(fin / d_year, st["impact_share"]) if d_year > 0 else (1 if fin <= 0 else 3)  # noqa: E731
    pos = positions()
    required = [p for p in pos]
    st_rows = staff()
    try:
        from . import dues as _dues
        debt = _dues.compute(today if today != date.today() else None, es if today != date.today() else None)
    except Exception:  # noqa: BLE001 — облік внесків не має ламати решту ризиків
        debt = None
    for b in bureaus():
        bid = b["id"]
        now = bureau_now(bid, today, byb)
        n = now["active"]
        # --- вихід за власним бажанням
        rates, hist = [], []
        q = cur.prev()
        for _ in range(4):
            m = quarter_moves(bid, q, byb, exit_data)
            if m["start_count"] and m["left_voluntary"] is not None:
                r = m["left_voluntary"] / m["start_count"]
                rates.append(r)
                hist.append({"квартал": q.short, "на початок": m["start_count"], "вийшли за власним бажанням": m["left_voluntary"],
                             "частка": round(r, 4)})
            q = q.prev()
        if rates:
            rhat = rates[0] if len(rates) == 1 else 0.5 * rates[0] + 0.5 * (sum(rates[1:]) / len(rates[1:]))
            exp_exits = rhat * n
            fin = exp_exits * d_q * 4
            out.append({
                "auto_key": f"exit_voluntary:{bid}", "category": "membership", "bureau_id": bid,
                "title": f"Вихід членів за власним бажанням — {b['code'] or b['name']}",
                "description": (f"Очікувана частка виходів за квартал {rhat:.1%} (зважено: останній квартал 50 %, попередні — 50 %). "
                                f"При {n} членах це ≈ {exp_exits:.1f} особи за квартал; втрата внесків за рік ≈ {fin:,.2f} грн."
                                ).replace(",", " "),
                "probability": band(rhat, st["p_rate"]), "impact": impact(fin), "financial": round(fin, 2), "data_ok": True,
                "calc": {"формула": "ймовірність — за часткою виходів; вплив — (очікувані виходи × внесок на члена за квартал × 4) / річні внески",
                         "членів зараз": n, "прогнозна частка за квартал": round(rhat, 4), "очікувані виходи": round(exp_exits, 2),
                         "внесок на члена за квартал, грн": d_q, "річні внески ППОС, грн": d_year, "історія": hist},
            })
        else:
            out.append({
                "auto_key": f"exit_voluntary:{bid}", "category": "membership", "bureau_id": bid,
                "title": f"Вихід членів за власним бажанням — {b['code'] or b['name']}",
                "description": "Немає даних про вихід членів за попередні квартали: внесіть рух членства профбюро або імпортуйте реєстр із датами й причинами виходу.",
                "probability": None, "impact": None, "financial": None, "data_ok": False,
                "calc": {"членів зараз": n},
            })
        # --- вихід у зв'язку із закінченням навчання
        c = {int(k): int(v or 0) for k, v in (now["courses"] or {}).items()}
        n4, n6 = c.get(4, 0), c.get(6, 0)
        if n and (n4 or n6 or c):
            g = p4 * n4 + n6
            pw = g / (n4 + n6) if (n4 + n6) else 0.0
            pr = 1 if not (n4 + n6) else (5 if pw >= 0.9 else 4 if pw >= 0.7 else 3 if pw >= 0.5 else 2 if pw >= 0.3 else 1)
            fin = g * d_q * 4
            share_members = g / n if n else 0
            out.append({
                "auto_key": f"exit_graduation:{bid}", "category": "membership", "bureau_id": bid,
                "title": f"Вихід членів у зв'язку із закінченням навчання — {b['code'] or b['name']}",
                "description": (f"До {grad.strftime('%d.%m.%Y')} закінчують навчання: 4 курс — {n4} (вийдуть ≈ {p4:.0%}), "
                                f"6 курс — {n6} (100 %). Очікувано вийдуть ≈ {g:.1f} з {n} членів ({share_members:.0%}); "
                                f"втрата внесків за рік ≈ {fin:,.2f} грн.").replace(",", " "),
                "probability": pr, "impact": impact(fin), "financial": round(fin, 2), "data_ok": bool(c),
                "calc": {"формула": "очікувані виходи = 4 курс × (1 − частка вступу до магістратури) + 6 курс × 100 %",
                         "4 курс": n4, "6 курс": n6, "ймовірність виходу 4 курсу": round(p4, 2),
                         "очікувані виходи": round(g, 2), "дата випуску": grad.isoformat(),
                         "внесок на члена за квартал, грн": d_q, "розподіл за курсами": c},
            })
        # --- заборгованість зі сплати внесків і виключення за несплату
        if debt is not None:
            bd = debt["by_bureau"].get(bid)
            if bd and bd["members"]:
                w1, w2, w3 = (float(x) for x in debt["settings"]["debt_w"])
                n1, n2, n3 = bd["1"], bd["2"], bd["3+"]
                exp_out = w1 * n1 + w2 * n2 + w3 * n3
                share = exp_out / bd["members"]
                fee = float(debt["fee"])
                fin = bd["amount"] + exp_out * fee * 12
                stale = f" Дані банку — станом на {_fmt_date(debt['as_of'])}." if debt["stale"] and debt["as_of"] else ""
                out.append({
                    "auto_key": f"dues_debt:{bid}", "category": "membership", "bureau_id": bid,
                    "title": f"Несплата членських внесків і виключення боржників — {b['code'] or b['name']}",
                    "description": (f"Боржники ({debt['eval_label']}): 1 місяць — {n1}, 2 місяці — {n2}, 3 і більше — {n3} із {bd['members']} членів; "
                                    f"борг {bd['amount']:,.2f} грн. Очікувано вийдуть або будуть виключені ≈ {exp_out:.1f} особи "
                                    f"({share:.0%}); з урахуванням втрати річних внесків ≈ {fin:,.2f} грн.".replace(",", " ") + stale
                                    + (f" Спосіб сплати не визначено в {bd['unreliable']} членів." if bd["unreliable"] else "")),
                    "probability": band(share, st["p_rate"]), "impact": impact(fin), "financial": round(fin, 2),
                    "data_ok": True,
                    "calc": {"формула": "очікувані виходи = 1 міс. × w₁ + 2 міс. × w₂ + 3+ міс. × w₃; ймовірність — за часткою очікуваних виходів "
                                        "серед членів (шкала квартальних виходів); вплив — (сума боргу + очікувані виходи × внесок × 12) / річні внески",
                             "членів (облік внесків)": bd["members"], "борг немає": bd["none"], "борг 1 місяць": n1, "борг 2 місяці": n2,
                             "борг 3 і більше місяців": n3, "сума боргу, грн": bd["amount"], "ваги w₁, w₂, w₃": [w1, w2, w3],
                             "очікувані виходи": round(exp_out, 2), "внесок на місяць, грн": fee, "станом на": debt["as_of"],
                             "спосіб сплати не визначено": bd["unreliable"]},
                })
        # --- дефіцит кадрів
        holders = [s for s in st_rows if s["bureau_id"] == bid]
        ev, crit_vacant, crit_risk, details = 0.0, False, False, []
        rhat_b = (rates[0] if rates else 0.0)
        for p in required:
            hs = [h for h in holders if h["position_id"] == p["id"] and h["holder"]]
            if not hs:
                ev += 1
                crit_vacant = crit_vacant or bool(p["critical"])
                details.append(f"{p['title']}: вакантна")
                continue
            h = hs[0]
            pl = 1.0 if h["course"] == 6 else p4 if h["course"] == 4 else min(1.0, rhat_b * 4)
            if h["reserve"]:
                pl *= 0.5
            ev += pl
            if p["critical"] and pl >= 0.5:
                crit_risk = True
            if pl > 0:
                details.append(f"{p['title']}: {h['holder']}{(', ' + str(h['course']) + ' курс') if h['course'] else ''} — "
                               f"ймовірність вакансії {pl:.0%}{' (є резерв)' if h['reserve'] else ''}")
        share = ev / len(required) if required else 0.0
        imp = 5 if crit_vacant else 4 if crit_risk else 3 if ev >= 1 else 2 if ev > 0 else 1
        out.append({
            "auto_key": f"staffing:{bid}", "category": "staffing", "bureau_id": bid,
            "title": f"Дефіцит кадрів на посадах профбюро — {b['code'] or b['name']}",
            "description": (f"Очікувані вакансії протягом року: {ev:.1f} з {len(required)} обов'язкових посад ({share:.0%}). "
                            + ("; ".join(details[:6]) if details else "Усі посади заповнені, ризику виходу виконавців не виявлено.")),
            "probability": band(share, st["staff_share"]), "impact": imp, "financial": None, "data_ok": True,
            "calc": {"формула": "очікувані вакансії = вакантні посади + Σ ймовірність виходу виконавця (6 курс — 100 %, 4 курс — за випуском, "
                                "інші — за часткою виходів; резерв зменшує вдвічі)",
                     "обов'язкових посад": len(required), "очікувані вакансії": round(ev, 2), "деталі": details},
        })
    # --- законодавство і строки
    evts = events(today, es)
    groups = [
        ("legal:tax", None, "Порушення податкового законодавства (несвоєчасне подання звітності до ДПС)", ["tax"]),
        ("legal:standards", None, "Порушення стандартів і вимог до звітності та інших законів", ["standards"]),
        ("legal:internal", None, "Несвоєчасне подання й затвердження внутрішніх документів ППОС", ["internal"]),
    ]
    for key, bid, title, gk in groups:
        sel = [e for e in evts if e["group_key"] in gk]
        p, i, fin, calc = _legal(sel, today, st)
        out.append({"auto_key": key, "category": "legal", "bureau_id": bid, "title": title,
                    "description": (f"За рік строків: {calc['строків за рік']}, із запізненням: {calc['подано із запізненням']}, "
                                    f"прострочено зараз: {calc['прострочено зараз']}; найближчі 30 днів: {calc['строки в найближчі 30 днів']}."
                                    + (f" Потенційні штрафи: {fin:,.2f} грн.".replace(",", " ") if fin else "")),
                    "probability": p, "impact": i, "financial": round(fin, 2) if fin else None, "data_ok": True, "calc": calc})
    for b in bureaus():
        sel = [e for e in evts if e["group_key"] == "bureau" and e["bureau_id"] == b["id"]]
        p, i, fin, calc = _legal(sel, today, st)
        out.append({"auto_key": f"legal:bureau:{b['id']}", "category": "legal", "bureau_id": b["id"],
                    "title": f"Несвоєчасне подання документів профбюро — {b['code'] or b['name']}",
                    "description": (f"За рік строків: {calc['строків за рік']}, із запізненням: {calc['подано із запізненням']}, "
                                    f"прострочено зараз: {calc['прострочено зараз']}."),
                    "probability": p, "impact": i, "financial": None, "data_ok": True, "calc": calc})
    for r in out:
        r["owner"] = _owner_for(r["bureau_id"])
    return out


# ------------------------------------------------------------------ реєстр
USER_FIELDS = ("owner", "response", "measures", "due", "status", "residual_p", "residual_i")
MANUAL_FIELDS = USER_FIELDS + ("category", "title", "description", "bureau_id", "probability", "impact", "financial")


def _next_code() -> str:
    n = db.q1("SELECT COALESCE(MAX(id),0)+1 AS n FROM risks")["n"]
    return f"Р-{n:03d}"


def _history(rid: int, actor: str, action: str, changes: dict) -> None:
    db.ex("INSERT INTO risk_history(risk_id,ts,actor,action,changes) VALUES(?,?,?,?,?)", rid, db.now_iso(), actor, action,
          json.dumps(changes, ensure_ascii=False, default=str))


def sync(today: date | None = None, actor: str = "system") -> None:
    """Оновлює автоматичні ризики й знімок поточного кварталу. Поля, внесені людьми, зберігаються."""
    today = _today(today)
    auto = compute_auto(today)
    keys = set()
    for a in auto:
        keys.add(a["auto_key"])
        row = db.q1("SELECT * FROM risks WHERE auto_key=?", a["auto_key"])
        calc = json.dumps({**a["calc"], "data_ok": a["data_ok"]}, ensure_ascii=False, default=str)
        if not row:
            rid = db.ex("INSERT INTO risks(code,kind,auto_key,category,title,description,bureau_id,owner,probability,impact,financial,calc,"
                        "status,created_at,updated_at,created_by,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        "", "auto", a["auto_key"], a["category"], a["title"], a["description"], a["bureau_id"], a["owner"],
                        a["probability"], a["impact"], a["financial"], calc, "open", db.now_iso(), db.now_iso(), actor, actor)
            db.ex("UPDATE risks SET code=? WHERE id=?", f"Р-{rid:03d}", rid)
        else:
            changed = (row["probability"], row["impact"]) != (a["probability"], a["impact"])
            db.ex("UPDATE risks SET category=?, title=?, description=?, bureau_id=?, probability=?, impact=?, financial=?, calc=?, deleted=0, "
                  "owner=COALESCE(NULLIF(owner,''), ?) WHERE id=?", a["category"], a["title"], a["description"], a["bureau_id"],
                  a["probability"], a["impact"], a["financial"], calc, a["owner"], row["id"])
            if changed:
                _history(row["id"], "система", "recalc", {"ймовірність": [row["probability"], a["probability"]],
                                                          "вплив": [row["impact"], a["impact"]]})
    # автоматичні ризики профбюро, яких більше немає, — приховати
    for r in db.q("SELECT id, auto_key FROM risks WHERE kind='auto' AND deleted=0"):
        if r["auto_key"] not in keys:
            db.ex("UPDATE risks SET deleted=1 WHERE id=?", r["id"])
    q = Quarter.of(today).key
    for r in db.q("SELECT * FROM risks WHERE deleted=0"):
        sc = (r["probability"] or 0) * (r["impact"] or 0) or None
        db.ex("INSERT OR REPLACE INTO risk_snapshots(risk_id,quarter,probability,impact,score,financial,residual_p,residual_i,ts) "
              "VALUES(?,?,?,?,?,?,?,?,?)", r["id"], q, r["probability"], r["impact"], sc, r["financial"], r["residual_p"],
              r["residual_i"], db.now_iso())


def _risk_dict(r, bnames: dict, prev: dict) -> dict:
    d = dict(r)
    d["calc"] = json.loads(d["calc"] or "{}")
    d["data_ok"] = bool(d["calc"].pop("data_ok", True)) if d["kind"] == "auto" else True
    d["score"] = (d["probability"] or 0) * (d["impact"] or 0) or None
    d["level"] = level(d["score"])
    d["residual_score"] = (d["residual_p"] or 0) * (d["residual_i"] or 0) or None
    d["residual_level"] = level(d["residual_score"])
    d["category_label"] = CATEGORIES.get(d["category"], d["category"])
    d["response_label"] = RESPONSES.get(d["response"] or "", "")
    d["status_label"] = STATUSES.get(d["status"], d["status"])
    d["bureau_name"] = bnames.get(d["bureau_id"], "ППОС ОНЕУ (загалом)") if d["bureau_id"] else "ППОС ОНЕУ (загалом)"
    d["prev_score"] = prev.get(d["id"])
    d["trend"] = None if d["prev_score"] is None or d["score"] is None else (
        "up" if d["score"] > d["prev_score"] else "down" if d["score"] < d["prev_score"] else "same")
    return d


def registry(today: date | None = None, include_closed: bool = True) -> dict:
    today = _today(today)
    sync(today)
    bl = bureaus()
    bnames = {b["id"]: b["name"] for b in bl}
    pq = Quarter.of(today).prev().key
    prev = {r["risk_id"]: r["score"] for r in db.q("SELECT risk_id, score FROM risk_snapshots WHERE quarter=?", pq)}
    rows = db.q("SELECT * FROM risks WHERE deleted=0" + ("" if include_closed else " AND status<>'closed'"))
    items = [_risk_dict(r, bnames, prev) for r in rows]
    items.sort(key=lambda x: (-(x["score"] or 0), x["code"]))
    active = [x for x in items if x["status"] != "closed" and x["score"]]
    kpi = {
        "total": len(items), "active": len(active),
        "by_level": {lv[1]: len([x for x in active if x["level"]["key"] == lv[1]]) for lv in LEVELS},
        "no_data": len([x for x in items if not x["data_ok"]]),
        "financial": round(sum(x["financial"] or 0 for x in active), 2),
        "without_measures": len([x for x in active if x["level"]["key"] in ("high", "critical") and not (x["measures"] or "").strip()]),
    }
    per_bureau = []
    for b in [{"id": None, "name": "ППОС ОНЕУ (загалом)", "code": "ППОС"}] + bl:
        own = [x for x in active if x["bureau_id"] == b["id"]]
        per_bureau.append({"bureau_id": b["id"], "name": b["name"], "code": b.get("code") or "",
                           "by_level": {lv[1]: len([x for x in own if x["level"]["key"] == lv[1]]) for lv in LEVELS},
                           "max_score": max([x["score"] for x in own], default=0), "count": len(own),
                           "financial": round(sum(x["financial"] or 0 for x in own), 2)})
    return {"risks": items, "kpi": kpi, "per_bureau": per_bureau, "bureaus": bl, "quarter": Quarter.of(today).key,
            "quarter_label": Quarter.of(today).label, "prev_quarter_label": Quarter.of(today).prev().label,
            "next_quarter_label": Quarter.of(today).next().label, "levels": [{"max": t, "key": k, "label": lbl, "color": c} for t, k, lbl, c in LEVELS],
            "categories": CATEGORIES, "responses": RESPONSES, "statuses": STATUSES, "settings": settings(),
            "dues": dues_base(today)}


def get_risk(rid: int) -> dict:
    r = db.q1("SELECT * FROM risks WHERE id=?", rid)
    if not r:
        raise KeyError("Ризик не знайдено")
    bnames = {b["id"]: b["name"] for b in bureaus(False)}
    d = _risk_dict(r, bnames, {})
    d["history"] = [dict(h) for h in db.q("SELECT ts, actor, action, changes FROM risk_history WHERE risk_id=? ORDER BY id DESC LIMIT 30", rid)]
    d["snapshots"] = [dict(s) for s in db.q("SELECT * FROM risk_snapshots WHERE risk_id=? ORDER BY quarter", rid)]
    return d


def _clean(fields: dict, allowed: tuple) -> dict:
    out: dict[str, Any] = {}
    for k in allowed:
        if k not in fields:
            continue
        v = fields[k]
        if k in ("probability", "impact", "residual_p", "residual_i"):
            v = _int(v)
            if v is not None and not 1 <= v <= 5:
                raise ValueError("Ймовірність і вплив — від 1 до 5")
        elif k == "financial":
            v = _num(v)
        elif k == "bureau_id":
            v = _int(v) or None
        elif k == "due":
            v = (str(v or "").strip() or None)
            if v:
                date.fromisoformat(v)
        elif k == "category":
            if v not in CATEGORIES:
                raise ValueError("Невідома категорія")
        elif k == "response":
            v = v or None
            if v and v not in RESPONSES:
                raise ValueError("Невідома стратегія реагування")
        elif k == "status":
            if v not in STATUSES:
                raise ValueError("Невідомий статус")
        else:
            v = (str(v or "").strip() or None)
        out[k] = v
    return out


def create_manual(fields: dict, actor: str) -> dict:
    f = _clean(fields, MANUAL_FIELDS)
    if not f.get("title"):
        raise ValueError("Вкажіть назву ризику")
    if not f.get("probability") or not f.get("impact"):
        raise ValueError("Оцініть ймовірність і вплив (1–5)")
    f.setdefault("category", "other")
    f.setdefault("status", "open")
    cols = list(f)
    rid = db.ex(f"INSERT INTO risks(kind,{','.join(cols)},created_at,updated_at,created_by,updated_by) VALUES('manual',"
                f"{','.join('?' * len(cols))},?,?,?,?)", *f.values(), db.now_iso(), db.now_iso(), actor, actor)
    db.ex("UPDATE risks SET code=? WHERE id=?", f"Р-{rid:03d}", rid)
    _history(rid, actor, "create", f)
    sync(actor=actor)
    return get_risk(rid)


def update_risk(rid: int, fields: dict, actor: str) -> dict:
    r = db.q1("SELECT * FROM risks WHERE id=? AND deleted=0", rid)
    if not r:
        raise KeyError("Ризик не знайдено")
    f = _clean(fields, MANUAL_FIELDS if r["kind"] == "manual" else USER_FIELDS)
    changes = {k: [r[k], v] for k, v in f.items() if r[k] != v}
    if changes:
        db.ex(f"UPDATE risks SET {', '.join(k + '=?' for k in changes)}, updated_at=?, updated_by=? WHERE id=?",
              *[v[1] for v in changes.values()], db.now_iso(), actor, rid)
        _history(rid, actor, "edit", changes)
    return get_risk(rid)


def delete_manual(rid: int, actor: str) -> None:
    r = db.q1("SELECT kind FROM risks WHERE id=?", rid)
    if not r:
        raise KeyError("Ризик не знайдено")
    if r["kind"] != "manual":
        raise PermissionError("Автоматичний ризик не видаляється — його можна закрити (статус «Закритий»).")
    db.ex("UPDATE risks SET deleted=1, updated_at=?, updated_by=? WHERE id=?", db.now_iso(), actor, rid)
    _history(rid, actor, "delete", {})


def bureau_profile(bid: int, today: date | None = None) -> dict:
    """Дані профбюро для квартальних документів: склад, посади, ризики, строки."""
    today = _today(today)
    return {"bureau": next((b for b in bureaus(False) if b["id"] == bid), None), "now": bureau_now(bid, today),
            "staff": staff(bid)}


def _fmt_date(iso: str | None) -> str:
    if not iso:
        return ""
    d = date.fromisoformat(iso[:10])
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def date_text(d: date) -> str:
    return f"«{d.day:02d}» {MONTHS_GEN[d.month]} {d.year} р."
