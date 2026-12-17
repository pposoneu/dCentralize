"""Динамічні права dcentralized — єдина модель для всіх програм (рішення від 03.12.2026).

* **Голова** має закріплені права в усіх програмах: усе з каталогу нижче — завжди, без надання й без можливості
  передати. У VNESOK закріплені також права Голови й Головного бухгалтера (Звіт, Кошторис, ризик-аналітика) — у
  каталозі їх немає, вони не передаються.
* Решта прав, які досі були прив'язані до посад, — **динамічні**. Кожне право має власників за замовчуванням
  (посади з «Налаштувань ППОС»), але його можна:
    - **передати** іншій особі — у попереднього власника право забирається;
    - **надати** ще одній особі — обидва мають право;
  за потреби — до певної дати (після неї надання перестає діяти саме).
* Передає чи надає право **Голова** (будь-яке) або **поточний власник** цього права; скасувати надання може Голова,
  той, хто надав, або сам отримувач (відмовитися). Усе — у журналі дій.
* **Зняти** право з будь-якого власника (і з власника за замовчуванням) може Голова, а власник — із себе; зняття
  скасовується так само, як надання. Голова може також **вимкнути** право цілком (напр. засідання підрозділу, якого
  вже немає, — тоді ним користується лише Голова) і **скинути** його до власників за замовчуванням.
* SPILKA — джерело правди. Інші модулі отримують чинних власників захищеним каналом dcentralized link v1:
  Strike — у довіднику (`strike.directory`), VNESOK — разом із реєстром, PPOSwiki — оп `wiki_login`/`rights`,
  profBOT — оп `rights`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
from datetime import date

from . import config, db, org

log = logging.getLogger("corp.rights")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TG_RE = re.compile(r"^\d{4,15}$")

# holder: email — особа за e-mail (обліковий запис SPILKA/Strike/VNESOK/вікі); tg — Telegram ID (profBOT)
CATALOG: dict[str, dict] = {
    "spilka.profkom": {
        "app": "SPILKA", "title": "Рівень «Профком» у SPILKA", "holder": "email",
        "desc": "усі документи й архів: створення, підписання, реєстрація, архівування — без налаштувань застосунку",
        "default": "усі посадові особи, підрозділи та службові скриньки з «Налаштувань ППОС»"},
    "wiki.edit": {
        "app": "PPOSwiki", "title": "Редагування сторінок вікі", "holder": "email",
        "desc": "вхід у редактор вікі (логін — e-mail, пароль задає Голова й надсилає бот Strike)",
        "default": "голова комісії масових комунікацій (КМК)"},
    "strike.credentials": {
        "app": "Strike", "title": "Архіви паролів Strike", "holder": "email", "strike": True,
        "desc": "отримувати в Strike зашифровані архіви з логінами й паролями нових акаунтів (Голова — завжди)",
        "default": "немає (лише Голова)"},
    "strike.meetings": {
        "app": "Strike", "title": "Керування засіданнями підрозділу", "holder": "email", "scope": "unit",
        "strike": True,
        "desc": "скликати, оголошувати, починати й завершувати засідання (запис) у кімнаті «Засідання»",
        "default": "голова й секретар підрозділу"},
    "vnesok.quarterly": {
        "app": "VNESOK", "title": "Квартальні документи ризик-менеджменту", "holder": "email",
        "desc": "«Комплаєнс» і «План безперервності»: складання, редагування, надсилання на підпис",
        "default": "немає (Голова й Головний бухгалтер — завжди; плюс CORP_EDITOR_EMAILS у VNESOK)"},
    "spilka.bot_chats": {
        "app": "SPILKA", "title": "Чати Телеграм-бота", "holder": "email",
        "desc": "призначати службові чати profBOT: адмін-чат, матеріальна допомога, скарги, внески, відвідуваність, профбюро",
        "default": "немає (лише Голова)"},
    "profbot.broadcast": {
        "app": "profBOT", "title": "Розсилки в Телеграм-боті", "holder": "tg",
        "desc": "надсилати розсилки всім користувачам бота", "default": "BOT_ADMIN_IDS у .env бота (Голова)"},
    "profbot.documents": {
        "app": "profBOT", "title": "Документи в Телеграм-боті", "holder": "tg",
        "desc": "оновлювати документи для ознайомлення в боті", "default": "BOT_ADMIN_IDS у .env бота (Голова)"},
}
SCHEMA = """   -- таблиця створюється разом із базою (db.SCHEMA)
CREATE TABLE IF NOT EXISTS right_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    right_key TEXT NOT NULL,          -- ключ каталогу, для прав підрозділу — «strike.meetings:06»
    mode TEXT NOT NULL,               -- transfer (у попереднього забирається) | add (ще одній особі) | remove (зняти)
    holder TEXT NOT NULL,             -- e-mail або tg:<id>
    holder_name TEXT,
    from_holder TEXT,                 -- для transfer: у кого забрано
    until TEXT,                       -- YYYY-MM-DD включно; NULL — безстроково
    note TEXT,
    created_by TEXT, created_at TEXT, revoked_by TEXT, revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS right_grants_key ON right_grants(right_key);
