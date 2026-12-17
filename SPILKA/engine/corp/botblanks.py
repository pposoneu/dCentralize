"""Заяви й основні документи для Телеграм-бота profBOT — у PDF (канал link v1: op blank_pdf, maindoc_pdf).

Заява формується за офіційним бланком Інструкції з діловодства (templates/blanks/33, 36, 37, 38) тим самим
рушієм, що й документи SPILKA (blanks/template.render), і перетворюється в PDF LibreOffice. Адресат — чинний
Голова з «Посадових осіб» (у давальному відмінку), дата — сьогоднішня (Київ). Файл не зберігається: PDF іде
одразу боту, а в реєстр потрапляє лише підписаний примірник (botdocs). Зберігається тільки геш виданого PDF
(applications.record_issued) — щоб упізнати підпис окремим файлом (.p7s без самого документа).

Основні документи (Статут ППОНУ, Положення про ППОС ОНЕУ …) — чинна редакція з «Основних документів»
(maindocs), DOCX перетворюється в PDF один раз і кешується (<дані>/bot_media/maindoc_<id>.pdf).
"""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import config, db, maindocs, org, render
from .blanks import names, template

KINDS = {
    "zayava_vstup": ("33", "Заява на вступ до Профспілки"),
    "zayava_vyhid": ("36", "Заява на вихід із Профспілки"),
    "zayava_stypendia": ("37", "Заява про відрахування зі стипендії"),
    "zayava_vidmina_stypendia": ("38", "Заява про припинення відрахування зі стипендії"),
}

# Повні назви для рядка «______ факультету» (службове слово бланка не дублюється — див. template._faculty_tail)
FACULTY_PHRASES = {
    "ФМЕ": "факультету міжнародної економіки",
    "ФЕУП": "факультету економіки та управління підприємництвом",
    "ФФБС": "факультету фінансів та банківської справи",
    "ФМОІТ": "факультету менеджменту, обліку та інформаційних технологій",
    "ЗФН": "Центру заочної форми навчання",
}

MAX_FIELD = 160


class BlankError(ValueError):
    pass


def _clean(v, limit: int = MAX_FIELD) -> str:
    return " ".join(str(v or "").split())[:limit]


def _date(v) -> str:
    if v:
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError:
            raise BlankError("Невірна дата")
    return datetime.now(ZoneInfo(config.settings.timezone or "Europe/Kyiv")).date().isoformat()


def faculty_phrase(code: str) -> str:
    code = _clean(code, 80)
    return FACULTY_PHRASES.get(code.upper(), code)


def director() -> tuple[str, str]:
    """(Ім’я ПРІЗВИЩЕ, давальний відмінок) чинного Голови."""
    name = (org.person("director") or {}).get("name") or ""
    return name, (names.to_dative(name) if name else "")


def values(kind: str, q: dict) -> dict:
    if kind not in KINDS:
        raise BlankError("Невідомий вид заяви")
    fio = _clean(q.get("fio"))
    if not fio:
        raise BlankError("Бракує ПІБ заявника")
    name = names.format_name(fio)
    doc_date = _date(q.get("date"))
    v = {
        "role:applicant": name,
        "applicant_group": _clean(q.get("group"), 20),
        "applicant_faculty": faculty_phrase(q.get("faculty") or ""),
        "applicant_phone": _clean(q.get("phone"), 20),
        "applicant_email": _clean(q.get("email"), 120),
        "doc_date": doc_date,
        "f1": _date(q.get("from_date")) if q.get("from_date") else doc_date,   # «припинити відрахування … із»
    }
    d_name, _ = director()
    if d_name:
        v["role:director"] = d_name
    return {k: val for k, val in v.items() if val}


def render_pdf(kind: str, q: dict) -> tuple[bytes, str]:
    from . import docs
    no, title = KINDS.get(kind, (None, None))
    if not no:
        raise BlankError("Невідомий вид заяви")
    b = docs.blank(no)
    vals = values(kind, q)
    out = template.render(docs.template_path(b), vals, units=org.units(), blank_no=b.number, drop_marks=True)
    pdf = render.docx_to_pdf(out, f"zayava_{kind}")
    surname = vals["role:applicant"].split(" ")[-1] if vals.get("role:applicant") else ""
    filename = re.sub(r"[\\/:*?\"<>|]+", "-", f"{title} — {vals.get('role:applicant', '')}".strip(" —")) + ".pdf"
    db.audit("profBOT", "bot_blank", kind, {"blank": no, "surname": surname[:1] + "…" if surname else ""})
    return pdf, filename


def blank_payload(q: dict) -> dict:
    kind = str(q.get("kind") or "")
    pdf, filename = render_pdf(kind, q)
    if q.get("member_id"):
        try:
            from . import applications
            applications.record_issued(str(q["member_id"]), kind, pdf)
        except Exception as e:  # noqa: BLE001 — геш потрібен лише для підпису окремим файлом
            import logging
            logging.getLogger("corp.botblanks").warning("геш заяви не збережено: %s", e)
    d_name, d_dat = director()
    return {"filename": filename, "sha256": hashlib.sha256(pdf).hexdigest(),
            "content_b64": base64.b64encode(pdf).decode(), "director": d_name, "director_dat": d_dat}


# ------------------------------------------------------------------ основні документи
def _cache_dir():
    d = config.settings.data_dir / "bot_media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def maindoc_pdf(key: str) -> tuple[bytes, str, dict]:
    keys = {k["key"] for k in maindocs.kinds()}
    if key not in keys:
        raise BlankError("Невідомий основний документ")
    row = maindocs.current(key)
    if not row:
        raise BlankError("Чинну редакцію не зареєстровано")
    cached = _cache_dir() / f"maindoc_{row['id']}_{(row.get('sha256') or 'x')[:12]}.pdf"
    if not cached.exists():
        content, name, _mime = maindocs.file(row["id"], original=True)
        pdf = render.bytes_to_pdf(content, name)
        tmp = cached.with_suffix(".tmp")
        tmp.write_bytes(pdf)
        tmp.replace(cached)
    kind = maindocs.kind(key)
    title = row.get("title") or kind.get("short") or key
    filename = re.sub(r"[\\/:*?\"<>|]+", "-", title).strip() + ".pdf"
    return cached.read_bytes(), filename, row


def maindoc_payload(q: dict) -> dict:
    pdf, filename, row = maindoc_pdf(str(q.get("key") or ""))
    sha = hashlib.sha256(pdf).hexdigest()
    meta = {"sha256": sha, "filename": filename, "edition": row.get("edition") or "",
            "approved_on": row.get("approved_on") or ""}
    if q.get("have") == sha:
        return {**meta, "unchanged": True}
    return {**meta, "content_b64": base64.b64encode(pdf).decode()}
