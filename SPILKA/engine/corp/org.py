"""Організація: дані з ЄДР (керівник = Голова), структурні підрозділи (п. 9.7 Інструкції),
посадові особи й службові скриньки для надсилання на підпис і листування."""
from __future__ import annotations

import copy
import html
import json
import logging
import re
from datetime import datetime, timedelta

import httpx

from . import config, db
from .blanks.names import format_name, is_valid

log = logging.getLogger("corp.org")

DEFAULTS = {
    "edrpou": "35991611",
    "name_full": "ПЕРВИННА ПРОФСПІЛКОВА ОРГАНІЗАЦІЯ СТУДЕНТІВ ОДЕСЬКОГО НАЦІОНАЛЬНОГО ЕКОНОМІЧНОГО УНІВЕРСИТЕТУ",
    "name_doc": "Первинна профспілкова організація студентів Одеського національного економічного університету",
    "name_gen": "Первинної профспілкової організації студентів Одеського національного економічного університету",
    "short": "ППОС ОНЕУ",
    "address": "Україна, 65082, Одеська обл., місто Одеса, ВУЛИЦЯ ПРЕОБРАЖЕНСЬКА, будинок 8",
    "address_short": "вул. Преображенська, 8, м. Одеса, 65082",
    "phone": "+380965315502",
    "email": "comitee@pposoneu.org",
    "head_raw": "СУШКОВ ІВАН ОЛЕГОВИЧ",
    "head_role": "ГОЛОВА",
    "head_since": "29.04.2025",
    "iban": "UA503220010000026003700023549",
    "bank": "«Універсал Банк»",
    "source": "youcontrol.com.ua (станом на 07.11.2026)",
    "checked_at": None,
}

# Структурні підрозділи та органи (п. 9.7 Інструкції) і службові скриньки
UNITS: dict[str, dict] = {
    "01": {"nom": "профспілкові збори (конференція)", "gen": "профспілкових зборів (конференції)",
           "acc": "профспілкові збори (конференцію)", "short": "Збори", "email": "comitee@pposoneu.org"},
    "02": {"nom": "профспілковий комітет", "gen": "профспілкового комітету", "acc": "профспілковий комітет",
           "short": "Профком", "email": "comitee@pposoneu.org"},
    "03": {"nom": "голова Профспілки", "gen": "голови Профспілки", "acc": "голову Профспілки",
           "short": "Голова", "email": "comitee@pposoneu.org"},
    "04": {"nom": "юридична комісія", "gen": "юридичної комісії", "acc": "юридичну комісію", "short": "Юридична комісія",
           "email": "comitee@pposoneu.org"},
    "05": {"nom": "комісія захисту прав студентів", "gen": "комісії захисту прав студентів",
           "acc": "комісію захисту прав студентів", "short": "КЗПС", "email": "zahyst@pposoneu.org",
           "purpose": "звернення зі скаргами"},
    "06": {"nom": "комісія масових заходів", "gen": "комісії масових заходів", "acc": "комісію масових заходів",
           "short": "КМЗ", "email": "events@pposoneu.org", "purpose": "пропозиції івентів, зв’язок з масами"},
    "07": {"nom": "комісія масових комунікацій", "gen": "комісії масових комунікацій", "acc": "комісію масових комунікацій",
           "short": "КМК", "email": "pr@pposoneu.org", "purpose": "партнерство, зв’язок, збір думок"},
    "08": {"nom": "житлово-побутова комісія", "gen": "житлово-побутової комісії", "acc": "житлово-побутову комісію",
           "short": "ЖПК", "email": ""},
    "09": {"nom": "економічна комісія", "gen": "економічної комісії", "acc": "економічну комісію", "short": "ФЕК",
           "email": "finance@pposoneu.org", "purpose": "фінансова інформація"},
    "10": {"nom": "ревізійна комісія", "gen": "ревізійної комісії", "acc": "ревізійну комісію", "short": "Ревізійна",
           "email": ""},
    "11-fme": {"nom": "профспілкове бюро ФМЕ", "gen": "профспілкового бюро ФМЕ", "acc": "профспілкове бюро ФМЕ",
               "short": "Профбюро ФМЕ", "email": "fme.bureu@pposoneu.org", "purpose": "пропозиції івентів від студентів, збір думок",
               "index": "11"},
    "11-feup": {"nom": "профспілкове бюро ФЕУП", "gen": "профспілкового бюро ФЕУП", "acc": "профспілкове бюро ФЕУП",
                "short": "Профбюро ФЕУП", "email": "feup.bureu@pposoneu.org", "purpose": "пропозиції івентів від студентів, збір думок",
                "index": "11"},
    "11-ffbs": {"nom": "профспілкове бюро ФФБС", "gen": "профспілкового бюро ФФБС", "acc": "профспілкове бюро ФФБС",
                "short": "Профбюро ФФБС", "email": "fbd.bureu@pposoneu.org", "purpose": "пропозиції івентів від студентів, збір думок",
                "index": "11"},
    "11-fmoit": {"nom": "профспілкове бюро ФМОІТ", "gen": "профспілкового бюро ФМОІТ", "acc": "профспілкове бюро ФМОІТ",
                 "short": "Профбюро ФМОІТ", "email": "fmoit.bureu@pposoneu.org", "purpose": "пропозиції івентів від студентів, збір думок",
                 "index": "11"},
    "12": {"nom": "профспілкова група", "gen": "профспілкової групи", "acc": "профспілкову групу", "short": "Профгрупа", "email": ""},
    "13": {"nom": "тимчасова комісія", "gen": "тимчасової комісії", "acc": "тимчасову комісію", "short": "Тимчасова комісія",
           "email": ""},
}

