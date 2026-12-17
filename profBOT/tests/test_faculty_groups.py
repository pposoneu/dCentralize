"""Чати ППОС: призначення групи факультету й загального чату в адмін-чаті, персональні посилання-заявки після вступу,
схвалення заявок власника й інших членів, відхилення сторонніх, повторна перевірка заявок, /group, збій створення."""
import itertools

import pytest
from aiogram import Bot
from aiogram.types import Chat, ChatInviteLink, ChatJoinRequest, ChatMemberLeft, ChatMemberUpdated, Update, User

import config
import screens
import database as db
import faculty_groups
import texts
from tg_mock import BOT_USER, NOW, Actor, MockSession, bot_admin

GROUP = -100777          # група факультету ФМЕ
GENERAL = -100888        # загальний чат організації
_upd = itertools.count(50000)


@pytest.fixture
def env():
    import ONEU_Profsouz_Bot as app
    import test_e2e
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    screens.setup(bot)                                   # облік повідомлень для чистого чату
    if "dp" not in test_e2e._DP:                         # роутери можна під'єднати лише один раз
        test_e2e._DP["dp"] = app.build_dispatcher()
    db.set_faculty_group("ФМЕ", GROUP, "Профспілка ФМЕ", "тест")
    db.set_faculty_group("*", GENERAL, "ППОС ОНЕУ — загальний чат", "тест")
    return app, session, bot, test_e2e._DP["dp"]


def member(uid, faculty="ФМЕ", member_id=None):
    db.add_student(uid, "Тест Тестович", "38П", "+380500000000", "t@x.ua", faculty, "Контракт", "Очна",
                   status="member", member_id=member_id or f"m-{uid}")


def created(session):
    return session.sent(kind="CreateChatInviteLink")


def last_text(session, chat_id):
    return session.texts(chat_id)[-1]


def link_for(uid, chat_id):
    inv = db.active_invite(uid, chat_id)
    return inv and inv["link"]


async def request(dp, bot, session, chat_id, user, url=None, title="Чат"):
    session.pending.add((chat_id, user.id))
    link = ChatInviteLink(invite_link=url, creator=BOT_USER, creates_join_request=True, is_primary=False,
                          is_revoked=False) if url else None
    ev = ChatJoinRequest(chat=Chat(id=chat_id, type="supergroup", title=title), from_user=user, user_chat_id=user.id,
                         date=NOW, invite_link=link)
    await dp.feed_update(bot, Update(update_id=next(_upd), chat_join_request=ev))


async def test_admin_chat_assigns_faculty_and_general_chat(env):
    app, session, bot, dp = env
    new_chat = -100999
    owner = User(id=7000, is_bot=False, first_name="Власник")
    ev = ChatMemberUpdated(chat=Chat(id=new_chat, type="supergroup", title="Профспілка ФЕУП"), from_user=owner,
                           date=NOW, old_chat_member=ChatMemberLeft(user=BOT_USER), new_chat_member=bot_admin(True))
    await dp.feed_update(bot, Update(update_id=next(_upd), my_chat_member=ev))
    prompt = session.sent(config.ADMIN_CHAT_ID)[-1]
    datas = [b.callback_data for row in prompt.reply_markup.inline_keyboard for b in row]
    assert f"fgrp:1:{new_chat}" in datas and f"fgrp:g:{new_chat}" in datas and f"fgrp:x:{new_chat}" in datas

    await Actor(dp, bot, 7001).press(f"fgrp:1:{new_chat}")          # кнопка з привата не діє
    assert db.faculty_group("ФЕУП") is None

    admin = Actor(dp, bot, 900, chat_id=config.ADMIN_CHAT_ID, chat_type="group", name="Профбюро")
    await admin.press(f"fgrp:1:{new_chat}")
    assert db.faculty_group("ФЕУП")["chat_id"] == new_chat
    assert "✅" in session.sent(kind="EditMessageText")[-1].text
    await admin.send("/groups")
    report = last_text(session, config.ADMIN_CHAT_ID)
    assert "ФЕУП — «" in report and "Загальний чат — «" in report and "ЗФН — не підключено" in report


async def test_welcome_ends_with_personal_join_request_links(env):
    app, session, bot, dp = env
    member(7101, member_id="m-7101")
    await app._welcome_new_member(bot, 7101)
    made = created(session)
    assert [m.chat_id for m in made] == [GROUP, GENERAL]
    assert all(m.creates_join_request and m.member_limit is None and m.name == "Член ППОС №m-7101" for m in made)
    sent = session.texts(7101)
    assert sent[0] == texts.MEMBER_WELCOME_TEXT
    msg = sent[1].rstrip().splitlines()
    assert msg[-2] == texts.CHAT_LINK_FACULTY.format(faculty="ФМЕ", link=link_for(7101, GROUP))
    assert msg[-1] == texts.CHAT_LINK_GENERAL.format(link=link_for(7101, GENERAL))
    assert "Членський внесок" in sent[2]                  # далі — як і раніше: внески, клавіатура

    await Actor(dp, bot, 7101).send("/group")              # ще не подав заявку — ті самі посилання, нових немає
    assert len(created(session)) == 2
    assert link_for(7101, GROUP) in last_text(session, 7101)


