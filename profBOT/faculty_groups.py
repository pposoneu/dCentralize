# faculty_groups.py
# ==========================================
# ЧАТИ ППОС ОНЕУ — група профспілкової організації факультету й загальний чат організації
#
# Додавати людей у групи боти Telegram не можуть (у Bot API немає такого методу). Тому бот — «вартовий»:
# після вступу новий член отримує персональні посилання-заявки (createChatInviteLink з creates_join_request) у групу
# свого факультету й у загальний чат. Людина натискає посилання, подає заявку — бот схвалює її автоматично, якщо це
# сам власник посилання або інший член ППОС, якому цей чат належить (група — лише своєму факультету). Заявку сторонньої
# людини за персональним посиланням бот відхиляє й повідомляє власника; заявки за іншими посиланнями від не-членів
# лишає людям-адміністраторам. Після схвалення власника посилання відкликається — воно одноразове.
#
# Налаштування без .env: бота додають адміністратором чату з правом «Запрошувати користувачів» (Add members) — у
# головному адмін-чаті з'являється запит «Що це за чат?», відповідь кнопкою (факультет або «Загальний чат»).
# Якщо бот уже був адміністратором до цього оновлення — надішліть у тому чаті /faculty_group.
# Список і стан — /groups у головному адмін-чаті; члени отримують посилання й перевіряють заявку командою /group.
# ==========================================

from __future__ import annotations

import logging
import time
from datetime import datetime

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

import chats
import config
import database as db
import texts
import ui
from registry import RegistryError, registry

router = Router(name="faculty_groups")
log = logging.getLogger("profbot.groups")

GENERAL = "*"                # ключ загального чату в таблиці faculty_groups
GROUP_TYPES = {"group", "supergroup", "channel"}
IN_CHAT = {"creator", "administrator", "member"}
WARN_EVERY_S = 3600          # попередження про збій посилань — не частіше разу на годину для чату


def _status(member) -> str:
    st = getattr(member, "status", "")
    return getattr(st, "value", st)


def _in_chat(member) -> bool:
    st = _status(member)
    return st in IN_CHAT or (st == "restricted" and bool(getattr(member, "is_member", False)))


def _until(ts: int) -> str:
    try:
        from zoneinfo import ZoneInfo
        d = datetime.fromtimestamp(ts, ZoneInfo("Europe/Kyiv"))
    except Exception:  # noqa: BLE001 — ZoneInfoNotFoundError на Windows
        d = datetime.fromtimestamp(ts)
    return d.strftime("%d.%m.%Y")


def _chat_name(key: str) -> str:
    """Назва чату для людини: «група профспілкової організації факультету ФМЕ» / «загальний чат організації»."""
    return texts.CHAT_GENERAL if key == GENERAL else texts.CHAT_FACULTY.format(faculty=ui.esc(key))


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _key_label(key: str) -> str:
    return "Загальний чат" if key == GENERAL else key


async def _to_admins(bot: Bot, text: str, markup=None) -> None:
    if not config.ADMIN_CHAT_ID:
        log.warning("ADMIN_CHAT_ID не задано: %s", text)
        return
    try:
        await bot.send_message(config.ADMIN_CHAT_ID, text, parse_mode="HTML", reply_markup=markup,
                               link_preview_options=ui.NO_PREVIEW)
    except TelegramAPIError as e:
        log.error("Адмін-чат: %s", e)


async def _warn_failure(bot: Bot, group: dict, key: str, err: Exception) -> None:
    k = f"fgroup_warn:{group['chat_id']}"
    if time.time() - int(db.get_kv(k) or 0) < WARN_EVERY_S:
        return
    db.set_kv(k, str(int(time.time())))
    await _to_admins(bot, f"⚠️ Не вдалося створити посилання в чат «{ui.esc(group['title'])}» ({_key_label(key)}): "
                          f"{ui.esc(str(err))}.\nПеревірте, що бот — адміністратор чату з правом «Запрошувати "
                          "користувачів». Члени тим часом отримують підказку спробувати пізніше командою /group.")


