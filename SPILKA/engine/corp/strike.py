"""Strike — робочий простір ППОС ОНЕУ на Matrix/Element (тека D:\\dcentralized\\Strike).

SPILKA — джерело правди для Strike:
* **довідник** посадових осіб і підрозділів → акаунти (один e-mail = один акаунт, ім'я — як у SPILKA, посада — в
  описі), простори й кімнати профкому, профбюро, комісій і робочих груп. Змінилася особа на посаді: пошта та сама
  (службова скринька) — Strike передає акаунт новій особі з новим паролем (сеанси попередника завершено, його
  особисті розмови прибрано); пошта інша — новий акаунт, старий деактивовано. Нові паролі — архівом Голові;
* **підписання**: документ, надісланий на підпис, іде посадовій особі ще й в особисті повідомлення Strike; відповідь
  файлом КЕП повертається сюди (маршрути /api/strike-link/signatures/…), реєструється й зберігається;
* **розсилка**: підписаний документ — в усі (або обрані) групи Strike одним кліком;
* **засідання**: порядок денний складає ШІ SPILKA, запис засідання стає чернеткою протоколу (бланк 16 або 17).

Обмін — HTTP усередині мережі Docker dcentralized-link із підписом HMAC-SHA256 спільним секретом
STRIKE_SHARED_SECRET (заголовки X-Strike-Timestamp, X-Strike-Nonce, X-Strike-Signature)."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from datetime import date

import httpx

from . import config, db, org

log = logging.getLogger("corp.strike")

WINDOW = 300
NO_ROOMS = {"01", "03", "12"}                 # збори (усі члени), Голова (особа), профгрупа — без кімнат
NOT_STRIKE = {"rector", "intake"}             # ректор (не посадова особа Профспілки), скринька заявок
KINDS = {"profkom": "Профспілковий комітет", "profburo": "Профбюро", "commission": "Постійна комісія",
         "temp_commission": "Тимчасова комісія", "working_group": "Робоча група"}
NEW_KINDS = ("commission", "temp_commission", "working_group")


class StrikeError(Exception):
    pass


def configured() -> bool:
    return bool(config.settings.strike_url and config.settings.strike_secret)


# ------------------------------------------------------------------ підпис запитів
def _sign(secret: str, method: str, path: str, body: bytes, ts: int, nonce: str) -> str:
    msg = f"{ts}.{nonce}.{method.upper()}.{path}.".encode() + body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def headers(method: str, path: str, body: bytes = b"") -> dict[str, str]:
    ts, nonce = int(time.time()), secrets.token_hex(8)
    return {"X-Strike-Timestamp": str(ts), "X-Strike-Nonce": nonce,
            "X-Strike-Signature": _sign(config.settings.strike_secret, method, path, body, ts, nonce)}


_seen: dict[str, float] = {}
_seen_lock = threading.Lock()


def verify(method: str, path: str, body: bytes, ts: str, nonce: str, sig: str) -> bool:
    secret = config.settings.strike_secret
    if not secret or not ts or not sig or not nonce:
        return False
    try:
        t = int(ts)
    except ValueError:
        return False
    now = time.time()
    if abs(now - t) > WINDOW:
        return False
    if not hmac.compare_digest(_sign(secret, method, path, body, t, nonce), sig):
        return False
    with _seen_lock:
        for k in [k for k, v in _seen.items() if v < now - WINDOW * 2]:
            _seen.pop(k, None)
        if sig in _seen:
            return False
        _seen[sig] = now
    return True


# ------------------------------------------------------------------ налаштування Strike у SPILKA
def settings() -> dict:
    s = db.kv_get("strike") or {}
    return {"credentials_to_secretary": bool(s.get("credentials_to_secretary"))}


def set_settings(patch: dict, actor: str) -> dict:
    s = db.kv_get("strike") or {}
    if "credentials_to_secretary" in patch:
        s["credentials_to_secretary"] = bool(patch["credentials_to_secretary"])
    db.kv_set("strike", s)
    db.audit(actor, "strike_settings", "settings", s)
    notify_sync()
    return settings()


# ------------------------------------------------------------------ члени підрозділів (крім голови й секретаря)
def unit_members(code: str | None = None):
    allm = db.kv_get("unit_members") or {}
    return list(allm.get(code) or []) if code else allm


def set_unit_members(code: str, items: list[dict], actor: str) -> list[dict]:
    from .blanks.names import format_name, is_valid
    if code not in org.units():
        raise ValueError("Підрозділ не знайдено")
    out, seen = [], set()
    for it in items or []:
        name = format_name(str(it.get("name") or "").strip())
        email = str(it.get("email") or "").strip().lower()
        if not name and not email:
            continue
        if not name or not is_valid(name):
            raise ValueError(f"«{it.get('name') or ''}»: ім'я записується у формі «Ім’я ПРІЗВИЩЕ» (п. 6.10 Інструкції)")
        if email and not org.EMAIL_RE.fullmatch(email):
            raise ValueError(f"Некоректний e-mail: {email}")
        if email and email in seen:
            raise ValueError(f"{email} указано двічі")
        seen.add(email)
        out.append({"name": name, "email": email, "note": str(it.get("note") or "").strip()[:120]})
    allm = db.kv_get("unit_members") or {}
    allm[code] = out
    db.kv_set("unit_members", allm)
    db.audit(actor, "unit_members", "settings", {"unit": code, "count": len(out)})
    notify_sync()
    return out


# ------------------------------------------------------------------ довідник для Strike
def unit_kind(code: str, u: dict) -> str | None:
    if code in NO_ROOMS:
        return None
    if u.get("kind") in KINDS:
        return u["kind"]
    if code == "02":
        return "profkom"
    head = code.split("-")[0]
    if head == "11":
        return "profburo"
    if head == "13":
        return "temp_commission"
    return "commission"


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def _clean(e: str | None) -> str:
    return (e or "").strip().lower()


def directory() -> dict:
    """GET /api/strike-link/directory — посадові особи (один e-mail = один акаунт) і підрозділи з їхнім складом."""
    from .blanks.template import ROLE_TITLES
    ps = org.people()
    us = org.units()
    officials: dict[str, dict] = {}
    warnings: list[str] = []
    skipped: list[dict] = []

    def add(role: str, info: dict, title: str, *, own_position: bool) -> str | None:
        name, email = (info.get("name") or "").strip(), _clean(info.get("email"))
        if not name or not email:
            if name or (email and not role.startswith("unit_")):
                skipped.append({"role": role, "title": title, "name": name, "email": email,
                                "reason": "немає e-mail" if name else "немає імені"})
            return None
        o = officials.get(email)
        if o is None:
            o = officials[email] = {"email": email, "name": name, "positions": [], "roles": []}
        elif o["name"].casefold() != name.casefold():
            warnings.append(f"{name} ({title}) має ту саму пошту {email}, що й {o['name']}: окремий акаунт Strike не "
                            "створюється — вкажіть особисту пошту")
            skipped.append({"role": role, "title": title, "name": name, "email": email, "reason": "спільна пошта"})
            return None
        o["roles"].append(role)
        if own_position and title and title not in o["positions"]:
            o["positions"].append(title)
        return email

    # керівництво: Голова першим (за ним — спільні скриньки), далі сталі й власні посади
    order = ["director"] + [r for r in org.FIXED_PEOPLE if r != "director"] + sorted(r for r in ps if r.startswith("custom:"))
    leaders: list[tuple[str, str]] = []
    for r in order:
        if r in NOT_STRIKE or r not in ps:
            continue
        title = ROLE_TITLES.get(r) or ps[r].get("position") or r
        if r.startswith("custom:"):
            title = ps[r].get("position") or title
        e = add(r, ps[r], title, own_position=True)
        if e:
            leaders.append((r, e))

    units: list[dict] = []
    chairs_of_bodies: list[str] = []
    pending_units = []
    for code, u in us.items():
        kind = unit_kind(code, u)
        if not kind or code == "02":
            continue
        gen = u.get("gen") or code
        members = []
        for role, mrole, word in (("unit_dir", "chair", "Голова"), ("unit_secretary", "secretary", "Секретар")):
            info = org.person(role, code)
            e = add(f"{role}:{code}", info, f"{word} {gen}", own_position=False)
            if e and all(m["email"] != e for m in members):
                members.append({"email": e, "role": mrole, "title": f"{word} {gen}"})
                if mrole == "chair" and kind in ("commission", "profburo"):
                    chairs_of_bodies.append(e)
        for i, m in enumerate(unit_members(code)):
            e = add(f"member:{code}:{i}", m, f"Член {gen}", own_position=False)
            if e and all(x["email"] != e for x in members):
                members.append({"email": e, "role": "member", "title": f"Член {gen}"})
        pending_units.append((code, u, kind, members))

    # профком: Голова, Головний секретар, керівництво, голови постійних комісій і профбюро, додаткові члени
    pk = us.get("02") or {}
    pk_members = []
    d_email = _clean(ps["director"].get("email"))
    if d_email in officials:
        pk_members.append({"email": d_email, "role": "chair", "title": "Голова профкому"})
    cs = _clean((ps.get("chief_secretary") or {}).get("email"))
    if cs in officials and officials[cs]["name"].casefold() == (ps["chief_secretary"].get("name") or "").casefold():
        if all(m["email"] != cs for m in pk_members):
            pk_members.append({"email": cs, "role": "secretary", "title": "Секретар профкому"})
    for _r, e in leaders:
        if all(m["email"] != e for m in pk_members):
            pk_members.append({"email": e, "role": "member", "title": "Член профкому"})
    for e in chairs_of_bodies:
        if all(m["email"] != e for m in pk_members):
            pk_members.append({"email": e, "role": "member", "title": "Член профкому"})
    for i, m in enumerate(unit_members("02")):
        e = add(f"member:02:{i}", m, "Член профкому", own_position=False)
        if e and all(x["email"] != e for x in pk_members):
            pk_members.append({"email": e, "role": "member", "title": "Член профкому"})
    if pk_members:
        units.append({"id": "02", "kind": "profkom", "name": _cap(pk.get("nom") or "профспілковий комітет"),
                      "short": pk.get("short") or "Профком", "members": pk_members})
    no_rooms = []
    for code, u, kind, members in pending_units:
        if not members:
            no_rooms.append({"code": code, "name": _cap(u.get("nom") or code)})
            continue
        units.append({"id": code, "kind": kind, "name": _cap(u.get("nom") or code), "short": u.get("short") or code,
                      "valid_until": u.get("valid_until") or None, "members": members})

    director = d_email or _clean(config.settings.director_email)
    # динамічні права (corp/rights.py): архіви паролів і керування засіданнями — Голова завжди, решта — за правами
    from . import rights
    creds = [director] + [e for e in rights.emails("strike.credentials") if e in officials and e != director]
    for unit in units:
        managers = set(rights.emails(f"strike.meetings:{unit['id']}")) | {director}
        have = {m["email"] for m in unit["members"]}
        for m in unit["members"]:
            m["manage"] = m["email"] in managers
        for e in sorted(managers - have):
            if e in officials and e != director:      # доручено особі поза складом — додається до кімнати
                unit["members"].append({"email": e, "role": "member", "title": "Керує засіданнями за дорученням",
                                        "manage": True})
    o = org.current()
    return {
        "version": 1,
        "organization": {"name": o.get("name_doc") or org.DEFAULTS["name_doc"], "short": o.get("short") or "ППОС ОНЕУ"},
        "head": {"email": director},
        "credentials_to": creds,
        "officials": [{"email": v["email"], "name": v["name"], "positions": v["positions"]} for v in officials.values()],
        "units": units,
        "spilka": {"generated_at": db.now_iso(), "warnings": warnings, "skipped": skipped, "units_without_people": no_rooms},
    }


# ------------------------------------------------------------------ клієнт strike-core
def _http(method: str, path: str, *, body: dict | None = None, files: dict | None = None, meta: dict | None = None,
          timeout: float = 30) -> dict:
    if not configured():
        raise StrikeError("Strike не підключено")
    url = config.settings.strike_url + path
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=5)) as c:
            if files is not None:
                m = dict(meta or {})
                m["files"] = {k: {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                              for k, (n, b, _t) in files.items()}
                mb = json.dumps(m, ensure_ascii=False).encode()
                parts = {"meta": ("meta.json", mb, "application/json"), **files}
                r = c.request(method, url, files=parts, headers=headers(method, path, mb))
            else:
                raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
                h = headers(method, path, raw)
                if body is not None:
                    h["Content-Type"] = "application/json"
                r = c.request(method, url, content=raw or None, headers=h)
    except httpx.HTTPError as e:
        raise StrikeError(f"Strike недоступний ({config.settings.strike_url}): {e}") from e
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {"error": r.text[:300]}
    if r.status_code >= 400:
        err = StrikeError(str(data.get("error") or data.get("detail") or f"HTTP {r.status_code}"))
        err.status = r.status_code  # type: ignore[attr-defined]
        raise err
    return data


_status_cache: tuple[float, dict] | None = None


def status(fresh: bool = False) -> dict:
    """Стан для сторінки «Налаштування ППОС»: акаунти, групи, остання синхронізація (кеш 20 с)."""
    global _status_cache
    if not configured():
        return {"configured": False}
    if not fresh and _status_cache and _status_cache[0] > time.time() - 20:
        return _status_cache[1]
    try:
        st = _http("GET", "/strike/api/status", timeout=10)
        out = {"configured": True, "ok": True, "public_url": config.settings.strike_public_url or st.get("public_url"),
               "server_name": st.get("server_name"), "last_sync": st.get("last_sync"),
               "accounts": {a["email"]: {"user_id": a["user_id"], "active": bool(a["active"]),
                                         "password_set_at": a.get("password_set_at"), "name": a.get("name")}
                            for a in st.get("accounts", [])},
               "units": {u["unit_id"]: {"active": bool(u["active"]), "name": u["name"], "links": u.get("links", {})}
                         for u in st.get("units", [])},
               "outbox": len(st.get("outbox") or []), "service_bots": st.get("service_bots") or []}
    except StrikeError as e:
        out = {"configured": True, "ok": False, "error": str(e)}
    err = db.kv_get("strike_sync_error")
    if err and out.get("ok"):
        # помилку «штовхання» знято, якщо Strike відтоді вже синхронізувався (сам забрав довідник)
        try:
            from datetime import datetime
            fin = float((out.get("last_sync") or {}).get("finished_at") or 0)
            if fin and fin >= datetime.fromisoformat(err["at"]).timestamp():
                err = None
        except (TypeError, ValueError, KeyError):
            pass
    out["sync_error"] = err
    out["notices"] = outbox_status()
    _status_cache = (time.time(), out)
    return out


def push_sync(force: bool = False) -> dict:
    global _status_cache
    try:
        res = _http("POST", "/strike/api/sync", body={"directory": directory(), "force": force}, timeout=180)
        db.kv_set("strike_sync_error", None)
        changes = [{"kind": "handover", "at": db.now_iso(), "email": h.get("email"), "old": h.get("old_name"),
                    "new": h.get("new_name")} for h in res.get("handed_over") or []]
        changes += [{"kind": "replaced", "at": db.now_iso(), "position": r.get("position"), "old": r.get("old_name"),
                     "old_email": r.get("old_email"), "new": r.get("new_name"), "email": r.get("new_email")}
                    for r in res.get("replaced") or []]
        for c in changes:
            db.audit("strike", f"strike_{c['kind']}", "settings", c)
        prev = (db.kv_get("strike_last_push") or {}).get("changes") or []
        db.kv_set("strike_last_push", {"at": db.now_iso(), "created": len(res.get("created") or []),
                                       "deactivated": len(res.get("deactivated") or []),
                                       "units": len(res.get("units_created") or []) + len(res.get("units_updated") or []),
                                       "changes": (changes + prev)[:20]})
        _status_cache = None
        return res
    except StrikeError as e:
        db.kv_set("strike_sync_error", {"at": db.now_iso(), "error": str(e)})
        raise


_timer: threading.Timer | None = None
_timer_lock = threading.Lock()


def notify_sync(delay: float = 3.0) -> None:
    """Після змін посадових осіб і підрозділів — синхронізувати Strike у фоні (кілька змін поспіль — один запит)."""
    global _timer
    if not configured():
        return

    def run():
        try:
            push_sync()
        except Exception as e:  # noqa: BLE001
            log.warning("Strike sync: %s", e)

    with _timer_lock:
        if _timer:
            _timer.cancel()
        _timer = threading.Timer(delay, run)
        _timer.daemon = True
        _timer.start()


def regenerate(emails: list[str], actor: str) -> dict:
    emails = [_clean(e) for e in emails if _clean(e)]
    if not emails:
        raise StrikeError("Не вказано e-mail")
    d = directory()
    known = {o["email"] for o in d["officials"]}
    missing = [e for e in emails if e not in known]
    if missing:
        raise StrikeError("Немає посадової особи з ім'ям і такою поштою: " + ", ".join(missing)
                          + " — спершу збережіть ім'я та e-mail")
    res = _http("POST", "/strike/api/accounts/regenerate", body={"emails": emails, "directory": d}, timeout=180)
    db.audit(actor, "strike_account", "settings", {"emails": emails, "results": [r.get("status") for r in res.get("results", [])]})
    global _status_cache
    _status_cache = None
    return res


def delete_unit(code: str, actor: str) -> dict | None:
    if not configured():
        return None
    try:
        res = _http("DELETE", f"/strike/api/units/{code}", timeout=120)
        db.audit(actor, "strike_unit_delete", "settings", {"unit": code})
        return res
    except StrikeError as e:
        if getattr(e, "status", 0) == 404:
            return None
        raise


def _bg(fn, *a, **kw) -> None:
    def run():
        try:
            fn(*a, **kw)
        except Exception as e:  # noqa: BLE001
            log.warning("Strike %s: %s", getattr(fn, "__name__", fn), e)
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ сповіщення від бота Strike (замість листів)
NOTIFY_MAX_ATTEMPTS = 72          # спроби кожні 10 хв (планувальник) — приблизно 12 годин
_flush_lock = threading.Lock()


def notify(to, text: str, html: str = "", ref: str = "", background: bool = True) -> int | None:
    """Сповіщення в особисті повідомлення від бота Strike (підпис «SPILKA»). Іде через чергу strike_outbox:
    якщо Strike тимчасово недоступний, повідомлення надішлеться пізніше. None — Strike не підключено або немає адресатів."""
    if not configured():
        return None
    rcpt = sorted({(e or "").strip().lower() for e in ([to] if isinstance(to, str) else (to or [])) if e and "@" in e})
    if not rcpt or not (text or "").strip():
        return None
    nid = db.ex("INSERT INTO strike_outbox(recipients,text,html,ref,status,attempts,created_at) VALUES(?,?,?,?,?,?,?)",
                json.dumps(rcpt), text.strip()[:20000], (html or "")[:40000], ref or "", "pending", 0, db.now_iso())
    if background:
        _bg(flush_outbox)
    else:
        flush_outbox()
    return nid


def flush_outbox(limit: int = 30) -> dict:
    """Надсилає чергу сповіщень. 404 (жоден адресат не має акаунта Strike) і 400 — без повторів."""
    if not configured() or not _flush_lock.acquire(blocking=False):
        return {"skipped": True}
    sent = failed = 0
    try:
        for r in db.q("SELECT * FROM strike_outbox WHERE status='pending' ORDER BY id LIMIT ?", limit):
            body = {"source": "spilka", "to": json.loads(r["recipients"]), "text": r["text"], "html": r["html"] or "",
                    "ref": r["ref"] or ""}
            try:
                res = _http("POST", "/strike/api/notify", body=body, timeout=30)
            except StrikeError as e:
                code = getattr(e, "status", 0)
                final = code in (400, 401, 404) or r["attempts"] + 1 >= NOTIFY_MAX_ATTEMPTS
                db.ex("UPDATE strike_outbox SET status=?, attempts=attempts+1, last_error=? WHERE id=?",
                      "failed" if final else "pending", str(e)[:300], r["id"])
                failed += 1
                if not code:           # Strike недоступний — решту спробуємо під час наступного проходу
                    break
                continue
            db.ex("UPDATE strike_outbox SET status='sent', attempts=attempts+1, last_error=NULL, result=?, sent_at=? WHERE id=?",
                  json.dumps({"to": [x.get("to") for x in res.get("sent", [])], "unknown": res.get("unknown", [])},
                             ensure_ascii=False), db.now_iso(), r["id"])
            sent += 1
    finally:
        _flush_lock.release()
    return {"sent": sent, "failed": failed, **outbox_status()}


def outbox_status() -> dict:
    cnt = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM strike_outbox GROUP BY status")}
    last = db.q1("SELECT last_error, created_at FROM strike_outbox WHERE status='failed' ORDER BY id DESC LIMIT 1")
    return {"pending": cnt.get("pending", 0), "failed": cnt.get("failed", 0), "sent": cnt.get("sent", 0),
            "last_error": dict(last) if last else None}


# ------------------------------------------------------------------ підписання в особистих повідомленнях
def doc_url(doc_id: int) -> str:
    return f"{config.settings.public_url}/corp/blanky?doc={doc_id}"


def sign_request(sig: dict, d: dict, pdf: bytes, fname: str, link: str = "", reminder: bool = False) -> dict | None:
    """Документ на підпис → особисті повідомлення Strike. None — Strike не підключено або в особи немає акаунта."""
    if not configured() or not config.settings.strike_sign or not sig.get("email"):
        return None
    from . import docs, words
    meta = {"doc_id": d["id"], "sig_id": sig["id"], "email": sig["email"], "name": sig.get("name") or "",
            "position": sig.get("position") or "", "title": d["blank"]["title"] if d.get("blank") else "",
            "number": d.get("reg_number") or "", "doc_date": words.date_numeric(d["values"].get("doc_date")) or "",
            "summary": docs.subject(d, d["values"]) or "", "link": link, "reminder": reminder}
    try:
        res = _http("POST", "/strike/api/sign/requests", files={"file": (fname, pdf, "application/pdf")}, meta=meta,
                    timeout=60)
    except StrikeError as e:
        if getattr(e, "status", 0) == 404:
            return None
        log.warning("Strike sign request %s: %s", sig.get("id"), e)
        return {"ok": False, "error": str(e)}
    return {"ok": True, **res}


def sign_close(doc_id: int, reason: str, sig_ids: list[int] | None = None, note: str = "", background: bool = True) -> None:
    if not configured():
        return
    body = {"doc_id": doc_id, "sig_ids": sig_ids, "reason": reason, "note": note[:500]}
    if background:
        _bg(_http, "POST", "/strike/api/sign/close", body=body, timeout=20)
    else:
        _http("POST", "/strike/api/sign/close", body=body, timeout=20)


def _sig_for(sig_id: int, meta: dict) -> dict:
    from . import docs
    s = db.q1("SELECT * FROM signatures WHERE id=?", sig_id)
    if not s or int(meta.get("doc_id") or 0) != s["doc_id"]:
        raise docs.DocError("Запит на підпис не знайдено")
    s = dict(s)
    if _clean(s.get("email")) != _clean(meta.get("email")):
        raise docs.DocError("Цей документ надіслано на підпис іншій особі")
    if s["status"] == "signed":
        raise docs.DocError("Ваш підпис на цьому документі вже отримано")
    if s["status"] in ("canceled", "rejected"):
        raise docs.DocError("Підписання цього документа скасовано або його повернуто на доопрацювання")
    d = db.q1("SELECT status FROM docs WHERE id=?", s["doc_id"])
    if not d or d["status"] not in ("signing", "partially_signed"):
        raise docs.DocError("Документ зараз не на підписі")
    return s


def _result(doc_id: int) -> dict:
    from . import docs
    d = docs.get(doc_id)
    waiting = [s.get("name") or s.get("position") or s["role"] for s in d["signatures"]
               if s["status"] in ("pending", "sent")]
    return {"doc_id": doc_id, "doc_status": d["status"], "reg_number": d.get("reg_number") or "",
            "number": d.get("reg_number") or "", "archived": d["status"] == "archived" or bool(d.get("paperless_id")),
            "waiting": waiting, "url": doc_url(doc_id)}


def receive_signature(sig_id: int, meta: dict, filename: str, content: bytes) -> dict:
    """POST /api/strike-link/signatures/{sig_id}: файл КЕП або підписаний PDF з особистих повідомлень Strike."""
    from . import signing
    s = _sig_for(sig_id, meta)
    actor = f"strike:{_clean(meta.get('email'))}"
    signing.upload_signature(s["doc_id"], sig_id, filename, content, actor, s.get("name") or "")
    db.audit(actor, "strike_signature", f"doc:{s['doc_id']}", {"sig": sig_id, "file": filename,
                                                               "event": meta.get("event_id")})
    return _result(s["doc_id"])


def receive_paper(sig_id: int, meta: dict) -> dict:
    from . import signing
    s = _sig_for(sig_id, meta)
    actor = f"strike:{_clean(meta.get('email'))}"
    signing.mark_paper(s["doc_id"], sig_id, actor, str(meta.get("note") or "Підписано власноруч (Strike)")[:300])
    return _result(s["doc_id"])


def receive_reject(sig_id: int, meta: dict) -> dict:
    from . import signing
    s = _sig_for(sig_id, meta)
    comment = str(meta.get("comment") or "").strip()
    if len(comment) < 3:
        from . import docs
        raise docs.DocError("Напишіть, що саме виправити")
    actor = f"strike:{_clean(meta.get('email'))}"
    signing.reject(s["doc_id"], sig_id, f"{comment}\n\n— {s.get('name') or s.get('email')} (Strike)", actor)
    return _result(s["doc_id"])


# ------------------------------------------------------------------ розсилка готових документів у групи
BROADCAST_STATUSES = ("signed", "archived")


def broadcast_targets() -> list[dict]:
    return _http("GET", "/strike/api/broadcast/targets", timeout=10)


def broadcast(doc_id: int, units: list[str] | None, note: str, mention_all: bool, actor: str, actor_name: str = "") -> dict:
    from . import docs, words
    d = docs.get(doc_id)
    if d["status"] not in BROADCAST_STATUSES:
        raise docs.DocError("Розсилати в групи Strike можна підписаний документ (статус «Підписано» або «В архіві»).")
    got = docs.signing_pdf(doc_id)
    if not got:
        raise docs.DocError("Немає PDF документа — сформуйте файли.")
    pdf, fname = got
    signed = [f"{s.get('name') or s.get('position')} ({'власноруч' if s['method'] == 'paper' else 'КЕП'})"
              for s in d["signatures"] if s["status"] == "signed"]
    meta = {"doc_id": doc_id, "title": d["blank"]["title"], "number": d.get("reg_number") or "",
            "doc_date": words.date_numeric(d["values"].get("doc_date")) or "",
            "summary": docs.subject(d, d["values"]) or "",
            "note": (note or "").strip()[:1500] + (("\n" if note else "") + "Підписали: " + ", ".join(signed) if signed else ""),
            "units": units or "all", "mention_all": bool(mention_all),
            "actor": {"email": actor, "name": actor_name or actor}}
    res = _http("POST", "/strike/api/broadcast", files={"file": (fname, pdf, "application/pdf")}, meta=meta, timeout=120)
    db.audit(actor, "strike_broadcast", f"doc:{doc_id}", {"units": units or "all", "sent": res.get("sent"),
                                                          "total": res.get("total")})
    hist = db.kv_get(f"strike_broadcast:{doc_id}") or []
    hist.insert(0, {"at": db.now_iso(), "by": actor_name or actor, "sent": res.get("sent"), "total": res.get("total"),
                    "units": [r.get("short") or r.get("name") for r in res.get("results", []) if r.get("ok")]})
    db.kv_set(f"strike_broadcast:{doc_id}", hist[:20])
    return res


def broadcast_history(doc_id: int) -> list[dict]:
    return db.kv_get(f"strike_broadcast:{doc_id}") or []


# ------------------------------------------------------------------ засідання: порядок денний і протокол
def _pending_questions(code: str, payload: dict) -> list[dict]:
    """Заяви на вступ, що чекають на розгляд підрозділу (applications), — питання з посиланням app:<id>."""
    from . import applications
    have = {str(i.get("ref") or "") for i in payload.get("current") or [] if isinstance(i, dict)}
    try:
        return [{"title": q["title"], "speaker": "", "ref": q["ref"]} for q in applications.questions(code)
                if q["ref"] not in have]
    except Exception as e:  # noqa: BLE001
        log.warning("Питання до розгляду (%s): %s", code, e)
        return []


def questions(payload: dict) -> dict:
    """POST /api/strike-link/questions — питання до розгляду підрозділу (віджет «Засідання»)."""
    from . import applications
    return {"items": applications.questions(str(payload.get("unit_id") or ""))}


def delegate(payload: dict) -> dict:
    """POST /api/strike-link/questions/delegate — профком передає питання профбюро факультету."""
    from . import applications
    return applications.delegate(str(payload.get("ref") or ""), payload.get("actor") or {})


def agenda(payload: dict) -> dict:
    """POST /api/strike-link/agenda — проєкт порядку денного від ШІ SPILKA (як у бланках протоколів).
    Заяви на вступ, що чекають на розгляд, ідуть першими — з посиланням app:<id> (рішення потрапить у відмітку)."""
    from . import ai, docs
    code = str(payload.get("unit_id") or "")
    pending = _pending_questions(code, payload)
    if ai.provider() == "none":
        if pending:
            return {"items": pending}
        raise StrikeError("ШІ-провайдер SPILKA не налаштований (AI_PROVIDER)")
    b = docs.blank("16" if code == "02" else "17")
    current = [i for i in payload.get("current") or [] if isinstance(i, dict) and (i.get("title") or "").strip()]
    prev = payload.get("previous") or []
    people = sorted({p.get("name") for p in org.people().values() if p.get("name")})
    prompt = (
        "Склади проєкт порядку денного засідання для протоколу за чинною Інструкцією з діловодства ППОС ОНЕУ.\n"
        "Поверни лише JSON {\"items\": [{\"title\": \"Про …\", \"speaker\": \"Ім’я ПРІЗВИЩЕ або порожньо\"}]}.\n"
        "Кожне питання — коротко, з «Про …» (п. 15.4: питання формулюються з прийменника «Про»); 2–8 питань; "
        "останнім можна поставити «Різне», лише якщо є підстави. Не вигадуй імен — доповідач лише з переліку.\n\n"
        f"Орган: {payload.get('unit_name') or ''} ({payload.get('unit_kind_label') or ''}).\n"
        f"Дата: {payload.get('date') or ''} {payload.get('time') or ''}.\n"
        f"Побажання голови/секретаря: {str(payload.get('hint') or '')[:1500]}\n"
        f"Уже внесені питання: {json.dumps(current, ensure_ascii=False)}\n"
        f"Окремо вже внесено (не повторюй): {json.dumps([p['title'] for p in pending], ensure_ascii=False)}\n"
        f"Попередні засідання: {json.dumps(prev[:5], ensure_ascii=False)[:2500]}\n"
        f"Голова: {', '.join(payload.get('chairs') or [])}; секретар: {', '.join(payload.get('secretaries') or [])}.\n"
        f"Посадові особи (можливі доповідачі): {', '.join(people)}\n\n"
        f"Пункти Інструкції:\n{ai._fmt_clauses(ai.instruction_context(b, 'порядок денний протокол засідання'))}"
    )
    res = ai._json(ai.complete(prompt, max_tokens=1200))
    items = []
    for it in (res.get("items") if isinstance(res, dict) else res) or []:
        if isinstance(it, str):
            it = {"title": it}
        t = re.sub(r"^\s*\d+[.)]\s*", "", str(it.get("title") or "")).strip()
        if t:
            items.append({"title": t[:400], "speaker": str(it.get("speaker") or "").strip()[:120]})
    return {"items": (pending + items)[:12]}


def _names(lst) -> list[str]:
    return [str(x.get("name") or "").strip() for x in lst or [] if isinstance(x, dict) and x.get("name")]


def meeting_protocol(meta: dict, files: dict[str, tuple[str, bytes]]) -> dict:
    """POST /api/strike-link/meetings — запис засідання → чернетка протоколу (бланк 16 — профком, 17 — інші)."""
    from . import ai, docs
    unit = meta.get("unit") or {}
    code = str(unit.get("unit_id") or "")
    us = org.units()
    if code not in us:
        raise docs.DocError(f"Підрозділ {code} не знайдено в SPILKA")
    blank_no = "16" if code == "02" else "17"
    secretaries = [x for x in meta.get("secretary") or [] if isinstance(x, dict)]
    chairs = [x for x in meta.get("chair") or [] if isinstance(x, dict)]
    owner = _clean((secretaries[0] if secretaries else chairs[0] if chairs else {}).get("email")) \
        or _clean(config.settings.director_email)
    present = _names(meta.get("attendance"))
    present_emails = {_clean(a.get("email")) for a in meta.get("attendance") or [] if isinstance(a, dict)}
    chair_name = next((c.get("name") for c in chairs if _clean(c.get("email")) in present_emails), "") \
        or (chairs[0].get("name") if chairs else "")
    held = str(meta.get("held_on") or date.today().isoformat())[:10]
    questions = [{"title": re.sub(r"^\s*\d+[.)]\s*", "", str(i.get("title") or "")).strip(),
                  "heard": [i["speaker"]] if i.get("speaker") else [], "za": "", "proty": "", "utr": "", "decided": [],
                  **({"ref": str(i["ref"])[:40]} if i.get("ref") else {})}
                 for i in meta.get("agenda") or [] if isinstance(i, dict) and i.get("title")]
    composition = [m for m in meta.get("members") or [] if isinstance(m, dict)]
    vals = {"doc_date": held, "present": ", ".join(present), "chair": chair_name}
    if questions:
        vals["questions"] = questions
    d = docs.create(blank_no, owner, {"email": owner, "name": ""}, unit=code if blank_no == "17" else None, values=vals)
    did = d["id"]
    try:                    # заяви на вступ у порядку денному → розглянуто, рішення — коли протокол підпишуть
        from . import applications
        applications.link_meeting(did, [i for i in meta.get("agenda") or [] if isinstance(i, dict)])
    except Exception as e:  # noqa: BLE001
        log.warning("Заяви в порядку денному (протокол %s): %s", did, e)
    folder = config.settings.files_dir / f"doc_{did}" / "strike"
    folder.mkdir(parents=True, exist_ok=True)
    transcript = ""
    for key, (name, data) in files.items():
        safe = re.sub(r"[^\w.\-() ]+", "_", name)[:100] or key
        p = folder / safe
        p.write_bytes(data)
        db.ex("INSERT INTO doc_files(doc_id,role,fmt,path,filename,sha256,created_at,created_by) VALUES(?,?,?,?,?,?,?,?)",
              did, "meeting", (p.suffix.lstrip(".") or key).lower(), str(p), f"Запис засідання — {safe}",
              hashlib.sha256(data).hexdigest(), db.now_iso(), "strike")
        if key == "transcript":
            transcript = data.decode("utf-8", "replace")
    # Реєстр присутніх (бланк 18) — документ-додаток до протоколу, заповнений із присутніх у дзвінку
    reg_id = None
    try:
        reg = docs.create("18", owner, {"email": owner, "name": ""}, None, None, did)
        expected = next((a for a in d.get("attachments") or [] if a.get("source") == "expected"
                         and "Реєстр присутніх" in (a.get("name") or "")), None)
        docs.link_attachment(did, reg["id"], expected["name"] if expected else docs.blank("18").title, owner,
                             expected["id"] if expected else None)
        if present:
            docs.fill_from(reg["id"], "protocol", {"doc_id": did}, owner)
        reg_id = reg["id"]
    except Exception as e:  # noqa: BLE001
        log.warning("Реєстр присутніх для протоколу %s: %s", did, e)
    db.audit("strike", "meeting_protocol", f"doc:{did}", {"meeting": meta.get("meeting_id"), "unit": code,
                                                          "present": len(present), "members": len(composition),
                                                          "register": reg_id})
    if transcript and ai.provider() != "none":
        _bg(_ai_protocol, did, meta, transcript)
    return {"id": did, "url": doc_url(did)}


def _ai_protocol(doc_id: int, meta: dict, transcript: str) -> None:
    """Хід обговорення й рішення зі стенограми — пропозиції ШІ, які секретар перевіряє й редагує."""
    from . import ai, docs
    d = docs.get(doc_id)
    agenda_txt = "\n".join(f"{n}. {i.get('title')}" for n, i in enumerate(meta.get("agenda") or [], 1))
    descr = (f"Протокол засідання ({(meta.get('unit') or {}).get('name')}) {meta.get('held_on')}. "
             f"Присутні: {', '.join(_names(meta.get('attendance')))}. Порядок денний:\n{agenda_txt}\n\n"
             "Заповни для кожного питання: «слухали» (хто доповідав і коротко про що), «виступили», результати "
             "голосування (за/проти/утрималися — лише якщо їх названо), «ухвалили». Нічого не вигадуй — лише зі "
             f"стенограми.\n\nСтенограма:\n{transcript[:14000]}")
    res = ai.fill(d, descr, overwrite=False)
    vals = res.get("values") or {}
    if vals:
        docs.update(doc_id, vals, "ai:strike")
        db.audit("ai", "meeting_protocol_ai", f"doc:{doc_id}", {"fields": sorted(vals), "notes": res.get("notes", "")[:300]})
