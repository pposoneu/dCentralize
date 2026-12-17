# expenses.py
# ==========================================
# МОДУЛЬ «ВИТРАТИ ППОС»
# Текст ШІ-агента: витрати за статтями кошторису за кожен минулий місяць
# (дані — VNESOK) + кнопка-посилання на сторінку вікі «Фінанси Профспілки».
# Ручне ведення звітів у Google-таблиці (/manage_expenses) прибрано:
# єдине джерело — облік VNESOK.
# ==========================================

from aiogram import F, Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import finance
import ui

router = Router()


def _markup():
    b = InlineKeyboardBuilder()
    b.button(text="📊 Фінанси Профспілки (вікі)", url=config.wiki_url(config.WIKI_PAGE_FINANCE))
    return ui.with_back(b.as_markup())


async def _screen() -> str:
    try:
        body = await finance.expenses_text()
    except Exception:
        body = None
    if not body:
        body = "Дані за минулі місяці ще готуються. Повна картина — на сторінці «Фінанси Профспілки» 👇"
    return "📊 <b>Витрати ППОС ОНЕУ за минулі місяці</b>\n\n" + body


@router.callback_query(F.data == "menu_expenses")
async def show_expenses(callback: types.CallbackQuery):
    await callback.answer()
    await ui.show_text(callback, await _screen(), _markup())


@router.message(F.text == "📊 Витрати ППОС")
async def reply_expenses(message: types.Message):
    await message.answer(await _screen(), parse_mode="HTML", reply_markup=_markup(),
                         link_preview_options=ui.NO_PREVIEW)
