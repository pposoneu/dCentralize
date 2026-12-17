"""Чистий чат (screens.py): зміна розділу прибирає попередній, «◀️ Головне меню», «📚 Вікі», щоденне прибирання о 05:00."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot

import config
import database as db
import keyboards
import screens
from registry import registry
import test_e2e
from tg_mock import Actor, MockSession


def buttons(method):
    kb = getattr(method, "reply_markup", None)
    rows = getattr(kb, "inline_keyboard", None) or []
    return [b for row in rows for b in row]


def deleted(session, chat_id):
    return {m for d in session.sent(chat_id, "DeleteMessages") for m in d.message_ids}


def kinds(chat_id):
    with db._conn() as con:
        return {r["message_id"]: r["kind"] for r in con.execute(
            "SELECT message_id, kind FROM chat_msgs WHERE chat_id=?", (chat_id,))}


@pytest.fixture
async def env():
    import ONEU_Profsouz_Bot as app
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    screens.setup(bot)
    if "dp" not in test_e2e._DP:                         # роутери можна під'єднати лише один раз
        test_e2e._DP["dp"] = app.build_dispatcher()
    return app, session, bot, test_e2e._DP["dp"]


async def _member(dp, bot, uid, phone):
    await registry().upsert_member({"fio": f"Тестовий Член{uid}", "phone": phone, "faculty": "ФМЕ", "group": "12",
                                    "form": "Контракт", "study_type": "Очна", "status": "member"})
    u = Actor(dp, bot, uid)
    await u.press("member_yes")
    await u.send_contact(phone)
    assert db.is_member(uid)
    return u


def _last_id(session, chat_id):
    """Номер останнього повідомлення бота в чаті (фейковий Telegram нумерує їх по черзі)."""
    with db._conn() as con:
        row = con.execute("SELECT max(message_id) FROM chat_msgs WHERE chat_id=? AND kind IN ('msg','notice','welcome')",
                          (chat_id,)).fetchone()
    return row[0]


async def test_menu_switch_back_and_wiki(env):
    app, session, bot, dp = env
    uid = 9601
    u = await _member(dp, bot, uid, "0670009601")

    # /start у члена: привітання з фото позначено, нижня панель тримається на самому привітанні
    await u.send("/start")
    welcome = [m for m, k in kinds(uid).items() if k == "welcome"]
    assert len(welcome) == 4                                                   # 3 фото + текст
    with db._conn() as con:
        anchor = con.execute("SELECT anchor FROM chat_screens WHERE chat_id=?", (uid,)).fetchone()[0]
    assert anchor == max(welcome) and screens.has_main_panel(uid)
    assert not deleted(session, uid) & set(welcome)

    # розділ 1 → розділ 2: попередній пост і натиснута кнопка зникають, привітання — ні
    await u.send("🔗 Корисні посилання")
    links_post = _last_id(session, uid)
    links_press = max(m for m, k in kinds(uid).items() if k == "user")
    await u.send("📊 Витрати ППОС")
    gone = deleted(session, uid)
    assert {links_post, links_press} <= gone and not gone & set(welcome)
    expenses = session.sent(uid)[-1]
    assert "main_menu" in [b.callback_data for b in buttons(expenses)]       # «◀️ Головне меню» на пості розділу

    # «◀️ Головне меню»: пост розділу зникає, з'являється навігація; панель уже є — без повторного «👋 Головне меню»
    exp_id = _last_id(session, uid)
    before = len(session.sent(uid))
    await u.press("main_menu", message_id=exp_id)
    new = session.sent(uid)[before:]
    assert [m.text for m in new] == ["👇 Навігація по розділах:"]
    assert exp_id in deleted(session, uid)

    # кожен розділ нижньої панелі має «◀️ Головне меню»
    for text in sorted(keyboards.main_menu_texts()):
        before = len(session.sent(uid))
        await u.send(text)
        posts = session.sent(uid)[before:]
        assert posts and any("main_menu" in [b.callback_data for b in buttons(m)] for m in posts), text

    # «📚 Вікі ППОС ОНЕУ» — у нижній панелі, з посиланнями на вікі
    assert "📚 Вікі ППОС ОНЕУ" in keyboards.main_menu_texts()
    await u.send("📚 Вікі ППОС ОНЕУ")
    wiki = session.sent(uid)[-1]
    assert config.wiki_url(config.WIKI_PAGE_HOME) in [b.url for b in buttons(wiki)]


async def test_document_step_survives_menu(env):
    """Посеред виходу (крок «надішли підписаний PDF») людина дивиться «Як підписати КЕП» — форма й пости лишаються."""
    app, session, bot, dp = env
    uid = 9602
    u = await _member(dp, bot, uid, "0670009602")
    await u.send("🚪 Вихід з профспілки")
    await u.press("exit_confirm_yes")
    exit_pdf = _last_id(session, uid)
    before_del = deleted(session, uid)
    await u.send("✍️ Як підписати КЕП")
    assert "PAdES-B-LTA" in session.sent(uid)[-1].text
    assert exit_pdf not in deleted(session, uid) and deleted(session, uid) == before_del
    await u.send_document("EXITDOC", name="Заява на вихід (підписано).pdf")      # форма жива — документ приймається
    await u.press("exit_doc1_done")
    assert any(getattr(m, "document", None) == "EXITDOC" for m in session.sent(config.ADMIN_CHAT_ID, "SendDocument"))


async def test_daily_cleanup_keeps_welcome_panel_and_forms(env):
    app, session, bot, dp = env
    a, b = 9603, 9604
    ua = await _member(dp, bot, a, "0670009603")
    ub = await _member(dp, bot, b, "0670009604")
    for u in (ua, ub):
        await u.send("/start")
        await u.send("🔗 Корисні посилання")
    await ub.press("menu_aid")
    await ub.press("aid_want")                                                 # b посеред заявки на допомогу
    await bot.send_message(a, "Сповіщення")                                    # поза розділом — «notice»
    assert "notice" in kinds(a).values()

    async def has_form(chat_id):
        return await app._has_form(bot, chat_id)
    app._FSM["storage"] = dp.storage
    keep_a = {m for m, k in kinds(a).items() if k == "welcome"}
    left_b, gone_b = set(kinds(b)), deleted(session, b)
    await screens.daily_cleanup(bot, has_form)
    assert set(kinds(a)) == keep_a                                             # лишилися привітання з фото (і панель на ньому)
    assert not deleted(session, a) & keep_a
    assert set(kinds(b)) == left_b and deleted(session, b) == gone_b          # чат із незавершеною формою не чіпаємо


def test_seconds_until_kyiv_five():
    kyiv = ZoneInfo("Europe/Kyiv")
    assert screens.seconds_until(5, datetime(2026, 12, 8, 4, 0, tzinfo=kyiv)) == 3600
    assert screens.seconds_until(5, datetime(2026, 12, 8, 5, 0, tzinfo=kyiv)) == 24 * 3600
    # перехід на літній час (29.03.2026, 03:00 → 04:00): з 23:00 до 05:00 — 5 годин
    assert screens.seconds_until(5, datetime(2026, 3, 28, 23, 0, tzinfo=kyiv)) == 5 * 3600
    assert config.CHAT_CLEANUP_HOUR == 5
