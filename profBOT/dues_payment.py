# dues_payment.py
# ==========================================
# МОДУЛЬ «СПЛАТА ВНЕСКІВ» — щомісячна підписка monobank (40 ₴/міс.)
#  - екран «Сплата внесків»: текст ШІ-агента «скільки ти вже сплатив(-ла)»;
#    кнопка «Розпочати сплату внесків» лише для тих, хто ще не підключив підписку
#  - повідомлення студентові про активацію, списання, збій, скасування
# Ручну перевірку скріншотів і реквізити прибрано: усі сплачують підпискою.
# ==========================================

from __future__ import annotations

import logging

from aiogram import Bot, F, Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database as db
import finance
import mono
import texts
import ui
from sync_worker import perform

router = Router()
log = logging.getLogger("profbot.dues")

_bot: Bot | None = None
_bot_username = ""


def setup(bot: Bot, username: str) -> None:
    global _bot, _bot_username
    _bot, _bot_username = bot, username


def start_button_markup() -> types.InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="💳 Розпочати сплату внесків", callback_data="dues_subscribe")
    return b.as_markup()


async def dues_screen(user_id) -> tuple[str, types.InlineKeyboardMarkup | None]:
    student = db.get_student(user_id)
    sub = db.current_subscription(user_id)
    paid = await finance.dues_text(user_id, student.get("member_id") if student else None, sub)
    subscribed = bool(sub and sub["status"] == "active")
    pending = bool(sub and sub["status"] == "pending")
    text = texts.dues_screen_text(ui.esc(paid), subscribed, pending)
    if subscribed:
        return text, ui.with_back()
    b = InlineKeyboardBuilder()
    if pending:
        b.button(text="➡️ Перейти до оплати", url=sub["page_url"])
        b.button(text="🔄 Я оплатив(-ла) — перевірити", callback_data="dues_check")
    else:
        b.button(text="💳 Розпочати сплату внесків", callback_data="dues_subscribe")
    b.adjust(1)
    return text, ui.with_back(b.as_markup())


async def _not_member(target: types.Message) -> None:
    await target.answer("⚠️ Сплата внесків доступна членам ППОС ОНЕУ. Спочатку пройди реєстрацію через /start.",
                        reply_markup=ui.with_back())


@router.callback_query(F.data == "menu_dues")
async def menu_dues(callback: types.CallbackQuery):
    await callback.answer()
    if not db.is_member(callback.from_user.id):
        await _not_member(callback.message)
        return
    text, markup = await dues_screen(callback.from_user.id)
    await ui.show_text(callback, text, markup)


@router.message(F.text == "💳 Сплата внесків")
async def reply_dues(message: types.Message):
    if not db.is_member(message.from_user.id):
        await _not_member(message)
        return
    text, markup = await dues_screen(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=ui.NO_PREVIEW)


@router.callback_query(F.data == "dues_subscribe")
async def dues_subscribe(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if not db.is_member(user_id):
        await callback.answer("Спочатку потрібно стати членом ППОС ОНЕУ", show_alert=True)
        return
    await callback.answer()
    try:
        sub = await mono.start_subscription(user_id, _bot_username)
    except mono.MonoError as e:
        log.error("Підписка для %s: %s", user_id, e)
        await callback.message.answer(
            "⚠️ Не вдалося створити посилання на оплату — банк тимчасово недоступний. "
            "Спробуй, будь ласка, трохи пізніше.")
        return
    if sub["status"] == "active":
        await callback.message.answer("✅ Автоматична сплата внесків у тебе вже підключена.")
        return
    b = InlineKeyboardBuilder()
    b.button(text="➡️ Перейти до оплати", url=sub["page_url"])
    b.button(text="🔄 Я оплатив(-ла) — перевірити", callback_data="dues_check")
    b.adjust(1)
    await callback.message.answer(
        f"🔐 Сторінка оплати monobank: введи дані картки — і щомісяця з неї списуватиметься "
        f"{config.DUES_MONTHLY_UAH} ₴ членського внеску.\n\n"
        "Після виходу з профспілки списання припиняються автоматично.\n"
        "Посилання діє 24 години.",
        reply_markup=b.as_markup())


@router.callback_query(F.data == "dues_check")
async def dues_check(callback: types.CallbackQuery):
    sub = db.current_subscription(callback.from_user.id)
    if not sub:
        await callback.answer("Посилання на оплату не знайдено — створи нове.", show_alert=True)
        return
    await callback.answer("Перевіряю…")
    await mono.sync_subscription(sub, notify_event)
    text, markup = await dues_screen(callback.from_user.id)
    await callback.message.answer(text, parse_mode="HTML", reply_markup=markup, link_preview_options=ui.NO_PREVIEW)


# ------------------------------------------
# Події підписки → повідомлення студентові, облік у VNESOK
# ------------------------------------------

async def notify_event(event: str, sub: dict, extra: dict) -> None:
    if _bot is None:
        return
    user_id = int(sub["user_id"])
    student = db.get_student(user_id)
    member_id = student.get("member_id") if student else None
    try:
        if event == "activated":
            await _bot.send_message(user_id, "✅ Автоматичну сплату внесків підключено. Дякуємо, що ти з нами! 💜")
            if member_id:
                await perform(_bot, "set_status", {"user_id": str(user_id), "member_id": member_id,
                                                  "status": "member", "actor": "profBOT",
                                                  "note": f"підключено підписку monobank {sub['sub_id']}"})
        elif event == "charge_ok":
            await perform(_bot, "report_charge", {"member_id": member_id, "tg_id": str(user_id),
                                                  "sub_id": sub["sub_id"], "amount_kop": extra["amount_kop"],
                                                  "charged_at": extra["charged_at"], "status": "success",
                                                  "purpose": config.DUES_PURPOSE})
            await finance.refresh_dues_text(user_id, member_id, sub)
            if config.DUES_NOTIFY_CHARGES:
                await _bot.send_message(user_id, f"✅ Членський внесок {extra['amount_kop'] / 100:.0f} ₴ сплачено. Дякуємо! 💜")
        elif event == "charge_failed":
            await perform(_bot, "report_charge", {"member_id": member_id, "tg_id": str(user_id),
                                                  "sub_id": sub["sub_id"], "amount_kop": extra["amount_kop"],
                                                  "charged_at": extra["charged_at"], "status": "failed",
                                                  "purpose": config.DUES_PURPOSE})
            await _bot.send_message(user_id, "⚠️ Не вдалося списати членський внесок. Перевір, будь ласка, "
                                             "картку (термін дії, баланс). Банк спробує ще раз.")
        elif event == "cancelled":
            await _bot.send_message(user_id, "ℹ️ Автоматичну сплату внесків припинено. Підключити знову можна "
                                             "в розділі «💳 Сплата внесків».", reply_markup=start_button_markup())
            if config.DUES_CHAT_ID:
                await _bot.send_message(config.DUES_CHAT_ID,
                                        f"ℹ️ Підписку на внески скасовано (член {member_id or '—'}, "
                                        f"підписка {sub['sub_id']}). {extra.get('reason', '')}")
        elif event == "expired":
            pass  # посилання не оплатили — кнопка «Розпочати сплату» знову з'явиться
    except Exception as e:
        log.warning("Подія %s для %s: %s", event, user_id, e)
