# clubs.py
# ==========================================
# МОДУЛЬ «КЛУБИ»
# Лише текст і картинка кожного клубу — їх редагують у SPILKA.
# Склад, розклад, відео, посилання тощо прибрано (за рішенням від 25.11.2026).
# Міні-адмінку /manage_clubs прибрано: редагування — у SPILKA.
# ==========================================

from __future__ import annotations

import logging

from aiogram import F, Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

import ui
from registry import registry, RegistryError

router = Router()
log = logging.getLogger("profbot.clubs")


async def get_clubs() -> dict[str, dict]:
    """{key: {name, text, image}} — використовується також у attendance.py."""
    try:
        items = await registry().content("clubs")
    except RegistryError as e:
        log.error("Клуби з SPILKA: %s", e)
        return {}
    return {str(i["key"]): i for i in items}


LIST_TEXT = (
    "🎭 <b>Клуби ППОС ОНЕУ</b>\n\n"
    "У нас є простір для кожного — обирай клуб за інтересами, знайомся з новими людьми "
    "та відкривай для себе щось нове! 🌟\n\n"
    "Обери клуб, щоб дізнатись більше 👇"
)


def _list_markup(clubs: dict):
    b = InlineKeyboardBuilder()
    for key, item in clubs.items():
        b.button(text=item["name"], callback_data=f"club_{key}")
    b.adjust(1)
    return ui.with_back(b.as_markup())


@router.callback_query(F.data == "menu_clubs")
async def process_menu_clubs(callback: types.CallbackQuery):
    await callback.answer()
    clubs = await get_clubs()
    if not clubs:
        await ui.show_text(callback, "Наразі клуби ще не додані. Зайдіть трохи пізніше 🙏", ui.with_back())
        return
    await ui.show_text(callback, LIST_TEXT, _list_markup(clubs))


@router.message(F.text == "🎭 Клуби")
async def reply_clubs(message: types.Message):
    clubs = await get_clubs()
    if not clubs:
        await message.answer("Наразі клуби ще не додані. Зайдіть трохи пізніше 🙏", reply_markup=ui.with_back())
        return
    await message.answer(LIST_TEXT, parse_mode="HTML", reply_markup=_list_markup(clubs))


@router.callback_query(F.data.startswith("club_"))
async def process_club_detail(callback: types.CallbackQuery):
    await callback.answer()
    item = (await get_clubs()).get(callback.data.removeprefix("club_"))
    if not item:
        await ui.show_text(callback, "⚠️ Клуб не знайдено.")
        return
    b = InlineKeyboardBuilder()
    b.button(text="◀️ До клубів", callback_data="menu_clubs")
    text = f"<b>{ui.esc(item['name'])}</b>\n\n{ui.esc(item.get('text', ''))}"
    await ui.show_card(callback, text, item.get("image"), b.as_markup())
