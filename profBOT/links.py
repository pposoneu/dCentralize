# links.py
# ==========================================
# «🔗 Корисні посилання» і «✍️ Як підписати КЕП»
# Посилання редагує Голова у SPILKA («Налаштування ППОС» → «Телеграм-бот» → «Посилання»); бот отримує їх
# каналом link v1 (content_list, kind=links) і кешує на хвилину. Поки в SPILKA нічого не збережено або він
# недоступний — показуються типові посилання нижче (ті самі, що й у SPILKA за замовчуванням).
# ==========================================

from __future__ import annotations

import logging

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import FSInputFile, InputMediaPhoto
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import ui
from registry import registry, RegistryError

router = Router()
log = logging.getLogger("profbot.links")

KEP_GROUP = "Підпис документів (КЕП)"
GET_KEP_GROUP = "Де отримати КЕП"

DEFAULT_LINKS = [
    {"group": KEP_GROUP, "title": "✍️ Підписати файл — id.gov.ua", "url": "https://id.gov.ua/sign", "order": 10},
    {"group": KEP_GROUP, "title": "✍️ Підписати файл — ЦЗО", "url": "https://czo.gov.ua/sign", "order": 20},
    {"group": KEP_GROUP, "title": "📱 Підписання документів у Дії", "url": "https://diia.gov.ua/services/pidpisannya-dokumentiv", "order": 30},
    {"group": KEP_GROUP, "title": "✅ Перевірити підпис — ЦЗО", "url": "https://czo.gov.ua/verify", "order": 40},
    {"group": GET_KEP_GROUP, "title": "🐈 monoКЕП (monobank)", "url": "https://monobank.ua/knowledge-base/kep/shcho-take-kep-ta-yak-otrymaty", "order": 10},
    {"group": GET_KEP_GROUP, "title": "🇺🇦 КНЕДП «Дія»", "url": "https://ca.diia.gov.ua/", "order": 20},
    {"group": GET_KEP_GROUP, "title": "🏦 АЦСК ПриватБанку", "url": "https://acsk.privatbank.ua/main", "order": 30},
    {"group": GET_KEP_GROUP, "title": "🏛 КЕП у податковій (безкоштовно)", "url": "https://ca.tax.gov.ua/", "order": 40},
    {"group": GET_KEP_GROUP, "title": "📋 Усі надавачі КЕП (реєстр ЦЗО)", "url": "https://czo.gov.ua/ca-registry", "order": 50},
    {"group": "ППОС ОНЕУ", "title": "📚 Вікі ППОС ОНЕУ", "url": config.wiki_url(config.WIKI_PAGE_HOME), "order": 10},
    {"group": "ППОС ОНЕУ", "title": "🎓 Сайт ОНЕУ", "url": "https://oneu.edu.ua/", "order": 20},
]

KEP_TEXT = (
    "✍️ <b>Як підписати заяву кваліфікованим електронним підписом (КЕП)</b>\n\n"
    "Документи ППОС зберігаються в архіві довгостроково, тому приймаємо лише <b>підписаний PDF у форматі "
    "PAdES-B-LTA</b> — «е-підпис для тривалого (архівного) зберігання». Окремі файли .p7s/.asice, фото чи скриншоти "
    "не підходять.\n\n"
    "<b>Дія.Підпис</b> — найпростіше, потрібен лише смартфон із застосунком Дія:\n"
    "1. Збережи PDF заяви, який надіслав бот (не відкривай і не пересохраняй його).\n"
    "2. Відкрий <b>id.gov.ua/sign</b> (кнопка нижче) і обери «Дія.Підпис-UA».\n"
    "3. Завантаж PDF, формат підпису — <b>PAdES</b>, тип — "
    "<b>«PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»</b>.\n"
    "4. Підтверди підпис у застосунку Дія.\n"
    "5. Завантаж підписаний PDF і надішли його сюди 📎\n\n"
    "<b>Інший ключ</b> (файловий ключ із податкової чи ПриватБанку, хмарний ключ банку): czo.gov.ua/sign → тип ключа → "
    "ключ і пароль → завантаж PDF → формат <b>PAdES</b> → тип <b>PAdES-B-LTA</b> → «Підписати».\n\n"
    "<b>monoКЕП</b>: підпис у застосунку monobank створюється в іншому форматі (не PAdES-B-LTA), тому для заяви "
    "скористайся Дія.Підписом або ключем, з яким працює czo.gov.ua/sign.\n\n"
    "🔎 Перевір себе на <b>czo.gov.ua/verify</b>: має бути «З повними даними для архівного зберігання (PAdES-B-LTA)». "
    "ШІ-агент ППОС також перевірить формат, підпис і ПІБ автоматично й підкаже, що виправити."
)


async def get_links() -> list[dict]:
    try:
        items = await registry().content("links")
    except RegistryError as e:
        log.warning("Посилання з SPILKA: %s — показую типові", e)
        items = []
    items = [i for i in items if i.get("title") and str(i.get("url") or "").startswith(("https://", "http://", "tg://"))]
    return items or [dict(i) for i in DEFAULT_LINKS]


def _groups(items: list[dict]) -> list[str]:
    seen: list[str] = []
    for i in sorted(items, key=lambda x: (x.get("order") or 0)):
        g = i.get("group") or "Посилання"
        if g not in seen:
            seen.append(g)
    return seen


