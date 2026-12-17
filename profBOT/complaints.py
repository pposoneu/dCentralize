# complaints.py
# ==========================================
# МОДУЛЬ "СКАРГИ НА ПРЕДСТАВНИКІВ УНІВЕРСИТЕТУ"
# Доступний через кнопку у картці Юридичної комісії
# ==========================================

import logging
from datetime import datetime
from aiogram import Router, F, types, Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import sheets
import ui

router = Router()


def _in_complaints_chat(chat_id: int) -> bool:          # чат призначається в SPILKA — перевірка щоразу
    return chat_id == config.COMPLAINTS_CHAT_ID


bot_instance = None

SHEET_COMPLAINTS = "Скарги"
# Аркуш "Скарги" (якщо SHEETS_ENABLED): Дата | Категорія | Telegram ID | ПІБ | Факультет | Інші підписанти | Текст


def set_complaints_bot(b: Bot):
    """Викликається з головного файлу, щоб модуль міг сповіщати адмінів та надсилати фідбек."""
    global bot_instance
    bot_instance = b


class ComplaintProcess(StatesGroup):
    waiting_for_text_anon = State()
    waiting_for_name_personal = State()
    waiting_for_faculty_personal = State()
    waiting_for_text_personal = State()
    waiting_for_name_collective = State()
    waiting_for_faculty_collective = State()
    waiting_for_signers_collective = State()
    waiting_for_text_collective = State()


async def save_complaint(category, telegram_id, fio, faculty, signers, text):
    """Дублювання в таблицю (якщо ввімкнено). Головне — повідомлення в чат скарг."""
    if config.SHEETS_ENABLED:
        date_str = datetime.now().strftime("%d.%m.%Y %H:%M")
        await sheets.append(SHEET_COMPLAINTS, [date_str, category, telegram_id, fio or "", faculty or "",
                                               signers or "", text])
    return True


@router.message(F.text == "📋 Скарги")
async def reply_complaints(message: types.Message):
    builder = InlineKeyboardBuilder()
    builder.button(text="🕵️ Анонімна скарга", callback_data="complaint_cat_anon")
    builder.button(text="🙋 Особиста скарга", callback_data="complaint_cat_personal")
    builder.button(text="👥 Колективна скарга", callback_data="complaint_cat_collective")
    builder.button(text="◀️ До комісій", callback_data="menu_commissions")
    builder.adjust(1)
    await message.answer("📋 <b>Скарга на представників університету</b>\n\nОберіть форму подачі скарги:",
                         parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data == "complaint_start")