def _targets(student: dict) -> list[tuple[str, dict]]:
    """Чати, у які має потрапити член: група його факультету й загальний чат (лише ті, що підключено)."""
    out = []
    for key in (student.get("faculty") or "", GENERAL):
        group = db.faculty_group(key) if key else None
        if group:
            out.append((key, group))
    return out


# ==========================================
# Схвалення заявок
# ==========================================

async def _approve(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Схвалити заявку, якщо вона є (поки бот не працював, оновлення могло не дійти)."""
    try:
        await bot.approve_chat_join_request(chat_id, user_id)
        return True
    except TelegramAPIError:
        return False                  # заявки немає (HIDE_REQUESTER_MISSING) або вже в чаті


async def _close_invite(bot: Bot, invite: dict, user_id) -> None:
    """Посилання використано власником — відкликати, щоб воно стало одноразовим."""
    db.mark_invite_used(invite["link"], user_id)
    try:
        await bot.revoke_chat_invite_link(invite["chat_id"], invite["link"])
    except TelegramAPIError as e:
        log.info("Відкликати посилання %s: %s", invite["link"], e)
    db.mark_invite_revoked(invite["link"])


async def _notify_approved(bot: Bot, user_id, key: str) -> None:
    try:
        await bot.send_message(int(user_id), texts.CHAT_APPROVED.format(chat=_chat_name(key)), parse_mode="HTML")
    except TelegramAPIError as e:
        log.info("Повідомити %s: %s", user_id, e)


async def _entitled(user_id: int, chat_id: int) -> bool | None:
    """Чи має людина право бути в цьому чаті: член ППОС (група факультету — лише свого).
    None — невідомо (SPILKA недоступна)."""
    keys = set(db.faculties_for_chat(chat_id))
    s = db.get_student(user_id)
    if s and s["status"] in db.MEMBER_STATUSES:
        return GENERAL in keys or (s.get("faculty") or "") in keys
    try:
        m = await registry().find_member(tg_id=str(user_id))
    except RegistryError as e:
        log.warning("Реєстр SPILKA: %s", e)
        return None
    if not m or m.get("status") not in db.MEMBER_STATUSES:
        return False
    return GENERAL in keys or (m.get("faculty") or "") in keys


@router.chat_join_request(F.chat.type.in_(GROUP_TYPES))
async def join_request(event: types.ChatJoinRequest, bot: Bot):
    user, chat = event.from_user, event.chat
    link = event.invite_link.invite_link if event.invite_link else ""
    invite = db.group_invite(link) if link else None
    keys = db.faculties_for_chat(chat.id)
    if invite and str(user.id) == invite["user_id"]:
        await event.approve()
        await _close_invite(bot, invite, user.id)
        await _notify_approved(bot, user.id, invite["faculty"] or (keys[0] if keys else GENERAL))
        return
    if not keys:
        return                                             # чат не підключено — вирішують люди
    ok = await _entitled(user.id, chat.id)
    if ok:
        await event.approve()                              # інший член ППОС, якому цей чат належить
        return
    if not invite:
        return                                             # заявка за загальним посиланням — вирішують люди
    title = ui.esc(chat.title or str(chat.id))
    owner = db.get_student(invite["user_id"]) or {}
    whose = f"члену №{ui.esc(owner['member_id'])}" if owner.get("member_id") else "новому члену"
    if ok is None:
        await _to_admins(bot, f"❔ До «{title}» за посиланням, виданим {whose}, просить вступити інша людина "
                              f"({ui.esc(user.full_name)}). Перевірити членство не вдалося (SPILKA недоступна) — "
                              "вирішіть заявку вручну.")
        return
    await event.decline()
    await _to_admins(bot, f"🚫 До «{title}» за посиланням, виданим {whose}, просилася людина, яка не є членом ППОС "
                          f"ОНЕУ або не з цього факультету ({ui.esc(user.full_name)}). Заявку відхилено.")
    try:
        await bot.send_message(int(invite["user_id"]),
                               texts.CHAT_LINK_MISUSED.format(chat=_chat_name(invite["faculty"] or GENERAL)),
                               parse_mode="HTML")
    except TelegramAPIError as e:
        log.info("Повідомити %s: %s", invite["user_id"], e)


async def approve_pending(bot: Bot) -> int:
    """Фонова перевірка: заявки за чинними посиланнями, яких бот не побачив (не працював). Повертає кількість."""
    n = 0
    for invite in db.open_invites():
        if await _approve(bot, invite["chat_id"], int(invite["user_id"])):
            await _close_invite(bot, invite, invite["user_id"])
            await _notify_approved(bot, invite["user_id"], invite["faculty"] or GENERAL)
            n += 1
    return n


# ==========================================
# Видача посилань
# ==========================================

async def issue_links(bot: Bot, user_id) -> tuple[str, list[dict]]:
    """Персональні посилання-заявки члену в його чати. Стан: ok | done | no_group | not_member.
    Пункти: {key, state: link | in | approved | error, link?, expires?}."""
    s = db.get_student(user_id)
    if not s or s["status"] not in db.MEMBER_STATUSES:
        return "not_member", []
    targets = _targets(s)
    if not targets:
        return "no_group", []
    items = []
    for key, group in targets:
        chat_id = group["chat_id"]
        try:
            if _in_chat(await bot.get_chat_member(chat_id, int(user_id))):
                items.append({"key": key, "state": "in"})
                continue
        except TelegramAPIError as e:
            log.info("Чи є %s у чаті %s: %s", user_id, chat_id, e)
        current = db.active_invite(user_id, chat_id)
        if await _approve(bot, chat_id, int(user_id)):     # заявку вже подано, але бот її не бачив
            if current:
                await _close_invite(bot, current, user_id)
            items.append({"key": key, "state": "approved"})
            continue
        if current:                                         # чинне посилання — те саме, нових не плодимо
            items.append({"key": key, "state": "link", "link": current["link"], "expires": current["expires_at"]})
            continue
        expires = int(time.time()) + config.FACULTY_LINK_DAYS * 86400
        name = f"Член ППОС №{s['member_id']}" if s.get("member_id") else "Новий член ППОС ОНЕУ"
        try:
            invite = await bot.create_chat_invite_link(chat_id, name=name[:32], expire_date=expires,
                                                       creates_join_request=True)
        except TelegramAPIError as e:
            log.error("Посилання в чат %s (%s): %s", chat_id, _key_label(key), e)
            await _warn_failure(bot, group, key, e)
            items.append({"key": key, "state": "error"})
            continue
        for old in db.active_group_invites(user_id):       # прострочені посилання в цей чат — прибрати
            if int(old["chat_id"]) == int(chat_id):
                db.mark_invite_revoked(old["link"])
        db.add_group_invite(invite.invite_link, user_id, key, chat_id, expires)
        items.append({"key": key, "state": "link", "link": invite.invite_link, "expires": expires})
    return ("ok" if any(i["state"] in ("link", "error") for i in items) else "done"), items


def _check_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🔄 Перевірити заявку", callback_data="fgroup_new")
    return b.as_markup()


async def send_links(bot: Bot, user_id, *, welcome: bool = False) -> str:
    """Повідомлення з посиланнями: після вступу (welcome), на /group і кнопку «Перевірити заявку». Повертає стан."""
    state, items = await issue_links(bot, user_id)
    if state == "no_group" and welcome:
        return state                                      # чатів ще не підключено — після вступу нічого не надсилаємо
    for i in items:
        if i["state"] == "approved":
            await _notify_approved(bot, user_id, i["key"])
    markup = None
    if state == "not_member":
        text = texts.CHATS_MEMBERS_ONLY
    elif state == "no_group":
        text = texts.CHATS_NONE
    elif state == "done":
        if all(i["state"] == "in" for i in items):
            text = texts.CHATS_ALL_IN
        else:
            return state                                  # щойно схвалено — повідомлення вже надіслано
    else:
        lines = []
        for i in items:
            name = _chat_name(i["key"])
            if i["state"] == "link":
                tpl = texts.CHAT_LINK_GENERAL if i["key"] == GENERAL else texts.CHAT_LINK_FACULTY
                lines.append(tpl.format(faculty=ui.esc(i["key"]), link=i["link"]))
            elif i["state"] == "in":
                lines.append(texts.CHAT_IN.format(chat=_cap(name)))
            elif i["state"] == "error":
                lines.append(texts.CHAT_ERROR.format(chat=_cap(name)))
        expiries = [i["expires"] for i in items if i["state"] == "link"]
        if expiries:
            text, markup = texts.chats_text(lines, _until(min(expiries))), _check_kb()
        else:
            text = "\n".join(lines)
    await bot.send_message(int(user_id), text, parse_mode="HTML", reply_markup=markup)
    return state



@router.message(Command("group"), F.chat.type == "private")
async def cmd_group(message: types.Message, bot: Bot):
    await send_links(bot, message.from_user.id)


@router.callback_query(F.data == "fgroup_new")
async def check_request(callback: types.CallbackQuery, bot: Bot):
    await callback.answer()
    await send_links(bot, callback.from_user.id)


# ==========================================
# Налаштування: що це за чат
# ==========================================

def _assign_kb(chat_id: int):
    b = InlineKeyboardBuilder()
    for i, faculty in enumerate(config.FACULTIES):
        b.button(text=faculty, callback_data=f"fgrp:{i}:{chat_id}")
    b.button(text="💬 Загальний чат", callback_data=f"fgrp:g:{chat_id}")
    b.button(text="Не чат ППОС", callback_data=f"fgrp:x:{chat_id}")
    b.adjust(3, 3, 1, 1)
    return b.as_markup()


async def ask_admins(bot: Bot, chat_id: int, title: str, can_invite: bool) -> None:
    text = (f"🤖 Бота зроблено адміністратором чату «{ui.esc(title)}».\n\n"
            "Якщо це група профспілкової організації факультету або загальний чат організації — оберіть кнопкою: "
            "нові члени ППОС отримуватимуть у нього персональні посилання-заявки, а бот схвалюватиме заявки членів.")
    if not can_invite:
        text += "\n\n⚠️ Дайте боту право «Запрошувати користувачів» — без нього бот не створює посилань і не схвалює заявок."
    await _to_admins(bot, text, _assign_kb(chat_id))


@router.my_chat_member(F.chat.type.in_(GROUP_TYPES))
async def bot_rights_changed(event: types.ChatMemberUpdated, bot: Bot):
    chat, new = event.chat, event.new_chat_member
    chats.remember(chat, new)                     # перелік груп бота для SPILKA («Телеграм-бот → Чати бота»)
    title = chat.title or str(chat.id)
    assigned = db.faculties_for_chat(chat.id)
    if assigned and chat.title:
        db.update_group_title(chat.id, chat.title)
    where = f"«{ui.esc(title)}» ({', '.join(_key_label(k) for k in assigned)})"
    if _status(new) == "administrator":
        can = bool(getattr(new, "can_invite_users", False))
        if not assigned and chat.id not in config.all_admin_chats():     # службові чати ППОС — не чати для членів
            await ask_admins(bot, chat.id, title, can)
        elif assigned and not can:
            await _to_admins(bot, f"⚠️ У чаті {where} бот утратив право «Запрошувати користувачів» — нові члени не "
                                  "отримають посилань, а заявки не схвалюватимуться, доки його не повернуть.")
    elif assigned and _status(event.old_chat_member) == "administrator":
        await _to_admins(bot, f"⚠️ Бот більше не адміністратор чату {where} — нові члени не отримають посилань, "
                              "доки бота не повернуть адміністратором.")


@router.callback_query(F.data.startswith("fgrp:"))
async def assign_group(callback: types.CallbackQuery, bot: Bot):
    if not (callback.message and config.ADMIN_CHAT_ID and callback.message.chat.id == config.ADMIN_CHAT_ID):
        await callback.answer("⛔ Немає доступу", show_alert=True)
        return
    _, idx, raw_id = callback.data.split(":", 2)
    chat_id = int(raw_id)
    try:
        title = (await bot.get_chat(chat_id)).title or raw_id
    except TelegramAPIError:
        title = raw_id
    who = ui.esc(callback.from_user.full_name)
    key = GENERAL if idx == "g" else (config.FACULTIES[int(idx)] if idx.isdigit() and int(idx) < len(config.FACULTIES)
                                      else None)
    if key is None:
        await callback.answer("Гаразд")
        text = f"Чат «{ui.esc(title)}» для посилань не використовуємо ({who})."
    else:
        before = db.faculty_group(key)
        db.set_faculty_group(key, chat_id, title, callback.from_user.full_name)
        await callback.answer(f"Готово: {_key_label(key)}")
        text = (f"✅ «{ui.esc(title)}» — {_chat_name(key)} ({who}). Нові члени отримуватимуть сюди персональні "
                "посилання-заявки, бот схвалюватиме заявки членів ППОС.")
        if before and int(before["chat_id"]) != chat_id:
            text += f"\nДо цього це був чат «{ui.esc(before['title'])}»."
    try:
        await callback.message.edit_text(text, parse_mode="HTML")
    except TelegramAPIError:
        await callback.message.answer(text, parse_mode="HTML")


@router.message(Command("faculty_group"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_faculty_group(message: types.Message, bot: Bot):
    """Бот уже адміністратор чату (до оновлення) — запит у адмін-чат на вимогу адміністратора чату."""
    try:
        sender = await bot.get_chat_member(message.chat.id, message.from_user.id)
        me = await bot.get_chat_member(message.chat.id, bot.id)
    except TelegramAPIError as e:
        log.info("/faculty_group у %s: %s", message.chat.id, e)
        return
    if _status(sender) not in ("creator", "administrator"):
        return
    if _status(me) != "administrator":
        await message.reply("Спершу зробіть бота адміністратором чату з правом «Запрошувати користувачів».")
        return
    await ask_admins(bot, message.chat.id, message.chat.title or str(message.chat.id),
                     bool(getattr(me, "can_invite_users", False)))
    await message.reply("Запит надіслано в адмін-чат ППОС ОНЕУ — там оберуть, що це за чат.")


@router.message(Command("groups"))
async def cmd_groups(message: types.Message, bot: Bot):
    if not config.ADMIN_CHAT_ID or message.chat.id != config.ADMIN_CHAT_ID:
        return
    mapped = db.faculty_groups()
    rows = []
    for key in [*config.FACULTIES, GENERAL]:
        group = mapped.get(key)
        if not group:
            rows.append(f"• {_key_label(key)} — не підключено")
            continue
        mark = "✅"
        try:
            me = await bot.get_chat_member(group["chat_id"], bot.id)
            if _status(me) != "administrator":
                mark = "⚠️ бот не адміністратор"
            elif not getattr(me, "can_invite_users", False):
                mark = "⚠️ немає права «Запрошувати користувачів»"
        except TelegramAPIError:
            mark = "⚠️ чат недоступний"
        rows.append(f"• {_key_label(key)} — «{ui.esc(group['title'])}» {mark}")
    await message.answer(
        "👥 <b>Чати ППОС ОНЕУ</b> (персональні посилання-заявки для членів)\n\n" + "\n".join(rows) + "\n\n"
        "Підключити чат: додайте бота адміністратором із правом «Запрошувати користувачів» — тут з'явиться запит. "
        "Якщо бот уже адміністратор — надішліть у тому чаті /faculty_group.",
        parse_mode="HTML")