# Службові скриньки (для поштових правил Paperless і листування)
MAILBOXES = [
    {"email": "comitee@pposoneu.org", "owner": "director", "label": "Профком / Голова", "purpose": "бюрократичні комунікації",
     "tags": ["Профком"]},
    {"email": "zahyst@pposoneu.org", "owner": "unit_dir:05", "label": "Голова КЗПС", "purpose": "звернення зі скаргами",
     "tags": ["КЗПС", "Звернення"]},
    {"email": "finance@pposoneu.org", "owner": "unit_dir:09", "label": "Голова ФЕК", "purpose": "фінансова інформація",
     "tags": ["Фінанси"]},
    {"email": "pr@pposoneu.org", "owner": "unit_dir:07", "label": "Голова КМК", "purpose": "партнерство, зв’язок, збір думок",
     "tags": ["КМК", "Партнерство"]},
    {"email": "events@pposoneu.org", "owner": "unit_dir:06", "label": "Голова КМЗ", "purpose": "пропозиції івентів, зв’язок з масами",
     "tags": ["КМЗ", "Івенти"]},
    {"email": "vstup@pposoneu.org", "owner": "intake", "label": "Заявки (функціональна)", "purpose": "робота із заявками",
     "tags": ["Заявки на вступ"]},
    {"email": "fme.bureu@pposoneu.org", "owner": "unit_dir:11-fme", "label": "Голова профбюро ФМЕ",
     "purpose": "івенти від студентів, збір думок", "tags": ["Профбюро ФМЕ"]},
    {"email": "feup.bureu@pposoneu.org", "owner": "unit_dir:11-feup", "label": "Голова профбюро ФЕУП",
     "purpose": "івенти від студентів, збір думок", "tags": ["Профбюро ФЕУП"]},
    {"email": "fbd.bureu@pposoneu.org", "owner": "unit_dir:11-ffbs", "label": "Голова профбюро ФФБС",
     "purpose": "івенти від студентів, збір думок", "tags": ["Профбюро ФФБС"]},
    {"email": "fmoit.bureu@pposoneu.org", "owner": "unit_dir:11-fmoit", "label": "Голова профбюро ФМОІТ",
     "purpose": "івенти від студентів, збір думок", "tags": ["Профбюро ФМОІТ"]},
]

