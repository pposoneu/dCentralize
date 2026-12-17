"""Заява на вступ через SPILKA (REGISTRY_BACKEND=spilka): перевірка ШІ-агентом → реєстрація → профком/профбюро →
рішення з протоколу; «підпишу власноруч»; «🔗 Корисні посилання» та інструкція з КЕП."""
import pytest
from aiogram import Bot

import config
import screens
import database as db
import registry as regmod
from tg_mock import Actor, MockSession


def buttons(method):
    kb = getattr(method, "reply_markup", None)
    rows = getattr(kb, "inline_keyboard", None) or []
    return [b for row in rows for b in row]


class ReviewRegistry(regmod.LocalRegistry):
    reviews = True

    def __init__(self):
        super().__init__()
        self.submitted, self.states = [], {}
        self.queue, self.posted, self.decided = [], [], []

    async def submit_application(self, member_id, tg_id, files, allow_unsigned=False):
        aid = len(self.submitted) + 1
        self.submitted.append({"member_id": member_id, "tg_id": tg_id, "files": files, "allow_unsigned": allow_unsigned})
        self.states[aid] = {"application_id": aid, "status": "checking"}
        return {"application_id": aid, "status": "checking"}

    async def application_status(self, application_id, member_id):
        assert member_id
        return self.states[application_id]

    # екстрений режим SPILKA: Telegram-група розгляду заяв
    queue, posted, decided = [], [], []

    async def review_queue(self, limit=2):
        return {"channel": "telegram", "items": [it for it in self.queue if it["application_id"] not in
                                                 {p for p, _c in self.posted}][:limit]}

    async def review_posted(self, application_id, chat):
        self.posted.append((application_id, chat))
        return {}

    async def review_decide(self, application_id, decision, actor, comment=""):
        if any(d[0] == application_id for d in self.decided):
            raise regmod.RegistryError("SPILKA application_review_decide: Цю заяву вже розглянуто")
        self.decided.append((application_id, decision, actor))
        by = f"Telegram-група розгляду заяв: {actor}"
        self.states[application_id] = (
            {"status": "approved", "decided_by": by, "review_channel": "telegram"} if decision == "approved" else
            {"status": "needs_fix", "returned": True, "decided_by": by, "review_channel": "telegram",
             "problems": ["документ, найімовірніше, підписано некоректно — підпишіть заяву ще раз і надішліть її повторно"]})
        return self.states[application_id]


@pytest.fixture
async def env(monkeypatch):
    import ONEU_Profsouz_Bot as app
    import test_e2e
    rr = ReviewRegistry()
    monkeypatch.setattr(regmod, "_registry", rr)

    async def no_wait(bot):
        return None

    monkeypatch.setattr(app, "_check_soon", no_wait)
    session = MockSession()
    bot = Bot("123456:TEST", session=session)
    screens.setup(bot)                                   # облік повідомлень для чистого чату
    if "dp" not in test_e2e._DP:
        test_e2e._DP["dp"] = app.build_dispatcher()
    return app, session, bot, test_e2e._DP["dp"], rr


async def _register(st, fio, phone, fac="ФЕУП", grp="21Е"):
    await st.press("member_no")
    await st.send(fio)
    await st.send_contact(phone)
    await st.send("ira@example.com")
    await st.press(f"fac_{fac}")
    await st.send(grp)
    await st.press("form_contract")
    await st.press("study_ochna")


