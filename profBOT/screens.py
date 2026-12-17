# screens.py
# ==========================================
# ЧИСТИЙ ЧАТ: «екрани» розділів і щоденне прибирання
#
# * Кожен вибір розділу з головного меню (кнопка нижньої панелі, «👇 Навігація по розділах», «◀️ Головне меню»,
#   /menu, /start) відкриває новий «екран». Щойно бот відповів, він видаляє повідомлення попередніх екранів:
#   свої й текстові повідомлення людини (натиснуті кнопки, відповіді у формах). Поки людина посеред форми, що чекає
#   на документ (реєстрація, вихід — підписаний PDF), нічого не видаляється: вона могла лише глянути «Як підписати КЕП».
# * Щодня о CHAT_CLEANUP_HOUR (типово 05:00 за Києвом) бот видаляє в особистих чатах усе, крім привітання
#   «Доброго дня! 🌞 Вас вітає ППОС ОНЕУ! 🎓» з фото та повідомлення, на якому тримається нижня панель (якщо його
#   видалити, Telegram сховає панель). Якщо людина посеред форми (заявка на допомогу, реєстрація, вихід, скарга…),
#   її чат цієї ночі не чіпається — там можуть бути недозаповнені дані.
# * Сповіщення, які бот надсилає сам (рішення за заявою, посилання в чати ППОС, списання внесків), при зміні розділу
#   не зникають — лише під час щоденного прибирання.
# * Файли й фото, які надіслала людина, не видаляються.
# * Бот пам'ятає лише номери повідомлень, без тексту. Telegram дозволяє ботам видаляти повідомлення, не старші 48 год.
# ==========================================

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from aiogram import BaseMiddleware, Bot, types
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ReplyKeyboardMarkup, ReplyKeyboardRemove

import config
import database as db

log = logging.getLogger("profbot.screens")

# розділи головного меню (кнопки «👇 Навігація по розділах»); «main_menu» — повернення до меню
SECTION_CALLBACKS = frozenset({"menu_commissions", "menu_clubs", "menu_aid", "menu_dues", "menu_expenses",
                               "menu_feedback", "menu_links", "kep_help", "menu_exit", "menu_wiki"})
MENU_CALLBACK = "main_menu"
MENU_COMMANDS = frozenset({"/start", "/menu", "/links", "/kep", "/wiki"})
DELETE_WINDOW_S = 47 * 3600          # Telegram: бот видаляє повідомлення, не старші 48 годин
DELETABLE_ON_SWITCH = ("msg", "user")
DELETABLE_DAILY = ("msg", "user", "notice")

_chat: contextvars.ContextVar[int | None] = contextvars.ContextVar("profbot_screen_chat", default=None)


# ------------------------------------------
# Зберігання: chat_msgs (номери повідомлень) і chat_screens (поточний екран, повідомлення з нижньою панеллю)
# ------------------------------------------

def _state(con, chat_id: int):
    row = con.execute("SELECT screen, anchor, anchor_sig FROM chat_screens WHERE chat_id=?", (chat_id,)).fetchone()
    return (row["screen"], row["anchor"], row["anchor_sig"]) if row else (0, None, None)


def record(chat_id: int, message_ids: list[int], kind: str) -> None:
    with db._conn() as con:
        screen = _state(con, chat_id)[0]
        con.executemany("INSERT OR REPLACE INTO chat_msgs (chat_id, message_id, kind, screen, created_at) "
                        "VALUES (?,?,?,?,?)", [(chat_id, m, kind, screen, db.now()) for m in message_ids])


def forget(chat_id: int, message_ids: list[int]) -> None:
    if not message_ids:
        return
    with db._conn() as con:
        con.executemany("DELETE FROM chat_msgs WHERE chat_id=? AND message_id=?", [(chat_id, m) for m in message_ids])


def _keyboard_sig(markup: ReplyKeyboardMarkup) -> str:
    rows = "\n".join("|".join(b.text for b in row) for row in markup.keyboard)
    return hashlib.sha256(rows.encode()).hexdigest()[:16]


def set_anchor(chat_id: int, message_id: int | None, sig: str | None = None) -> None:
    with db._conn() as con:
        screen = _state(con, chat_id)[0]
        con.execute("INSERT INTO chat_screens (chat_id, screen, anchor, anchor_sig) VALUES (?,?,?,?) "
                    "ON CONFLICT(chat_id) DO UPDATE SET anchor=excluded.anchor, anchor_sig=excluded.anchor_sig",
                    (chat_id, screen, message_id, sig))


