"""Реєстр членів із SPILKA (джерело істини) — через захищений канал dcentralized link v1.

VNESOK лише читає: раз на ``SPILKA_SYNC_EVERY_MINUTES`` (за замовчуванням 60 хв) і за кнопкою «Синхронізувати».
SPILKA передає мінімум полів, потрібних для фінансового обліку й ризик-аналітики: ідентифікатор запису,
ПІБ (для зіставлення внесків), факультет, групу, курс/рівень, статус, дати вступу й виходу, посаду в профбюро.
Контакти (телефон, e-mail, Telegram) не передаються. У VNESOK ПІБ зберігається лише зашифровано (corp/vault.py).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

import httpx

from . import config, db, linkproto as lp

log = logging.getLogger("corp.link")

CHANNEL = "spilka->vnesok/registry"
PATH = "/api/link/vnesok/registry"
LEAVE = {"voluntary": "voluntary", "graduation": "graduation", "graduated": "graduation", "expelled": "other",
         "excluded": "other", "other": "other"}


def secret() -> str:
    """SPILKA_LINK_SECRET або (якщо порожньо) виведений із CORP_ENGINE_SECRET — того самого значення, що в SPILKA
    записане як VNESOK_ENGINE_SECRET для «Звіту» й «Кошторису»."""
    s = config.settings
    return s.spilka_link_secret or lp.derived_secret(s.engine_secret, CHANNEL)


def configured() -> bool:
    url = config.settings.spilka_link_url
    return bool(url and url.lower() not in ("off", "none", "0") and secret())


def active() -> bool:
    """SPILKA уже хоч раз віддав реєстр — він джерело істини (файловий імпорт ховається)."""
    st = db.kv_get("spilka_sync") or {}
    return configured() and bool(st.get("ever_ok") or (st.get("ok") and st.get("members") is not None))


def _key_path():
    return config.settings.data_dir / "keys" / "link_spilka.key"


def static_key():
    return lp.load_or_create_key(_key_path())


def my_public() -> str:
    return lp.b64e(lp.pub_raw(static_key()))


def pinned_server() -> bytes | None:
    if config.settings.spilka_link_pubkey:
        return lp.b64d(config.settings.spilka_link_pubkey)
    v = db.kv_get("spilka_link_server_pub")
    return lp.b64d(v) if v else None


def status() -> dict:
    st = db.kv_get("spilka_sync") or {}
    srv = pinned_server()
    return {"configured": configured(), "active": active(), "url": config.settings.spilka_link_url or None,
            "secret_source": "SPILKA_LINK_SECRET" if config.settings.spilka_link_secret else "CORP_ENGINE_SECRET",
            "every_minutes": config.settings.spilka_sync_minutes,
            "client_public_key": my_public(), "client_fingerprint": lp.fingerprint(my_public()),
            "server_fingerprint": lp.fingerprint(srv) if srv else None,
            "server_pinned_by": "SPILKA_LINK_PUBKEY" if config.settings.spilka_link_pubkey else ("перший обмін" if srv else None),
            "protocol": "X25519 (3×DH, пряма секретність) + PSK + HKDF-SHA256 + AES-256-GCM", **st}


def due() -> bool:
    if not configured():
        return False
    st = db.kv_get("spilka_sync") or {}
    last = st.get("at")
    if not last:
        return True
    # поки SPILKA жодного разу не відповів (не запущений або не в спільній мережі) — пробуємо раз на 6 годин
    every = config.settings.spilka_sync_minutes if active() or st.get("ok") else 360
    try:
        return datetime.fromisoformat(last) + timedelta(minutes=max(5, every)) <= datetime.fromisoformat(db.now_iso())
    except ValueError:
        return True


def fetch(client: httpx.Client | None = None) -> dict:
    """Один захищений обмін із SPILKA; повертає розшифровані дані."""
    if not configured():
        raise lp.LinkError("Зв'язок із SPILKA не налаштовано")
    body, state = lp.client_request(CHANNEL, secret(), static_key(), {"fields": "registry/v1"})
    own = client is None
    c = client or httpx.Client(timeout=30)
    try:
        r = c.post(config.settings.spilka_link_url + PATH, json=body)
    except httpx.HTTPError as e:
        raise lp.LinkError(f"SPILKA недоступний: {e.__class__.__name__}") from e
    finally:
        if own:
            c.close()
    if r.status_code != 200:
        try:
            detail = r.json().get("detail")
        except Exception:  # noqa: BLE001
            detail = None
        raise lp.LinkError(f"SPILKA відхилив запит ({r.status_code}){': ' + str(detail) if detail else ''}")
    pinned = pinned_server()
    data, server_pub = lp.client_open(state, r.json(), pinned)
    if pinned is None:                       # перший обмін: ключ сервера закріплюється (PSK уже підтвердив автентичність)
        db.kv_set("spilka_link_server_pub", lp.b64e(server_pub))
        db.audit("system", "link_pinned", "spilka", {"fingerprint": lp.fingerprint(server_pub)})
    return data


def _course_from_group(grp: str | None) -> int | None:
    m = re.match(r"\s*([1-6])\d", grp or "")
    return int(m.group(1)) if m else None


def to_records(data: dict) -> list[dict]:
    """Перетворює реєстр SPILKA на записи VNESOK. Заявники (ще не члени) і відхилені заяви не переносяться."""
    from .risks import _course, _date
    out = []
    for m in data.get("members") or []:
        st = (m.get("status") or "member").lower()
        if st not in ("member", "left"):
            continue
        faculty = (m.get("faculty") or m.get("faculty_code") or "").strip()
        if not faculty or not m.get("uid"):
            continue
        level = (m.get("level") or "").strip() or None
        course = _course(m.get("course"), level) if m.get("course") not in (None, "") else _course_from_group(m.get("group"))
        left_on = _date(m.get("left_on")) if st == "left" or m.get("left_on") else None
        if st == "left" and not left_on:
            left_on = _date(m.get("status_changed_on")) or _date(m.get("updated_on"))
        out.append({
            "ext_id": f"spilka:{m['uid']}", "full_name": (m.get("full_name") or "").strip() or None,
            "bureau": faculty, "course": course, "level": level, "grp": (m.get("group") or "").strip() or None,
            "joined_on": _date(m.get("joined_on")), "left_on": left_on,
            "leave_reason": (LEAVE.get((m.get("leave_reason") or "").lower(), "other") if left_on else None),
            "position": (m.get("position") or "").strip() or None, "status": st,
            "pay_hint": m.get("pay_hint") if m.get("pay_hint") in ("stipend", "individual", "exempt") else None,
        })
    return out


def _officials(data: dict, actor: str) -> int:
    """Посадові особи профбюро з SPILKA, яких SPILKA не зіставив із записом реєстру, — у «Актив профбюро»."""
    from . import risks
    n = 0
    for o in data.get("officials") or []:
        fac, pos, name = (o.get("faculty") or "").strip(), (o.get("position") or "").strip(), (o.get("name") or "").strip()
        if not (fac and pos and name):
            continue
        bid = risks.ensure_bureau(fac)
        pid = risks.match_position(pos) or risks.save_position({"title": pos[:80]}, actor)["id"]
        if db.q1("SELECT 1 FROM staff WHERE bureau_id=? AND position_id=? AND holder IS NOT NULL AND holder<>''", bid, pid):
            continue
        db.ex("INSERT INTO staff(bureau_id,position_id,holder,course,member_id,source,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?)",
              bid, pid, name, None, None, "registry", db.now_iso(), actor)
        n += 1
    return n


def sync(actor: str = "system", client: httpx.Client | None = None) -> dict:
    from . import risks
    started = db.now_iso()
    try:
        data = fetch(client)
        recs = to_records(data)
        res = risks.upsert_members(recs, "spilka", actor, replace=True)
        if recs:                              # SPILKA — єдине джерело: записи з файлового імпорту більше не потрібні
            res["removed_file_records"] = db.ex_count("DELETE FROM members WHERE source='import'")
        res["officials"] = _officials(data, actor)
        if isinstance(data.get("rights"), dict):  # динамічні права SPILKA (vnesok.*) — хто, крім Голови й Гол. бухгалтера
            db.kv_set("spilka_rights", data["rights"])
    except lp.LinkError as e:
        st = {"at": started, "ok": False, "error": str(e)}
        db.kv_set("spilka_sync", {**(db.kv_get("spilka_sync") or {}), **st})
        db.audit(actor, "spilka_sync_failed", "link", {"error": str(e)})
        log.warning("SPILKA: %s", e)
        raise
    total = len(data.get("members") or [])
    st = {"at": started, "ok": True, "ever_ok": True, "error": None, "received": total, "members": len(recs),
          "active": sum(1 for r in recs if not r["left_on"]), **res, "source_generated_at": data.get("generated_at")}
    db.kv_set("spilka_sync", st)
    db.kv_set("registry_imported", {"at": started, "by": actor, "file": "SPILKA", "count": len(recs), "source": "spilka"})
    db.audit(actor, "spilka_sync", "link", {k: st[k] for k in ("received", "members", "created", "updated", "removed")})
    return st
