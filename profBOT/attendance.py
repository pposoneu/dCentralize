from aiogram import Router, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from datetime import datetime
import asyncio
import logging
 
import config
import sheets
from clubs import get_clubs
 
router = Router()
 
def _in_attendance_chat(chat_id: int) -> bool:          # чат призначається в SPILKA — перевірка щоразу
    return chat_id == config.ATTENDANCE_CHAT_ID


FEE_PER_VISIT = config.env_int("CLUB_FEE_PER_VISIT", 20)  # грн, однаково для всіх клубів
 
class AttendanceStates(StatesGroup):
    waiting_for_count = State()
 
async def get_or_create_attendance_sheet():
    return await sheets.worksheet("Відвідуваність", ["Дата", "Клуб", "Кількість людей", "Виручка (грн)", "Хто відмітив"])
 
@router.message(Command("attendance"), F.chat.id.func(_in_attendance_chat))
async def cmd_attendance(message: types.Message, state: FSMContext):
    await state.clear()
 
    clubs = await get_clubs()
 
    if not clubs:
        await message.answer("⚠️ Немає жодного клубу.")
        return
 
    builder = InlineKeyboardBuilder()
    for club_key, club_data in clubs.items():
        builder.button(text=club_data["name"], callback_data=f"att_club_{club_key}")
    builder.adjust(1)
 
    await message.answer(
        "📋 Відмітка відвідуваності\n\nОбери клуб, за яким сьогодні звітуєш:",
        reply_markup=builder.as_markup()
    )
 
@router.callback_query(F.data.startswith("att_club_"), F.message.chat.id.func(_in_attendance_chat))
async def process_attendance_club_choice(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
 
    club_key = callback.data.replace("att_club_", "", 1)
    clubs = await get_clubs()
    club_data = clubs.get(club_key)
 
    if not club_data:
        # Используем edit_text вместо answer, чтобы обновить сообщение при ошибке
        await callback.message.edit_text("⚠️ Клуб не знайдено.")
        return
 
    await state.update_data(att_club_key=club_key, att_club_name=club_data["name"])
    await state.set_state(AttendanceStates.waiting_for_count)
 
    # ИЗМЕНЕНИЕ ЗДЕСЬ: используем edit_text вместо answer, 
    # чтобы сообщение с кнопками плавно превратилось в текст с запросом числа
    await callback.message.edit_text(
        f"✅ Обрано клуб: {club_data['name']}\n\n"
        f"Скільки людей сьогодні прийшло? Введи число:"
    )
 
@router.message(AttendanceStates.waiting_for_count, F.chat.id.func(_in_attendance_chat), F.text)
async def process_attendance_count(message: types.Message, state: FSMContext):
    text = message.text.strip()
 
    if not text.isdigit():
        await message.answer("⚠️ Будь ласка, введи просто число (наприклад: 9).")
        return
 
    count = int(text)
    revenue = count * FEE_PER_VISIT
 
    data = await state.get_data()
    club_name = data.get("att_club_name", "Невідомий клуб")
 
    try:
        sheet = await get_or_create_attendance_sheet()
        if sheet is None:
            await message.answer("⚠️ Немає підключення до Google Sheets (SHEETS_ENABLED). Дані НЕ збережено.")
            await state.clear()
            return
        today_str = datetime.now().strftime("%d.%m.%Y")
        reporter = message.from_user.full_name
 
        await asyncio.to_thread(
            sheet.append_row,
            [today_str, club_name, count, revenue, reporter]
        )
 
        await message.answer(
            f"✅ Записано!\n\n"
            f"📅 {today_str}\n"
            f"{club_name}\n"
            f"👥 Людей: {count}\n"
            f"💰 Виручка: {revenue}₴"
        )
    except Exception as e:
        logging.error(f"Помилка запису відвідуваності: {e}")
        await message.answer("⚠️ Сталася помилка при збереженні. Спробуй ще раз пізніше.")
 
    await state.clear()