# Посадові особи за замовчуванням (Голова вносить і змінює на сторінці «Налаштування ППОС»)
PEOPLE_DEFAULTS: dict[str, dict] = {
    "director": {"name": "", "email": "comitee@pposoneu.org", "position": "Голова Первинної профспілкової організації студентів Одеського національного економічного університету"},
    "chief_secretary": {"name": "Даніїл ГОРДІЄНКО", "email": "comitee@pposoneu.org", "position": "Головний секретар Первинної профспілкової організації студентів Одеського національного економічного університету"},
    "finance_director": {"name": "Ольга МУСІЄНКО", "email": "finance@pposoneu.org", "position": "Головний бухгалтер Первинної профспілкової організації студентів Одеського національного економічного університету"},
    "legal_director": {"name": "", "email": "comitee@pposoneu.org", "position": "Голова юридичної комісії Первинної профспілкової організації студентів Одеського національного економічного університету"},
    "hr_officer": {"name": "", "email": "comitee@pposoneu.org", "position": "Відповідальний за кадровий облік"},
    "records_officer": {"name": "", "email": "comitee@pposoneu.org", "position": "Відповідальна особа з діловодства"},
    "rector": {"name": "", "email": "", "position": "Ректор Одеського національного економічного університету"},
    "intake": {"name": "", "email": "vstup@pposoneu.org", "position": "Скринька заявок"},
    "unit_dir:06": {"name": "Ольга ДАНИЛКО", "email": "events@pposoneu.org"},
}

UA_UPPER = "А-ЯІЇЄҐ"
NAME3 = re.compile(rf"([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)\s+([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)\s+([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)")
PATRONYMIC = re.compile(r"(ОВИЧ|ЕВИЧ|ЄВИЧ|ЙОВИЧ|ІЧ|ОВНА|ЕВНА|ЄВНА|ІВНА|ЇВНА|ІНІЧНА|ИЧ)$")
STOP = {"ГОЛОВА", "ДИРЕКТОР", "КЕРІВНИК", "ПІБ", "ПЕРВИННА", "ПРОФСПІЛКОВА", "ОРГАНІЗАЦІЯ", "СТУДЕНТІВ", "УКРАЇНА",
        "ОДЕСЬКОГО", "НАЦІОНАЛЬНОГО", "ЕКОНОМІЧНОГО", "УНІВЕРСИТЕТУ", "ТОВ", "ФОП", "ЄДРПОУ", "ПІДПИСАНТ"}


# ------------------------------------------------------------------ дані організації
def current() -> dict:
    data = dict(DEFAULTS)
    data.update(db.kv_get("org_registry") or {})
    manual = db.kv_get("org_manual") or {}
    data.update({k: v for k, v in manual.items() if v})
    data["director_display"] = format_name(manual.get("director_name") or data.get("head_raw", ""))
    data["manual"] = manual
    data["director_email"] = config.settings.director_email
    return data


# Посади, що завжди показуються в «Налаштування ППОС → Посадові особи» (крім видалених Головою)
FIXED_PEOPLE = ["director", "chief_secretary", "finance_director", "legal_director", "hr_officer", "records_officer", "rector"]
PROTECTED_PEOPLE = {"director"}                 # Голова — обов'язковий підписант, видалити не можна
PROTECTED_UNITS = {"01", "02", "03"}            # збори, профком, Голова — базові органи Профспілки
UNIT_CODE_RE = re.compile(r"\d{2}(-[a-z0-9]{2,12})?")
# Вид підрозділу (для Strike і вкладок «Посадових осіб»): для нових комісій зберігається явно
UNIT_KINDS = ("profkom", "profburo", "commission", "temp_commission", "working_group")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _unit_sort(code: str) -> tuple:
    head, _, tail = code.partition("-")
    return (int(head) if head.isdigit() else 99, tail)