def has_main_panel(chat_id: int) -> bool:
    """Чи вже показано людині чинну нижню панель (і повідомлення, що її тримає, не видалено)."""
    from keyboards import get_main_keyboard
    with db._conn() as con:
        _, anchor, sig = _state(con, chat_id)
    return bool(anchor) and sig == _keyboard_sig(get_main_keyboard())


def mark_welcome(chat_id: int, message_ids: list[int]) -> None:
    """Нове привітання з фото: воно не видаляється, а попереднє зникне разом зі старим екраном."""
    with db._conn() as con:
        con.execute("UPDATE chat_msgs SET kind='msg' WHERE chat_id=? AND kind='welcome'", (chat_id,))
        con.executemany("UPDATE chat_msgs SET kind='welcome' WHERE chat_id=? AND message_id=?",
                        [(chat_id, m) for m in message_ids])


def new_screen(chat_id: int, keep: int | None = None) -> int:
    with db._conn() as con:
        screen = _state(con, chat_id)[0] + 1
        con.execute("INSERT INTO chat_screens (chat_id, screen) VALUES (?,?) "
                    "ON CONFLICT(chat_id) DO UPDATE SET screen=excluded.screen", (chat_id, screen))
        if keep:                         # повідомлення, яке розділ змінює «на місці», переходить у новий екран
            con.execute("UPDATE chat_msgs SET screen=? WHERE chat_id=? AND message_id=?", (screen, chat_id, keep))
    return screen


def _collect(chat_id: int, kinds: tuple[str, ...], *, before: int | None = None) -> tuple[list[int], list[int]]:
    """(повідомлення, які можна видалити; застарілі записи старші 48 год, які лише забуваємо)."""
    q = ",".join("?" * len(kinds))
    with db._conn() as con:
        _, anchor, _ = _state(con, chat_id)
        rows = con.execute(f"SELECT message_id, screen, created_at FROM chat_msgs WHERE chat_id=? AND kind IN ({q})",
                           (chat_id, *kinds)).fetchall()
    fresh, stale, edge = [], [], db.now() - DELETE_WINDOW_S
    for r in rows:
        if r["message_id"] == anchor:
            continue
        if before is not None and r["screen"] >= before:
            continue
        (fresh if r["created_at"] >= edge else stale).append(r["message_id"])
    return sorted(fresh), stale


async def _delete(bot: Bot, chat_id: int, ids: list[int]) -> None:
    for i in range(0, len(ids), 100):          # deleteMessages — до 100 за раз; відсутні Telegram пропускає
        chunk = ids[i:i + 100]
        try:
            await bot.delete_messages(chat_id, chunk)
        except TelegramAPIError as e:
            log.info("Не вдалося видалити %s повідомлень у чаті %s: %s", len(chunk), chat_id, e)
    forget(chat_id, ids)


async def clear_previous(bot: Bot, chat_id: int, screen: int) -> int:
    ids, stale = _collect(chat_id, DELETABLE_ON_SWITCH, before=screen)
    forget(chat_id, stale)
    if ids:
        await _delete(bot, chat_id, ids)
    return len(ids)


# ------------------------------------------
# Хто що надсилає
# ------------------------------------------

def _private_chat(event) -> int | None:
    msg = event.message if isinstance(event, types.CallbackQuery) else event
    if isinstance(msg, types.Message) and msg.chat.type == "private":
        return msg.chat.id
    return None


def _command(text: str) -> str:
    return text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text.startswith("/") else ""


def _switch(event) -> tuple[bool, int | None]:
    """(чи це вибір розділу з головного меню; повідомлення, яке розділ змінює на місці)."""
    if isinstance(event, types.CallbackQuery):
        if event.data == MENU_CALLBACK:
            return True, None
        if event.data in SECTION_CALLBACKS and event.message:
            return True, event.message.message_id
        return False, None
    text = event.text or ""
    if not text:
        return False, None
    from keyboards import main_menu_texts
    return (text in main_menu_texts() or text == "📲 Головне меню" or _command(text) in MENU_COMMANDS), None


