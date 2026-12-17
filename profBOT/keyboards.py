# keyboards.py
from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config


def get_main_keyboard() -> ReplyKeyboardMarkup:
    """Нижня постійна панель із усіма розділами головного меню."""
    kb = [
        [KeyboardButton(text="🧩 Комісії"), KeyboardButton(text="🎭 Клуби")],
        [KeyboardButton(text="💰 Матеріальна допомога"), KeyboardButton(text="💳 Сплата внесків")],
        [KeyboardButton(text="📊 Витрати ППОС"), KeyboardButton(text="🔗 Корисні посилання")],
        [KeyboardButton(text="📚 Вікі ППОС ОНЕУ"), KeyboardButton(text="✍️ Як підписати КЕП")],
        [KeyboardButton(text="💬 Зворотній зв'язок"), KeyboardButton(text="🚪 Вихід з профспілки")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True, input_field_placeholder="Обери розділ нижче 👇")


def main_menu_texts() -> frozenset[str]:
    """Підписи кнопок нижньої панелі — їх натискання завжди відкриває розділ, навіть посеред незавершеної форми."""
    return frozenset(btn.text for row in get_main_keyboard().keyboard for btn in row)


def contact_keyboard(manual_text: str = "✍️ Ввести ПІБ вручну") -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Поділитися номером", request_contact=True)],
                  [KeyboardButton(text=manual_text)]],
        resize_keyboard=True, one_time_keyboard=True)


def nav_keyboard() -> InlineKeyboardMarkup:
    """«👇 Навігація по розділах»."""
    b = InlineKeyboardBuilder()
    b.button(text="🧩 Комісії", callback_data="menu_commissions")
    b.button(text="🎭 Клуби", callback_data="menu_clubs")
    b.button(text="💰 Матеріальна допомога", callback_data="menu_aid")
    b.button(text="💳 Сплата внесків", callback_data="menu_dues")
    b.button(text="📊 Витрати ППОС", callback_data="menu_expenses")
    b.button(text="💬 Зворотній зв'язок", callback_data="menu_feedback")
    b.button(text="🔗 Корисні посилання", callback_data="menu_links")
    b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
    b.button(text="📚 Вікі ППОС ОНЕУ — Головна", url=config.wiki_url(config.WIKI_PAGE_HOME))
    b.button(text="🚪 Вихід з профспілки", callback_data="menu_exit")
    b.adjust(1)
    return b.as_markup()


def faculty_keyboard(prefix: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for fac in config.FACULTIES:
        b.button(text="ЗФН (заочна)" if fac == "ЗФН" else fac, callback_data=f"{prefix}{fac}")
    b.adjust(2)
    return b.as_markup()