def units() -> dict[str, dict]:
    u = copy.deepcopy(UNITS)
    for code, patch in (db.kv_get("units_patch") or {}).items():
        if code in u:
            u[code].update({k: v for k, v in patch.items() if v is not None})
        else:
            u[code] = dict(patch, custom=True)
    for code in db.kv_get("units_removed") or []:
        if code not in PROTECTED_UNITS:
            u.pop(code, None)
    return {c: u[c] for c in sorted(u, key=_unit_sort)}


def unit_index(code: str | None) -> str:
    if not code:
        return ""
    u = units().get(code) or {}
    return u.get("index") or code.split("-")[0]


def people() -> dict[str, dict]:
    p = copy.deepcopy(PEOPLE_DEFAULTS)
    for role, info in (db.kv_get("people") or {}).items():
        p.setdefault(role, {}).update(info)
    for role in db.kv_get("people_removed") or []:
        if role not in PROTECTED_PEOPLE:
            p.pop(role, None)
    p["director"]["name"] = p["director"].get("name") or current()["director_display"]
    p["director"]["email"] = p["director"].get("email") or config.settings.director_email
    return p


def person(role: str, unit: str | None = None) -> dict:
    """Ім'я, e-mail і посада для ролі підписанта; unit_dir/unit_secretary — для обраного підрозділу."""
    ps = people()
    u = units()
    if role in ("unit_dir", "unit_secretary") and unit:
        role = f"{role}:{unit}"
    info = dict(ps.get(role) or {})
    if role.startswith("unit_dir:"):
        code = role.split(":", 1)[1]
        uu = u.get(code) or {}
        if code in ("02", "03"):
            return {**ps["director"], "role": role}
        if code == "04" and not info.get("name") and ps.get("legal_director"):
            info = {k: v for k, v in ps["legal_director"].items() if v}  # юридична комісія = legal_director
        info.setdefault("email", uu.get("email", ""))
        if not info.get("email"):
            info["email"] = uu.get("email", "")
        info.setdefault("position", f"Голова {uu.get('gen', '')} {DEFAULTS['name_gen']}".strip())
    if role.startswith("unit_secretary:"):
        code = role.split(":", 1)[1]
        uu = u.get(code) or {}
        info.setdefault("email", uu.get("email", ""))
        info.setdefault("position", f"Секретар {uu.get('gen', '')} {DEFAULTS['name_gen']}".strip())
    info["role"] = role
    return info


def set_people(patch: dict, actor: str) -> dict:
    cur = db.kv_get("people") or {}
    for role, info in patch.items():
        clean = {}
        for k in ("name", "email", "position", "phone", "tin"):
            if k in info:
                v = str(info.get(k) or "").strip()
                if k == "name" and v:
                    v = format_name(v)
                    if not is_valid(v):
                        raise ValueError(f"«{info.get(k)}»: ім'я записується у формі «Ім’я ПРІЗВИЩЕ» (п. 6.10 Інструкції)")
                if k == "email" and v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
                    raise ValueError(f"Некоректний e-mail: {v}")
                if k == "tin" and v and not re.fullmatch(r"\d{10}", v):
                    raise ValueError("РНОКПП має містити 10 цифр")
                clean[k] = v
        cur.setdefault(role, {}).update(clean)
    db.kv_set("people", cur)
    db.audit(actor, "people", "settings", {r: {k: v for k, v in i.items() if k != "tin"} for r, i in patch.items()})
    return people()


