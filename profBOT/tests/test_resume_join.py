"""Анкету заповнено, а підписану заяву не надіслано, і бот перезапустився (очікування файлу в пам'яті загублено):
/start продовжує з кроку «надішли PDF». Надіслана заява — «уже на розгляді»; повернута — знову крок «надішли PDF»."""
import pytest
from aiogram import Bot

import config
import database as db
from tg_mock import Actor, MockSession

UID = 5801
RESUME = "підписаної заяви на вступ я ще не отримав"


@pytest.fixture
def env():
    import ONEU_Profsouz_Bot as app
    import test_e2e
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    if "dp" not in test_e2e._DP:                         # роутери можна під'єднати лише один раз
        test_e2e._DP["dp"] = app.build_dispatcher()
    return app, session, bot, test_e2e._DP["dp"]


def app_ok_buttons(method):
    rows = getattr(getattr(method, "reply_markup", None), "inline_keyboard", None) or []
    return [b.callback_data for row in rows for b in row if b.callback_data and b.callback_data.startswith("app_ok_")]


async def test_start_resumes_unsent_application(env):
    app, session, bot, dp = env
    db.add_student(UID, "Коваль Ірина Петрівна", "38П", "+380501234567", "iryna@example.com", "ФЕУП", "Контракт",
                   "Очна", status="applied", member_id="m-resume-5801")
    st = Actor(dp, bot, UID)

    await st.send("/start")                                  # як після перезапуску: форма «чекаю PDF» загублена
    sent = session.texts(UID)
    assert any(RESUME in t for t in sent) and not any("уже на розгляді" in t for t in sent)
    blank = [d for d in session.sent(UID, "SendDocument") if getattr(d.document, "filename", "").startswith("Заява на вступ")]
    assert blank and blank[-1].document.data[:5] == b"%PDF-"   # бланк заяви — ще раз

    await st.send_document("SIGNED-RESUME")                  # бот знову чекає файл — заява йде на розгляд
    await st.press("doc1_done")
    to_admin = session.sent(config.ADMIN_CHAT_ID, "SendDocument")
    assert to_admin and app_ok_buttons(to_admin[-1])
    assert db.join_application_open(UID)

    await st.send("/start")                                  # надіслану заяву вже розглядають
    assert "уже на розгляді" in session.texts(UID)[-1]

    app_id = int(app_ok_buttons(to_admin[-1])[0].rsplit("_", 1)[1])
    assert db.decide_application(app_id, "returned", "Профбюро")
    assert not db.join_application_open(UID)                 # повернуту — знову крок «надішли PDF»
    await st.send("/start")
    assert any(RESUME in t for t in session.texts(UID)[-4:])
