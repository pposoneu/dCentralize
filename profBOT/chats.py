# chats.py
# ==========================================
# СЛУЖБОВІ ЧАТИ БОТА — ПРИЗНАЧАЮТЬСЯ В SPILKA
#
# Бот запам'ятовує групи, у які його додано (подія my_chat_member, команда /spilka у групі, чати з .env під час
# старту), і повідомляє їх SPILKA (op chats_report). Голова або власник права «Чати Телеграм-бота» обирає в SPILKA
# («Налаштування ППОС → Телеграм-бот → Чати бота»), який чат для чого: адмін-чат, матеріальна допомога, скарги,
# внески, відвідуваність, розгляд заяв профбюро факультетів. Бот забирає призначення (op chats_config) під час
# старту й кожні 5 хв, пише в новий чат, що його призначено, і в попередній — що він більше не використовується.
# Роль, не призначену в SPILKA, бот бере з .env (ADMIN_CHAT_ID тощо). Останнє призначення зберігається в базі
# бота — діє й тоді, коли SPILKA тимчасово недоступна. Тестовий бот у бойові чати (PROD_CHAT_IDS) не пише.
# ==========================================

from __future__ import annotations

import json
import logging

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command

import config
import database as db
import ui
from registry import RegistryError, registry

router = Router(name="chats")
log = logging.getLogger("profbot.chats")

GROUP_TYPES = {"group", "supergroup"}
ROLE_TITLES = {
    "admin": "адмін-чат бота (заяви на вступ і вихід, комісії, службові повідомлення)",
    "aid": "чат заявок на матеріальну допомогу",
    "complaints": "чат скарг",
    "dues": "чат повідомлень про внески",
    "attendance": "чат відвідуваності клубів",
}
KV = "spilka_chats"
_state = {"dirty": True}            # групи змінилися — треба повідомити SPILKA


def _status(member) -> str:
    st = getattr(member, "status", "")
    return getattr(st, "value", st) or ""


def remember(chat: types.Chat, member=None) -> None:
    """Група, де є бот (або звідки його прибрали). member — ChatMember самого бота."""
    if chat.type not in GROUP_TYPES:
        return
    status = _status(member) if member is not None else "member"
    db.remember_chat(chat.id, chat.title or "", chat.type, status, bool(getattr(member, "can_invite_users", False)))
    _state["dirty"] = True


async def seed(bot: Bot) -> None:
    """Під час старту: чати з .env, чати ППОС і вже відомі групи — щоб SPILKA бачила й ті, де бот давно."""
    ids = {c["chat_id"] for c in db.bot_chats()}
    ids |= set(config.ENV_CHATS.values()) | set(config.ENV_FACULTY_CHATS.values())
    ids |= {g["chat_id"] for g in db.faculty_groups().values()}
    ids = {int(i) for i in ids if i and int(i) < 0}
    me = await bot.me()
    for cid in sorted(ids):
        try:
            chat = await bot.get_chat(cid)
            member = await bot.get_chat_member(cid, me.id)
        except TelegramAPIError as e:
            log.info("Група %s: %s", cid, e)
            db.set_chat_status(cid, "left")
            _state["dirty"] = True
            continue
        if chat.type in GROUP_TYPES:
            db.remember_chat(cid, chat.title or "", chat.type, _status(member), bool(getattr(member, "can_invite_users", False)))
            _state["dirty"] = True


async def report() -> bool:
    """Перелік груп → SPILKA. Без SPILKA (тестовий реєстр) — нічого."""
    reg = registry()
    if not hasattr(reg, "chats_report"):
        return False
    chats = [{"id": c["chat_id"], "title": c["title"] or "", "type": c["type"] or "", "status": c["status"] or "",
              "can_invite": bool(c["can_invite"])} for c in db.bot_chats()]
    try:
        await reg.chats_report(chats)
    except RegistryError as e:
        log.warning("Чати → SPILKA: %s", e)
        return False
    _state["dirty"] = False
    return True


