"""Службові чати Телеграм-бота profBOT — призначаються в SPILKA, а не в .env бота.

profBOT повідомляє, у яких групах він є (op chats_report: назва, ID, статус бота, право «Запрошувати користувачів»).
Голова або власник динамічного права «Чати Телеграм-бота» (corp/rights.py, spilka.bot_chats) обирає тут, який чат
для чого: адмін-чат, матеріальна допомога, скарги, внески, відвідуваність, розгляд заяв профбюро факультетів. Бот
забирає призначення (op chats_config) під час старту й кожні кілька хвилин; поки тут нічого не обрано — діють значення
з .env бота (ADMIN_CHAT_ID тощо). Кожна зміна — у журналі дій.

Зберігання: kv «bot_chats» = {"known": {"<chat_id>": {title, type, status, can_invite, present, seen_at}},
"roles": {"admin": id, …}, "faculty": {"ФМЕ": id, …}, "rev", "set_by", "set_at"}.
"""
from __future__ import annotations

from . import db

KV = "bot_chats"
RIGHT = "spilka.bot_chats"
ROLES: dict[str, str] = {
    "admin": "Адмін-чат: заяви на вступ і вихід, комісії, службові повідомлення бота",
    "aid": "Матеріальна допомога",
    "complaints": "Скарги",
    "dues": "Внески: збої списань",
    "attendance": "Відвідуваність клубів",
}
FACULTIES = ("ФМЕ", "ФЕУП", "ФФБС", "ФМОІТ", "ЗФН")
PRESENT = {"creator", "administrator", "member", "restricted"}
MAX_CHATS = 200


class BotChatsError(ValueError):
    pass


def _load() -> dict:
    c = db.kv_get(KV) or {}
    for k, v in (("known", {}), ("roles", {}), ("faculty", {}), ("rev", 0)):
        c.setdefault(k, v)
    return c


def _chat_id(v) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise BotChatsError(f"Неправильний ID чату: {v!r}") from None
    if n >= 0:
        raise BotChatsError("Службовий чат бота — це група (ID Telegram-групи від'ємний)")
    return n


def report(chats: list, actor: str = "profBOT") -> dict:
    """op chats_report — повний перелік груп, які бот бачив, з поточним статусом бота в кожній."""
    if not isinstance(chats, list):
        raise BotChatsError("chats: очікується список")
    c = _load()
    now = db.now_iso()
    seen = set()
    for x in chats[:MAX_CHATS]:
        if not isinstance(x, dict):
            continue
        try:
            cid = str(_chat_id(x.get("id")))
        except BotChatsError:
            continue
        status = str(x.get("status") or "")[:20]
        seen.add(cid)
        c["known"][cid] = {"title": " ".join(str(x.get("title") or "").split())[:128], "type": str(x.get("type") or "")[:20],
                           "status": status, "can_invite": bool(x.get("can_invite")), "present": status in PRESENT,
                           "seen_at": now}
    for cid, k in c["known"].items():
        if cid not in seen:
            k["present"] = False
    if len(c["known"]) > MAX_CHATS:                 # найдавніші відсутні чати — геть
        gone = sorted((k for k, v in c["known"].items() if not v.get("present")), key=lambda k: c["known"][k].get("seen_at") or "")
        for k in gone[: len(c["known"]) - MAX_CHATS]:
            c["known"].pop(k, None)
    c["reported_at"] = now
    db.kv_set(KV, c)
    return {"ok": True, "rev": c["rev"]}


def config_for_bot() -> dict:
    """op chats_config — призначення для бота (порожні ролі бот бере з .env)."""
    c = _load()
    return {"rev": c["rev"], "roles": {k: int(v) for k, v in c["roles"].items() if v and k in ROLES},
            "faculty": {k: int(v) for k, v in c["faculty"].items() if v and k in FACULTIES},
            "set_by": c.get("set_by"), "set_at": c.get("set_at")}


def view() -> dict:
    c = _load()
    known = [{"id": int(k), **v} for k, v in c["known"].items()]
    known.sort(key=lambda x: (not x.get("present"), (x.get("title") or "").lower()))
    return {"roles": ROLES, "faculties": list(FACULTIES), "known": known,
            "assigned": {"roles": {k: int(v) for k, v in c["roles"].items() if v},
                         "faculty": {k: int(v) for k, v in c["faculty"].items() if v}},
            "rev": c["rev"], "set_by": c.get("set_by"), "set_at": c.get("set_at"), "reported_at": c.get("reported_at")}


def set_roles(roles: dict | None, faculty: dict | None, actor: str) -> dict:
    """Призначає чати ролям. Порожнє значення — роль бере значення з .env бота (для профбюро — адмін-чат)."""
    roles, faculty = roles or {}, faculty or {}
    bad = sorted(set(roles) - set(ROLES)) + sorted(set(faculty) - set(FACULTIES))
    if bad:
        raise BotChatsError(f"Невідомі ролі: {', '.join(bad)}")
    c = _load()

    def pick(v):
        if v in (None, "", 0, "0"):
            return None
        cid = str(_chat_id(v))
        k = c["known"].get(cid)
        if not k:
            raise BotChatsError("Бот ще не бачив цього чату: додайте бота в групу або надішліть у ній /spilka")
        if not k.get("present"):
            raise BotChatsError(f"Бота немає в чаті «{k.get('title') or cid}» — спершу поверніть його туди")
        return int(cid)

    new_roles = {k: pick(roles.get(k)) for k in ROLES}
    new_fac = {f: pick(faculty.get(f)) for f in FACULTIES}
    before = config_for_bot()
    c["roles"] = {k: v for k, v in new_roles.items() if v}
    c["faculty"] = {k: v for k, v in new_fac.items() if v}
    changed = c["roles"] != before["roles"] or c["faculty"] != before["faculty"]
    if changed:
        c["rev"] = int(c.get("rev") or 0) + 1
        c["set_by"], c["set_at"] = actor, db.now_iso()
        db.kv_set(KV, c)
        db.audit(actor, "bot_chats", "set", {"roles": c["roles"], "faculty": c["faculty"]})
    return view()
