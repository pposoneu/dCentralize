from aiogram import Router, F, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

import ui

router = Router()

FEEDBACK_FORM_URL = "https://forms.gle/oX4rMS86jfKJqgzn9"


@router.message(F.text == "💬 Зворотній зв'язок")
async def reply_feedback(message: types.Message):
    await _send(message)


@router.callback_query(F.data == "menu_feedback")
async def process_menu_feedback(callback: types.CallbackQuery):
    await callback.answer()
    await _send(callback.message)


async def _send(target: types.Message):

    feedback_builder = InlineKeyboardBuilder()
    feedback_builder.button(text="💡 Поділитись думкою", url=FEEDBACK_FORM_URL)
    
    feedback_builder.adjust(1)

    await target.answer(
        "💬 <b>Зворотній зв'язок</b>\n\n"
        "Твоя думка — це те, з чого починаються найкращі заходи! ✨\n\n"
        "Тут можна не просто залишити відгук, а й:\n"
        "💭 поділитись ідеєю, яку хочеш побачити втіленою\n"
        "🎯 сказати, чого саме тобі не вистачає\n"
        "🔥 запропонувати формат заходу, про який мріяв(-ла)\n\n"
        "Кожна відповідь — це не просто рядок у таблиці. Ми реально читаємо, "
        "обговорюємо і втілюємо круті ідеї в життя! Можливо, саме твоя пропозиція "
        "стане наступною вечіркою, турніром чи квізом 🎉\n\n"
        "Заповнення анкети займе лише 2-3 хвилини — а твій голос допоможе зробити "
        "студентське життя ще яскравішим. Дякуємо, що ти з нами! 💜",
        parse_mode="HTML",
        reply_markup=ui.with_back(feedback_builder.as_markup())
    )