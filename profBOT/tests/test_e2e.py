"""Наскрізна перевірка бота: реєстрація → заява → рішення профбюро → реєстр/документи (імітація SPILKA)
→ підписка на внески → «Сплата внесків» → «Витрати ППОС» → комісії/клуби → вихід."""
import sqlite3

import pytest
from aiogram import Bot

import config
import screens
import database as db
import dues_payment
import mono
from mono_mock import MonoMock
from registry import registry
from tg_mock import Actor, MockSession

STUDENT = 5501
ADMIN = 900


def buttons(method):
    kb = getattr(method, "reply_markup", None)
    rows = getattr(kb, "inline_keyboard", None) or []
    return [b for row in rows for b in row]


_DP = {}


@pytest.fixture
async def env(aiohttp_server, monkeypatch):
    import ONEU_Profsouz_Bot as app
    bank = MonoMock()
    server = await aiohttp_server(bank.app())
    monkeypatch.setattr(mono, "_client", mono.MonoClient("test-token", str(server.make_url(""))))
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    screens.setup(bot)                                   # облік повідомлень для чистого чату
    dues_payment.setup(bot, "test_profbot")
    import complaints
    complaints.set_complaints_bot(bot)
    if "dp" not in _DP:                                  # роутери можна під'єднати лише один раз
        _DP["dp"] = app.build_dispatcher()
    dp = _DP["dp"]
    student = Actor(dp, bot, STUDENT)
    admin = Actor(dp, bot, ADMIN, chat_id=config.ADMIN_CHAT_ID, chat_type="group", name="Профбюро")
    return app, session, bot, bank, student, admin


