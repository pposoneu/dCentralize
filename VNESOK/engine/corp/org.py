"""Дані організації з ЄДР (ЄДРПОУ 35991611): керівник, адреса, телефон.

Хто є Головою (керівником) організації, береться з відкритих джерел за
кодом ЄДРПОУ і записується у документи у форматі «Ім'я ПРІЗВИЩЕ»
(ДСТУ 4163:2020, п. 5.22). Моніторинг — раз на добу (EDR_CHECK_EVERY_HOURS);
зміни автоматично потрапляють у нові/незатверджені документи.
Дані Головного бухгалтера вносить вручну Голова (зберігаються в базі
Firefly III — таблиця configuration — і дублюються тут).
"""
from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timedelta

import httpx

from . import config, db

log = logging.getLogger("corp.org")

DEFAULTS = {
    "edrpou": "35991611",
    "name_full": "ПЕРВИННА ПРОФСПІЛКОВА ОРГАНІЗАЦІЯ СТУДЕНТІВ ОДЕСЬКОГО НАЦІОНАЛЬНОГО ЕКОНОМІЧНОГО УНІВЕРСИТЕТУ",
    "name_short_doc": "Первинна профспілкова організація студентів Одеського національного економічного університету",
    "address": "Україна, 65082, Одеська обл., місто Одеса, ВУЛИЦЯ ПРЕОБРАЖЕНСЬКА, будинок 8",
    "phone": "+380965315502",
    "head_raw": "СУШКОВ ІВАН ОЛЕГОВИЧ",
    "head_role": "ГОЛОВА",
    "head_since": "29.04.2025",
    "status": "зареєстровано",
    "iban": "UA503220010000026003700023549",
    "bank": "«Універсал Банк»",
    "source": "youcontrol.com.ua (станом на 07.11.2026)",
    "checked_at": None,
}

UA_UPPER = "А-ЯІЇЄҐ"
NAME3 = re.compile(rf"([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)\s+([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)\s+([{UA_UPPER}][{UA_UPPER}'’ʼ\-]+)")


def _cap(word: str) -> str:
    parts = re.split(r"(-)", word.lower())
    return "".join(p[:1].upper() + p[1:] if p != "-" else p for p in parts)


def format_name(full: str) -> str:
    """«СУШКОВ ІВАН ОЛЕГОВИЧ» / «Сушков Іван Олегович» → «Іван СУШКОВ»; «Іван Сушков» → «Іван СУШКОВ»."""
    full = re.sub(r"\s+", " ", (full or "").replace("’", "'").replace("ʼ", "'")).strip()
    if not full:
        return ""
    parts = full.split(" ")
    if len(parts) >= 3:
        surname, first = parts[0], parts[1]
    elif len(parts) == 2:
        a, b = parts
        # «Ім'я Прізвище» або «Прізвище Ім'я»: якщо одне слово вже ВЕЛИКИМИ — це прізвище
        if a.isupper() and not b.isupper():
            surname, first = a, b
        elif b.isupper() and not a.isupper():
            surname, first = b, a
        else:
            first, surname = a, b
    else:
        return full
    return f"{_cap(first)} {surname.upper()}"


def current() -> dict:
    data = dict(DEFAULTS)
    data.update(db.kv_get("org_registry") or {})
    manual = db.kv_get("org_manual") or {}
    data.update({k: v for k, v in manual.items() if v})
    data["director_display"] = format_name(manual.get("director_name") or data.get("head_raw", ""))
    data["manual"] = manual
    data["director_email"] = director_email()
    return data


def director_email() -> str:
    return config.settings.director_email


def finance_director() -> dict:
    return db.kv_get("finance_director") or {}


def set_finance_director(info: dict, actor: str) -> dict:
    clean = {k: (str(info.get(k) or "").strip()) for k in ("full_name", "email", "phone", "tin", "position", "since")}
    if clean["tin"] and not re.fullmatch(r"\d{10}", clean["tin"]):
        raise ValueError("РНОКПП має містити 10 цифр")
    if clean["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean["email"]):
        raise ValueError("Некоректний e-mail")
    clean["position"] = clean["position"] or "Головний бухгалтер"
    clean["updated_by"] = actor
    clean["updated_at"] = db.now_iso()
    db.kv_set("finance_director", clean)
    db.audit(actor, "finance_director", "signers", {k: v for k, v in clean.items() if k != "tin"})
    return clean


# ---------------------------------------------------------------- джерела ЄДР
def _text(html_src: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_src, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))


