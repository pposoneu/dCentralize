"""Рівні доступу SPILKA.

  1. «Голова» (director) — CORP_DIRECTOR_EMAIL, єдиний суперкористувач Paperless-ngx: усе, зокрема налаштування.
  2. «Профком» (member) — власники динамічного права «spilka.profkom» (corp/rights.py): за замовчуванням e-mail
     посадових осіб, підрозділів і службових скриньок «Налаштування ППОС», а право можна передати чи надати іншій
     особі; або обліковий запис у групі «ППОС · Профспілковий комітет». Повний доступ до документів і архіву, але без налаштувань застосунку (сторінка «Налаштування ППОС»,
     заміна бланків і Інструкції, Довідник ШІ-діловода, реєстр основних документів, журнал дій).
  3. «Гість» (guest) — усі інші облікові записи: перегляд і завантаження бланків, Інструкції, основних документів і
     власних документів; створення документів (зокрема з ШІ й автозаповненням); надсилання на підпис члену профкому,
     якого стосується документ, або на вказаний вручну e-mail.

Права в самому Paperless-ngx (групи, доступ до архіву) синхронізує застосунок corp у Paperless: рушій після змін
у «Налаштуваннях ППОС» і раз на 10 хвилин передає йому перелік e-mail членів профкому.
"""
from __future__ import annotations

import logging
import threading

import httpx

from . import config, db, org

log = logging.getLogger("corp.access")

DIRECTOR, MEMBER, GUEST = "director", "member", "guest"
LABELS = {DIRECTOR: "Голова", MEMBER: "Профком", GUEST: "Гість"}
LEVEL_NAMES = {DIRECTOR: "повний доступ", MEMBER: "повний доступ без налаштувань", GUEST: "гостьовий доступ"}

GROUP_MEMBER = "ППОС · Профспілковий комітет"
GROUP_GUEST = "ППОС · Гості"
# службові групи профкому (створює ініціалізація контейнера) — теж рівень «Профком»
MEMBER_GROUPS = (GROUP_MEMBER, "ППОС · Голови комісій", "ППОС · Профбюро факультетів", "ППОС · Функціональні скриньки")

# посадові особи, що не є членами профкому
NOT_MEMBERS = {"rector"}


def _norm(e: str | None) -> str:
    return (e or "").strip().lower()


def member_emails() -> set[str]:
    """Рівень «Профком»: чинні власники права spilka.profkom (за замовчуванням — official_emails(); передача й
    надання — corp/rights.py), без Голови."""
    from . import rights
    return set(rights.emails("spilka.profkom")) - {_norm(config.settings.director_email), ""}


def official_emails() -> set[str]:
    """E-mail членів профкому з «Налаштувань ППОС»: посадові особи, підрозділи й службові скриньки (без Голови)."""
    out: set[str] = set()
    for role, p in org.people().items():
        if role not in NOT_MEMBERS and p.get("email"):
            out.add(_norm(p["email"]))
    for u in org.units().values():
        if u.get("email"):
            out.add(_norm(u["email"]))
    for m in org.mailboxes():
        if m.get("email") and m.get("owner") not in NOT_MEMBERS:
            out.add(_norm(m["email"]))
    out.discard(_norm(config.settings.director_email))
    out.discard("")
    return out


def level(email: str, superuser: bool = False, groups: list[str] | None = None) -> str:
    email = _norm(email)
    if superuser or (email and email == _norm(config.settings.director_email)):
        return DIRECTOR
    if set(groups or []) & set(MEMBER_GROUPS) or (email and email in member_emails()):
        return MEMBER
    return GUEST


# ------------------------------------------------------------------ id користувачів Paperless (для доступу до архіву)
_uids: dict[str, int] = {}


def remember_uid(email: str, uid: int) -> None:
    """Запам'ятовує id облікового запису Paperless за e-mail: підписаний документ гостя відкривається йому в архіві."""
    email = _norm(email)
    if not email or not uid or _uids.get(email) == uid:
        return
    _uids[email] = uid
    m = db.kv_get("paperless_uids") or {}
    if m.get(email) != uid:
        m[email] = uid
        db.kv_set("paperless_uids", m)


def uid_for(email: str | None) -> int | None:
    email = _norm(email)
    if not email:
        return None
    if email in _uids:
        return _uids[email]
    v = (db.kv_get("paperless_uids") or {}).get(email)
    return int(v) if v else None


# ------------------------------------------------------------------ синхронізація груп Paperless
def sync_payload() -> dict:
    return {"member_emails": sorted(member_emails()), "director_email": _norm(config.settings.director_email)}


def push_sync(timeout: float = 30, backfill: bool = False) -> dict | None:
    """Передає Paperless-ngx перелік членів профкому — він оновлює групи облікових записів
    (backfill — заново відкрити профкому всі документи архіву)."""
    if not config.settings.engine_secret:
        return None
    try:
        r = httpx.post(f"{config.settings.paperless_url}/corp/internal/access-sync", json={**sync_payload(), "backfill": backfill},
                       headers={"X-Corp-Secret": config.settings.engine_secret}, timeout=timeout)
        if r.status_code >= 400:
            log.info("access sync: HTTP %s %s", r.status_code, r.text[:200])
            return None
        res = r.json()
        db.kv_set("access_sync", {"at": db.now_iso(), **{k: v for k, v in res.items() if k != "ok"}})
        return res
    except Exception as e:  # noqa: BLE001 — Paperless ще стартує або недоступний: спробуємо пізніше
        log.info("access sync: %s", e)
        return None


def notify_sync() -> None:
    """Після змін у «Налаштуваннях ППОС» — у фоні, щоб не затримувати відповідь."""
    threading.Thread(target=push_sync, daemon=True).start()