async def test_full_member_lifecycle(env):
    app, session, bot, bank, st, admin = env

    # --- /start: привітання з посиланнями на вікі ---
    await st.send("/start")
    welcome = [t for t in session.texts(STUDENT) if "Вас вітає" in t][0]
    assert config.wiki_url("Що таке профспілка") in welcome and config.wiki_url("Фінанси Профспілки") in welcome

    # --- реєстрація ---
    await st.press("member_no")
    await st.send("Петренко Олена Іванівна")
    await st.send_contact("+380501112233")
    await st.send("olena@example.com")
    await st.press("fac_ФЕУП")
    await st.send("38П")
    await st.press("form_contract")
    await st.press("study_ochna")
    s = db.get_student(STUDENT)
    assert s["status"] == "applied" and s["member_id"]                      # запис у реєстрі (імітація SPILKA)
    found = await registry().find_member(tg_id=str(STUDENT))
    assert found["status"] == "applied" and found["fio"] == "Петренко Олена Іванівна"
    docs = session.sent(STUDENT, "SendDocument")
    caps = {d.caption: d.document for d in docs}
    for cap, fname in (("📜 Статут ППОНУ", "Статут_ППОНУ_2020.pdf"), ("📜 Положення про ППОС ОНЕУ", "Положення_ППОС_ОНЕУ_2025.pdf")):
        assert cap in caps                                                     # PDF для ознайомлення
        assert isinstance(caps[cap], str) or caps[cap].filename == fname       # файлом або вже за file_id
    zayava = [d for d in docs if getattr(d.document, "filename", "") == "Заява на вступ до Профспілки — Олена ПЕТРЕНКО.pdf"]
    assert zayava and zayava[0].document.data[:5] == b"%PDF-"                       # заява за бланком 33, PDF
    assert not (config.DATA_DIR / "generated").exists() or not any((config.DATA_DIR / "generated").iterdir())

    # --- підписаний документ → профбюро ---
    await st.send_document("SIGNED1")
    await st.press("doc1_done")
    to_admin = session.sent(config.ADMIN_CHAT_ID, "SendDocument")[-1]
    ok_btn = [b for b in buttons(to_admin) if b.callback_data.startswith("app_ok_")][0]

    # підроблена кнопка з привату не спрацьовує
    await st.press(ok_btn.callback_data)
    assert db.get_student(STUDENT)["status"] == "applied"

    # --- профбюро приймає ---
    await admin.press(ok_btn.callback_data)
    assert db.get_student(STUDENT)["status"] == "member"
    member = await registry().find_member(tg_id=str(STUDENT))
    assert member["status"] == "member"
    con = sqlite3.connect(registry().db)
    docs = con.execute("SELECT kind, path FROM documents WHERE member_id=?", (member["member_id"],)).fetchall()
    assert [d[0] for d in docs] == ["zayava_vstup"]
    assert open(docs[0][1], "rb").read().startswith(b"%PDF")                # файл завантажено з Telegram
    offer = [m for m in session.sent(STUDENT) if "Членський внесок — 40 ₴" in (getattr(m, "text", "") or "")][-1]
    assert "Куди витрачаються наші внески:" in offer.text
    assert [b.callback_data for b in buttons(offer)] == ["dues_subscribe"]
    # повторне натискання не дублює рішення
    before = len(session.sent(STUDENT))
    await admin.press(ok_btn.callback_data)
    assert len(session.sent(STUDENT)) == before

    # --- «Сплата внесків»: кнопка є, поки немає підписки ---
    await st.press("menu_dues")
    screen = session.sent(STUDENT)[-1]
    assert "Поки що внесків від тебе не надходило" in screen.text
    assert [b.callback_data for b in buttons(screen)] == ["dues_subscribe", "main_menu"]     # + «◀️ Головне меню»
    await st.press("dues_subscribe")
    pay = session.sent(STUDENT)[-1]
    assert any((b.url or "").startswith("https://pay.mbnk.biz/") for b in buttons(pay))
    sid = db.current_subscription(STUDENT)["sub_id"]

    # оплата в банку → опитування → повідомлення й текст «скільки сплачено»
    bank.pay(sid)
    await mono.sync_all(dues_payment.notify_event)
    msgs = session.texts(STUDENT)
    assert any("підключено" in t for t in msgs) and any("сплачено" in t for t in msgs)
    await st.press("menu_dues")
    screen = session.sent(STUDENT)[-1]
    assert "40 ₴" in screen.text and "Автоматична сплата підключена" in screen.text
    assert [b.callback_data for b in buttons(screen)] == ["main_menu"]         # лише «◀️ Головне меню» — вже підписаний
    assert "UA07" not in screen.text

    # --- «Витрати ППОС» ---
    await st.press("menu_expenses")
    exp = session.sent(STUDENT)[-1]
    assert "Витрати ППОС ОНЕУ" in exp.text
    assert [b.url for b in buttons(exp) if b.url] == [config.wiki_url("Фінанси Профспілки")]
    assert "main_menu" in [b.callback_data for b in buttons(exp)]

    # --- головне меню: посилання на «Головна» ---
    await st.send("📲 Головне меню")
    nav = session.sent(STUDENT)[-1]
    assert config.wiki_url("Головна") in [b.url for b in buttons(nav)]

    # --- комісії: текст+картинка з SPILKA, статичне посилання на вікі ---
    await st.press("menu_commissions")
    await st.press("comm_05")
    card = session.sent(STUDENT, "SendPhoto")[-1]
    assert "Комісія захисту прав студентів" in card.caption
    urls = [b.url for b in buttons(card) if b.url]
    assert urls == [config.wiki_url("Комісія захисту прав студентів")]
    await st.press("comm_04")                                                # сторінки у вікі немає — без посилання
    assert not [b.url for b in buttons(session.sent(STUDENT, "SendPhoto")[-1]) if b.url]
    assert "complaint_start" in [b.callback_data for b in buttons(card)]

    # --- анонімна скарга: в адмін-чат без Telegram ID і юзернейму ---
    await st.press("complaint_start")
    await st.press("complaint_cat_anon")
    await st.send("Викладач вимагає гроші за залік")
    note = session.sent(config.COMPLAINTS_CHAT_ID)[-1]
    assert "Викладач вимагає гроші за залік" in note.text and "Нова скарга" in note.text
    assert str(STUDENT) not in note.text and f"u{STUDENT}" not in note.text and "ID" not in note.text

    # --- клуби: лише текст і картинка; повторно — з кешу file_id ---
    await st.press("club_board_games")
    first = session.sent(STUDENT, "SendPhoto")[-1]
    assert [b.callback_data for b in buttons(first)] == ["menu_clubs"]
    await st.press("club_board_games")
    second = session.sent(STUDENT, "SendPhoto")[-1]
    assert isinstance(second.photo, str)                                     # file_id, без повторного завантаження

    # --- матеріальна допомога: посилання на вікі ---
    await st.press("menu_aid")
    aid = session.sent(STUDENT)[-1]
    assert [b.url for b in buttons(aid) if b.url] == [config.wiki_url("Положення про виплати"),
                                                      config.wiki_url("Комісія захисту прав студентів")]

    # --- кнопка нижньої панелі посеред заявки: відкривається розділ, а не стає «ситуацією» ---
    await st.press("aid_want")
    assert "Опишіть" in session.sent(STUDENT)[-1].text
    await st.send("🔗 Корисні посилання")
    shown = session.sent(STUDENT)[-1]
    assert shown.text.startswith("🔗 <b>Корисні посилання</b>")                # розділ, не крок заявки
    before = len(session.sent(STUDENT))
    await st.send("Просто текст")                                            # форму скасовано
    assert not any("Бажаєте додати" in (m.text or "") for m in session.sent(STUDENT)[before:])

    # --- заявка на допомогу йде в адмін-чат без Telegram ID ---
    await st.press("aid_want")
    await st.send("Пожежа в гуртожитку")
    await st.press("aid_add_doc_no")
    card = session.sent(config.AID_CHAT_ID)[-1]
    assert "Пожежа в гуртожитку" in card.text and "Нова заявка на матеріальну допомогу" in card.text
    assert str(STUDENT) not in card.text and "ID" not in card.text
    assert [b.callback_data[:9] for b in buttons(card)] == ["aidapp_ok", "aidapp_no"]

    # --- вихід ---
    await st.press("exit_confirm_yes")
    exit_doc = session.sent(STUDENT, "SendDocument")[-1]
    assert exit_doc.document.filename == "Заява на вихід із Профспілки — Олена ПЕТРЕНКО.pdf"
    assert exit_doc.document.data[:5] == b"%PDF-"
    await st.send_document("EXIT0")                                          # окремий .p7s — не для архіву
    assert "PAdES-B-LTA" in session.sent(STUDENT)[-1].text
    await st.press("exit_doc1_done")
    assert "Спершу надішліть документ" in session.sent(STUDENT)[-1].text
    await st.send_document("EXIT1", name="Заява на вихід (підписано).pdf")
    await st.press("exit_doc1_done")
    to_admin = session.sent(config.ADMIN_CHAT_ID, "SendDocument")[-1]
    ok = [b for b in buttons(to_admin) if b.callback_data.startswith("app_ok_")][0]
    await admin.press(ok.callback_data)
    assert (await registry().find_member(tg_id=str(STUDENT)))["status"] == "left"
    assert sid in bank.removed                                               # списання припинено
    assert db.get_student(STUDENT) is None                                   # локально персональних даних немає


