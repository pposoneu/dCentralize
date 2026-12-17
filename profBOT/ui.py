# ui.py
# ==========================================
# Спільні хелпери інтерфейсу: «оновлення на місці» без сміття в чаті,
# картка «картинка + текст» з кешем file_id, перевірка адмін-чатів.
# ==========================================

from __future__ import annotations

import hashlib
import logging

from aiogram import types
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

import config
import database as db
from registry import registry

log = logging.getLogger("profbot.ui")

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
CAPTION_LIMIT = 1024


BACK_TEXT = "◀️ Головне меню"


def with_back(markup: InlineKeyboardMarkup | None = None) -> InlineKeyboardMarkup:
    """Пост розділу головного меню завжди має кнопку повернення до навігації по розділах."""
    rows = [list(r) for r in (markup.inline_keyboard if markup else [])]
    if not any(b.callback_data == "main_menu" for r in rows for b in r):
        rows.append([InlineKeyboardButton(text=BACK_TEXT, callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def from_admin_chat(callback: types.CallbackQuery) -> bool:
    """Кнопки рішень діють лише в адмін-чатах (захист від підроблених callback у приваті)."""
    return bool(callback.message and callback.message.chat.id in config.all_admin_chats())


async def show_text(callback: types.CallbackQuery, text: str, markup=None):
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=markup, link_preview_options=NO_PREVIEW)
        return
    except Exception:
        pass
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=NO_PREVIEW)


async def _photo_input(image: dict):
    """file_id з кешу або байти з SPILKA (і запам'ятати file_id після надсилання)."""
    sha = image.get("sha256") or hashlib.sha256(image["id"].encode()).hexdigest()
    cached = db.media_file_id(sha)
    if cached:
        return cached, sha, False
    data, mime = await registry().media(image["id"])
    ext = "png" if "png" in mime else "jpg"
    return BufferedInputFile(data, filename=f"image.{ext}"), sha, True


async def send_card(target: types.Message, text: str, image: dict | None, markup=None):
    """Надсилає картку: картинка з підписом (або картинка + окремий текст, якщо текст довгий)."""
    if image:
        try:
            photo, sha, fresh = await _photo_input(image)
            if len(text) <= CAPTION_LIMIT:
                msg = await target.answer_photo(photo, caption=text, parse_mode="HTML", reply_markup=markup)
            else:
                msg = await target.answer_photo(photo)
                await target.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=NO_PREVIEW)
            if fresh and msg.photo:
                db.media_put(sha, msg.photo[-1].file_id)
            return
        except Exception as e:
            log.warning("Картинку не показано (%s) — лише текст", e)
    await target.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=NO_PREVIEW)


async def show_card(callback: types.CallbackQuery, text: str, image: dict | None, markup=None):
    if not image:
        await show_text(callback, text, markup)
        return
    try:
        await callback.message.delete()
    except Exception:
        pass
    await send_card(callback.message, text, image, markup)


def esc(text) -> str:
    import html
    return html.escape(str(text or ""), quote=False)


# ------------------------------------------
# Кнопки нижньої панелі посеред незавершеної форми
# ------------------------------------------

from aiogram import BaseMiddleware  # noqa: E402


class MenuButtonsLeaveForms(BaseMiddleware):
    """Натиснута кнопка нижньої панелі («🔗 Корисні посилання», «💬 Зворотній зв'язок»…) посеред незавершеної форми
    (заявка на матеріальну допомогу, скарга, відгук…) відкриває свій розділ, а форма скасовується. Без цього підпис
    кнопки потрапляв у форму як відповідь — наприклад, ставав «ситуацією» в заявці на допомогу.
    Крок «надішли документ» (підписана заява на вступ чи вихід, фото до заявки) лишається: такі кроки текст не
    перехоплюють, а людина могла лише глянути «✍️ Як підписати КЕП» і повернутися з підписаним файлом."""

    async def __call__(self, handler, event, data):
        raw = data.get("raw_state")
        if isinstance(event, types.Message) and event.text and raw is not None and "doc" not in raw.split(":")[-1]:
            from keyboards import main_menu_texts
            if event.text in main_menu_texts():
                state = data.get("state")
                if state is not None:
                    await state.clear()
                data["raw_state"] = None
        return await handler(event, data)