"""


class RightsError(ValueError):
    pass


def _norm(e: str | None) -> str:
    return (e or "").strip().lower()


def director() -> str:
    return _norm((org.people().get("director") or {}).get("email") or config.settings.director_email)


def is_director(email: str | None) -> bool:
    return bool(_norm(email)) and _norm(email) in {director(), _norm(config.settings.director_email)}


def _ensure() -> None:
    if not db.kv_get("rights_migrated_v1"):
        db.kv_set("rights_migrated_v1", db.now_iso())
        # «Архіви паролів і Головному секретарю» (перемикач до 03.12.2026) → надання права strike.credentials
        try:
            if (db.kv_get("strike") or {}).get("credentials_to_secretary"):
                cs = org.people().get("chief_secretary") or {}
                if _norm(cs.get("email")) and not is_director(cs.get("email")):
                    db.ex("INSERT INTO right_grants(right_key,mode,holder,holder_name,note,created_by,created_at) "
                          "VALUES(?,?,?,?,?,?,?)", "strike.credentials", "add", _norm(cs["email"]),
                          cs.get("name") or "", "перенесено з перемикача «архіви паролів — і Головному секретарю»",
                          "система", db.now_iso())
        except Exception as e:  # noqa: BLE001
            log.warning("rights migration: %s", e)


def split_key(key: str) -> tuple[str, str]:
    base, _, scope = (key or "").partition(":")
    return base, scope


def validate_key(key: str) -> dict:
    base, scope = split_key(key)
    spec = CATALOG.get(base)
    if not spec:
        raise RightsError(f"Невідоме право: {key}")
    if spec.get("scope") == "unit":
        if scope not in org.units():
            raise RightsError("Оберіть підрозділ")
    elif scope:
        raise RightsError(f"Право «{spec['title']}» не прив'язане до підрозділу")
    return spec


# ------------------------------------------------------------------ власники за замовчуванням (посади)
def _official(role: str, unit: str | None = None) -> dict | None:
    p = org.person(role, unit) if unit or role.startswith("unit_") else (org.people().get(role) or {})
    e = _norm(p.get("email"))
    if not e or not EMAIL_RE.match(e):
        return None
    return {"holder": e, "name": (p.get("name") or "").strip(), "source": (p.get("position") or role)}


def defaults(key: str) -> list[dict]:
    base, scope = split_key(key)
    out: list[dict] = []
    if base == "spilka.profkom":
        from . import access
        for e in sorted(access.official_emails()):
            out.append({"holder": e, "name": "", "source": "посадова особа / службова скринька"})
    elif base == "wiki.edit":
        h = _official("unit_dir", "07")
        if h:
            h["source"] = "голова КМК"
            out.append(h)
    elif base == "strike.meetings" and scope:
        if scope == "02":
            for role, label in (("director", "Голова профкому"), ("chief_secretary", "Секретар профкому")):
                h = _official(role)
                if h:
                    h["source"] = label
                    out.append(h)
        else:
            for role, label in (("unit_dir", "голова підрозділу"), ("unit_secretary", "секретар підрозділу")):
                h = _official(role, scope)
                if h:
                    h["source"] = label
                    out.append(h)
    seen: set[str] = set()
    uniq = []
    for h in out:
        if h["holder"] not in seen and not is_director(h["holder"]):
            seen.add(h["holder"])
            uniq.append(h)
    return uniq


def _active(g: dict, today: str) -> bool:
    return not g.get("revoked_at") and (not g.get("until") or g["until"] >= today)


def grants(key: str | None = None, include_inactive: bool = False) -> list[dict]:
    _ensure()
    rows = [dict(r) for r in (db.q("SELECT * FROM right_grants WHERE right_key=? ORDER BY id", key) if key
                              else db.q("SELECT * FROM right_grants ORDER BY id"))]
    today = date.today().isoformat()
    for g in rows:
        g["active"] = _active(g, today)
    return rows if include_inactive else [g for g in rows if g["active"]]


def disabled() -> dict:
    """Вимкнені права: {ключ: {"by", "at", "note"}} — ними користується лише Голова."""
    return (db.kv_get("rights_settings") or {}).get("disabled") or {}


def is_disabled(key: str) -> bool:
    return key in disabled()


def holders(key: str) -> list[dict]:
    """Чинні власники права (без Голови — він має всі права завжди)."""
    if is_disabled(key):
        return []
    cur: dict[str, dict] = {h["holder"]: h for h in defaults(key)}
    for g in grants(key):
        if g["mode"] == "remove":
            cur.pop(g["holder"], None)
            continue
        if g["mode"] == "transfer" and g.get("from_holder"):
            cur.pop(g["from_holder"], None)
        cur[g["holder"]] = {"holder": g["holder"], "name": g.get("holder_name") or "",
                            "source": ("передано" if g["mode"] == "transfer" else "надано")
                            + (f" до {g['until']}" if g.get("until") else ""), "grant_id": g["id"]}
    return [h for h in cur.values() if not is_director(h["holder"])]


def emails(key: str) -> list[str]:
    return sorted(h["holder"] for h in holders(key) if "@" in h["holder"])


def tg_ids(key: str) -> list[int]:
    return sorted(int(h["holder"][3:]) for h in holders(key) if h["holder"].startswith("tg:"))


def has(key: str, email: str | None) -> bool:
    e = _norm(email)
    return bool(e) and (is_director(e) or e in {h["holder"] for h in holders(key)})


def keys() -> list[str]:
    """Усі ключі: прості права й права для кожного підрозділу (strike.meetings)."""
    from . import strike
    out = []
    for base, spec in CATALOG.items():
        if spec.get("scope") == "unit":
            for code, u in org.units().items():
                if strike.unit_kind(code, u) or code == "02":
                    out.append(f"{base}:{code}")
        else:
            out.append(base)
    return out


def label(key: str) -> str:
    base, scope = split_key(key)
    t = CATALOG[base]["title"]
    if scope:
        u = org.units().get(scope) or {}
        t += f": {u.get('short') or scope}"
    return t


# ------------------------------------------------------------------ передача, надання, скасування
def _holder(spec: dict, holder: str) -> str:
    h = _norm(holder)
    if spec["holder"] == "tg":
        h = h.removeprefix("tg:")
        if not TG_RE.match(h):
            raise RightsError("Для прав Телеграм-бота вкажіть числовий Telegram ID отримувача")
        return "tg:" + h
    if not EMAIL_RE.match(h):
        raise RightsError("Вкажіть e-mail отримувача")
    if spec.get("strike"):
        from . import strike
        if h not in {o["email"] for o in strike.directory()["officials"]}:
            raise RightsError("Право Strike можна надати лише посадовій особі з акаунтом Strike (окрема пошта в "
                              "«Налаштування ППОС → Посадові особи»)")
    return h


def grant(key: str, mode: str, holder: str, actor: str, *, holder_name: str = "", from_holder: str = "",
          until: str = "", note: str = "") -> dict:
    spec = validate_key(key)
    if mode not in ("transfer", "add", "remove"):
        raise RightsError("Спосіб: передати, надати ще одній особі або зняти")
    if is_disabled(key):
        raise RightsError("Право вимкнено — спершу Голова має його ввімкнути")
    if mode == "remove":
        return _remove(key, spec, holder, actor, note=note)
    h = _holder(spec, holder)
    if is_director(h):
        raise RightsError("Голова має всі права завжди — надавати їх не потрібно")
    actor_n = _norm(actor)
    dir_ = is_director(actor_n)
    current = {x["holder"] for x in holders(key)}
    if not dir_ and actor_n not in current:
        raise RightsError("Передати чи надати право може лише Голова або поточний власник цього права")
    frm = ""
    if mode == "transfer":
        frm = _norm(from_holder) or ("" if dir_ else actor_n)
        if spec["holder"] == "tg" and frm and not frm.startswith("tg:"):
            frm = "tg:" + frm
        if not frm:
            raise RightsError("Оберіть, у кого забрати право")
        if not dir_ and frm != actor_n:
            raise RightsError("Власник може передати лише власне право")
        if frm not in current:
            raise RightsError("У цієї особи немає цього права")
        if frm == h:
            raise RightsError("Отримувач уже має це право")
    elif h in current:
        raise RightsError("Ця особа вже має це право")
    if until:
        try:
            if date.fromisoformat(until[:10]) < date.today():
                raise RightsError("Строк дії — не раніше сьогоднішньої дати")
        except ValueError:
            raise RightsError("Строк дії — дата у форматі РРРР-ММ-ДД")
        until = until[:10]
    gid = db.ex("INSERT INTO right_grants(right_key,mode,holder,holder_name,from_holder,until,note,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)", key, mode, h, " ".join(str(holder_name or "").split())[:160], frm or None,
                until or None, " ".join(str(note or "").split())[:300], actor_n or "система", db.now_iso())
    db.audit(actor_n, "right_" + mode, key, {"holder": h, "from": frm or None, "until": until or None})
    _changed(key)
    return {"id": gid, "key": key, "holders": holders(key)}


def _remove(key: str, spec: dict, holder: str, actor: str, note: str = "") -> dict:
    """Зняти право з особи (і з власника за замовчуванням): Голова — з будь-кого, власник — із себе."""
    h = _norm(holder)
    if spec["holder"] == "tg" and h and not h.startswith("tg:"):
        h = "tg:" + h
    a = _norm(actor)
    cur = {x["holder"]: x for x in holders(key)}
    if h not in cur:
        raise RightsError("У цієї особи немає цього права")
    if not (is_director(a) or a == h):
        raise RightsError("Зняти право з іншої особи може лише Голова; власник може відмовитися від свого права")
    gid = db.ex("INSERT INTO right_grants(right_key,mode,holder,holder_name,note,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
                key, "remove", h, cur[h].get("name") or "", " ".join(str(note or "").split())[:300], a or "система",
                db.now_iso())
    db.audit(a, "right_remove", key, {"holder": h})
    _changed(key)
    return {"id": gid, "key": key, "holders": holders(key)}


def set_state(key: str, action: str, actor: str, note: str = "") -> dict:
    """Голова: вимкнути право (лише Голова), увімкнути, скинути до власників за замовчуванням."""
    a = _norm(actor)
    if not is_director(a):
        raise RightsError("Вимикати й скидати права може лише Голова")
    base, scope = split_key(key)
    if base not in CATALOG or (scope and CATALOG[base].get("scope") != "unit"):
        raise RightsError(f"Невідоме право: {key}")
    st = db.kv_get("rights_settings") or {}
    dis = dict(st.get("disabled") or {})
    if action == "disable":
        dis[key] = {"by": a, "at": db.now_iso(), "note": " ".join(str(note or "").split())[:300]}
    elif action == "enable":
        dis.pop(key, None)
    elif action == "reset":
        dis.pop(key, None)
        db.ex("UPDATE right_grants SET revoked_by=?, revoked_at=? WHERE right_key=? AND revoked_at IS NULL", a, db.now_iso(), key)
    else:
        raise RightsError("Дія: вимкнути, увімкнути або скинути")
    st["disabled"] = dis
    db.kv_set("rights_settings", st)
    db.audit(a, "right_" + action, key, {"note": note or None})
    _changed(key)
    return {"key": key, "disabled": key in dis, "holders": holders(key)}


def revoke(gid: int, actor: str) -> dict:
    _ensure()
    g = db.q1("SELECT * FROM right_grants WHERE id=?", gid)
    if not g or g["revoked_at"]:
        raise RightsError("Надання не знайдено або вже скасовано")
    a = _norm(actor)
    if g["mode"] == "remove":
        # зняття скасовує Голова або той, хто зняв (власник, що відмовився від права, може передумати)
        if not (is_director(a) or a == _norm(g["created_by"])):
            raise RightsError("Повернути зняте право може Голова (або власник, який сам від нього відмовився)")
    elif not (is_director(a) or a == _norm(g["created_by"]) or a == g["holder"]):
        raise RightsError("Скасувати може Голова, той, хто надав право, або сам отримувач")
    db.ex("UPDATE right_grants SET revoked_by=?, revoked_at=? WHERE id=?", a, db.now_iso(), gid)
    db.audit(a, "right_revoke", g["right_key"], {"grant": gid, "holder": g["holder"]})
    _changed(g["right_key"])
    return {"id": gid, "key": g["right_key"], "holders": holders(g["right_key"])}


def _changed(key: str) -> None:
    """Права змінилися — розповсюдити: Paperless (рівень «Профком»), Strike (засідання, архіви паролів)."""
    base, _ = split_key(key)
    try:
        if base == "spilka.profkom":
            from . import access
            access.notify_sync()
        elif CATALOG.get(base, {}).get("strike"):
            from . import strike
            strike.notify_sync()
    except Exception as e:  # noqa: BLE001
        log.info("rights propagate %s: %s", key, e)


# ------------------------------------------------------------------ огляд для інтерфейсу й модулів
def overview(actor: str) -> dict:
    a = _norm(actor)
    dir_ = is_director(a)
    items = []
    for key in keys():
        base, scope = split_key(key)
        spec = CATALOG[base]
        off = is_disabled(key)
        if off and not dir_:
            continue
        hs = holders(key)
        mine = dir_ or a in {h["holder"] for h in hs}
        gs = grants(key, include_inactive=dir_)
        items.append({"key": key, "base": base, "scope": scope, "app": spec["app"], "title": label(key),
                      "desc": spec["desc"], "default": spec["default"], "holder_type": spec["holder"],
                      "disabled": off, "disabled_info": disabled().get(key),
                      "holders": hs, "mine": mine and not dir_, "can_grant": mine and not off,
                      "grants": [g for g in gs if dir_ or a in (g["holder"], _norm(g["created_by"]))]})
    return {"items": items, "director": director(), "is_director": dir_, "me": a,
            "apps": sorted({v["app"] for v in CATALOG.values()})}


def snapshot(prefix: str = "") -> dict:
    """Чинні власники для модулів: {key: {"emails": [...], "tg": [...]}} (Голова — окремо, у head)."""
    out = {}
    for key in keys():
        if prefix and not key.startswith(prefix):
            continue
        hs = holders(key)
        out[key] = {"emails": sorted(h["holder"] for h in hs if "@" in h["holder"]),
                    "tg": sorted(int(h["holder"][3:]) for h in hs if h["holder"].startswith("tg:"))}
    return {"head": director(), "rights": out, "generated_at": db.now_iso()}


# ------------------------------------------------------------------ паролі редакторів вікі (задає Голова)
WIKI_PW_MIN = 10


def _hash(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def _check(pw: str, stored: str) -> bool:
    try:
        _algo, s, h = stored.split("$")
        dk = hashlib.scrypt(pw.encode(), salt=base64.b64decode(s), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk, base64.b64decode(h))
    except Exception:  # noqa: BLE001
        return False


def wiki_passwords() -> dict:
    return db.kv_get("wiki_passwords") or {}


def set_wiki_password(email: str, password: str, actor: str, deliver: bool = True) -> dict:
    """Голова задає пароль редактору вікі; бот Strike надсилає його в особисті повідомлення (не зберігаючи в черзі)."""
    if not is_director(actor):
        raise RightsError("Пароль редактора вікі задає Голова")
    e = _norm(email)
    if not EMAIL_RE.match(e):
        raise RightsError("Вкажіть e-mail")
    if not has("wiki.edit", e):
        raise RightsError("У цієї особи немає права «Редагування сторінок вікі» — спершу надайте або передайте його")
    pw = str(password or "")
    if len(pw) < WIKI_PW_MIN or pw.strip() != pw:
        raise RightsError(f"Пароль — щонайменше {WIKI_PW_MIN} символів, без пробілів на початку й у кінці")
    store = wiki_passwords()
    store[e] = {"hash": _hash(pw), "set_at": db.now_iso(), "set_by": _norm(actor)}
    db.kv_set("wiki_passwords", store)
    db.audit(_norm(actor), "wiki_password_set", e, {})
    delivered = None
    if deliver:
        delivered = _deliver_wiki_password(e, pw)
    return {"email": e, "set_at": store[e]["set_at"], "delivered": delivered}


def _deliver_wiki_password(email: str, pw: str) -> dict:
    from . import strike
    if not strike.configured():
        return {"ok": False, "error": "Strike не підключено — передайте пароль особисто"}
    url = config.settings.pposwiki_url or "сайт вікі"
    text = ("PPOSwiki · редагування сторінок\n"
            f"Голова встановив вам пароль до редактора вікі.\nЛогін: {email}\nПароль: {pw}\n"
            f"Вхід: {url} → кнопка «✎ Редагувати» на будь-якій сторінці.\n"
            "Пароль діє, доки у вас є право редагувати вікі. Не пересилайте це повідомлення.")
    try:
        # напряму, без черги strike_outbox: пароль не зберігається в базі SPILKA
        res = strike._http("POST", "/strike/api/notify", body={"source": "spilka", "to": [email], "text": text,
                                                              "html": "", "ref": "wiki-password"}, timeout=30)
        ok = bool(res.get("sent"))
        return {"ok": ok, "error": None if ok else "у цієї особи немає акаунта Strike — передайте пароль особисто"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"Strike: {e} — передайте пароль особисто"}


def clear_wiki_password(email: str, actor: str) -> None:
    if not is_director(actor):
        raise RightsError("Пароль редактора вікі скасовує Голова")
    store = wiki_passwords()
    if store.pop(_norm(email), None) is not None:
        db.kv_set("wiki_passwords", store)
        db.audit(_norm(actor), "wiki_password_clear", _norm(email), {})


def wiki_login(email: str, password: str) -> dict:
    """Перевірка входу в редактор вікі (оп link v1 «wiki_login»): право wiki.edit + пароль від Голови."""
    e = _norm(email)
    rec = wiki_passwords().get(e)
    ok = bool(rec) and _check(str(password or ""), rec["hash"]) and has("wiki.edit", e)
    db.audit("PPOSwiki", "wiki_login_ok" if ok else "wiki_login_denied", e, {})
    if not ok:
        return {"ok": False}
    name = ""
    for h in holders("wiki.edit"):
        if h["holder"] == e:
            name = h.get("name") or ""
    if not name and is_director(e):
        name = (org.people().get("director") or {}).get("name") or "Голова"
    return {"ok": True, "email": e, "name": name, "director": is_director(e)}


def wiki_status() -> list[dict]:
    """Хто з власників права «Редагування вікі» має пароль (для «Налаштування ППОС → Права»)."""
    store = wiki_passwords()
    people = [{"holder": director(), "name": (org.people().get("director") or {}).get("name") or "Голова",
               "source": "Голова"}] + holders("wiki.edit")
    return [{"email": h["holder"], "name": h.get("name") or "", "source": h.get("source") or "",
             "password_set_at": (store.get(h["holder"]) or {}).get("set_at")} for h in people]