async def test_join_via_spilka_review(env):
    app, session, bot, dp, rr = env
    uid = 8801
    st = Actor(dp, bot, uid)
    await _register(st, "Коваль Ірина Петрівна", "+380501119988")
    assert db.get_student(uid)["member_id"]
    kep = [m for m in session.sent(uid) if "Як підписати заяву" in (getattr(m, "text", "") or "")]
    assert kep and {"https://id.gov.ua/sign", "https://czo.gov.ua/verify"} <= {b.url for b in buttons(kep[-1])}
    admin_before = len(session.sent(config.ADMIN_CHAT_ID))
    await st.send_document("SIGNED_A")
    await st.press("doc1_done")
    sub = rr.submitted[-1]
    assert sub["files"][0]["content"].startswith(b"%PDF") and sub["files"][0]["kind"] == "zayava_vstup"
    assert sub["member_id"] == db.get_student(uid)["member_id"] and not sub["allow_unsigned"]
    assert any("ШІ-агент ППОС перевіряє" in t for t in session.texts(uid))
    assert len(session.sent(config.ADMIN_CHAT_ID)) == admin_before       # кнопок профбюро в Telegram більше немає
    # перевірка не пройдена → пояснення, бот знову чекає файл
    rr.states[1] = {"status": "needs_fix", "problems": ["Заява на вступ: заяву підписано КЕП іншої особи («Шевчук Андрій»)"]}
    assert await app.check_spilka_applications(bot) == 1
    msg = session.sent(uid)[-1]
    assert "Заяву не прийнято до розгляду" in msg.text and "іншої особи" in msg.text
    assert not any((b.callback_data or "").startswith("app_unsigned_") for b in buttons(msg))   # підпис є, але чужий
    assert await app.check_spilka_applications(bot) == 0
    await st.send_document("SIGNED_B")
    await st.press("doc1_done")
    assert len(rr.submitted) == 2
    rr.states[2] = {"status": "registered", "reg_number": "15-З", "reg_date": "2026-11-28", "warnings": []}
    await app.check_spilka_applications(bot)
    assert "Заяву зареєстровано за № 15-З від 28.11.2026" in session.texts(uid)[-1]
    rr.states[2] = {"status": "delegated", "unit_name": "профспілкове бюро ФЕУП"}
    await app.check_spilka_applications(bot)
    assert "профспілкове бюро ФЕУП" in session.texts(uid)[-1]
    rr.states[2] = {"status": "approved", "protocol": {"number": "16", "date": "2026-12-03"}}
    await app.check_spilka_applications(bot)
    assert db.get_student(uid)["status"] == "member"
    assert any("Тебе прийнято до ППОС ОНЕУ (протокол № 16 від 03.12.2026)" in t for t in session.texts(uid))
    assert await app.check_spilka_applications(bot) == 0


async def test_no_kep_sign_by_hand_and_rejection(env):
    app, session, bot, dp, rr = env
    uid = 8802
    st = Actor(dp, bot, uid)
    await _register(st, "Мороз Денис Олегович", "+380671119977", fac="ФМЕ", grp="11М")
    await st.send_document("SCAN")
    await st.press("doc1_done")
    n = len(rr.submitted)
    rr.states[n] = {"status": "needs_fix", "problems": ["Заява на вступ: кваліфікованого електронного підпису (КЕП) не знайдено"]}
    await app.check_spilka_applications(bot)
    btn = [b for b in buttons(session.sent(uid)[-1]) if (b.callback_data or "").startswith("app_unsigned_")][0]
    await st.press(btn.callback_data)
    assert rr.submitted[-1]["allow_unsigned"] is True and len(rr.submitted) == n + 1
    assert any("передай оригінал" in t for t in session.texts(uid))
    rr.states[n + 1] = {"status": "registered", "reg_number": "16-З", "reg_date": "2026-11-28",
                        "warnings": ["Заява на вступ без КЕП: заявник подає оригінал із власноручним підписом до профбюро"]}
    await app.check_spilka_applications(bot)
    assert "оригінал заяви з власноручним підписом" in session.texts(uid)[-1]
    await st.press(btn.callback_data)                     # повторне натискання — без нового подання
    assert len(rr.submitted) == n + 1
    rr.states[n + 1] = {"status": "rejected", "protocol": {"number": "17", "date": "2026-12-04"}}
    await app.check_spilka_applications(bot)
    assert db.get_student(uid)["status"] == "rejected" and "відмовлено" in session.texts(uid)[-1]


async def test_links_menu_and_kep_help(env):
    app, session, bot, dp, rr = env
    uid = 8803
    st = Actor(dp, bot, uid)
    await st.send("/links")
    menu = session.sent(uid)[-1]
    labels = [b.text for b in buttons(menu)]
    assert "Корисні посилання" in menu.text and labels[0] == "✍️ Як підписати КЕП"
    assert {"Підпис документів (КЕП)", "Де отримати КЕП", "ППОС ОНЕУ"} <= set(labels)
    await st.press("links_g_1")
    group = session.calls[-1]
    assert any("monobank.ua" in (b.url or "") for b in buttons(group))
    await st.send("✍️ Як підписати КЕП")
    kep = session.sent(uid)[-1]
    assert "monoКЕП" in kep.text and "PAdES" in kep.text
    assert any(b.callback_data == "kep_pics" for b in buttons(kep))
    await st.press("kep_pics")
    assert session.sent(uid, "SendMediaGroup")


