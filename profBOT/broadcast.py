# broadcast.py
# ==========================================
# МОДУЛЬ "РОЗСИЛКА" — оголошення всім учасникам ППОС прямо з чату з ботом
# ==========================================
 
import logging
import asyncio
 
from aiogram import Router, F, types, Bot
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
 
import config

router = Router()
 
# ID людей, яким дозволено робити розсилку (BROADCAST_ADMIN_IDS або BOT_ADMIN_IDS у .env)
BROADCAST_ADMIN_IDS = config.BROADCAST_ADMIN_IDS
 
 
def is_broadcast_admin(user_id: int) -> bool:
    """Закріплені ID з .env (Голова) і власники динамічного права SPILKA «profbot.broadcast»."""
    import rights
    return rights.allowed("profbot.broadcast", user_id)
 
 
class Broadcast(StatesGroup):
    entering_text = State()
    waiting_photo_or_skip = State()
    confirming = State()
 
 
@router.message(Command("broadcast"))
async def cmd_broadcast(message: types.Message, state: FSMContext):
    if not is_broadcast_admin(message.from_user.id):
        await message.answer("⛔ У вас немає доступу до цієї команди.")
        return
 
    await message.answer(
        "📢 Введіть текст оголошення, яке підуть всім учасникам ППОС:\n\n"
        "(Можна використовувати HTML-теги: <b>жирний</b>, <i>курсив</i>)"
    )
    await state.set_state(Broadcast.entering_text)
 
 
@router.message(Broadcast.entering_text, F.text)
async def broadcast_text_entered(message: types.Message, state: FSMContext):
    await state.update_data(text=message.html_text)
 
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Без фото", callback_data="broadcast_skip_photo")
    builder.adjust(1)
 
    await message.answer(
        "Тепер надішліть фото до оголошення, або натисніть «Без фото»:",
        reply_markup=builder.as_markup()
    )
    await state.set_state(Broadcast.waiting_photo_or_skip)
 
 
@router.message(Broadcast.waiting_photo_or_skip, F.photo)
async def broadcast_photo_received(message: types.Message, state: FSMContext):
    await state.update_data(photo_id=message.photo[-1].file_id)
    await _show_preview(message, state)
 
 
@router.callback_query(Broadcast.waiting_photo_or_skip, F.data == "broadcast_skip_photo")
async def broadcast_skip_photo(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(photo_id=None)
    await _show_preview(callback.message, state)
 
 
async def _show_preview(message: types.Message, state: FSMContext):
    data = await state.get_data()
    text = data.get("text", "")
    photo_id = data.get("photo_id")
 
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Надіслати всім", callback_data="broadcast_confirm")
    builder.button(text="❌ Скасувати", callback_data="broadcast_cancel")
    builder.adjust(1)
 
    await message.answer("👇 Ось так виглядатиме оголошення:")
    if photo_id:
        await message.answer_photo(photo_id, caption=text, parse_mode="HTML")
    else:
        await message.answer(text, parse_mode="HTML")
 
    await message.answer("Надіслати це всім учасникам?", reply_markup=builder.as_markup())
    await state.set_state(Broadcast.confirming)
 
 
@router.callback_query(Broadcast.confirming, F.data == "broadcast_cancel")
async def broadcast_cancel(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("Скасовано.")
    await state.clear()
 
 
@router.callback_query(Broadcast.confirming, F.data == "broadcast_confirm")
async def broadcast_confirm(callback: types.CallbackQuery, state: FSMContext, bot: Bot):
    await callback.answer()
    data = await state.get_data()
    text = data.get("text", "")
    photo_id = data.get("photo_id")
 
    from database import get_all_student_ids
    user_ids = get_all_student_ids()
 
    await callback.message.answer(f"⏳ Починаю розсилку на {len(user_ids)} людей...")
 
    sent, failed = 0, 0
    for uid in user_ids:
        try:
            if photo_id:
                await bot.send_photo(int(uid), photo_id, caption=text, parse_mode="HTML")
            else:
                await bot.send_message(int(uid), text, parse_mode="HTML")
            sent += 1
        except Exception as e:
            logging.warning(f"Не вдалося надіслати розсилку {uid}: {e}")
            failed += 1
        await asyncio.sleep(0.05)  # щоб не впертись у ліміти Telegram (~20 повідомлень/сек)
 
    await callback.message.answer(f"✅ Розсилку завершено.\nНадіслано: {sent}\nНе вдалося: {failed}")
    await state.clear()