def people_list() -> list[dict]:
    """Посадові особи для сторінки налаштувань: стандартні посади, голови й секретарі підрозділів, власні посади."""
    from .blanks.template import ROLE_TITLES
    ps = people()
    removed = set(db.kv_get("people_removed") or []) - PROTECTED_PEOPLE
    u = units()
    rows = []
    for r in FIXED_PEOPLE:
        if r not in removed:
            rows.append({"role": r, "title": ROLE_TITLES.get(r, r), **{k: ps.get(r, {}).get(k, "") for k in ("name", "email")},
                         "builtin": True, "removable": r not in PROTECTED_PEOPLE})
    for code, uu in u.items():
        if code in ("01", "02", "03", "04"):   # збори, профком, Голова; юридична комісія = legal_director
            continue
        for kind, word in (("unit_dir", "Голова"), ("unit_secretary", "Секретар")):
            role = f"{kind}:{code}"
            if role in removed:
                continue
            info = ps.get(role, {})
            rows.append({"role": role, "title": f"{word} {uu.get('gen', code)}", "name": info.get("name", ""),
                         "email": info.get("email") or (uu.get("email", "") if kind == "unit_dir" else ""),
                         "builtin": True, "removable": True, "unit": code})
    for role, info in ps.items():
        if role.startswith("custom:"):
            rows.append({"role": role, "title": info.get("position", ""), "name": info.get("name", ""),
                         "email": info.get("email", ""), "builtin": False, "removable": True, "custom": True})
    return rows


def add_person(info: dict, actor: str) -> dict:
    position = str(info.get("position") or "").strip()
    if len(position) < 3:
        raise ValueError("Вкажіть назву посади")
    cur = db.kv_get("people") or {}
    n = 1 + max([int(r.split(":", 1)[1]) for r in cur if r.startswith("custom:") and r.split(":", 1)[1].isdigit()] or [0])
    role = f"custom:{n}"
    set_people({role: {"position": position, "name": info.get("name", ""), "email": info.get("email", "")}}, actor)
    return {"role": role, "people": people_list()}


def remove_person(role: str, actor: str) -> list[dict]:
    if role in PROTECTED_PEOPLE:
        raise ValueError("Посаду Голови видалити не можна — це обов'язковий підписант документів")
    cur = db.kv_get("people") or {}
    if role.startswith("custom:"):
        if role not in cur:
            raise ValueError("Посаду не знайдено")
        cur.pop(role)
        db.kv_set("people", cur)
    else:
        removed = list(db.kv_get("people_removed") or [])
        if role not in removed:
            removed.append(role)
        db.kv_set("people_removed", removed)
    db.audit(actor, "people_remove", "settings", {"role": role})
    return people_list()


def restore_people(actor: str) -> list[dict]:
    db.kv_set("people_removed", [])
    db.audit(actor, "people_restore", "settings", {})
    return people_list()


def add_unit(info: dict, actor: str) -> dict:
    code = str(info.get("code") or "").strip().lower()
    if not UNIT_CODE_RE.fullmatch(code):
        raise ValueError("Індекс підрозділу — дві цифри (п. 9.7 Інструкції), для профбюро — з суфіксом: 14, 11-fpm")
    removed = list(db.kv_get("units_removed") or [])
    if code in units():
        raise ValueError(f"Підрозділ з індексом {code} уже існує")
    nom, gen = str(info.get("nom") or "").strip(), str(info.get("gen") or "").strip()
    if not nom or not gen:
        raise ValueError("Вкажіть назву підрозділу в називному і родовому відмінках")
    if code in removed:                       # повернення раніше видаленого стандартного підрозділу
        removed.remove(code)
        db.kv_set("units_removed", removed)
    patch = {k: info.get(k) for k in ("nom", "gen", "acc", "short", "email", "academic_year", "kind", "valid_until")
             if info.get(k) not in (None, "")}
    if patch.get("kind") and patch["kind"] not in UNIT_KINDS:
        raise ValueError("Вид підрозділу: постійна комісія, тимчасова комісія або робоча група")
    patch.setdefault("acc", nom)
    if "-" in code:
        patch["index"] = code.split("-")[0]
    set_units({code: patch}, actor)
    return {"code": code, "units": units()}