async def test_existing_member_by_contact(env):
    app, session, bot, bank, st, admin = env
    reg = registry()
    await reg.upsert_member({"fio": "Коваль Андрій", "phone": "0671234567", "faculty": "ФМЕ", "group": "12",
                             "form": "Бюджет", "study_type": "Очна", "status": "member"})
    other = Actor(st.dp, bot, 7702)
    await other.press("member_yes")
    await other.send_contact("+380671234567", user_id=999)                   # чужий контакт — відмова
    assert db.get_student(7702) is None
    await other.send_contact("+380671234567")
    s = db.get_student(7702)
    assert s and s["status"] == "member" and s["fio"] == "Коваль Андрій"
    assert (await reg.find_member(tg_id="7702"))["match"] == "tg"            # Telegram прив'язано в реєстрі


async def test_name_match_needs_bureau_confirmation(env):
    app, session, bot, bank, st, admin = env
    await registry().upsert_member({"fio": "Мельник Ірина", "phone": "0931112233", "faculty": "ФФБС",
                                    "group": "21Ф", "form": "Контракт", "study_type": "Очна", "status": "member"})
    u = Actor(st.dp, bot, 7703)
    await u.press("member_yes")
    await u.send("✍️ Ввести ПІБ вручну")
    await u.send("Мельник Ірина Петрівна")
    await u.press("chkfac_ФФБС")
    await u.send("21Ф")
    assert db.get_student(7703) is None                                      # без підтвердження доступу немає
    req = [m for m in session.sent(config.ADMIN_CHAT_ID) if "Запит на прив'язку" in (getattr(m, "text", "") or "")][-1]
    await admin.press([b for b in buttons(req) if b.callback_data.startswith("link_ok_")][0].callback_data)
    assert db.get_student(7703)["status"] == "member"


async def test_return_for_correction_then_resend(env):
    app, session, bot, bank, st, admin = env
    u = Actor(st.dp, bot, 7704)
    await u.press("member_no")
    await u.send("Шевчук Марія")
    await u.send_contact("+380661234567")
    await u.send("m@example.com")
    await u.press("fac_ФМЕ")
    await u.send("11М")
    await u.press("form_budget")
    await u.press("study_zaochna")
    await u.send_document("BAD1")
    await u.press("doc1_done")                    # бюджет без заяви про стипендію (STIPEND_DEDUCTION_DOCS=false)
    msg = session.sent(config.ADMIN_CHAT_ID, "SendDocument")[-1]
    no = [b for b in buttons(msg) if b.callback_data.startswith("app_no_")][0]
    await admin.press(no.callback_data)
    assert "підписано некоректно" in session.texts(7704)[-1]
    await u.send_document("GOOD1")                # бот знову чекає документ
    await u.press("doc1_done")
    msg2 = session.sent(config.ADMIN_CHAT_ID, "SendDocument")[-1]
    assert msg2.document == "GOOD1"
    assert db.get_student(7704)["status"] == "applied"


async def test_registry_down_goes_to_queue(env, monkeypatch):
    app, session, bot, bank, st, admin = env
    from registry import RegistryError
    reg = registry()

    async def down(*a, **k):
        raise RegistryError("SPILKA недоступний")

    u = Actor(st.dp, bot, 7705)
    monkeypatch.setattr(reg, "upsert_member", down)
    monkeypatch.setattr(reg, "find_member", down)
    await u.press("member_no")
    await u.send("Бондар Олег")
    await u.send_contact("+380631112244")
    await u.send("o@example.com")
    await u.press("fac_ФМОІТ")
    await u.send("31І")
    await u.press("form_contract")
    await u.press("study_ochna")
    assert any("реєстр оновиться трохи згодом" in t for t in session.texts(7705))
    assert db.get_student(7705)["member_id"] is None and db.outbox_size() >= 1
    monkeypatch.undo()
    monkeypatch.setattr(mono, "_client", mono._client)
    import sqlite3
    with sqlite3.connect(db.DB_PATH) as con:
        con.execute("UPDATE outbox SET next_try=0")
    import sync_worker
    await sync_worker.process_outbox(bot)
    assert db.get_student(7705)["member_id"]       # після відновлення SPILKA запис створено