async def test_owner_request_approved_and_link_revoked(env):
    app, session, bot, dp = env
    member(7201)
    await Actor(dp, bot, 7201).send("/group")
    url = link_for(7201, GROUP)
    me = User(id=7201, is_bot=False, first_name="Власник")
    await request(dp, bot, session, GROUP, me, url)
    assert session.members[(GROUP, 7201)] == "member"
    assert [r.invite_link for r in session.sent(kind="RevokeChatInviteLink")] == [url]
    assert db.group_invite(url)["used_by"] == "7201" and db.active_invite(7201, GROUP) is None
    assert last_text(session, 7201) == texts.CHAT_APPROVED.format(chat=texts.CHAT_FACULTY.format(faculty="ФМЕ"))

    await Actor(dp, bot, 7201).send("/group")              # у групі вже є — лише загальний чат
    text = last_text(session, 7201)
    assert "ти вже там" in text and link_for(7201, GENERAL) in text and len(created(session)) == 2


async def test_strangers_declined_members_approved(env):
    app, session, bot, dp = env
    member(7301, member_id="m-7301")
    await Actor(dp, bot, 7301).send("/group")
    url = link_for(7301, GROUP)

    outsider = User(id=99001, is_bot=False, first_name="Сторонній")
    await request(dp, bot, session, GROUP, outsider, url)
    assert [m.user_id for m in session.sent(kind="DeclineChatJoinRequest")] == [99001]
    assert "№m-7301" in last_text(session, config.ADMIN_CHAT_ID)
    assert last_text(session, 7301) == texts.CHAT_LINK_MISUSED.format(chat=texts.CHAT_FACULTY.format(faculty="ФМЕ"))
    assert db.active_invite(7301, GROUP)                    # посилання й далі чинне для власника

    member(7302, faculty="ФЕУП")                            # член іншого факультету — не в групу ФМЕ
    other = User(id=7302, is_bot=False, first_name="ФЕУП")
    await request(dp, bot, session, GROUP, other, url)
    assert 7302 in [m.user_id for m in session.sent(kind="DeclineChatJoinRequest")]
    await request(dp, bot, session, GENERAL, other, link_for(7301, GENERAL))   # а в загальний чат — так
    assert session.members[(GENERAL, 7302)] == "member"

    stranger = User(id=99002, is_bot=False, first_name="Гість")    # за загальним посиланням групи — вирішують люди
    await request(dp, bot, session, GROUP, stranger)
    assert (GROUP, 99002) in session.pending


async def test_missed_request_approved_later(env):
    app, session, bot, dp = env
    member(7401)
    await Actor(dp, bot, 7401).send("/group")
    session.pending.add((GROUP, 7401))                      # заявку подано, поки бот не працював
    assert await faculty_groups.approve_pending(bot) == 1
    assert session.members[(GROUP, 7401)] == "member" and db.active_invite(7401, GROUP) is None
    session.pending.add((GENERAL, 7401))                    # друга — через кнопку «Перевірити заявку»
    await Actor(dp, bot, 7401).press("fgroup_new")
    assert session.members[(GENERAL, 7401)] == "member"
    assert last_text(session, 7401) == texts.CHAT_APPROVED.format(chat=texts.CHAT_GENERAL)


async def test_no_chats_not_member_already_in(env):
    app, session, bot, dp = env
    member(7501, faculty="ЗФН")                              # групи факультету немає — лише загальний чат
    await app._welcome_new_member(bot, 7501)
    assert [m.chat_id for m in created(session)] == [GENERAL]

    member(7502)
    session.members[(GROUP, 7502)] = "member"
    session.members[(GENERAL, 7502)] = "member"
    await Actor(dp, bot, 7502).send("/group")
    assert last_text(session, 7502) == texts.CHATS_ALL_IN

    db.add_student(7503, "Х", "1", "+380500000001", "x@x.ua", "ФМЕ", "Контракт", "Очна")   # ще не член
    await Actor(dp, bot, 7503).send("/group")
    assert last_text(session, 7503) == texts.CHATS_MEMBERS_ONLY


async def test_link_failure_warns_admins_once(env):
    app, session, bot, dp = env
    db.set_kv(f"fgroup_warn:{GROUP}", "0")
    db.set_kv(f"fgroup_warn:{GENERAL}", "0")
    session.fail_invites = True
    member(7601)
    member(7602)
    await app._welcome_new_member(bot, 7601)
    assert texts.CHAT_ERROR.format(chat="Група профспілкової організації факультету ФМЕ") in session.texts(7601)[1]
    assert "Членський внесок" in session.texts(7601)[2]    # привітання не зірвалося
    await app._welcome_new_member(bot, 7602)
    warns = [t for t in session.texts(config.ADMIN_CHAT_ID) if "Не вдалося створити посилання" in t]
    assert len(warns) == 2                                  # по одному на кожен чат, не на кожного члена