def remove_unit(code: str, actor: str) -> dict:
    from . import catalog
    if code in PROTECTED_UNITS:
        raise ValueError("Збори, профспілковий комітет і Голова — базові органи Профспілки, їх видалити не можна")
    if code not in units():
        raise ValueError("Підрозділ не знайдено")
    used = [b.no for b in catalog.BLANKS if b.unit_default == code]
    if used:
        raise ValueError(f"Підрозділ закріплено за бланками № {', '.join(used)} (Інструкція); його можна перейменувати, але не видалити")
    row = db.q1("SELECT COUNT(*) AS n FROM docs WHERE unit=? AND status IN ('draft','ready','signing','partially_signed')", code)
    n = row["n"] if row else 0
    if n:
        raise ValueError(f"У підрозділу є документи в роботі ({n}): спершу завершіть, анулюйте або перенесіть їх в інший підрозділ")
    cur = db.kv_get("units_patch") or {}
    if code in UNITS:
        removed = list(db.kv_get("units_removed") or [])
        if code not in removed:
            removed.append(code)
        db.kv_set("units_removed", removed)
        cur.pop(code, None)
    else:
        cur.pop(code, None)
    db.kv_set("units_patch", cur)
    db.audit(actor, "unit_remove", "settings", {"code": code})
    return {"units": units()}


def set_units(patch: dict, actor: str) -> dict:
    cur = db.kv_get("units_patch") or {}
    for code, info in patch.items():
        clean = {k: str(v).strip() for k, v in info.items()
                 if k in ("nom", "gen", "acc", "short", "email", "academic_year", "index", "kind", "valid_until")}
        if clean.get("kind") and clean["kind"] not in UNIT_KINDS:
            raise ValueError(f"Невідомий вид підрозділу: {clean['kind']}")
        if clean.get("valid_until") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", clean["valid_until"]):
            raise ValueError("Строк повноважень — дата у форматі РРРР-ММ-ДД")
        if code not in UNITS and code not in cur and not (clean.get("nom") and clean.get("gen")):
            raise ValueError(f"Невідомий підрозділ {code}")
        if clean.get("email") and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean["email"]):
            raise ValueError(f"Некоректний e-mail: {clean['email']}")
        cur.setdefault(code, {}).update(clean)
    db.kv_set("units_patch", cur)
    db.audit(actor, "units", "settings", patch)
    return units()


def mailboxes() -> list[dict]:
    saved = db.kv_get("mailboxes")
    if saved is not None:                      # список, збережений Головою
        return copy.deepcopy(saved)
    patch = db.kv_get("mailboxes_patch") or {}
    out = []
    for mb in MAILBOXES:
        m = dict(mb)
        m.update(patch.get(mb["email"], {}))
        out.append(m)
    return out


def set_mailboxes(items: list[dict], actor: str) -> list[dict]:
    out, seen = [], set()
    for it in items:
        email = str(it.get("email") or "").strip().lower()
        if not email:
            continue
        if not EMAIL_RE.fullmatch(email):
            raise ValueError(f"Некоректний e-mail скриньки: {email}")
        if email in seen:
            raise ValueError(f"Скринька {email} указана двічі")
        seen.add(email)
        tags = it.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,;]", tags)]
        out.append({"email": email, "label": str(it.get("label") or "").strip(), "purpose": str(it.get("purpose") or "").strip(),
                    "owner": str(it.get("owner") or "").strip(), "tags": [t for t in tags if t][:6]})
    db.kv_set("mailboxes", out)
    db.audit(actor, "mailboxes", "settings", {"count": len(out)})
    return out


# ------------------------------------------------------------------ ЄДР
def _text(html_src: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_src, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))


def _find_person(text: str) -> str | None:
    for kw in re.finditer(r"Керівник|КЕРІВНИК|Голова|ГОЛОВА|Директор|ДИРЕКТОР|Підписант", text):
        window = text[kw.end(): kw.end() + 600]
        for m in NAME3.finditer(window.upper()):
            ws = [m.group(i) for i in (1, 2, 3)]
            if any(w in STOP for w in ws):
                continue
            if PATRONYMIC.search(ws[2]):
                return " ".join(ws)
    return None


def parse_registry_text(text: str) -> dict:
    out: dict = {}
    person_ = _find_person(text)
    if person_:
        out["head_raw"] = person_
    a = re.search(r"(Україна,\s*\d{5},[^|]{10,160}?будинок\s*\d+[А-Яа-я]?)", text)
    if a and "*" not in a.group(1):
        out["address"] = a.group(1).strip()
    ph = re.search(r"(\+380\d{9})", text)
    if ph:
        out["phone"] = ph.group(1)
    return out