PATRONYMIC = re.compile(r"(ОВИЧ|ЕВИЧ|ЄВИЧ|ЙОВИЧ|ІЧ|ОВНА|ЕВНА|ЄВНА|ІВНА|ЇВНА|ІНІЧНА|ИЧ)$")
STOP = {"ГОЛОВА", "ДИРЕКТОР", "КЕРІВНИК", "ПІБ", "ПЕРВИННА", "ПРОФСПІЛКОВА", "ОРГАНІЗАЦІЯ", "СТУДЕНТІВ", "УКРАЇНА",
        "ОДЕСЬКОГО", "НАЦІОНАЛЬНОГО", "ЕКОНОМІЧНОГО", "УНІВЕРСИТЕТУ", "ТОВ", "ФОП", "ЄДРПОУ", "ПІДПИСАНТ"}


def _find_person(text: str) -> str | None:
    """Шукає повне ПІБ (з по батькові) поруч зі словами «Керівник/Голова/Директор»."""
    for kw in re.finditer(r"Керівник|КЕРІВНИК|Голова|ГОЛОВА|Директор|ДИРЕКТОР|Підписант", text):
        window = text[kw.end(): kw.end() + 600]
        for m in NAME3.finditer(window.upper()):
            words = [m.group(i) for i in (1, 2, 3)]
            if any(w in STOP for w in words):
                continue
            if PATRONYMIC.search(words[2]):
                return " ".join(words)
    return None


def parse_registry_text(text: str) -> dict:
    """Евристичний розбір сторінки реєстру: керівник, адреса, телефон."""
    out: dict = {}
    person = _find_person(text)
    if person:
        out["head_raw"] = person
    else:
        m2 = re.search(r"(?:директором підприємства є|Директор підприємства|Керівник)\s*[—–-]\s*([А-ЯІЇЄҐ][а-яіїєґ'’\-]+ [А-ЯІЇЄҐ][а-яіїєґ'’\-]+ [А-ЯІЇЄҐ][а-яіїєґ'’\-]+)", text)
        if m2:
            out["head_raw"] = m2.group(1).upper()
    a = re.search(r"(Україна,\s*\d{5},[^|]{10,160}?будинок\s*\d+[А-Яа-я]?)", text)
    if a and "*" not in a.group(1):
        out["address"] = a.group(1).strip()
    ph = re.search(r"(\+380\d{9})", text)
    if ph:
        out["phone"] = ph.group(1)
    if re.search(r"припинен", text, re.I) and not re.search(r"не перебуває в процесі припинення", text, re.I):
        out["status_hint"] = "Можливо, у процесі припинення — перевірте!"
    return out


def _fetch(url: str) -> str:
    r = httpx.get(url, timeout=30, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (FireflyIII-Corp EDR monitor)", "Accept-Language": "uk-UA,uk;q=0.9"})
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
            blob = json.dumps(j, ensure_ascii=False)
            res = parse_registry_text(blob)
            for k in ("head_name", "ceo_name", "director", "head"):
                v = j.get(k) if isinstance(j, dict) else None
                if isinstance(v, str) and len(v.split()) >= 2:
                    res["head_raw"] = v.upper()
            if j.get("address") if isinstance(j, dict) else None:
                res.setdefault("address", j["address"])
            if res.get("head_raw"):
                res["source"] = "Opendatabot API"
                return res
        except Exception as e:  # noqa: BLE001
            errors.append(f"opendatabot api: {e}")
    sources = [
        ("youcontrol.com.ua", f"https://youcontrol.com.ua/catalog/company_details/{code}/"),
        ("opendatabot.ua", f"https://opendatabot.ua/c/{code}"),
        ("clarity-project.info", f"https://clarity-project.info/edr/{code}"),
    ]
    for name, url in sources:
        try:
            text = _fetch(url)
            plain = _text(text)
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
        db.ex("INSERT INTO edr_snapshots(ts,source,data,changed) VALUES(?,?,?,0)", db.now_iso(), "error", json.dumps({"error": str(e)}, ensure_ascii=False))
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
        db.kv_set("org_registry_changes", {"at": db.now_iso(), "changes": changed})
        text = ("Під час моніторингу ЄДР за кодом 35991611 виявлено зміни:\n" +
                "\n".join(f"• {k}: {v['from']} → {v['to']}" for k, v in changed.items()) +
                "\n\nНові дані автоматично підставлено в незатверджені документи розділу «Звітність».")
        try:
            from . import notify
            if notify.strike_configured():
                notify.enqueue("strike", "ЄДР: змінилися дані ППОС ОНЕУ\n" + text, ref="edr", to=[director_email()])
                notify.flush_bg()
        except Exception as e:  # noqa: BLE001
            log.warning("strike: %s", e)
        try:
            from . import mailer
            mailer.send(director_email(), "ЄДР: змінилися дані ППОС ОНЕУ", text)
        except Exception as e:  # noqa: BLE001
            log.warning("mail: %s", e)
    return {"ok": True, "changed": changed, "org": current()}


def due() -> bool:
    reg = db.kv_get("org_registry") or {}
    at = reg.get("checked_at")
    if not at:
        return True
    return datetime.now().astimezone() - datetime.fromisoformat(at) >= timedelta(hours=config.settings.edr_check_hours)
