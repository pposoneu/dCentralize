"""Службові чати бота з SPILKA (chats.py): звіт про групи, призначення ролей, повідомлення в новий і старий чат,
.env як запасний варіант, збережене призначення, захист тестового бота від бойових чатів, /spilka у групі."""
import itertools
import json

import pytest
from aiogram import Bot
from aiogram.types import Chat, ChatMemberLeft, ChatMemberUpdated, Update, User

import chats
import config
import database as db
import screens
from registry import RegistryError
from tg_mock import BOT_USER, NOW, Actor, MockSession, bot_admin

NEW_ADMIN, AID = -100901, -100902
_upd = itertools.count(70000)


class FakeSpilka:
    """Імітація SPILKA для op chats_report / chats_config."""

    def __init__(self):
        self.reported: list[list[dict]] = []
        self.cfg = {"rev": 0, "roles": {}, "faculty": {}, "set_by": None, "set_at": None}
        self.down = False

    async def chats_report(self, items):
        if self.down:
            raise RegistryError("SPILKA недоступна")
        self.reported.append(items)
        return {"ok": True}

    async def chats_config(self):
        if self.down:
            raise RegistryError("SPILKA недоступна")
        return self.cfg


@pytest.fixture
def env(monkeypatch):
    import ONEU_Profsouz_Bot as app
    import test_e2e
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    screens.setup(bot)
    if "dp" not in test_e2e._DP:
        test_e2e._DP["dp"] = app.build_dispatcher()
    fake = FakeSpilka()
    monkeypatch.setattr(chats, "registry", lambda: fake)
    with db._conn() as con:
        con.execute("DELETE FROM bot_chats")
        con.execute("DELETE FROM kv WHERE k=?", (chats.KV,))
    config.set_spilka_chats({}, {})
    yield session, bot, test_e2e._DP["dp"], fake
    config.set_spilka_chats({}, {})


def test_env_fallback_and_spilka_override():
    assert config.ADMIN_CHAT_ID == -100111 and config.AID_CHAT_ID == -100222
    assert config.DUES_CHAT_ID == -100111                 # не задано в .env — адмін-чат
    assert config.faculty_chat("ФЕУП") == -100111
    config.set_spilka_chats({"admin": NEW_ADMIN, "bogus": 1}, {"ФЕУП": AID})
    try:
        assert config.ADMIN_CHAT_ID == NEW_ADMIN and config.DUES_CHAT_ID == NEW_ADMIN
        assert config.AID_CHAT_ID == -100222              # роль не призначена в SPILKA — з .env
        assert config.faculty_chat("ФЕУП") == AID and config.faculty_chat("ФМЕ") == NEW_ADMIN
        assert {NEW_ADMIN, AID, -100222, -100333} <= config.all_admin_chats()
    finally:
        config.set_spilka_chats({}, {})
    assert config.ADMIN_CHAT_ID == -100111


async def test_bot_reports_groups_and_applies_assignment(env):
    session, bot, dp, fake = env
    owner = User(id=7100, is_bot=False, first_name="Голова")
    for cid, title in ((NEW_ADMIN, "Профком ППОС"), (AID, "Допомога ППОС")):
        ev = ChatMemberUpdated(chat=Chat(id=cid, type="supergroup", title=title), from_user=owner, date=NOW,
                               old_chat_member=ChatMemberLeft(user=BOT_USER), new_chat_member=bot_admin(True))
        await dp.feed_update(bot, Update(update_id=next(_upd), my_chat_member=ev))
    assert {c["chat_id"]: c["title"] for c in db.bot_chats()} == {NEW_ADMIN: "Профком ППОС", AID: "Допомога ППОС"}

    # нічого не призначено — звіт пішов, чати з .env, повідомлень у групи немає
    before = len(session.calls)
    assert await chats.refresh(bot) is not None
    sent = fake.reported[-1]
    assert {x["id"] for x in sent} == {NEW_ADMIN, AID} and all(x["status"] == "administrator" for x in sent)
    assert config.ADMIN_CHAT_ID == -100111
    assert not [c for c in session.calls[before:] if type(c).__name__ == "SendMessage"]

    # Голова призначила в SPILKA адмін-чат і чат допомоги
    fake.cfg = {"rev": 1, "roles": {"admin": NEW_ADMIN, "aid": AID}, "faculty": {}, "set_by": "comitee@pposoneu.org",
                "set_at": "2026-12-13T20:00:00"}
    await chats.refresh(bot)
    assert config.ADMIN_CHAT_ID == NEW_ADMIN and config.AID_CHAT_ID == AID
    hello = session.texts(NEW_ADMIN)[-1]
    assert "призначено в SPILKA" in hello and "адмін-чат" in hello and "comitee@pposoneu.org" in hello
    assert "матеріальну допомогу" in session.texts(AID)[-1]
    bye = session.texts(-100111)[-1]                      # старий адмін-чат дізнається, що його замінено
    assert "інший чат" in bye and "адмін-чат" in bye
    assert "інший чат" in session.texts(-100222)[-1]      # і старий чат допомоги

    # без змін — повторних повідомлень немає; призначення збережене в базі бота
    n = len(session.texts(NEW_ADMIN))
    await chats.refresh(bot)
    assert len(session.texts(NEW_ADMIN)) == n
    assert json.loads(db.get_kv(chats.KV))["roles"] == {"admin": NEW_ADMIN, "aid": AID}

    # перезапуск бота, SPILKA недоступна — діє збережене призначення
    config.set_spilka_chats({}, {})
    fake.down = True
    chats.load_cached()
    assert await chats.refresh(bot) is None
    assert config.ADMIN_CHAT_ID == NEW_ADMIN


async def test_test_bot_ignores_prod_chats(env, monkeypatch):
    session, bot, dp, fake = env
    monkeypatch.setattr(config, "PROD_CHAT_IDS", {NEW_ADMIN})
    fake.cfg = {"rev": 2, "roles": {"admin": NEW_ADMIN, "aid": AID}, "faculty": {"ФМЕ": NEW_ADMIN}}
    await chats.refresh(bot)
    assert config.ADMIN_CHAT_ID == -100111 and config.AID_CHAT_ID == AID and config.faculty_chat("ФМЕ") == -100111
    assert not session.texts(NEW_ADMIN)


async def test_spilka_command_in_group(env):
    session, bot, dp, fake = env
    admin = Actor(dp, bot, 7200, chat_id=-100950, chat_type="supergroup", name="Профбюро ФЕУП")
    await admin.send("/spilka")
    assert -100950 in {c["chat_id"] for c in db.bot_chats()}
    assert fake.reported and -100950 in {x["id"] for x in fake.reported[-1]}
    assert "передано в SPILKA" in session.texts(-100950)[-1]