def _clean(cfg: dict) -> tuple[dict, dict]:
    roles = {k: int(v) for k, v in (cfg.get("roles") or {}).items() if k in config.ENV_CHATS and str(v).lstrip("-").isdigit() and int(v)}
    faculty = {k: int(v) for k, v in (cfg.get("faculty") or {}).items() if str(v).lstrip("-").isdigit() and int(v)}
    if config.IS_TEST:                               # тестовий бот не пише в бойові чати
        bad = {v for v in (*roles.values(), *faculty.values()) if v in config.PROD_CHAT_IDS}
        if bad:
            log.error("SPILKA призначила тестовому боту бойові чати %s — ігнорую", sorted(bad))
            roles = {k: v for k, v in roles.items() if v not in bad}
            faculty = {k: v for k, v in faculty.items() if v not in bad}
    return roles, faculty


def load_cached() -> None:
    """Останнє призначення з бази бота — під час старту, до відповіді SPILKA."""
    raw = db.get_kv(KV)
    if raw:
        try:
            config.set_spilka_chats(*_clean(json.loads(raw)))
        except (ValueError, TypeError) as e:
            log.warning("Збережене призначення чатів пошкоджене: %s", e)


def _snapshot() -> dict[str, int]:
    out = {f"role:{r}": config.chat_id(r) for r in config.ENV_CHATS}
    out.update({f"faculty:{f}": v for f, v in config.faculty_admin_chats().items()})   # не призначені — за адмін-чатом
    return out


def _title(key: str) -> str:
    kind, name = key.split(":", 1)
    return ROLE_TITLES.get(name, name) if kind == "role" else f"чат розгляду заяв профбюро {name}"


async def refresh(bot: Bot | None = None, announce: bool = True) -> dict | None:
    """Звіт про групи (якщо змінилися) і призначення з SPILKA. Повертає отримане призначення або None."""
    if _state["dirty"]:
        await report()
    reg = registry()
    if not hasattr(reg, "chats_config"):
        return None
    try:
        cfg = await reg.chats_config()
    except RegistryError as e:
        log.warning("Чати з SPILKA: %s — лишаються попередні", e)
        return None
    roles, faculty = _clean(cfg or {})
    before = _snapshot()
    config.set_spilka_chats(roles, faculty)
    db.set_kv(KV, json.dumps({"roles": roles, "faculty": faculty, "rev": cfg.get("rev"),
                              "set_by": cfg.get("set_by"), "set_at": cfg.get("set_at")}, ensure_ascii=False))
    after = _snapshot()
    if announce and bot is not None and before != after:
        await _announce(bot, before, after, cfg)
    return cfg


async def _announce(bot: Bot, before: dict, after: dict, cfg: dict) -> None:
    gained: dict[int, list[str]] = {}
    lost: dict[int, list[str]] = {}
    for key, new in after.items():
        old = before.get(key)
        if new == old:
            continue
        if new:
            gained.setdefault(new, []).append(_title(key))
        if old:
            lost.setdefault(old, []).append(_title(key))
    who = f" ({ui.esc(cfg.get('set_by'))})" if cfg.get("set_by") else ""
    for chat_id, what in gained.items():
        await _say(bot, chat_id, "✅ Цей чат призначено в SPILKA" + who + ":\n• " + "\n• ".join(what))
    for chat_id, what in lost.items():
        if chat_id in gained:
            continue
        still = [_title(k) for k, v in after.items() if v == chat_id]
        text = "ℹ️ У SPILKA для цього призначено інший чат:\n• " + "\n• ".join(what)
        if still:
            text += "\n\nЦей чат лишається:\n• " + "\n• ".join(still)
        await _say(bot, chat_id, text)


async def _say(bot: Bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id, text, parse_mode="HTML")
    except TelegramAPIError as e:
        log.warning("Повідомлення в чат %s: %s", chat_id, e)


@router.message(Command("spilka"), F.chat.type.in_(GROUP_TYPES))
async def cmd_spilka(message: types.Message, bot: Bot):
    """Передати цю групу в SPILKA, щоб її можна було призначити службовим чатом."""
    me = await bot.me()
    try:
        member = await bot.get_chat_member(message.chat.id, me.id)
    except TelegramAPIError:
        member = None
    remember(message.chat, member)
    if await report():
        await message.reply("✅ Чат передано в SPILKA. Призначити його службовим чатом бота можна в «Налаштування ППОС → "
                            "Телеграм-бот → Чати бота».")
    elif hasattr(registry(), "chats_report"):
        await message.reply("⚠️ SPILKA зараз недоступна — бот передасть чат під час наступної перевірки (за кілька хвилин).")
    else:
        await message.reply("ℹ️ Тестовий режим без SPILKA: службові чати задаються в .env.test.")