def _item(aid, fio, faculty="ФЕУП", group="21Е"):
    return {"application_id": aid, "fio": fio, "faculty": faculty, "group": group, "form": "Контракт",
            "study_type": "Очна", "reg_number": f"{20 + aid}-З", "reg_date": "2026-12-02", "unsigned": False,
            "check": ["✅ КЕП: " + fio + " — підписувач = заявник", "✅ Формат: PAdES-B-LTA",
                      "✅ ПІБ підписувача збігається з реєстром членів"],
            "files": [{"name": f"Заява № {20 + aid}-З (зареєстровано).pdf", "mime": "application/pdf",
                       "content": b"%PDF-1.7 registered"},
                      {"name": "заява.pdf", "mime": "application/pdf", "content": b"%PDF-1.7 signed"}]}


async def test_emergency_telegram_group_review(env):
    """Екстрений режим SPILKA: зареєстрована заява → Telegram-група з кнопками, як раніше; рішення групи → SPILKA."""
    app, session, bot, dp, rr = env
    uid = 8804
    st = Actor(dp, bot, uid)
    await _register(st, "Ткач Софія Андріївна", "+380501119966")
    await st.send_document("SIGNED_T")
    await st.press("doc1_done")
    aid = len(rr.submitted)
    rr.states[aid] = {"status": "registered", "reg_number": f"{20 + aid}-З", "reg_date": "2026-12-02",
                      "warnings": [], "review_channel": "telegram"}
    await app.check_spilka_applications(bot)
    assert "передано на розгляд профбюро" in session.texts(uid)[-1]
    # заява з файлами — у групу розгляду заяв (ФЕУП → адмін-група), кнопки «Прийняти» / «Повернути»
    rr.queue.append(_item(aid, "Ткач Софія Андріївна"))
    before = len(session.sent(config.ADMIN_CHAT_ID))
    assert await app.check_spilka_review_queue(bot) == 1
    sent = session.sent(config.ADMIN_CHAT_ID)[before:]
    assert [type(m).__name__ for m in sent] == ["SendDocument", "SendDocument"]
    cap = sent[0].caption
    assert "Нова заявка на вступ" in cap and "Ткач Софія Андріївна" in cap and f"№ {20 + aid}-З від 02.12.2026" in cap
    assert "Перевірка ШІ-агента SPILKA" in cap and "PAdES-B-LTA" in cap and "Файлів: 2" in cap
    assert sent[0].document.filename.startswith("Заява №") and sent[1].document.filename == "заява.pdf"
    assert {b.callback_data for b in buttons(sent[0])} == {f"sapp_ok_{aid}", f"sapp_no_{aid}"}
    assert rr.posted == [(aid, config.ADMIN_CHAT_ID)]
    assert await app.check_spilka_review_queue(bot) == 0                  # повторно не надсилається
    # не з адмін-групи — без доступу
    await Actor(dp, bot, 555).press(f"sapp_ok_{aid}")
    assert not rr.decided
    # «❌ Повернути на доопрацювання» → заявник отримує пояснення, бот знову чекає файл
    admin = Actor(dp, bot, 42, chat_id=config.ADMIN_CHAT_ID, chat_type="supergroup", name="Олег")
    await admin.press(f"sapp_no_{aid}")
    assert rr.decided == [(aid, "returned", "Олег")]
    assert any("Заявку повернуто на доопрацювання (Олег)" in t for t in session.texts(config.ADMIN_CHAT_ID))
    msg = [t for t in session.texts(uid) if "повернуто на доопрацювання" in t][-1]
    assert "підписано некоректно" in msg and "Олег" not in msg
    await admin.press(f"sapp_ok_{aid}")                                   # уже розглянуто — лише попередження
    assert len(rr.decided) == 1
    assert [m for m in session.calls if type(m).__name__ == "AnswerCallbackQuery" and m.show_alert
            and "розглянуто" in (m.text or "")]
    # повторне подання → «✅ Прийняти» → член ППОС, привітання
    await st.send_document("SIGNED_T2")
    await st.press("doc1_done")
    aid2 = len(rr.submitted)
    assert aid2 == aid + 1
    rr.states[aid2] = {"status": "registered", "reg_number": f"{20 + aid2}-З", "reg_date": "2026-12-02",
                       "warnings": [], "review_channel": "telegram"}
    await app.check_spilka_applications(bot)
    rr.queue.append(_item(aid2, "Ткач Софія Андріївна"))
    assert await app.check_spilka_review_queue(bot) == 1
    await admin.press(f"sapp_ok_{aid2}")
    assert rr.decided[-1] == (aid2, "approved", "Олег")
    assert db.get_student(uid)["status"] == "member"
    assert any("Тебе прийнято до ППОС ОНЕУ" in t for t in session.texts(uid))