async def complaint_start(callback: types.CallbackQuery):
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="🕵️ Анонімна скарга", callback_data="complaint_cat_anon")
    builder.button(text="🙋 Особиста скарга", callback_data="complaint_cat_personal")
    builder.button(text="👥 Колективна скарга", callback_data="complaint_cat_collective")
    builder.button(text="◀️ До комісій", callback_data="menu_commissions")
    builder.adjust(1)
    
    await callback.message.edit_text(
        "📋 <b>Скарга на представників університету</b>\n\n"
        "Оберіть, у якій формі ви хочете подати скаргу:\n\n"
        "🕵️ <b>Анонімна</b> — ваші особисті дані не публікуються, "
        "але заявка технічно прив'язана до вашого Telegram-акаунту (щоб можна було уточнити деталі).\n"
        "🙋 <b>Особиста</b> — скарга від вашого імені.\n"
        "👥 <b>Колективна</b> — скарга від кількох студентів одразу.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )


# ------------------------------------------
# АНОНІМНА СКАРГА
# ------------------------------------------

@router.callback_query(F.data == "complaint_cat_anon")
async def complaint_cat_anon(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.edit_text("✍️ Опишіть ситуацію якомога детальніше (дата, факультет, що сталося):")
    await state.set_state(ComplaintProcess.waiting_for_text_anon)


@router.message(ComplaintProcess.waiting_for_text_anon, F.text)
async def complaint_text_anon(message: types.Message, state: FSMContext):
    await _finish_complaint(message, state, category="Анонімна", fio=None, faculty=None, signers=None, text=message.text)


# ------------------------------------------
# ОСОБИСТА СКАРГА
# ------------------------------------------

@router.callback_query(F.data == "complaint_cat_personal")
async def complaint_cat_personal(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.edit_text("👤 Вкажіть ваше ПІБ:")
    await state.set_state(ComplaintProcess.waiting_for_name_personal)


@router.message(ComplaintProcess.waiting_for_name_personal, F.text)
async def complaint_name_personal(message: types.Message, state: FSMContext):
    await state.update_data(fio=message.text)
    await message.answer("🏛 Вкажіть ваш факультет:")
    await state.set_state(ComplaintProcess.waiting_for_faculty_personal)


@router.message(ComplaintProcess.waiting_for_faculty_personal, F.text)
async def complaint_faculty_personal(message: types.Message, state: FSMContext):
    await state.update_data(faculty=message.text)
    await message.answer("✍️ Опишіть ситуацію якомога детальніше (дата, що сталося, хто причетний):")
    await state.set_state(ComplaintProcess.waiting_for_text_personal)


@router.message(ComplaintProcess.waiting_for_text_personal, F.text)
async def complaint_text_personal(message: types.Message, state: FSMContext):
    data = await state.get_data()
    await _finish_complaint(
        message, state, category="Особиста",
        fio=data.get("fio"), faculty=data.get("faculty"), signers=None, text=message.text
    )


# ------------------------------------------
# КОЛЕКТИВНА СКАРГА
# ------------------------------------------

@router.callback_query(F.data == "complaint_cat_collective")
async def complaint_cat_collective(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.edit_text("👤 Вкажіть ваше ПІБ (представника групи):")
    await state.set_state(ComplaintProcess.waiting_for_name_collective)


@router.message(ComplaintProcess.waiting_for_name_collective, F.text)
async def complaint_name_collective(message: types.Message, state: FSMContext):
    await state.update_data(fio=message.text)
    await message.answer("🏛 Вкажіть факультет:")
    await state.set_state(ComplaintProcess.waiting_for_faculty_collective)


@router.message(ComplaintProcess.waiting_for_faculty_collective, F.text)
async def complaint_faculty_collective(message: types.Message, state: FSMContext):
    await state.update_data(faculty=message.text)
    await message.answer("👥 Перелічіть ПІБ інших студентів, які підписуються під скаргою (через кому):")
    await state.set_state(ComplaintProcess.waiting_for_signers_collective)


@router.message(ComplaintProcess.waiting_for_signers_collective, F.text)
async def complaint_signers_collective(message: types.Message, state: FSMContext):
    await state.update_data(signers=message.text)
    await message.answer("✍️ Опишіть ситуацію якомога детальніше (дата, що сталося, хто причетний):")
    await state.set_state(ComplaintProcess.waiting_for_text_collective)


@router.message(ComplaintProcess.waiting_for_text_collective, F.text)
async def complaint_text_collective(message: types.Message, state: FSMContext):
    data = await state.get_data()
    await _finish_complaint(
        message, state, category="Колективна",
        fio=data.get("fio"), faculty=data.get("faculty"), signers=data.get("signers"), text=message.text
    )


# ------------------------------------------
# ЗАВЕРШЕННЯ ТА НАДСИЛАННЯ В АДМІН-ЧАТ
# ------------------------------------------

async def _finish_complaint(message: types.Message, state: FSMContext, category, fio, faculty, signers, text):
    user_id = message.from_user.id
    telegram_id = str(user_id)
    saved = await save_complaint(category, telegram_id, fio, faculty, signers, text)
    await state.clear()

    if not saved:
        await message.answer("⚠️ Сталася помилка при збереженні скарги. Спробуйте пізніше.")
        return

    # Текст відповіді користувачеві після подачі
    await message.answer(
        "Дякуємо за вашу скаргу! Комісія опрацює її та ми повідомимо про зміни. "
        "Наша задача — ваш спокійний стан. 🤝✨"
    )

    if bot_instance:
        # Telegram ID і юзернейм у адмін-чат не публікуються: анонімну скаргу вони б розкрили
        info_lines = [f"📋 <b>Нова скарга ({category})</b>"]
        if fio:
            info_lines.append(f"👤 {ui.esc(fio)}")
        if faculty:
            info_lines.append(f"🏛 {ui.esc(faculty)}")
        if signers:
            info_lines.append(f"👥 Інші підписанти: {ui.esc(signers)}")
        info_lines.append(f"\n📝 {ui.esc(text)}")

        # Створюємо кнопки для адмін-чату
        admin_builder = InlineKeyboardBuilder()
        admin_builder.button(text="✅ Опрацьовано", callback_data=f"complaint_status_ok_{user_id}")
        admin_builder.button(text="⏳ В обробці", callback_data=f"complaint_status_pending_{user_id}")
        admin_builder.adjust(2)

        await bot_instance.send_message(
            config.COMPLAINTS_CHAT_ID,
            "\n".join(info_lines)[:4096],
            parse_mode="HTML",
            reply_markup=admin_builder.as_markup()
        )


# ------------------------------------------
# ОБРОБКА КНОПОК У ЧАТІ АДМІНІСТРАТОРІВ
# ------------------------------------------

@router.callback_query(F.data.startswith("complaint_status_ok_"), F.message.chat.id.func(_in_complaints_chat))
async def process_complaint_status_ok(callback: types.CallbackQuery):
    user_id = int(callback.data.replace("complaint_status_ok_", "", 1))
    admin_name = callback.from_user.full_name

    # 1. Відправляємо сповіщення користувачу
    if bot_instance:
        try:
            await bot_instance.send_message(
                chat_id=user_id,
                text="Ваша скарга була розглянута, та найближчим часом ми вирішимо це питання. "
                     "Дякуємо, що залишаєтесь з нами! ❤️\n\nВаше ППОС ОНЕУ."
            )
            await callback.answer("Сповіщення відправлено користувачеві! ✅")
        except Exception as e:
            logging.error(f"Не вдалося відправити повідомлення користувачу {user_id}: {e}")
            await callback.answer("⚠️ Не вдалося відправити повідомлення (можливо бот заблокований).", show_alert=True)

    # 2. Оновлюємо текст у чаті адмінів
    updated_text = callback.message.html_text + f"\n\n✅ <b>Опрацьовано</b> (Адмін: {ui.esc(admin_name)})"
    
    # Залишаємо кнопку "В обробці" або прибираємо зовсім (тут залишено статус без активних дій)
    done_builder = InlineKeyboardBuilder()
    done_builder.button(text="🟢 Опрацьовано", callback_data="complaint_done_noop")
    
    try:
        await callback.message.edit_text(
            updated_text,
            parse_mode="HTML",
            reply_markup=done_builder.as_markup()
        )
    except Exception as e:
        logging.error(f"Помилка оновлення повідомлення в адмін-чаті: {e}")


@router.callback_query(F.data.startswith("complaint_status_pending_"), F.message.chat.id.func(_in_complaints_chat))
async def process_complaint_status_pending(callback: types.CallbackQuery):
    # При натисканні "В обробці" / "Не опрацьовано" людині нічого не відправляємо
    await callback.answer("Статус: В обробці. Користувачу нічого не надсилалось ⏳", show_alert=True)


@router.callback_query(F.data == "complaint_done_noop", F.message.chat.id.func(_in_complaints_chat))
async def process_complaint_noop(callback: types.CallbackQuery):
    await callback.answer("Цю скаргу вже опрацьовано!")