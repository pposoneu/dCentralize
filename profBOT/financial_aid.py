# financial_aid.py
# ==========================================
# МОДУЛЬ «МАТЕРІАЛЬНА ДОПОМОГА» — заявка на профспілкову виплату
# Замість файлу Положення — посилання на вікі: «Положення про виплати» і «КЗПС».
# ==========================================

from __future__ import annotations

import logging

from aiogram import Bot, F, Router, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database as db
import sheets
import ui

router = Router()
log = logging.getLogger("profbot.aid")

MAX_FILES = 10

AID_INTRO_TEXT = (
    "💰 <b>Матеріальна допомога</b>\n\n"
    "Матеріальна допомога — це фінансова підтримка від профспілкової організації "
    "для членів ППОС, які опинилися у складній життєвій ситуації (хвороба, важкі "
    "обставини, надзвичайна подія тощо).\n\n"
    "Перед поданням заявки, будь ласка, ознайомтесь з умовами та порядком надання "
    "допомоги за посиланнями нижче."
)


class AidApplication(StatesGroup):
    waiting_for_reason = State()
    waiting_for_documents = State()


def aid_intro_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="📄 Положення про виплати", url=config.wiki_url(config.WIKI_PAGE_PAYOUTS))
    kb.button(text="⚖️ КЗПС", url=config.wiki_url(config.WIKI_PAGE_KZPS))
    kb.button(text="✋ Хочу отримати", callback_data="aid_want")
    kb.adjust(1)
    return ui.with_back(kb.as_markup())


@router.callback_query(F.data == "menu_aid")
async def start_aid(callback: types.CallbackQuery):
    await callback.answer()
    await ui.show_text(callback, AID_INTRO_TEXT, aid_intro_keyboard())


@router.message(F.text == "💰 Матеріальна допомога")
async def reply_aid(message: types.Message):
    await message.answer(AID_INTRO_TEXT, parse_mode="HTML", reply_markup=aid_intro_keyboard(),
                         link_preview_options=ui.NO_PREVIEW)


