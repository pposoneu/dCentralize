# commissions.py
# ==========================================
# МОДУЛЬ «КОМІСІЇ»
# Текст і картинку кожної комісії редагують у SPILKA (розділ комісій);
# бот лише показує їх. Посилання на сторінку комісії у вікі — статичне
# (config.WIKI_COMMISSION_PAGES). Заявка «Бажаю вступити» — як і раніше.
# Міні-адмінку /manage_commissions прибрано: редагування — у SPILKA.
# ==========================================

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from aiogram import Bot, F, Router, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database as db
import sheets
import ui
from registry import registry, RegistryError

router = Router()
log = logging.getLogger("profbot.commissions")

MAX_COMMISSIONS = 3
REAPPLY_DAYS = 30


class CommissionApplication(StatesGroup):
    waiting_for_q1 = State()
    waiting_for_q2 = State()
    waiting_for_q3 = State()
    waiting_for_q4 = State()
    waiting_for_q5 = State()


QUESTIONS = [
    "1️⃣ Чому ви хочете вступити саме до цієї комісії?",
    "2️⃣ Чи був у вас досвід роботи/участі у цій сфері раніше?",
    "3️⃣ Скільки часу на тиждень ви готові приділяти роботі в комісії?",
    "4️⃣ Яка ваша найсильніша навичка, що стане в нагоді для цієї комісії?",
    "5️⃣ Наведіть приклад проєкту чи заходу, в організації якого ви брали участь.",
]


async def get_commissions() -> dict[str, dict]:
    try:
        items = await registry().content("commissions")
    except RegistryError as e:
        log.error("Комісії з SPILKA: %s", e)
        return {}
    return {str(i["key"]): i for i in items}


def wiki_page_for(item: dict) -> str | None:
    short = (item.get("short") or "").strip()
    return config.WIKI_COMMISSION_PAGES.get(short)


def _list_markup(commissions: dict):
    b = InlineKeyboardBuilder()
    for key, item in commissions.items():
        b.button(text=item["name"], callback_data=f"comm_{key}")
    b.adjust(1)
    return ui.with_back(b.as_markup())


LIST_TEXT = (
    "🧩 <b>Постійні комісії ППОС ОНЕУ</b>\n\n"
    "Профспілка тримається на людях, які щодня працюють над тим, щоб студентське життя "
    "було кращим. Кожна комісія відповідає за свій напрямок — від захисту прав студентів "
    "до організації яскравих подій.\n\n"
    "Обери комісію, щоб дізнатись більше про її роботу 👇"
)


@router.callback_query(F.data == "menu_commissions")
async def process_menu_commissions(callback: types.CallbackQuery):
    await callback.answer()
    commissions = await get_commissions()
    if not commissions:
        await ui.show_text(callback, "Наразі комісії ще не додані. Зайдіть трохи пізніше 🙏", ui.with_back())
        return
    await ui.show_text(callback, LIST_TEXT, _list_markup(commissions))


@router.message(F.text == "🧩 Комісії")
async def reply_commissions(message: types.Message):
    commissions = await get_commissions()
    if not commissions:
        await message.answer("Наразі комісії ще не додані. Зайдіть трохи пізніше 🙏", reply_markup=ui.with_back())
        return
    await message.answer(LIST_TEXT, parse_mode="HTML", reply_markup=_list_markup(commissions))


@router.callback_query(F.data.startswith("comm_"))
async def process_commission_detail(callback: types.CallbackQuery):
    await callback.answer()
    key = callback.data.removeprefix("comm_")
    item = (await get_commissions()).get(key)
    if not item:
        await ui.show_text(callback, "⚠️ Комісію не знайдено.")
        return
    b = InlineKeyboardBuilder()
    b.button(text="✋ Бажаю вступити", callback_data=f"join_commission_{key}")
    page = wiki_page_for(item)
    if page:
        b.button(text="📚 Сторінка комісії у вікі", url=config.wiki_url(page))
    if (item.get("short") or "").upper() == "КЗПС":
        b.button(text="📋 Поскаржитись на представників університету", callback_data="complaint_start")
    b.button(text="◀️ До комісій", callback_data="menu_commissions")
    b.adjust(1)
    text = f"<b>{ui.esc(item['name'])}</b>\n\n{ui.esc(item.get('text', ''))}"
    await ui.show_card(callback, text, item.get("image"), b.as_markup())


# ------------------------------------------
# Заявка до комісії
# ------------------------------------------

