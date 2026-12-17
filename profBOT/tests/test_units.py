
import pytest

import ai_agent
import config
import finance
from registry import LocalRegistry
from secure import FieldCipher, normalize_name, normalize_phone


# ---------- шифрування й нормалізація ----------

def test_field_cipher_roundtrip(tmp_path):
    c = FieldCipher.from_env_or_file("", tmp_path / "k")
    enc = c.encrypt("Сушков Іван")
    assert enc.startswith("e1.") and "Сушков" not in enc
    assert c.decrypt(enc) == "Сушков Іван"
    assert c.decrypt("відкритий старий текст") == "відкритий старий текст"
    assert FieldCipher.from_env_or_file("", tmp_path / "k").decrypt(enc) == "Сушков Іван"   # ключ із файлу


def test_normalize():
    assert normalize_phone("067 123 45 67") == "+380671234567"
    assert normalize_phone("+38 (067) 123-45-67") == "+380671234567"
    assert normalize_name("  ШЕВЧЕНКО   Тарас Григорович") == "шевченко тарас"
    assert normalize_name("Об’єднаний Ім'я") == normalize_name("Обʼєднаний ім'я")


# ---------- локальна імітація SPILKA ----------

async def test_local_registry_flow(tmp_path):
    reg = LocalRegistry(tmp_path, config.BASE_DIR / "test_data" / "content.json")
    res = await reg.upsert_member({"tg_id": "77", "fio": "Петренко Олена Іванівна", "phone": "0501112233",
                                   "email": "o@x.ua", "faculty": "ФЕУП", "group": "38П", "form": "Контракт",
                                   "study_type": "Очна", "status": "applied"})
    mid = res["member_id"]
    assert (await reg.find_member(tg_id="77"))["match"] == "tg"
    by_phone = await reg.find_member(phone="+380501112233")
    assert by_phone["match"] == "phone" and by_phone["fio"] == "Петренко Олена Іванівна"
    by_name = await reg.find_member(name="петренко олена", faculty="ФЕУП", group="38 п")
    assert by_name["match"] == "name" and "phone" not in by_name           # без контактів при збігу за ПІБ
    assert await reg.find_member(name="петренко олена", faculty="ФМЕ") is None
    await reg.set_status(mid, "member", "тест")
    assert (await reg.find_member(tg_id="77"))["status"] == "member"
    doc = await reg.add_document(mid, "zayava_vstup", "Заява", "z.pdf", "application/pdf", b"%PDF", {})
    assert doc["document_id"].startswith("d-")
    raw_db = (tmp_path / "local_spilka.db").read_bytes()
    assert "Петренко".encode() not in raw_db and b"0501112233" not in raw_db   # ПІБ і телефон зашифровано


async def test_local_content_and_media(tmp_path):
    reg = LocalRegistry(tmp_path, config.BASE_DIR / "test_data" / "content.json")
    comms = await reg.content("commissions")
    assert [c["short"] for c in comms][:2] == ["Юридична комісія", "КЗПС"]
    img = comms[0]["image"]
    data, mime = await reg.media(img["id"])
    assert mime == "image/png" and data[:4] == b"\x89PNG"
    clubs = await reg.content("clubs")
    assert all("text" in c and "name" in c for c in clubs)
    with pytest.raises(Exception):
        await reg.media("../../config.py")


# ---------- ШІ: не дозволяємо вигадані числа ----------

def test_numbers_guard():
    facts = {"сума": 120, "місяці": ["вересень 2026"], "наступне": "01.12.2026"}
    fb = "Ти вже сплатив(-ла) 120 ₴. Наступне списання — 01.12.2026."
    assert ai_agent.numbers_ok("Сплачено 120 ₴ за вересень 2026, далі — 01.12.2026.", facts, fb)
    assert not ai_agent.numbers_ok("Сплачено 160 ₴.", facts, fb)
    assert ai_agent.numbers_ok("Усього 12 345 ₴", {"s": 12345}, "")


