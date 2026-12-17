# ==========================================
# profBOT — Telegram-бот ППОС ОНЕУ для рядових членів
# (зовнішній шар зв'язку; внутрішній шар апарату — Strike)
#
# Запуск:
#   тест:   python ONEU_Profsouz_Bot.py --env .env.test
#   бойовий: python ONEU_Profsouz_Bot.py --env .env
# ==========================================
import asyncio
import json
import logging
import re
import sys

import config  # першим: читає .env / .env.test

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage, StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, FSInputFile, InputMediaPhoto, ReplyKeyboardRemove
from aiogram.utils.keyboard import InlineKeyboardBuilder

import chats
import database as db
import dues_payment
import faculty_groups
import finance
import mono
import sheets
import sync_worker
import texts
import ui
from documents import ensure_documents_uploaded, send_document
from keyboards import contact_keyboard, faculty_keyboard, get_main_keyboard, nav_keyboard
from registry import RegistryError, registry
import rights
import screens
from secure import normalize_phone

log = logging.getLogger("profbot")

core = Router(name="core")        # команди й головне меню — найвищий пріоритет
main = Router(name="registration")

MAX_DOWNLOAD_SIZE = 19 * 1024 * 1024   # Telegram-бот може завантажити ≤20 МБ
MAX_FILES_PER_STAGE = 3
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DOC_KINDS = {
    "zayava_vstup": "Заява про вступ до ППОС ОНЕУ",
    "zayava_stypendia": "Заява про відрахування членських внесків зі стипендії",
    "zayava_vyhid": "Заява про вихід із ППОС ОНЕУ",
    "zayava_vidmina_stypendia": "Заява про відміну відрахування зі стипендії",
}


class Registration(StatesGroup):
    verify_contact = State()
    check_fio = State()
    check_faculty = State()
    check_group = State()
    waiting_for_fio = State()
    waiting_for_phone = State()
    waiting_for_email = State()
    waiting_for_faculty = State()
    waiting_for_group = State()
    waiting_for_form = State()
    waiting_for_study_type = State()
    waiting_for_doc1 = State()
    waiting_for_doc2 = State()


class ExitProcess(StatesGroup):
    waiting_for_exit_doc1 = State()
    waiting_for_exit_doc2 = State()


# ==========================================
# Головне меню
# ==========================================

async def send_main_menu(target: types.Message):
    if not screens.has_main_panel(target.chat.id):     # нижньої панелі ще немає або вона застаріла
        await target.answer("👋 <b>Головне меню ППОС ОНЕУ</b>\n\nОбери, що тебе цікавить:",
                            parse_mode="HTML", reply_markup=get_main_keyboard())
    await target.answer("👇 Навігація по розділах:", reply_markup=nav_keyboard())


async def send_authorized(target: types.Message):
    await target.answer("🎉 <b>Авторизацію успішно пройдено!</b>\n\nТвій профіль у профспілці активний.",
                        parse_mode="HTML", reply_markup=get_main_keyboard())
    await target.answer("👇 Навігація по розділах:", reply_markup=nav_keyboard())


@core.message(F.text == "📲 Головне меню")
@core.message(Command("menu"))
async def menu_from_text(message: types.Message, state: FSMContext):
    await state.clear()
    await send_main_menu(message)


@core.callback_query(F.data == "main_menu")
async def menu_from_button(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await send_main_menu(callback.message)


@core.message(Command("chatid"))
async def cmd_chatid(message: types.Message):
    """Допомога з налаштуванням: показує ID чату (для ADMIN_CHAT_ID тощо) і ваш Telegram ID."""
    await message.answer(f"ID цього чату: <code>{message.chat.id}</code>\nВаш Telegram ID: <code>{message.from_user.id}</code>",
                         parse_mode="HTML")


@core.message(Command("help"))
async def cmd_help(message: types.Message):
    await message.answer(texts.HELP_TEXT, parse_mode="HTML")


# ==========================================
# /start
# ==========================================

@core.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext, command: CommandObject):
    await state.clear()
    user_id = message.from_user.id

    if command.args == "dues" and db.is_member(user_id):     # повернення зі сторінки оплати monobank
        sub = db.current_subscription(user_id)
        if sub:
            await mono.sync_subscription(sub, dues_payment.notify_event)
        text, markup = await dues_payment.dues_screen(user_id)
        await message.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=ui.NO_PREVIEW)
        return

    student = db.get_student(user_id)
    member = bool(student and student["status"] in db.MEMBER_STATUSES)
    welcome_ids = []
    photos = [InputMediaPhoto(media=FSInputFile(config.BASE_DIR / f"welcome_images/welcome{i}.jpg")) for i in (1, 2, 3)]
    try:
        welcome_ids += [m.message_id for m in await message.answer_media_group(media=photos)]
    except Exception as e:
        log.warning("Вітальні фото: %s", e)
    sent = await message.answer(texts.welcome_text(), parse_mode="HTML", link_preview_options=ui.NO_PREVIEW,
                                reply_markup=get_main_keyboard() if member else None)
    screens.mark_welcome(message.chat.id, welcome_ids + [sent.message_id])   # щоденне прибирання його не чіпає

    if member:
        await message.answer("Ти вже з нами 💙 Скористайся меню нижче 👇")
        await message.answer("👇 Навігація по розділах:", reply_markup=nav_keyboard())
        return
    if student and student["status"] == "applied":
        if db.join_application_open(user_id):
            await message.answer("⏳ Твоя заява на вступ уже на розгляді. Ми повідомимо тебе про рішення тут.")
        else:
            await resume_join(message, state, student)
        return

    b = InlineKeyboardBuilder()
    b.button(text="Так, я вже є у профспілці ✅", callback_data="member_yes")
    b.button(text="Ні, я новий член ❌", callback_data="member_no")
    b.adjust(1)
    await message.answer("Підкажи, будь ласка, ти вже є діючим членом нашої профспілки?", reply_markup=b.as_markup())


async def resume_join(message: types.Message, state: FSMContext, s: dict):
    """Анкету заповнено, а підписану заяву ще не надіслано (або її повернули) — продовжити з кроку «надішли PDF».
    Очікування файлу бот тримає в пам'яті, і після перезапуску воно губиться; тож бланк — ще раз і чекаємо файл."""
    await message.answer("📎 Анкету ти вже заповнив(-ла), а підписаної заяви на вступ я ще не отримав. "
                         "Продовжимо з цього кроку — ось заява ще раз:")
    await _send_blank(message, "zayava_vstup", s, "📄 Заява на вступ (PDF) — перевірте дані та підпишіть КЕП:")
    if s.get("stipend_deduction"):
        await _send_blank(message, "zayava_stypendia", s,
                          "📄 Заява про відрахування членських внесків зі стипендії (PDF):")
    b = InlineKeyboardBuilder()
    b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
    await message.answer("Підпишіть заяву на вступ (PAdES-B-LTA) і надішліть мені підписаний PDF 📎",
                         reply_markup=b.as_markup())
    await state.set_data({})
    await state.set_state(Registration.waiting_for_doc1)


# ==========================================
# Перевірка існуючого члена за реєстром SPILKA
# ==========================================