def _fetch(url: str) -> str:
    r = httpx.get(url, timeout=30, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (SPILKA EDR monitor)", "Accept-Language": "uk-UA,uk;q=0.9"})
    r.raise_for_status()
    return r.text


def lookup(code: str | None = None) -> dict:
    code = code or config.settings.edrpou
    errors = []
    if config.settings.opendatabot_key:
        try:
            r = httpx.get(f"https://opendatabot.com/api/v3/company/{code}", params={"apiKey": config.settings.opendatabot_key}, timeout=30)
            r.raise_for_status()
            j = r.json()
            res = parse_registry_text(json.dumps(j, ensure_ascii=False))
            if res.get("head_raw"):
                res["source"] = "Opendatabot API"
                return res
        except Exception as e:  # noqa: BLE001
            errors.append(f"opendatabot api: {e}")
    for name, url in (("youcontrol.com.ua", f"https://youcontrol.com.ua/catalog/company_details/{code}/"),
                      ("opendatabot.ua", f"https://opendatabot.ua/c/{code}"),
                      ("clarity-project.info", f"https://clarity-project.info/edr/{code}")):
        try:
            plain = _text(_fetch(url))
            res = parse_registry_text(plain)
            if not res.get("head_raw"):
                from . import ai
                res.update(ai.extract_registry(plain[:12000]) or {})
            if res.get("head_raw"):
                res["source"] = f"{name} (перевірено {datetime.now():%d.%m.%Y %H:%M})"
                return res
            errors.append(f"{name}: керівника не знайдено")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
    raise RuntimeError("; ".join(errors))


def refresh(actor: str = "system") -> dict:
    prev = current()
    try:
        found = lookup()
    except Exception as e:  # noqa: BLE001
        db.kv_set("org_registry_error", {"at": db.now_iso(), "error": str(e)})
        return {"ok": False, "error": str(e), "org": prev}
    reg = db.kv_get("org_registry") or {}
    changed = {}
    for k in ("head_raw", "address", "phone"):
        if found.get(k) and found[k] != (reg.get(k) or DEFAULTS.get(k)):
            changed[k] = {"from": reg.get(k) or DEFAULTS.get(k), "to": found[k]}
    reg.update({k: v for k, v in found.items() if v})
    reg["checked_at"] = db.now_iso()
    db.kv_set("org_registry", reg)
    db.kv_set("org_registry_error", None)
    db.ex("INSERT INTO edr_snapshots(ts,source,data,changed) VALUES(?,?,?,?)", db.now_iso(), found.get("source", ""),
          json.dumps(found, ensure_ascii=False), 1 if changed else 0)
    if changed:
        db.audit(actor, "edr_changed", "org", changed)
        text = ("Під час моніторингу ЄДР за кодом 35991611 виявлено зміни:\n" +
                "\n".join(f"• {k}: {v['from']} → {v['to']}" for k, v in changed.items()) +
                "\n\nНові дані автоматично підставляються в чернетки документів SPILKA.")
        try:
            from . import strike
            strike.notify(config.settings.director_email, "ЄДР: змінилися дані ППОС ОНЕУ\n" + text, ref="edr")
        except Exception as e:  # noqa: BLE001
            log.warning("strike notify: %s", e)
        try:
            from . import mailer
            mailer.send(config.settings.director_email, "ЄДР: змінилися дані ППОС ОНЕУ", text)
        except Exception as e:  # noqa: BLE001
            log.warning("mail: %s", e)
    return {"ok": True, "changed": changed, "org": current()}


def due() -> bool:
    reg = db.kv_get("org_registry") or {}
    at = reg.get("checked_at")
    if not at:
        return True
    return datetime.now().astimezone() - datetime.fromisoformat(at) >= timedelta(hours=config.settings.edr_check_hours)