async def test_compose_falls_back(aiohttp_server, monkeypatch):
    from aiohttp import web
    answer = {"text": "Ти сплатив 999 ₴"}

    async def chat(request):
        return web.json_response({"choices": [{"message": {"content": answer["text"]}}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", chat)
    server = await aiohttp_server(app)
    monkeypatch.setattr(config, "AI_ENABLED", True)
    monkeypatch.setattr(config, "AI_BASE_URL", str(server.make_url("/v1")))
    fb = "Ти вже сплатив(-ла) 120 ₴."
    assert await ai_agent.compose("s", {"сума": 120}, fb) == fb                      # вигадане число → шаблон
    answer["text"] = "**Ти вже внесла 120 ₴** — дякуємо!"
    assert await ai_agent.compose("s", {"сума": 120}, fb) == "Ти вже внесла 120 ₴ — дякуємо!"


# ---------- тексти фінансів ----------

def test_money_and_plural():
    assert finance.money(12345) == "12 345 ₴"
    assert finance.money(12730.5) == "12 730,50 ₴"
    assert finance.plural_uk(1, "a", "b", "c") == "a"
    assert finance.plural_uk(3, "a", "b", "c") == "b"
    assert finance.plural_uk(11, "a", "b", "c") == "c"
    assert finance.last_completed_months(3, __import__("datetime").date(2026, 1, 15)) == ["2025-12", "2025-11", "2025-10"]


async def test_expenses_text(monkeypatch):
    monkeypatch.setattr(finance, "last_completed_months", lambda n, today=None: ["2026-10", "2026-09", "2026-08"])
    text = await finance.expenses_text()
    assert text.index("Жовтень 2026") < text.index("Вересень 2026")
    assert "Культурно-масова робота — 9 200 ₴" in text
    assert "Усього — 18 450 ₴" in text


def test_dues_fallback():
    f = {"внесок_на_місяць_грн": 40, "сплачено_підпискою_грн": 120, "кількість_списань": 3,
         "місяці_сплати": ["вересень 2026", "жовтень 2026", "листопад 2026"], "останнє_списання": "01.11.2026",
         "наступне_списання": "01.12.2026", "підписка": "активна", "останнє_списання_не_пройшло": False}
    t = finance.dues_fallback(f)
    assert "120 ₴" in t and "3 місячні внески" in t and "01.12.2026" in t
    f0 = {**f, "сплачено_підпискою_грн": 0, "кількість_списань": 0, "місяці_сплати": [], "наступне_списання": None}
    assert finance.dues_fallback(f0) == "Поки що внесків від тебе не надходило."


# ---------- запобіжники тестового режиму ----------

def test_safety_guards(monkeypatch, tmp_path):
    assert config.safety_problems() == []
    # бойові ідентифікатори беруться з бойового .env (у коді їх немає)
    prod = tmp_path / "prod.env"
    prod.write_text("BOT_TOKEN=9000000001:PROD\nGOOGLE_SHEET_ID=prod-sheet-id\nADMIN_CHAT_ID=-100500\n"
                    "FACULTY_CHATS=ФМЕ:-100600\n", encoding="utf-8")
    monkeypatch.setenv("PROFBOT_PROD_ENV", str(prod))
    bots, sheets, chats = config._prod_ids()
    assert bots == {8914025013, 9000000001} and sheets == {"prod-sheet-id"} and chats == {-100500, -100600}
    monkeypatch.setattr(config, "PROD_BOT_IDS", bots)
    monkeypatch.setattr(config, "PROD_SHEET_IDS", sheets)
    monkeypatch.setattr(config, "PROD_CHAT_IDS", chats)
    monkeypatch.setattr(config, "BOT_TOKEN", "9000000001:AAA")
    assert any("БОЙОВОГО" in p for p in config.safety_problems())
    monkeypatch.setattr(config, "BOT_TOKEN", "123456:TEST")
    monkeypatch.setattr(config, "SHEETS_ENABLED", True)
    monkeypatch.setattr(config, "GOOGLE_SHEET_ID", "prod-sheet-id")
    assert any("таблицю" in p for p in config.safety_problems())
    monkeypatch.setattr(config, "SHEETS_ENABLED", False)
    monkeypatch.setitem(config.ENV_CHATS, "admin", -100500)
    assert any("адмін-чати" in p for p in config.safety_problems())
    monkeypatch.setitem(config.ENV_CHATS, "admin", -100111)
    config.set_spilka_chats({"aid": -100500}, {})              # і призначене в SPILKA теж перевіряється
    try:
        assert any("адмін-чати" in p for p in config.safety_problems())
    finally:
        config.set_spilka_chats({}, {})


def test_wiki_urls():
    # як encodeURIComponent у вікі (app.js: href="#/${encodeURIComponent(id)}")
    from urllib.parse import quote, unquote
    for page in ("Що таке профспілка", "Фінанси Профспілки", "Комісія захисту прав студентів", "Головна"):
        url = config.wiki_url(page)
        assert url == "https://wiki.pposoneu.org/#/" + quote(page, safe="-_.!~*'()")
        assert unquote(url.split("#/", 1)[1]) == page
    import texts
    from keyboards import nav_keyboard
    w = texts.welcome_text()
    assert w.index(config.wiki_url(config.WIKI_PAGE_WHAT_IS)) < w.index(config.wiki_url(config.WIKI_PAGE_FINANCE))
    assert ">Що таке профспілка?</a>" in w
    urls = [b.url for row in nav_keyboard().inline_keyboard for b in row if b.url]
    assert urls == [config.wiki_url("Головна")]
    offer = texts.dues_offer_text()
    assert "40 ₴" in offer and "статутну діяльність" in offer
    assert "Куди витрачаються наші внески: " + texts.link(config.WIKI_PAGE_FINANCE) in offer
    screen = texts.dues_screen_text("x", subscribed=False, pending_link=False)
    assert "UA07" not in screen and "35991611" not in screen     # реквізитів немає


async def test_local_kep_check(tmp_path):
    """Тестовий режим: окремий файл підпису не приймається — лише підписаний PDF (PAdES-B-LTA)."""
    from registry import LocalRegistry
    r = LocalRegistry(data_dir=tmp_path)
    assert (await r.kep_check("заява.pdf.p7s", b"0"))["problem"]
    assert not (await r.kep_check("заява.pdf", b"%PDF"))["problem"]


def test_dynamic_rights_from_spilka(monkeypatch):
    """Права бота: закріплені ID з .env (Голова) + власники динамічних прав SPILKA (оп «rights»)."""
    import asyncio
    import broadcast
    import documents
    import registry as regmod
    import rights

    class Reg(regmod.LocalRegistry):
        reviews = True

        async def rights(self):
            return {"rights": {"profbot.broadcast": {"tg": [777001]}, "profbot.documents": {"tg": []},
                               "wiki.edit": {"emails": ["x@y.z"]}}}

    monkeypatch.setattr(regmod, "_registry", Reg())
    fixed = next(iter(rights.FIXED["profbot.broadcast"]), None)
    assert not broadcast.is_broadcast_admin(777001)
    assert asyncio.run(rights.refresh()) == 1
    assert broadcast.is_broadcast_admin(777001) and not documents.is_documents_admin(777001)
    if fixed:
        assert broadcast.is_broadcast_admin(fixed)                  # Голова — закріплено
    rights.set_dynamic({})
    assert not broadcast.is_broadcast_admin(777001)


def test_main_menu_without_mriya():
    import keyboards
    texts = keyboards.main_menu_texts()
    assert "🔗 Корисні посилання" in texts and "💬 Зворотній зв'язок" in texts
    assert not any("МРІЯ" in t or "Банка" in t for t in texts)
    nav = [b.text for row in keyboards.nav_keyboard().inline_keyboard for b in row]
    assert not any("МРІЯ" in t for t in nav)