@main.callback_query(F.data == "member_yes")
async def process_member_yes(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer(
        "Добре! Давай знайдемо тебе в реєстрі членів 🔍\n\n"
        "Найпростіше — поділитися номером телефону кнопкою нижче: так ми переконаємося, "
        "що це саме ти. Номер бачить лише профспілка.",
        reply_markup=contact_keyboard())
    await state.set_state(Registration.verify_contact)


@main.message(Registration.verify_contact, F.contact)
async def verify_by_contact(message: types.Message, state: FSMContext):
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer("Будь ласка, поділись саме своїм номером — кнопкою «📱 Поділитися номером».")
        return
    await message.answer("Шукаю тебе в реєстрі ППОС... ⏳", reply_markup=ReplyKeyboardRemove())
    try:
        found = await registry().find_member(tg_id=str(message.from_user.id), phone=contact.phone_number)
    except RegistryError as e:
        log.error("Пошук у реєстрі: %s", e)
        await message.answer("⚠️ Реєстр тимчасово недоступний. Спробуй, будь ласка, трохи пізніше (/start).")
        await state.clear()
        return
    if not found:
        await message.answer("За цим номером тебе в реєстрі не знайдено. Спробуймо за ПІБ.")
        await message.answer("Введіть ваше ПІБ (Прізвище Ім'я По батькові):")
        await state.set_state(Registration.check_fio)
        return
    await _on_found(message, state, found, verified=True, user=message.from_user)


@main.message(Registration.verify_contact, F.text)
async def verify_manual(message: types.Message, state: FSMContext):
    await message.answer("Введіть ваше ПІБ (Прізвище Ім'я По батькові):", reply_markup=ReplyKeyboardRemove())
    await state.set_state(Registration.check_fio)


@main.message(Registration.check_fio, F.text)
async def process_check_fio(message: types.Message, state: FSMContext):
    await state.update_data(c_fio=message.text.strip())
    await message.answer("Оберіть ваш факультет:", reply_markup=faculty_keyboard("chkfac_"))
    await state.set_state(Registration.check_faculty)


@main.callback_query(Registration.check_faculty, F.data.startswith("chkfac_"))
async def process_check_faculty(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(c_faculty=callback.data.removeprefix("chkfac_"))
    await callback.message.answer("Тепер введіть вашу навчальну групу (наприклад, 15/2М):")
    await state.set_state(Registration.check_group)


@main.message(Registration.check_group, F.text)
async def process_check_group(message: types.Message, state: FSMContext):
    data = await state.get_data()
    await message.answer("Шукаю вас у реєстрі ППОС... ⏳")
    try:
        found = await registry().find_member(tg_id=str(message.from_user.id), name=data.get("c_fio"),
                                             faculty=data.get("c_faculty"), group=message.text.strip())
    except RegistryError as e:
        log.error("Пошук у реєстрі: %s", e)
        await message.answer("⚠️ Реєстр тимчасово недоступний. Спробуйте, будь ласка, пізніше (/start).")
        await state.clear()
        return
    if found:
        await state.update_data(c_group=message.text.strip())
        await _on_found(message, state, found, verified=found.get("match") == "tg", user=message.from_user)
        return
    b = InlineKeyboardBuilder()
    b.button(text="Так, бажаю зареєструватися 📝", callback_data="offer_reg_yes")
    b.button(text="Ні, дякую ❌", callback_data="offer_reg_no")
    b.adjust(1)
    await message.answer("❌ Тебе немає в реєстрі або дані введено не зовсім коректно.\n\n"
                         "Бажаєш пройти реєстрацію з нуля?", reply_markup=b.as_markup())
    await state.update_data(saved_fio=data.get("c_fio"))


async def _on_found(message: types.Message, state: FSMContext, found: dict, verified: bool, user: types.User):
    user_id = user.id
    status = found.get("status")
    if status == "applied":
        await message.answer("⏳ Твоя заява на вступ уже є в реєстрі й очікує рішення.")
        await state.clear()
        return
    if status in ("left", "rejected"):
        b = InlineKeyboardBuilder()
        b.button(text="Так, хочу вступити знову 📝", callback_data="member_no")
        await message.answer("За реєстром ти зараз не є членом ППОС ОНЕУ. Бажаєш вступити знову?",
                             reply_markup=b.as_markup())
        await state.clear()
        return

    if verified:
        # збіг за Telegram або підтвердженим номером — прив'язуємо одразу
        if found.get("match") != "tg":
            await sync_worker.perform(message.bot, "bind_tg", {"member_id": found["member_id"],
                                                              "user_id": str(user_id), "actor": "profBOT: номер"})
        db.add_student(user_id, found.get("fio", ""), found.get("group", ""), found.get("phone", ""),
                       found.get("email", ""), found.get("faculty", ""), found.get("form", ""),
                       found.get("study_type", ""), status="member", member_id=found["member_id"])
        await state.clear()
        await send_authorized(message)
        return

    # збіг лише за ПІБ/групою — підтверджує профбюро (щоб ніхто не «привласнив» чужий запис)
    data = await state.get_data()
    db.set_kv(f"link:{user_id}", json.dumps({
        "member_id": found["member_id"], "fio": data.get("c_fio", ""), "faculty": found.get("faculty") or data.get("c_faculty", ""),
        "group": found.get("group") or data.get("c_group", ""), "form": found.get("form", ""),
        "study_type": found.get("study_type", ""),
    }, ensure_ascii=False))
    b = InlineKeyboardBuilder()
    b.button(text="✅ Це він(вона)", callback_data=f"link_ok_{user_id}")
    b.button(text="❌ Ні", callback_data=f"link_no_{user_id}")
    b.adjust(2)
    username = f"@{user.username}" if user.username else "без нікнейму"
    await message.bot.send_message(
        config.faculty_chat(found.get("faculty") or data.get("c_faculty", "")),
        f"🔗 <b>Запит на прив'язку Telegram до запису реєстру</b>\n\n"
        f"ПІБ (введено): {ui.esc(data.get('c_fio'))}\nФакультет: {ui.esc(found.get('faculty'))}\n"
        f"Група: {ui.esc(found.get('group') or data.get('c_group'))}\nTelegram: {ui.esc(username)}\n\n"
        "Підтвердіть, якщо знаєте, що це саме ця людина.",
        parse_mode="HTML", reply_markup=b.as_markup())
    await message.answer("✅ Знайшли запис у реєстрі! Профбюро твого факультету підтвердить, що це ти, — "
                         "і меню відкриється автоматично.\n\nПорада: наступного разу натисни "
                         "«📱 Поділитися номером» — тоді підтвердження відбувається миттєво.")
    await state.clear()


@main.callback_query(F.data.startswith("link_ok_") | F.data.startswith("link_no_"))
async def link_decide(callback: types.CallbackQuery):
    if not ui.from_admin_chat(callback):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    ok = callback.data.startswith("link_ok_")
    user_id = callback.data.rsplit("_", 1)[1]
    raw = db.get_kv(f"link:{user_id}")
    if not raw:
        await callback.answer("Запит уже розглянуто", show_alert=True)
        return
    db.set_kv(f"link:{user_id}", "")
    info = json.loads(raw)
    admin = callback.from_user.full_name
    await callback.answer("Готово")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if ok:
        await sync_worker.perform(callback.bot, "bind_tg", {"member_id": info["member_id"], "user_id": user_id,
                                                           "actor": f"profBOT: підтвердив(ла) {admin}"})
        db.add_student(user_id, info["fio"], info["group"], "", "", info["faculty"], info["form"],
                       info["study_type"], status="member", member_id=info["member_id"])
        await callback.message.answer(f"✅ Прив'язку підтверджено ({ui.esc(admin)})")
        await callback.bot.send_message(int(user_id), "✅ Профбюро підтвердило твоє членство!",
                                        reply_markup=get_main_keyboard())
        await callback.bot.send_message(int(user_id), "👇 Навігація по розділах:", reply_markup=nav_keyboard())
    else:
        await callback.message.answer(f"❌ Прив'язку відхилено ({ui.esc(admin)})")
        contact = config.FACULTY_CONTACTS.get(info.get("faculty"), "профбюро свого факультету")
        await callback.bot.send_message(int(user_id), f"❌ Не вдалося підтвердити членство. Звернись, будь ласка, до {contact}.")


# ==========================================
# Реєстрація нового члена
# ==========================================

@main.callback_query(F.data == "member_no")
async def process_member_no(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await callback.message.answer("Чудово! Тоді давай пройдемо швидку реєстрацію. 📋")
    await callback.message.answer("Крок 1: Введіть ваше ПІБ (Прізвище Ім'я По батькові):")
    await state.set_state(Registration.waiting_for_fio)


@main.callback_query(F.data == "offer_reg_yes")
async def process_offer_reg_yes(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    fio = (await state.get_data()).get("saved_fio")
    await callback.message.answer("Чудово! Починаємо реєстрацію. 🚀")
    if fio:
        await callback.message.answer(f"Ваше ПІБ я вже переніс: <b>{ui.esc(fio)}</b>", parse_mode="HTML")
        await state.update_data(fio=fio)
        await _ask_phone(callback.message, state)
    else:
        await callback.message.answer("Крок 1: Введіть ваше ПІБ (Прізвище Ім'я По батькові):")
        await state.set_state(Registration.waiting_for_fio)


@main.callback_query(F.data == "offer_reg_no")
async def process_offer_reg_no(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("Добре, без проблем! Гарного вам дня! 👋")
    await state.clear()


@main.message(Registration.waiting_for_fio, F.text)
async def process_reg_fio(message: types.Message, state: FSMContext):
    fio = " ".join(message.text.split())
    if len(fio.split()) < 2:
        await message.answer("Будь ласка, введіть щонайменше прізвище та ім'я.")
        return
    await state.update_data(fio=fio)
    await _ask_phone(message, state)


async def _ask_phone(message: types.Message, state: FSMContext):
    await message.answer("Крок 2: Поділіться номером телефону кнопкою нижче або введіть його вручну:",
                         reply_markup=contact_keyboard("✍️ Введу вручну"))
    await state.set_state(Registration.waiting_for_phone)


@main.message(Registration.waiting_for_phone, F.contact | F.text)
async def process_reg_phone(message: types.Message, state: FSMContext):
    if message.contact:
        if message.contact.user_id != message.from_user.id:
            await message.answer("Будь ласка, поділіться саме своїм номером.")
            return
        phone, verified = normalize_phone(message.contact.phone_number), True
    else:
        if message.text == "✍️ Введу вручну":
            await message.answer("Введіть номер телефону (наприклад, +380671234567):", reply_markup=ReplyKeyboardRemove())
            return
        phone, verified = normalize_phone(message.text), False
    if len(phone) < 11:
        await message.answer("Схоже, номер неповний. Введіть, будь ласка, у форматі +380XXXXXXXXX.")
        return
    await state.update_data(phone=phone, phone_verified=verified)
    await message.answer("Крок 3: Введіть вашу електронну пошту:", reply_markup=ReplyKeyboardRemove())
    await state.set_state(Registration.waiting_for_email)


@main.message(Registration.waiting_for_email, F.text)
async def process_reg_email(message: types.Message, state: FSMContext):
    email = message.text.strip()
    if not EMAIL_RE.match(email):
        await message.answer("Схоже, адреса некоректна. Введіть, будь ласка, e-mail ще раз:")
        return
    await state.update_data(email=email)
    await message.answer("Крок 4: Оберіть ваш факультет:", reply_markup=faculty_keyboard("fac_"))
    await state.set_state(Registration.waiting_for_faculty)


@main.callback_query(Registration.waiting_for_faculty, F.data.startswith("fac_"))
async def process_reg_faculty(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(faculty=callback.data.removeprefix("fac_"))
    await callback.message.answer("Крок 5: Вкажіть вашу навчальну групу (наприклад: 15/1М):")
    await state.set_state(Registration.waiting_for_group)


@main.message(Registration.waiting_for_group, F.text)
async def process_reg_group(message: types.Message, state: FSMContext):
    await state.update_data(group=message.text.strip())
    b = InlineKeyboardBuilder()
    b.button(text="Бюджет 🎓", callback_data="form_budget")
    b.button(text="Контракт 💼", callback_data="form_contract")
    b.adjust(2)
    await message.answer("Крок 6: Оберіть форму фінансування навчання:", reply_markup=b.as_markup())
    await state.set_state(Registration.waiting_for_form)


@main.callback_query(Registration.waiting_for_form, F.data.startswith("form_"))
async def process_reg_form(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(form="Бюджет" if callback.data == "form_budget" else "Контракт")
    b = InlineKeyboardBuilder()
    b.button(text="Очна 📚", callback_data="study_ochna")
    b.button(text="Заочна 📖", callback_data="study_zaochna")
    b.adjust(2)
    await callback.message.answer("Крок 7: Оберіть форму навчання:", reply_markup=b.as_markup())
    await state.set_state(Registration.waiting_for_study_type)


async def send_signing_instructions(message: types.Message):
    """Коротка інструкція (PAdES-B-LTA через id.gov.ua/sign чи czo.gov.ua/sign) з кнопками; докладна з картинками — кнопкою."""
    import links
    await links.send_kep_help(message, back=None)


async def _send_blank(message: types.Message, kind: str, s: dict, caption: str) -> bool:
    """Заява за офіційним бланком (Інструкція з діловодства) у PDF: SPILKA або локальний знімок бланка.
    PDF формується в пам'яті й одразу йде в Telegram — на диску персональні дані не лишаються."""
    try:
        pdf, filename = await registry().blank_pdf(kind, s)
    except RegistryError as e:
        logging.error("Заява %s не сформована: %s", kind, e)
        await message.answer("⚠️ Не вдалося сформувати заяву. Спробуйте трохи пізніше або зверніться до профбюро "
                             "свого факультету.")
        return False
    await message.answer(caption)
    await message.answer_document(BufferedInputFile(pdf, filename=filename))
    return True


def _budget_with_deduction(form: str) -> bool:
    return form == "Бюджет" and config.STIPEND_DEDUCTION_DOCS


@main.callback_query(Registration.waiting_for_study_type, F.data.startswith("study_"))
async def process_study_type(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    study_type = {"study_ochna": "Очна", "study_zaochna": "Заочна"}.get(callback.data, "Очна")
    await state.update_data(study_type=study_type)
    d = await state.get_data()
    user_id = callback.from_user.id
    msg = callback.message

    # Номер уже є в реєстрі як член?
    try:
        existing = await registry().find_member(tg_id=str(user_id), phone=d["phone"])
    except RegistryError:
        existing = None
    if existing and existing.get("status") == "member":
        if d.get("phone_verified") or existing.get("match") == "tg":
            await _on_found(msg, state, existing, verified=True, user=callback.from_user)
        else:
            await msg.answer("ℹ️ Цей номер уже є в реєстрі членів ППОС ОНЕУ. Щоб підтвердити, що це ти, "
                             "натисни /start → «Так, я вже є у профспілці» і поділись номером кнопкою.")
            await state.clear()
        return

    await msg.answer("Зберігаю дані в реєстр ППОС ОНЕУ... ⏳")
    stipend = _budget_with_deduction(d["form"])
    db.add_student(user_id, d["fio"], d["group"], d["phone"], d["email"], d["faculty"], d["form"], study_type,
                   status="applied", stipend_deduction=stipend)
    done = await sync_worker.perform(callback.bot, "upsert_member", {"user_id": str(user_id), "status": "applied"})
    await msg.answer(f"🎉 Дякую! Дані збережено{'' if done else ' (реєстр оновиться трохи згодом)'}. "
                     f"Факультет: {ui.esc(d['faculty'])}.")
    await sheets.append(f"Кадри — {d['faculty']}", [user_id, d["fio"], d["phone"], d["email"], d["group"], d["form"],
                                                   d["faculty"], study_type, "На розгляді", sheets.today(), "", "", ""])

    for key, caption in (("statut_pponu", "📜 Статут ППОНУ"), ("polozhennya_ppos", "📜 Положення про ППОС ОНЕУ")):
        try:
            await send_document(callback.bot, user_id, key, caption=caption)
        except Exception as e:  # noqa: BLE001 — документ для ознайомлення не має зривати реєстрацію
            logging.error("Не вдалося надіслати %s: %s", key, e)

    s = db.get_student(user_id)
    await _send_blank(msg, "zayava_vstup", s, "📄 Ось заповнена заява на вступ (PDF) — перевірте дані та підпишіть КЕП:")
    if stipend:
        await _send_blank(msg, "zayava_stypendia", s,
                          "📄 А також заява про відрахування членських внесків зі стипендії (PDF):")
    await msg.answer("📋 Перед підписанням документів, будь ласка, ознайомтесь з інструкцією нижче:")
    await send_signing_instructions(msg)
    await msg.answer("Тепер підпишіть заяву на вступ (PAdES-B-LTA) і надішліть мені підписаний PDF 📎\n"
                     "Надсилайте документи в тій послідовності, яку дав бот. Дякую за розуміння!")
    await state.set_state(Registration.waiting_for_doc1)


# ==========================================
# Прийом підписаних документів
# ==========================================

def _done_kb(cb: str, skip: str | None = None):
    b = InlineKeyboardBuilder()
    b.button(text="✅ Готово, це всі документи", callback_data=cb)
    if skip:
        b.button(text="⏭ Пропустити (утримань не було)", callback_data=skip)
    b.adjust(1)
    return b.as_markup()


def _file_info(message: types.Message, kind: str) -> dict | None:
    if message.photo:
        p = message.photo[-1]
        return {"file_id": p.file_id, "is_photo": True, "name": f"{kind}.jpg", "mime": "image/jpeg",
                "size": p.file_size, "kind": kind}
    d = message.document
    return {"file_id": d.file_id, "is_photo": False, "name": d.file_name or f"{kind}.pdf",
            "mime": d.mime_type or "application/octet-stream", "size": d.file_size, "kind": kind}


# Підписані файли приймаються лише у форматі PAdES-B-LTA (архівне зберігання). Заяву на вступ перевіряє SPILKA
# (application_submit); заяви на вихід і про стипендію — тут, одразу під час надсилання (op kep_check).
ARCHIVE_CHECK_KINDS = {"zayava_vyhid", "zayava_vidmina_stypendia"}


async def _archive_format_ok(message: types.Message, info: dict) -> bool:
    try:
        content = await sync_worker._download(message.bot, info["file_id"])
        res = await registry().kep_check(info["name"], content)
    except Exception as e:  # noqa: BLE001 — SPILKA недоступний: формат перевірить профбюро
        log.warning("Перевірка формату підпису: %s", e)
        return True
    if res.get("problem"):
        b = InlineKeyboardBuilder()
        b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
        await message.answer(f"⚠️ Файл «{ui.esc(info['name'])}» не прийнято: {ui.esc(res['problem'])}.\n\n"
                             "Підпиши заяву ще раз і надішли підписаний PDF 📎", parse_mode="HTML",
                             reply_markup=b.as_markup())
        return False
    return True


async def _collect(message: types.Message, state: FSMContext, key: str, kind: str, done_cb: str, skip: str | None = None):
    data = await state.get_data()
    files = data.get(key, [])
    if len(files) >= MAX_FILES_PER_STAGE:
        await message.answer(f"⚠️ Максимум {MAX_FILES_PER_STAGE} файлів на цьому кроці. Натисніть «✅ Готово».")
        return
    info = _file_info(message, kind)
    if info["size"] and info["size"] > MAX_DOWNLOAD_SIZE:
        await message.answer("⚠️ Файл завеликий (більше 19 МБ). Стисніть архів або надішліть PDF/фото меншого розміру.")
        return
    if kind in ARCHIVE_CHECK_KINDS and not info["is_photo"] and not await _archive_format_ok(message, info):
        return
    files.append(info)
    await state.update_data(**{key: files})
    await message.answer(f"📎 Файл отримано ({len(files)}/{MAX_FILES_PER_STAGE}). Можна надіслати ще "
                         "(zip-архів теж підійде) або натисніть «✅ Готово».", reply_markup=_done_kb(done_cb, skip))


@main.message(Registration.waiting_for_doc1, F.photo | F.document)
async def process_doc1(message: types.Message, state: FSMContext):
    await _collect(message, state, "doc1_files", "zayava_vstup", "doc1_done")


@main.callback_query(F.data == "doc1_done", Registration.waiting_for_doc1)
async def doc1_done(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if not (await state.get_data()).get("doc1_files"):
        await callback.message.answer("⚠️ Спершу надішліть документ 📎")
        return
    s = db.get_student(callback.from_user.id) or {}
    if s.get("stipend_deduction"):
        await callback.message.answer("Дякую! Тепер підпишіть та надішліть заяву про відрахування внесків зі стипендії 📎")
        await state.set_state(Registration.waiting_for_doc2)
    else:
        await finalize_application(callback, state, "join")


@main.message(Registration.waiting_for_doc2, F.photo | F.document)
async def process_doc2(message: types.Message, state: FSMContext):
    await _collect(message, state, "doc2_files", "zayava_stypendia", "doc2_done")


@main.callback_query(F.data == "doc2_done", Registration.waiting_for_doc2)
async def doc2_done(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if not (await state.get_data()).get("doc2_files"):
        await callback.message.answer("⚠️ Спершу надішліть документ 📎")
        return
    await finalize_application(callback, state, "join")


async def _send_files_to_admins(bot: Bot, chat_id: int, files: list[dict], caption: str, markup):
    first, rest = files[0], files[1:]
    if first["is_photo"]:
        await bot.send_photo(chat_id, first["file_id"], caption=caption, parse_mode="HTML", reply_markup=markup)
    else:
        await bot.send_document(chat_id, first["file_id"], caption=caption, parse_mode="HTML", reply_markup=markup)
    for f in rest:
        if f["is_photo"]:
            await bot.send_photo(chat_id, f["file_id"])
        else:
            await bot.send_document(chat_id, f["file_id"])


async def finalize_application(callback: types.CallbackQuery, state: FSMContext, kind: str):
    data = await state.get_data()
    user_id = callback.from_user.id
    s = db.get_student(user_id)
    if kind == "join":
        files = data.get("doc1_files", []) + data.get("doc2_files", [])
        title = "📥 <b>Нова заявка на вступ</b>"
    else:
        files = data.get("exit_doc1_files", []) + data.get("exit_doc2_files", [])
        title = "📤 <b>Заявка на ВИХІД з профспілки</b>"
    if not files or not s:
        await callback.message.answer("⚠️ Немає жодного завантаженого файлу. Спробуйте ще раз.")
        return
    if kind == "join" and getattr(registry(), "reviews", False):
        if await submit_to_spilka(callback.bot, user_id, files, callback.message):
            await state.clear()
        return
    app_id = db.create_application(user_id, kind, files)
    b = InlineKeyboardBuilder()
    b.button(text="✅ Прийняти" if kind == "join" else "✅ Прийняти вихід", callback_data=f"app_ok_{app_id}")
    b.button(text="❌ Повернути на доопрацювання", callback_data=f"app_no_{app_id}")
    b.adjust(1)
    caption = (f"{title}\n\nПІБ: {ui.esc(s['fio'])}\nФакультет: {ui.esc(s['faculty'])}\nГрупа: {ui.esc(s['group'])}\n"
               f"Форма: {ui.esc(s['form'])}\nНавчання: {ui.esc(s['study_type'])}\nФайлів: {len(files)}")
    await _send_files_to_admins(callback.bot, config.faculty_chat(s["faculty"]), files, caption, b.as_markup())
    await callback.message.answer("✅ Ваші документи надіслано на розгляд. Очікуйте на рішення."
                                  if kind == "join" else "✅ Документи на вихід надіслано на розгляд.")
    await state.clear()


# ==========================================
# Заява на вступ через SPILKA: ШІ-агент → профком у Strike → протокол
# ==========================================

_FSM: dict = {}          # сховище станів диспетчера (щоб повернути заявника до кроку «надішли документ»)
NO_KEP_HINTS = ("КЕП) не знайдено", "без самого документа", "алгоритм гешування")


async def submit_to_spilka(bot: Bot, user_id: int, files: list[dict], msg: types.Message, allow_unsigned: bool = False,
                           app_id: int | None = None) -> bool:
    s = db.get_student(user_id) or {}
    if not s.get("member_id"):
        await sync_worker.perform(bot, "upsert_member", {"user_id": str(user_id), "status": "applied"})
        s = db.get_student(user_id) or {}
    if not s.get("member_id"):
        await msg.answer("⚠️ Реєстр ППОС тимчасово недоступний. Спробуй натиснути «✅ Готово» ще раз за кілька хвилин.")
        return False
    payload = []
    try:
        for f in files:
            payload.append({"kind": f["kind"], "filename": f["name"], "mime": f["mime"],
                            "content": await sync_worker._download(bot, f["file_id"])})
    except Exception as e:  # noqa: BLE001 — Telegram не віддав файл
        log.error("Заява %s: файл не завантажено з Telegram: %s", user_id, e)
        await msg.answer("⚠️ Не вдалося отримати файл із Telegram. Надішли його ще раз 📎")
        return False
    try:
        res = await registry().submit_application(s["member_id"], str(user_id), payload, allow_unsigned)
    except RegistryError as e:
        log.error("Заява %s → SPILKA: %s", user_id, e)
        await msg.answer("⚠️ Не вдалося передати заяву на перевірку. Спробуй натиснути «✅ Готово» ще раз за кілька "
                         "хвилин або звернись до профбюро свого факультету.")
        return False
    app_id = app_id or db.create_application(user_id, "join", files)
    db.set_application_spilka(app_id, int(res["application_id"]), res.get("status") or "checking")
    await msg.answer("📨 Заяву отримано! ШІ-агент ППОС перевіряє електронний підпис і ПІБ — це займе до кількох "
                     "хвилин. Я напишу, щойно буде результат 🙌")
    asyncio.create_task(_check_soon(bot))
    return True


async def _check_soon(bot: Bot):
    for delay in (15, 45, 120):
        await asyncio.sleep(delay)
        try:
            await check_spilka_applications(bot)
            await check_spilka_review_queue(bot)
        except Exception as e:  # noqa: BLE001
            log.warning("Стан заяв SPILKA: %s", e)


def _protocol(st: dict) -> str:
    p = st.get("protocol") or {}
    if not p.get("number"):
        return ""
    d = p.get("date") or ""
    return f" (протокол № {p['number']}" + (f" від {d[8:10]}.{d[5:7]}.{d[0:4]}" if len(d) >= 10 else "") + ")"


TG_REVIEW = "Telegram-група розгляду заяв: "


def _decider(st: dict) -> str:
    """Хто вирішив: ім'я адміністратора Telegram-групи (екстрений режим) або «SPILKA» (профком у Strike)."""
    by = st.get("decided_by") or ""
    return by[len(TG_REVIEW):] if by.startswith(TG_REVIEW) else "SPILKA"


async def _notify_application(bot: Bot, app: dict, st: dict) -> None:
    uid = int(app["user_id"])
    s = db.get_student(uid) or {}
    status = st.get("status")
    contact = config.FACULTY_CONTACTS.get(s.get("faculty"), "профбюро свого факультету")
    if status == "needs_fix" and st.get("returned"):
        # екстрений режим: Telegram-група розгляду заяв повернула заяву (як «❌ Повернути на доопрацювання» раніше)
        reason = "; ".join(st.get("problems") or []) or "документ, найімовірніше, підписано некоректно"
        b = InlineKeyboardBuilder()
        b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
        await bot.send_message(uid, f"❌ <b>Заяву повернуто на доопрацювання</b>: {ui.esc(reason)}.\n\n"
                                    f"Будь ласка, звернись до {ui.esc(contact)}, а потім надішли підписаний документ "
                                    "ще раз тут, у цьому чаті 📎", parse_mode="HTML", reply_markup=b.as_markup())
        storage = _FSM.get("storage")
        if storage is not None:
            key = StorageKey(bot_id=bot.id, chat_id=uid, user_id=uid)
            await storage.set_data(key, {})
            await storage.set_state(key, Registration.waiting_for_doc1)
        await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, uid, {9: "Повернуто", 13: _decider(st)})
    elif status == "needs_fix":
        problems = "\n".join(f"• {ui.esc(p)}" for p in (st.get("problems") or [])[:6]) or "• підпис не підтверджено"
        b = InlineKeyboardBuilder()
        b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
        if all(any(h in p for h in NO_KEP_HINTS) for p in st.get("problems") or ["КЕП) не знайдено"]):
            b.button(text="🖊 Немає КЕП — підпишу власноруч", callback_data=f"app_unsigned_{app['id']}")
        b.adjust(1)
        await bot.send_message(uid, "⚠️ <b>Заяву не прийнято до розгляду</b> — ШІ-агент ППОС знайшов проблеми:\n"
                                    f"{problems}\n\nПідпиши заяву КЕП і надішли підписаний файл сюди ще раз 📎",
                               parse_mode="HTML", reply_markup=b.as_markup())
        storage = _FSM.get("storage")
        if storage is not None:
            key = StorageKey(bot_id=bot.id, chat_id=uid, user_id=uid)
            await storage.set_data(key, {})
            await storage.set_state(key, Registration.waiting_for_doc1)
        await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, uid, {9: "Повернуто (ШІ-перевірка)"})
    elif status == "registered":
        extra = ""
        if any("без КЕП" in w for w in st.get("warnings") or []):
            extra = f"\n\n🖊 Не забудь передати оригінал заяви з власноручним підписом до {ui.esc(contact)}."
        await bot.send_message(uid, f"📝 Заяву зареєстровано за № {ui.esc(st.get('reg_number') or '—')}"
                                    + (f" від {st['reg_date'][8:10]}.{st['reg_date'][5:7]}.{st['reg_date'][0:4]}" if st.get("reg_date") else "")
                                    + (". Її передано на розгляд профбюро — рішення надійде найближчим часом, я повідомлю 🙌"
                                       if st.get("review_channel") == "telegram" else
                                       ". Її передано на розгляд профспілкового комітету — рішення ухвалять на засіданні, "
                                       "я повідомлю 🙌") + extra, parse_mode="HTML")
    elif status == "delegated":
        await bot.send_message(uid, f"📨 Заяву передано на розгляд: {ui.esc(st.get('unit_name') or 'профбюро факультету')}.")
    elif status == "considered":
        await bot.send_message(uid, "🗳 Твою заяву розглянули на засіданні. Щойно протокол підпишуть — повідомлю рішення.")
    elif status == "approved":
        db.set_student_status(uid, "member")
        await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, uid, {9: "Схвалено", 13: _decider(st)})
        await bot.send_message(uid, f"🎉 <b>Вітаємо!</b> Тебе прийнято до ППОС ОНЕУ{ui.esc(_protocol(st))}.",
                               parse_mode="HTML")
        await _welcome_new_member(bot, uid)
    elif status == "rejected":
        db.set_student_status(uid, "rejected")
        await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, uid, {9: "Відмовлено", 13: "SPILKA"})
        await bot.send_message(uid, f"❌ На жаль, у прийнятті до Профспілки відмовлено{ui.esc(_protocol(st))}. "
                                    f"Якщо маєш питання — звернись до {ui.esc(contact)}.", parse_mode="HTML")


async def check_spilka_applications(bot: Bot) -> int:
    """Опитування SPILKA: зміни стану заяв → повідомлення заявникам. Повертає кількість змін."""
    if not getattr(registry(), "reviews", False):
        return 0
    n = 0
    for app in db.spilka_applications_open():
        s = db.get_student(app["user_id"]) or {}
        if not s.get("member_id"):
            continue
        try:
            st = await registry().application_status(app["spilka_id"], s["member_id"])
        except RegistryError as e:
            log.warning("Стан заяви %s: %s", app["spilka_id"], e)
            continue
        status = st.get("status") or ""
        if status == app.get("spilka_status"):
            continue
        db.set_application_spilka(app["id"], None, status)
        if status not in ("checking", "needs_decision", "superseded"):
            await _notify_application(bot, app, st)
        n += 1
    return n


@main.callback_query(F.data.startswith("app_unsigned_"))
async def application_unsigned(callback: types.CallbackQuery, state: FSMContext):
    """Немає КЕП: та сама заява реєструється з позначкою «без КЕП», оригінал із підписом — у профбюро."""
    await callback.answer()
    app = db.get_application(int(callback.data.rsplit("_", 1)[1]))
    if not app or str(app["user_id"]) != str(callback.from_user.id) or app.get("spilka_status") != "needs_fix":
        await callback.message.answer("Цю заяву вже опрацьовано.")
        return
    s = db.get_student(callback.from_user.id) or {}
    contact = config.FACULTY_CONTACTS.get(s.get("faculty"), "профбюро свого факультету")
    await callback.message.answer(f"🖊 Добре. Роздрукуй заяву, підпиши власноруч і передай оригінал до {ui.esc(contact)}. "
                                  "Надіслану заяву зареєструють із позначкою «без КЕП», а профком розгляне її разом "
                                  "з оригіналом.", parse_mode="HTML")
    if await submit_to_spilka(callback.bot, callback.from_user.id, app["files"], callback.message, allow_unsigned=True):
        db.set_application_spilka(app["id"], None, "superseded")
        await state.clear()


# ==========================================
# Екстрений режим SPILKA: заяви розглядає Telegram-група (як до Strike)
# ==========================================

_review_lock = asyncio.Lock()
CAPTION_MAX = 1000          # підпис до файлу в Telegram — до 1024 символів


def _review_caption(it: dict) -> str:
    rd = it.get("reg_date") or ""
    head = ("📥 <b>Нова заявка на вступ</b>\n\n"
            f"ПІБ: {ui.esc(it.get('fio') or it.get('name') or '—')}\nФакультет: {ui.esc(it.get('faculty') or '—')}\n"
            f"Група: {ui.esc(it.get('group') or '—')}\nФорма: {ui.esc(it.get('form') or '—')}\n"
            f"Навчання: {ui.esc(it.get('study_type') or '—')}\nФайлів: {len(it.get('files') or [])}\n"
            f"Реєстрація: № {ui.esc(it.get('reg_number') or '—')}"
            + (f" від {rd[8:10]}.{rd[5:7]}.{rd[0:4]}" if len(rd) >= 10 else ""))
    if it.get("unsigned"):
        head += "\n🖊 <b>Без КЕП</b> — оригінал із власноручним підписом подається до профбюро"
    out = head + "\n\n🤖 <b>Перевірка ШІ-агента SPILKA:</b>"
    for line in it.get("check") or []:
        add = f"\n{ui.esc(line)}"
        if len(out) + len(add) > CAPTION_MAX - 2:
            return out + "\n…"
        out += add
    return out


async def check_spilka_review_queue(bot: Bot) -> int:
    """Екстрений режим (перемикач Голови в SPILKA): зареєстровані заяви з файлами → Telegram-група розгляду заяв
    профбюро факультету (або адмін-група) з кнопками «✅ Прийняти» / «❌ Повернути на доопрацювання»."""
    if not getattr(registry(), "reviews", False):
        return 0
    async with _review_lock:                 # опитування за розкладом і після подання не дублюють повідомлення
        try:
            res = await registry().review_queue()
        except RegistryError as e:
            log.warning("Черга Telegram-групи SPILKA: %s", e)
            return 0
        n = 0
        for it in res.get("items") or []:
            aid, files = int(it["application_id"]), it.get("files") or []
            chat = config.faculty_chat(it.get("faculty") or "")
            if not chat or not files:
                log.error("Заява SPILKA %s: немає групи розгляду або файлів", aid)
                continue
            b = InlineKeyboardBuilder()
            b.button(text="✅ Прийняти", callback_data=f"sapp_ok_{aid}")
            b.button(text="❌ Повернути на доопрацювання", callback_data=f"sapp_no_{aid}")
            b.adjust(1)
            try:
                first, rest = files[0], files[1:]
                await bot.send_document(chat, BufferedInputFile(first["content"], filename=first["name"]),
                                        caption=_review_caption(it), parse_mode="HTML", reply_markup=b.as_markup())
                for f in rest:
                    await bot.send_document(chat, BufferedInputFile(f["content"], filename=f["name"]))
            except Exception as e:  # noqa: BLE001 — Telegram недоступний: спробуємо наступного разу
                log.error("Заява SPILKA %s → Telegram-група %s: %s", aid, chat, e)
                continue
            try:
                await registry().review_posted(aid, chat)
            except RegistryError as e:
                log.warning("Заява SPILKA %s: позначку «надіслано в групу» не збережено: %s", aid, e)
            n += 1
        return n


@main.callback_query(F.data.startswith("sapp_ok_") | F.data.startswith("sapp_no_"))
async def decide_spilka_application(callback: types.CallbackQuery):
    """Рішення Telegram-групи в екстреному режимі: SPILKA змінює статус у реєстрі, бот повідомляє заявника."""
    if not ui.from_admin_chat(callback):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    approve = callback.data.startswith("sapp_ok_")
    aid = int(callback.data.rsplit("_", 1)[1])
    admin = callback.from_user.full_name
    try:
        await registry().review_decide(aid, "approved" if approve else "returned", admin)
    except RegistryError as e:
        why = str(e).split(": ", 1)[-1]
        await callback.answer(f"⚠️ {why}"[:190], show_alert=True)
        if "розглянуто" in why or "вимкнено" in why:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:  # noqa: BLE001
                pass
            if "вимкнено" in why:
                await callback.message.answer("ℹ️ Екстрений режим вимкнено — цю заяву розгляне профком у Strike.")
        return
    await callback.answer("Прийнято!" if approve else "Повернуто")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await callback.message.answer(
        f"✅ Заявку прийнято ({ui.esc(admin)}). У реєстрі SPILKA — «член», заява й файли — в архіві."
        if approve else f"↩️ Заявку повернуто на доопрацювання ({ui.esc(admin)}). Заявник отримав пояснення.")
    try:
        await check_spilka_applications(callback.bot)        # заявник дізнається одразу
    except Exception as e:  # noqa: BLE001
        log.warning("Стан заяв SPILKA: %s", e)


# ==========================================
# Рішення профбюро: прийняти / повернути
# ==========================================

@main.callback_query(F.data.startswith("app_ok_") | F.data.startswith("app_no_"))
async def decide_application(callback: types.CallbackQuery, fsm_storage: BaseStorage):
    if not ui.from_admin_chat(callback):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    approve = callback.data.startswith("app_ok_")
    app_id = int(callback.data.rsplit("_", 1)[1])
    admin = callback.from_user.full_name
    if not db.decide_application(app_id, "approved" if approve else "returned", admin):
        await callback.answer("Цю заявку вже розглянуто", show_alert=True)
        return
    await callback.answer("Прийнято!" if approve else "Повернуто")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    app = db.get_application(app_id)
    user_id = app["user_id"]
    s = db.get_student(user_id) or {}
    bot = callback.bot

    if not approve:
        await callback.message.answer(f"↩️ Заявку повернуто на доопрацювання ({ui.esc(admin)})")
        if app["kind"] == "join":
            await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, user_id, {9: "Повернуто", 13: admin})
        contact = config.FACULTY_CONTACTS.get(s.get("faculty"), "профбюро свого факультету")
        await bot.send_message(int(user_id), "❌ Документ, найімовірніше, підписано некоректно.\n\n"
                                             f"Будь ласка, зверніться до {contact}, а потім надішліть підписаний "
                                             "документ ще раз тут, у цьому чаті 📎")
        key = StorageKey(bot_id=bot.id, chat_id=int(user_id), user_id=int(user_id))
        await fsm_storage.set_data(key, {})
        await fsm_storage.set_state(key, Registration.waiting_for_doc1 if app["kind"] == "join"
                                    else ExitProcess.waiting_for_exit_doc1)
        return

    meta = {"application_id": app_id, "decided_by": admin, "source": "profBOT"}
    if app["kind"] == "join":
        db.set_student_status(user_id, "member")
        await sync_worker.perform(bot, "set_status", {"user_id": user_id, "status": "member", "actor": admin,
                                                      "note": f"заяву прийнято через profBOT (№{app_id})"})
        stored = 0
        for f in app["files"]:
            ok = await sync_worker.perform(bot, "add_document", {
                "user_id": user_id, "kind": f["kind"], "title": DOC_KINDS.get(f["kind"], f["kind"]),
                "name": f["name"], "mime": f["mime"], "file_id": f["file_id"], "meta": meta})
            stored += ok
        await sheets.update_by_id(f"Кадри — {s.get('faculty')}", 1, user_id, {9: "Схвалено", 13: admin})
        await callback.message.answer(
            f"✅ Заявку прийнято ({ui.esc(admin)}). "
            f"Документи: {stored}/{len(app['files'])} збережено"
            + ("" if stored == len(app["files"]) else ", решта — у черзі"))
        await _welcome_new_member(bot, int(user_id))
    else:
        await sync_worker.perform(bot, "set_status", {"user_id": user_id, "member_id": s.get("member_id"),
                                                      "status": "left", "actor": admin,
                                                      "note": f"вихід через profBOT (№{app_id})"})
        for f in app["files"]:
            await sync_worker.perform(bot, "add_document", {
                "user_id": user_id, "member_id": s.get("member_id"), "kind": f["kind"],
                "title": DOC_KINDS.get(f["kind"], f["kind"]), "name": f["name"], "mime": f["mime"],
                "file_id": f["file_id"], "meta": meta})
        try:
            cancelled = await mono.cancel_user_subscriptions(user_id)
            note = f"; підписок скасовано: {cancelled}" if cancelled else ""
        except mono.MonoError as e:
            note = f"; ⚠️ підписку monobank скасувати не вдалося ({ui.esc(str(e))}) — скасуйте вручну"
        await sheets.delete_by_id(f"Кадри — {s.get('faculty')}", 1, user_id)
        if s.get("member_id"):
            db.delete_student(user_id)     # запис у реєстрі SPILKA лишається зі статусом «вибув»
        else:
            db.set_student_status(user_id, "left")   # спершу черга має передати документи в SPILKA
        await callback.message.answer(f"✅ Вихід підтверджено ({ui.esc(admin)}){note}")
        await bot.send_message(int(user_id), "Тебе офіційно виключено з членів ППОС ОНЕУ на підставі заяви. 💔\n\n"
                                             "Дякуємо, що був(-ла) з нами! Двері завжди відчинені, якщо захочеш "
                                             "повернутись. Гарного тобі шляху! 👋", reply_markup=ReplyKeyboardRemove())


async def _welcome_new_member(bot: Bot, user_id: int):
    try:
        b = InlineKeyboardBuilder()
        b.button(text="📲 Головне меню", callback_data="main_menu")
        await bot.send_message(user_id, texts.MEMBER_WELCOME_TEXT, parse_mode="HTML", reply_markup=b.as_markup())
        try:                                    # персональні посилання-заявки в групу факультету й загальний чат
            await faculty_groups.send_links(bot, user_id, welcome=True)
        except Exception as e:  # noqa: BLE001 — привітання не має зірватися через чати
            log.error("Посилання в чати ППОС для %s: %s", user_id, e)
        await bot.send_message(user_id, texts.dues_offer_text(), parse_mode="HTML",
                               reply_markup=dues_payment.start_button_markup(), link_preview_options=ui.NO_PREVIEW)
        await bot.send_message(user_id, "Кнопки розділів тепер завжди під рукою внизу екрана 👇",
                               reply_markup=get_main_keyboard())
    except Exception as e:
        log.error("Привітання нового члена %s: %s", user_id, e)


# ==========================================
# Вихід із профспілки
# ==========================================

def _exit_confirm_kb():
    b = InlineKeyboardBuilder()
    b.button(text="Так, я впевнений(а) 💔", callback_data="exit_confirm_yes")
    b.button(text="Ні, залишаюсь ✅", callback_data="exit_confirm_no")
    b.adjust(1)
    return ui.with_back(b.as_markup())


EXIT_ASK = ("😢 Шкода, що ти розглядаєш вихід із ППОС ОНЕУ.\n\n"
            "Перш ніж прийняти рішення — подумай: саме завдяки профспілці ти маєш підтримку, "
            "знижки, участь у заходах та людей, які завжди готові допомогти в скрутну хвилину.\n\n"
            "Ти дійсно бажаєш вийти з профспілки?")


@main.callback_query(F.data == "menu_exit")
async def process_menu_exit(callback: types.CallbackQuery):
    await callback.answer()
    await callback.message.answer(EXIT_ASK, reply_markup=_exit_confirm_kb())


@main.message(F.text == "🚪 Вихід з профспілки")
async def reply_exit(message: types.Message):
    await message.answer(EXIT_ASK, reply_markup=_exit_confirm_kb())


@main.callback_query(F.data == "exit_confirm_no")
async def process_exit_no(callback: types.CallbackQuery):
    await callback.answer()
    b = InlineKeyboardBuilder()
    b.button(text="📲 Головне меню", callback_data="main_menu")
    await callback.message.answer("🎉 Ура! Ми знали, що ти залишишся з нами!\n\n"
                                  "ППОС ОНЕУ без тебе — це як каву без кофеїну ☕😄 Дякуємо, що довіряєш нам!",
                                  reply_markup=b.as_markup())


@main.callback_query(F.data == "exit_confirm_yes")
async def process_exit_yes(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    s = db.get_student(callback.from_user.id)
    if not s or s["status"] not in db.MEMBER_STATUSES:
        await callback.message.answer("⚠️ Не вдалося знайти твоє членство. Звернись до профбюро свого факультету.")
        return
    if not s["fio"]:
        await callback.message.answer("⚠️ У реєстрі бракує твоїх даних для заяви. Звернись до профбюро свого факультету.")
        return
    await callback.message.answer("Формую документ(и) на вихід... ⏳")
    await _send_blank(callback.message, "zayava_vyhid", s, "📄 Ось заява про вихід (PDF) — підпишіть її КЕП:")
    if s["form"] == "Бюджет":
        await _send_blank(callback.message, "zayava_vidmina_stypendia", s,
                          "📄 А також заява про припинення відрахування внесків зі стипендії (PDF) "
                          "(знадобиться, якщо внески утримувались зі стипендії):")
    await callback.message.answer("📋 Ознайомтесь з інструкцією підпису документа нижче:")
    await send_signing_instructions(callback.message)
    await callback.message.answer("Тепер надішліть мені підписану заяву про вихід — PDF із підписом PAdES-B-LTA 📎")
    await state.set_state(ExitProcess.waiting_for_exit_doc1)


@main.message(ExitProcess.waiting_for_exit_doc1, F.photo | F.document)
async def process_exit_doc1(message: types.Message, state: FSMContext):
    await _collect(message, state, "exit_doc1_files", "zayava_vyhid", "exit_doc1_done")


@main.callback_query(F.data == "exit_doc1_done", ExitProcess.waiting_for_exit_doc1)
async def exit_doc1_done(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if not (await state.get_data()).get("exit_doc1_files"):
        await callback.message.answer("⚠️ Спершу надішліть документ 📎")
        return
    s = db.get_student(callback.from_user.id) or {}
    if s.get("form") == "Бюджет":
        await callback.message.answer(
            "Дякую! Якщо з твоєї стипендії утримувались внески — надішли підписану заяву про відміну "
            "відрахування. Якщо ні — натисни «Пропустити».",
            reply_markup=_done_kb("exit_doc2_done", skip="exit_doc2_skip"))
        await state.set_state(ExitProcess.waiting_for_exit_doc2)
    else:
        await finalize_application(callback, state, "exit")


@main.message(ExitProcess.waiting_for_exit_doc2, F.photo | F.document)
async def process_exit_doc2(message: types.Message, state: FSMContext):
    await _collect(message, state, "exit_doc2_files", "zayava_vidmina_stypendia", "exit_doc2_done", skip="exit_doc2_skip")


@main.callback_query(F.data.in_({"exit_doc2_done", "exit_doc2_skip"}), ExitProcess.waiting_for_exit_doc2)
async def exit_doc2_done(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.data == "exit_doc2_done" and not (await state.get_data()).get("exit_doc2_files"):
        await callback.message.answer("⚠️ Спершу надішліть документ 📎 або натисніть «Пропустити».")
        return
    await finalize_application(callback, state, "exit")


# ==========================================
# ЗАПУСК
# ==========================================

async def _periodic(name: str, every_s: int, coro_factory, first_delay: int = 5):
    await asyncio.sleep(first_delay)
    while True:
        try:
            await coro_factory()
        except Exception as e:
            log.error("Фонова задача «%s»: %s", name, e)
        await asyncio.sleep(every_s)


async def _has_form(bot: Bot, chat_id: int) -> bool:
    """Чи людина зараз посеред форми (заявка, реєстрація, вихід…) — тоді щоденне прибирання її чат не чіпає."""
    storage = _FSM.get("storage")
    if storage is None:
        return False
    return bool(await storage.get_state(StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)))


async def _check_mono_token() -> None:
    """Під час старту: чи приймає monobank MONO_TOKEN (запит лише на читання — ключ для перевірки вебхуків).
    Без цього збій токена видно лише як «банк тимчасово недоступний» у студента."""
    if not config.MONO_TOKEN:
        return
    try:
        await asyncio.wait_for(mono.client().pubkey(), 15)
        log.warning("monobank: токен прийнято")
    except mono.MonoError as e:
        if e.status in (401, 403):
            log.critical("monobank відхилив MONO_TOKEN (HTTP %s): це не токен інтернет-еквайрингу або його відкликано. "
                         "Кнопка «Розпочати сплату внесків» не працюватиме. Тестовий токен — api.monobank.ua, "
                         "бойовий — кабінет monobank для бізнесу → Еквайринг.", e.status)
        else:
            log.error("monobank: перевірка токена — %s", e)
    except Exception as e:  # noqa: BLE001 — мережа; старт бота це не зупиняє
        log.error("monobank: перевірка токена не вдалася — %s", e)


def build_dispatcher() -> Dispatcher:
    import attendance, broadcast, clubs, commissions, complaints, documents, expenses, feedback, financial_aid, links
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(ui.MenuButtonsLeaveForms())   # кнопка меню посеред форми → розділ, а не текст форми
    dp.message.outer_middleware(screens.ScreenMiddleware())   # вибір розділу прибирає попередній (screens.py)
    dp.callback_query.outer_middleware(screens.ScreenMiddleware())
    dp.include_routers(
        core,                       # /start, /help, /menu, «📲 Головне меню» — завжди першими
        dues_payment.router, expenses.router, commissions.router, clubs.router, financial_aid.router,
        feedback.router, complaints.router, broadcast.router, documents.router,
        attendance.router, links.router, faculty_groups.router, chats.router,
        main,                       # реєстрація, заявки, вихід
    )
    _FSM["storage"] = dp.storage
    return dp


async def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    problems = config.safety_problems()
    if problems:
        for p in problems:
            log.critical("⛔ %s", p)
        log.critical("Запуск скасовано. Налаштування: %s", config.ENV_FILE)
        sys.exit(2)

    db.init_db()
    sheets.connect()
    bot = Bot(token=config.BOT_TOKEN, session=AiohttpSession(timeout=120), default=DefaultBotProperties())
    me = await bot.get_me()
    log.warning("═" * 60)
    log.warning("profBOT @%s — РЕЖИМ: %s", me.username, "ТЕСТОВИЙ" if config.IS_TEST else "БОЙОВИЙ")
    log.warning("Дані: %s | Реєстр: %s | Фінанси: %s | Sheets: %s", config.DATA_DIR, registry().name,
                config.FINANCE_BACKEND, "так" if config.SHEETS_ENABLED else "ні")
    log.warning("monobank: %s | вебхуки: %s | ШІ: %s", "токен задано" if config.MONO_TOKEN else "НЕМАЄ токена",
                config.MONO_WEBHOOK_BASE_URL or "ні (опитування)",
                config.AI_MODEL if config.AI_ENABLED else "вимкнено (шаблони)")
    log.warning("═" * 60)
    await _check_mono_token()

    dues_payment.setup(bot, me.username)
    screens.setup(bot)                                     # номери надісланих повідомлень — для прибирання чату
    import complaints
    complaints.set_complaints_bot(bot)
    dp = build_dispatcher()

    chats.load_cached()                                    # службові чати з SPILKA (останнє відоме призначення)
    try:
        await chats.seed(bot)
        await chats.refresh(bot)
    except Exception as e:  # noqa: BLE001 — чати з .env діють і без SPILKA
        log.warning("Службові чати з SPILKA під час старту: %s", e)
    if config.ADMIN_CHAT_ID:
        await ensure_documents_uploaded(bot, config.ADMIN_CHAT_ID)
    elif config.IS_TEST:
        log.warning("ADMIN_CHAT_ID не задано: додайте тестового бота в тестову групу, надішліть там /chatid "
                    "і впишіть число в .env.test. До того заявки нікуди не надсилатимуться.")
    else:
        log.warning("Адмін-чат не призначено: додайте бота в групу профкому й оберіть її в SPILKA («Налаштування ППОС → "
                    "Телеграм-бот → Чати бота») або впишіть ADMIN_CHAT_ID у .env. До того заявки нікуди не надсилатимуться.")

    tasks = [
        asyncio.create_task(_periodic("черга SPILKA/VNESOK", 120, lambda: sync_worker.process_outbox(bot))),
        asyncio.create_task(_periodic("тексти витрат", 24 * 3600, finance.warm_expenses_cache, first_delay=30)),
        asyncio.create_task(_periodic("заяви на вступ (SPILKA)", 300, lambda: check_spilka_applications(bot), first_delay=40)),
        asyncio.create_task(_periodic("динамічні права SPILKA", 600, rights.refresh, first_delay=15)),
        asyncio.create_task(_periodic("службові чати з SPILKA", 300, lambda: chats.refresh(bot), first_delay=300)),
        asyncio.create_task(_periodic("заявки в чати ППОС (якщо бот їх не бачив)", 600,
                                      lambda: faculty_groups.approve_pending(bot), first_delay=35)),
        asyncio.create_task(_periodic("заяви → Telegram-група (екстрений режим SPILKA)", 60,
                                      lambda: check_spilka_review_queue(bot), first_delay=50)),
    ]
    if config.CHAT_CLEANUP_ENABLED:                        # о 05:00 за Києвом — чистий чат (screens.py)
        tasks.append(asyncio.create_task(screens.run_daily(bot, lambda chat_id: _has_form(bot, chat_id))))
    if config.MONO_TOKEN:
        tasks.append(asyncio.create_task(_periodic("підписки monobank", config.MONO_POLL_MINUTES * 60,
                                                   lambda: mono.sync_all(dues_payment.notify_event), first_delay=20)))
    runner = None
    if config.MONO_WEBHOOK_BASE_URL and config.MONO_TOKEN:
        from aiohttp import web
        host, port = config.MONO_WEBHOOK_LISTEN.rsplit(":", 1)
        runner = web.AppRunner(mono.webhook_app(dues_payment.notify_event))
        await runner.setup()
        await web.TCPSite(runner, host, int(port)).start()
        log.info("Вебхуки monobank слухають %s", config.MONO_WEBHOOK_LISTEN)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()
        if runner:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(run())