class ScreenMiddleware(BaseMiddleware):
    """Особисті чати: вибір розділу відкриває новий екран, після відповіді старі екрани видаляються."""

    async def __call__(self, handler, event, data):
        chat_id = _private_chat(event)
        if chat_id is None:
            return await handler(event, data)
        switch, keep = _switch(event)
        screen = new_screen(chat_id, keep) if switch else None
        if isinstance(event, types.Message) and (event.text or event.contact):
            record(chat_id, [event.message_id], "user")      # файли й фото людини не видаляються
        token = _chat.set(chat_id)
        try:
            result = await handler(event, data)
        finally:
            _chat.reset(token)
        if screen is not None:
            try:
                state = data.get("state")
                if not (state and await state.get_state()):      # посеред форми нічого не видаляємо
                    await clear_previous(data["bot"], chat_id, screen)
            except Exception as e:  # noqa: BLE001 — прибирання не має ламати відповідь
                log.warning("Прибирання екрана в чаті %s: %s", chat_id, e)
        return result


class SentRecorder(BaseRequestMiddleware):
    """Запам'ятовує номери повідомлень, які бот надсилає в особисті чати (без тексту)."""

    async def __call__(self, make_request, bot, method):
        result = await make_request(bot, method)
        try:
            _on_request(method, result)
        except Exception as e:  # noqa: BLE001
            log.warning("Облік повідомлень (%s): %s", type(method).__name__, e)
        return result


def _on_request(method, result) -> None:
    name = type(method).__name__
    chat_id = getattr(method, "chat_id", None)
    if name == "DeleteMessage" and isinstance(chat_id, int) and chat_id > 0:
        forget(chat_id, [method.message_id])
        return
    if not (name.startswith("Send") or name in ("CopyMessage", "ForwardMessage")):
        return
    msgs = result if isinstance(result, list) else [result]
    msgs = [m for m in msgs if isinstance(m, types.Message) and m.chat.type == "private" and m.chat.id > 0]
    if not msgs:
        return
    chat_id = msgs[0].chat.id
    record(chat_id, [m.message_id for m in msgs], "msg" if _chat.get() == chat_id else "notice")
    markup = getattr(method, "reply_markup", None)
    if isinstance(markup, ReplyKeyboardMarkup):
        set_anchor(chat_id, msgs[-1].message_id, _keyboard_sig(markup))
    elif isinstance(markup, ReplyKeyboardRemove):
        set_anchor(chat_id, None)


def setup(bot: Bot) -> None:
    bot.session.middleware(SentRecorder())


# ------------------------------------------
# Щоденне прибирання
# ------------------------------------------

async def daily_cleanup(bot: Bot, has_form) -> int:
    """Видаляє все, крім привітання з фото й повідомлення з нижньою панеллю; чати з незавершеною формою не чіпає.
    has_form(chat_id) -> bool | awaitable — чи людина зараз посеред форми."""
    with db._conn() as con:
        chats = [r[0] for r in con.execute("SELECT DISTINCT chat_id FROM chat_msgs WHERE kind != 'welcome'")]
    total = 0
    for chat_id in chats:
        form = has_form(chat_id)
        if asyncio.iscoroutine(form):
            form = await form
        if form:
            continue
        ids, stale = _collect(chat_id, DELETABLE_DAILY)
        forget(chat_id, stale)
        if ids:
            await _delete(bot, chat_id, ids)
            total += len(ids)
            await asyncio.sleep(0.05)                    # не впертися в ліміти Telegram
    log.info("Щоденне прибирання чатів: видалено %s повідомлень у %s чатах", total, len(chats))
    return total


def kyiv_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:  # noqa: BLE001 — немає бази часових поясів: годинник сервера
        return datetime.now().astimezone()


def seconds_until(hour: int, now: datetime | None = None) -> float:
    """Скільки чекати до найближчої години hour:00 за Києвом (з урахуванням переходу на літній час)."""
    now = now or kyiv_now()
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt = (now + timedelta(days=1)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return (nxt.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()


async def run_daily(bot: Bot, has_form) -> None:
    hour = config.CHAT_CLEANUP_HOUR
    while True:
        await asyncio.sleep(max(60.0, seconds_until(hour)))
        try:
            await daily_cleanup(bot, has_form)
        except Exception as e:  # noqa: BLE001
            log.error("Щоденне прибирання чатів: %s", e)