@router.callback_query(F.data.startswith("join_commission_"))
async def start_commission_application(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    current = await state.get_state()
    if current and current.startswith("CommissionApplication"):
        await callback.message.answer("⚠️ Ваші попередні відповіді скинуто, оскільки ви обрали іншу комісію.")
        await state.clear()

    key = callback.data.removeprefix("join_commission_")
    item = (await get_commissions()).get(key)
    name = item["name"] if item else key
    user_id = callback.from_user.id

    student = db.get_student(user_id)
    if not student or not db.is_member(user_id):
        await callback.message.answer("⚠️ Подати заявку до комісії можуть члени ППОС ОНЕУ. Спершу пройдіть реєстрацію через /start.")
        return
    if db.commission_pending(user_id, key):
        await callback.message.answer("⏳ У вас вже є заявка до цієї комісії на розгляді. Дочекайтесь рішення.")
        return
    if db.commission_active_count(user_id) >= MAX_COMMISSIONS:
        await callback.message.answer(f"⚠️ Ви вже подали заявки/берете участь у {MAX_COMMISSIONS} комісіях — це максимум.")
        return
    last = db.commission_last_rejection(user_id)
    if last and datetime.now() - datetime.fromtimestamp(last) < timedelta(days=REAPPLY_DAYS):
        next_date = (datetime.fromtimestamp(last) + timedelta(days=REAPPLY_DAYS)).strftime("%d.%m.%Y")
        await callback.message.answer(f"❌ Ви зможете подати нову заявку не раніше {next_date}.")
        return

    await state.update_data(commission_key=key, commission_name=name, answers=[])
    await callback.message.answer(
        f"📋 Ви подаєте заявку до: <b>{ui.esc(name)}</b>\n\n"
        "⚠️ Будь ласка, дайте відповідь на всі питання анкети. "
        "Якщо ви перейдете до заповнення іншої комісії, ваші відповіді буде скинуто.",
        parse_mode="HTML")
    await callback.message.answer(QUESTIONS[0])
    await state.set_state(CommissionApplication.waiting_for_q1)


_STEPS = [CommissionApplication.waiting_for_q1, CommissionApplication.waiting_for_q2,
          CommissionApplication.waiting_for_q3, CommissionApplication.waiting_for_q4,
          CommissionApplication.waiting_for_q5]


@router.message(CommissionApplication.waiting_for_q1, F.text)
@router.message(CommissionApplication.waiting_for_q2, F.text)
@router.message(CommissionApplication.waiting_for_q3, F.text)
@router.message(CommissionApplication.waiting_for_q4, F.text)
@router.message(CommissionApplication.waiting_for_q5, F.text)
async def commission_answer(message: types.Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    answers = data.get("answers", []) + [message.text]
    await state.update_data(answers=answers)
    if len(answers) < len(QUESTIONS):
        await message.answer(QUESTIONS[len(answers)])
        await state.set_state(_STEPS[len(answers)])
        return

    student = db.get_student(message.from_user.id)
    app_id = db.add_commission_app(message.from_user.id, data["commission_key"], data["commission_name"])
    await sheets.append("Вступ до комісій", [
        message.from_user.id, student["fio"], student["phone"], student["faculty"], data["commission_name"],
        sheets.today(), *answers, "На розгляді", "", ""])
    await state.clear()
    await message.answer("🎉 Дякуємо за ваш ентузіазм! Протягом деякого часу вашу заявку буде розглянуто. "
                         "Відповідь надійде вам у цьому чаті.")

    b = InlineKeyboardBuilder()
    b.button(text="✅ Прийняти", callback_data=f"commapp_ok_{app_id}")
    b.button(text="❌ Відхилити", callback_data=f"commapp_no_{app_id}")
    b.adjust(2)
    caption = (
        f"🗂 <b>ЗАЯВКА ДО КОМІСІЇ</b>\n\n"
        f"ПІБ: {ui.esc(student['fio'])}\nФакультет: {ui.esc(student['faculty'])}\n"
        f"Телефон: {ui.esc(student['phone'])}\nКомісія: <b>{ui.esc(data['commission_name'])}</b>\n\n"
        + "\n\n".join(f"{q}\n{ui.esc(a)}" for q, a in zip(QUESTIONS, answers))
        + "\n\n⏳ Рішення приймається після обговорення командою."
    )
    await bot.send_message(config.ADMIN_CHAT_ID, caption[:4096], parse_mode="HTML", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("commapp_ok_") | F.data.startswith("commapp_no_"))
async def commission_decide(callback: types.CallbackQuery, bot: Bot):
    if not ui.from_admin_chat(callback):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    approve = callback.data.startswith("commapp_ok_")
    app_id = int(callback.data.rsplit("_", 1)[1])
    admin = callback.from_user.full_name
    if not db.decide_commission_app(app_id, "approved" if approve else "rejected", admin):
        await callback.answer("Цю заявку вже розглянуто", show_alert=True)
        return
    app = db.get_commission_app(app_id)
    await callback.answer("Прийнято!" if approve else "Відхилено")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await sheets.update_by_id("Вступ до комісій", 1, app["user_id"],
                              {12: "Схвалено" if approve else "Відхилено", 13: "" if approve else sheets.today(),
                               14: admin}, extra_match=(5, app["commission_name"]))
    if approve:
        await callback.message.answer(f"✅ Заявку до комісії прийнято ({ui.esc(admin)})")
        await bot.send_message(int(app["user_id"]), "🎉 Вітаємо! Вашу заявку до комісії схвалено. "
                                                    "З вами зв'яжуться найближчим часом.")
    else:
        await callback.message.answer(f"❌ Заявку до комісії відхилено ({ui.esc(admin)})")
        await bot.send_message(int(app["user_id"]), "На жаль, вашу заявку до комісії відхилено. "
                                                    f"Ви зможете подати нову заявку через {REAPPLY_DAYS} днів.")