def kep_markup(items: list[dict], back: str | None = "main_menu"):
    b = InlineKeyboardBuilder()
    for i in [x for x in items if x.get("group") == KEP_GROUP] or [x for x in DEFAULT_LINKS if x["group"] == KEP_GROUP]:
        b.button(text=i["title"], url=i["url"])
    b.button(text="🔑 Де отримати КЕП", callback_data="links_kepget")
    b.button(text="🖼 Детальна інструкція з картинками", callback_data="kep_pics")
    if back:
        b.button(text="◀️ Головне меню", callback_data=back)
    b.adjust(1)
    return b.as_markup()


async def send_kep_help(message: types.Message, back: str | None = "main_menu") -> None:
    await message.answer(KEP_TEXT, parse_mode="HTML", reply_markup=kep_markup(await get_links(), back),
                         link_preview_options=ui.NO_PREVIEW)


def _menu_markup(groups: list[str]):
    b = InlineKeyboardBuilder()
    b.button(text="✍️ Як підписати КЕП", callback_data="kep_help")
    for n, g in enumerate(groups):
        b.button(text=g, callback_data=f"links_g_{n}")
    b.button(text="◀️ Головне меню", callback_data="main_menu")
    b.adjust(1)
    return b.as_markup()


MENU_TEXT = "🔗 <b>Корисні посилання</b>\n\nОбери розділ 👇"


@router.message(F.text == "🔗 Корисні посилання")
@router.message(Command("links"))
async def reply_links(message: types.Message):
    await message.answer(MENU_TEXT, parse_mode="HTML", reply_markup=_menu_markup(_groups(await get_links())))


@router.callback_query(F.data == "menu_links")
async def cb_links(callback: types.CallbackQuery):
    await callback.answer()
    await ui.show_text(callback, MENU_TEXT, _menu_markup(_groups(await get_links())))


async def _show_group(callback: types.CallbackQuery, group: str, items: list[dict]):
    b = InlineKeyboardBuilder()
    for i in sorted([x for x in items if (x.get("group") or "Посилання") == group], key=lambda x: (x.get("order") or 0)):
        b.button(text=i["title"][:60], url=i["url"])
    b.button(text="◀️ До посилань", callback_data="menu_links")
    b.adjust(1)
    await ui.show_text(callback, f"🔗 <b>{ui.esc(group)}</b>", b.as_markup())


@router.callback_query(F.data.startswith("links_g_"))
async def cb_group(callback: types.CallbackQuery):
    await callback.answer()
    items = await get_links()
    groups = _groups(items)
    try:
        group = groups[int(callback.data.removeprefix("links_g_"))]
    except (ValueError, IndexError):
        await ui.show_text(callback, "⚠️ Розділ не знайдено — відкрий «🔗 Корисні посилання» ще раз.")
        return
    await _show_group(callback, group, items)


@router.callback_query(F.data == "links_kepget")
async def cb_kep_get(callback: types.CallbackQuery):
    await callback.answer()
    items = await get_links()
    if not any(i.get("group") == GET_KEP_GROUP for i in items):
        items = items + [dict(i) for i in DEFAULT_LINKS if i["group"] == GET_KEP_GROUP]
    await _show_group(callback, GET_KEP_GROUP, items)


WIKI_TEXT = ("📚 <b>Вікі ППОС ОНЕУ</b>\n\n"
             "Усе про профспілку в одному місці: структура й посадові особи, основні документи, фінанси, "
             "виплати, комісії та клуби.")


def wiki_markup():
    b = InlineKeyboardBuilder()
    b.button(text="📚 Відкрити вікі — Головна", url=config.wiki_url(config.WIKI_PAGE_HOME))
    b.button(text="📖 Що таке профспілка?", url=config.wiki_url(config.WIKI_PAGE_WHAT_IS))
    b.button(text="💰 Фінанси Профспілки", url=config.wiki_url(config.WIKI_PAGE_FINANCE))
    b.adjust(1)
    return ui.with_back(b.as_markup())


@router.message(F.text == "📚 Вікі ППОС ОНЕУ")
@router.message(Command("wiki"))
async def reply_wiki(message: types.Message):
    await message.answer(WIKI_TEXT, parse_mode="HTML", reply_markup=wiki_markup(), link_preview_options=ui.NO_PREVIEW)


@router.callback_query(F.data == "menu_wiki")
async def cb_wiki(callback: types.CallbackQuery):
    await callback.answer()
    await ui.show_text(callback, WIKI_TEXT, wiki_markup())


@router.message(F.text == "✍️ Як підписати КЕП")
@router.message(Command("kep"))
async def reply_kep(message: types.Message):
    await send_kep_help(message)


@router.callback_query(F.data == "kep_help")
async def cb_kep(callback: types.CallbackQuery):
    await callback.answer()
    await send_kep_help(callback.message)


@router.callback_query(F.data == "kep_pics")
async def cb_kep_pics(callback: types.CallbackQuery):
    await callback.answer()
    media = []
    for i in range(1, 6):
        p = config.BASE_DIR / f"instructions_images/instr_page-{i}.jpg"
        if p.exists():
            media.append(InputMediaPhoto(media=FSInputFile(p), caption="Як підписати документ КЕП — докладно" if not media else None))
    if media:
        await callback.message.answer_media_group(media)