@router.callback_query(F.data == "aid_want")
async def aid_want(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    user_id = callback.from_user.id
    if not db.is_member(user_id):
        await callback.message.answer("⚠️ Спочатку пройдіть реєстрацію в боті через /start, щоб подати заявку.")
        return
    if db.aid_pending(user_id):
        await callback.message.answer("⏳ У вас вже є заявка на матеріальну допомогу на розгляді. "
                                      "Дочекайтесь рішення, перш ніж подавати нову.")
        return
    await callback.message.answer(
        "📝 <b>Заявка на матеріальну допомогу (профспілкову виплату)</b>\n\n"
        "Опишіть, будь ласка, вашу ситуацію та причину звернення:", parse_mode="HTML")
    await state.set_state(AidApplication.waiting_for_reason)


@router.message(AidApplication.waiting_for_reason, F.text)
async def aid_reason(message: types.Message, state: FSMContext):
    await state.update_data(reason=message.text, files=[])
    b = InlineKeyboardBuilder()
    b.button(text="📸 Додати фото/документ", callback_data="aid_add_doc_yes")
    b.button(text="⏭ Без документа", callback_data="aid_add_doc_no")
    b.adjust(1)
    await message.answer(f"📎 Бажаєте додати документи або фото, що підтверджують ситуацію? (до {MAX_FILES} шт.)",
                         reply_markup=b.as_markup())


def _done_kb():
    b = InlineKeyboardBuilder()
    b.button(text="✅ Готово, надіслати заявку", callback_data="aid_done_photos")
    return b.as_markup()


@router.callback_query(F.data == "aid_add_doc_yes", AidApplication.waiting_for_reason)
async def aid_add_doc_yes(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.edit_text("📤 Надішліть фото чи документи (по одному або альбомом).\n\n"
                                     "Коли закінчите — натисніть кнопку нижче 👇", reply_markup=_done_kb())
    await state.set_state(AidApplication.waiting_for_documents)


@router.callback_query(F.data == "aid_add_doc_no", AidApplication.waiting_for_reason)
async def aid_add_doc_no(callback: types.CallbackQuery, state: FSMContext, bot: Bot):
    await callback.answer()
    await callback.message.edit_text("⏳ Заявку майже сформовано...")
    await _finish(callback.message, callback.from_user, state, bot)


@router.message(AidApplication.waiting_for_documents, F.photo | F.document)
async def aid_file(message: types.Message, state: FSMContext):
    data = await state.get_data()
    files = data.get("files", [])
    if len(files) >= MAX_FILES:
        await message.answer(f"⚠️ Досягнуто ліміту {MAX_FILES} файлів. Натисніть кнопку нижче 👇", reply_markup=_done_kb())
        return
    if message.photo:
        files.append({"id": message.photo[-1].file_id, "photo": True})
    else:
        files.append({"id": message.document.file_id, "photo": False})
    await state.update_data(files=files)
    await message.answer(f"✅ Додано ({len(files)}/{MAX_FILES}). Натисніть кнопку нижче, коли закінчите 👇",
                         reply_markup=_done_kb())


@router.callback_query(F.data == "aid_done_photos", AidApplication.waiting_for_documents)
async def aid_done(callback: types.CallbackQuery, state: FSMContext, bot: Bot):
    await callback.answer()
    await _finish(callback.message, callback.from_user, state, bot)


async def _finish(target: types.Message, user: types.User, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    student = db.get_student(user.id) or {}
    files = data.get("files", [])
    app_id = db.add_aid_app(user.id)
    await sheets.append("Матеріальна допомога", [
        user.id, student.get("fio"), student.get("phone"), student.get("faculty"), sheets.today(),
        data.get("reason"), f"Додано файлів/фото: {len(files)}" if files else "Без документа", "На розгляді", "", ""])
    await target.answer("Дякуємо, що поділилися ситуацією. Ми з вами та зробимо усе, що в наших силах, "
                        "аби допомогти! Дякуємо, що залишаєтесь з нами ❤️\n\nВаше ППОС ОНЕУ 🏛")

    b = InlineKeyboardBuilder()
    b.button(text="✅ Схвалити", callback_data=f"aidapp_ok_{app_id}")
    b.button(text="❌ Відхилити", callback_data=f"aidapp_no_{app_id}")
    b.adjust(2)
    caption = (
        f"💰 <b>Нова заявка на матеріальну допомогу</b>\n\n"
        f"👤 <b>ПІБ:</b> {ui.esc(student.get('fio'))}\n🏛 <b>Факультет:</b> {ui.esc(student.get('faculty'))}\n"
        f"📞 <b>Телефон:</b> {ui.esc(student.get('phone'))}\n\n"
        f"📝 <b>Ситуація:</b> {ui.esc(data.get('reason'))}"
    )
    chat = config.AID_CHAT_ID
    photos = [f["id"] for f in files if f["photo"]]
    docs = [f["id"] for f in files if not f["photo"]]
    if len(photos) > 1:
        await bot.send_media_group(chat, [types.InputMediaPhoto(media=p) for p in photos])
    elif photos:
        await bot.send_photo(chat, photos[0])
    for d in docs:
        await bot.send_document(chat, d)
    await bot.send_message(chat, caption[:4096], parse_mode="HTML", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("aidapp_ok_") | F.data.startswith("aidapp_no_"))
async def aid_decide(callback: types.CallbackQuery, bot: Bot):
    if not ui.from_admin_chat(callback):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    approve = callback.data.startswith("aidapp_ok_")
    app_id = int(callback.data.rsplit("_", 1)[1])
    admin = callback.from_user.full_name
    if not db.decide_aid_app(app_id, "approved" if approve else "rejected", admin):
        await callback.answer("Цю заявку вже розглянуто", show_alert=True)
        return
    app = db.get_aid_app(app_id)
    await callback.answer("Заявку схвалено! ✅" if approve else "Заявку відхилено ❌")
    await sheets.update_by_id("Матеріальна допомога", 1, app["user_id"],
                              {8: "Схвалено" if approve else "Відхилено", 9: admin, 10: sheets.today()})
    text = ("✅ <b>Вашу заявку на матеріальну допомогу схвалено!</b>\n\n"
            "Найближчим часом з вами зв'яжуться представники профкому щодо подальших кроків "
            "та отримання виплати. Все буде добре! ❤️") if approve else (
            "❌ На жаль, вашу заявку на матеріальну допомогу відхилено.\n\n"
            "За роз'ясненнями ви завжди можете звернутися до профспілкового комітету.")
    try:
        await bot.send_message(int(app["user_id"]), text, parse_mode="HTML")
    except Exception as e:
        log.error("Повідомлення %s: %s", app["user_id"], e)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(f"{'🟢' if approve else '🔴'} <b>Заявку {'схвалено' if approve else 'відхилено'}</b> "
                                  f"(Адмін: {ui.esc(admin)})", parse_mode="HTML")
