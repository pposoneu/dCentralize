"""Заяви за офіційними бланками (PDF) і документи для ознайомлення (PDF, кеш file_id за sha256)."""
from datetime import date

import pytest

import blank_pdf as B
import config
import documents
import registry as reg

STUDENT = {"fio": "Петренко Олена Іванівна", "group": "38П", "faculty": "ФЕУП", "phone": "+380501112233",
           "email": "olena@example.com"}


def texts(model):
    out = []
    for b in model["blocks"]:
        if b["t"] == "p":
            out.append(B._text(b))
        else:
            for row in b["rows"]:
                for cell in row:
                    out.extend(B._text(p) for p in cell["blocks"] if p["t"] == "p")
    return out


def test_values_and_names():
    assert B.format_name("Сушков Іван Олегович") == "Іван СУШКОВ"
    assert B.format_name("СУШКОВ Іван") == "Іван СУШКОВ"
    assert B.format_name("Олена Петренко") == "Олена ПЕТРЕНКО"
    assert B.format_name("Іван СУШКОВ") == "Іван СУШКОВ"
    assert B.phone_blank("0501112233") == B.phone_blank("+38 (050) 111-22-33") == "50 111 22 33"
    assert B.date_blank(date(2026, 3, 1)) == "«01» березня 2026 р."
    assert B.faculty_phrase("ЗФН") == "Центру заочної форми навчання"
    with pytest.raises(B.BlankError):
        B.values({"fio": " "})


def test_fill_blank_33_fields_in_their_places():
    v = B.values(STUDENT, director_dat="Івану СУШКОВУ", doc_date=date(2026, 11, 25))
    model = B.fill(B.load_blank(B.BLANKS_DIR / "33.docx"), v)
    t = texts(model)
    addressee = model["blocks"][0]["rows"][0][1]["blocks"]          # права клітинка реквізиту «Адресат»
    lines = [B._text(p) for p in addressee]
    assert lines[2] == "Івану СУШКОВУ"                                 # Голова — у давальному
    assert lines[3] == "студента(-ки) 38П групи"
    assert lines[4] == "факультету економіки та управління підприємництвом"   # без подвійного «факультету»
    assert lines[5] == "Олена ПЕТРЕНКО"
    assert lines[6] == "тел.: +380 50 111 22 33" and lines[7] == "email: olena@example.com"
    left = [B._text(p) for p in model["blocks"][0]["rows"][0][0]["blocks"]]
    assert left[-1] == "від:"                                          # ліва клітинка не зачеплена
    assert "«25» листопада 2026 р." in t and "Олена ПЕТРЕНКО" in t
    assert not any("ПРІЗВИЩЕ/" in x for x in t)
    assert not any("____" in x for x in t if "ПЕТРЕНКО" in x)          # без лінії для підпису
    assert not any("Відмітка" in x for x in t)                           # службова відмітка не друкується
    # формат: кегль 14 у всіх заповнених полях, «ЗАЯВА» жирна
    sizes = {r["sz"] for p in addressee for r in p["runs"] if r["text"].strip()}
    assert sizes == {14.0}
    title = [b for b in model["blocks"] if b["t"] == "p" and B._text(b) == "ЗАЯВА"][0]
    assert title["runs"][0]["b"] and title["props"]["jc"] == "center"


def test_fill_rector_blanks_keep_rector_and_drop_note():
    v = B.values({**STUDENT, "faculty": "ЗФН"}, director_dat="Івану СУШКОВУ", doc_date=date(2026, 11, 25))
    for no in ("37", "38"):
        t = texts(B.fill(B.load_blank(B.BLANKS_DIR / f"{no}.docx"), v))
        assert "Анатолію КОВАЛЬОВУ" in t and "Івану СУШКОВУ" not in t        # адресат — ректор з бланка
        assert "Олена ПЕТРЕНКО" in t and "Центру заочної форми навчання" in t
        assert not any(x.startswith("/Заява подається") for x in t)           # примітка бланка не друкується


def test_render_pdf_all_kinds():
    for kind in B.KINDS:
        pdf, name = B.render(kind, STUDENT, director_dat="Івану СУШКОВУ")
        assert pdf[:5] == b"%PDF-" and name.endswith("— Олена ПЕТРЕНКО.pdf")
        assert b"/FontFile2" in pdf                # шрифт вбудований (Times New Roman або Liberation Serif)
    with pytest.raises(B.BlankError):
        B.render("zayava_bad", STUDENT)


async def test_local_registry_uses_test_director():
    pdf, name = await reg.LocalRegistry().blank_pdf("zayava_vstup", STUDENT)
    assert pdf[:5] == b"%PDF-" and name == "Заява на вступ до Профспілки — Олена ПЕТРЕНКО.pdf"


async def test_spilka_blank_and_fallback(monkeypatch):
    r = reg.SpilkaRegistry.__new__(reg.SpilkaRegistry)
    import base64
    import hashlib
    fake = b"%PDF-1.7 from SPILKA"

    async def ok(op, **params):
        assert op == "blank_pdf" and params["kind"] == "zayava_vstup" and params["fio"] == STUDENT["fio"]
        return {"content_b64": base64.b64encode(fake).decode(), "sha256": hashlib.sha256(fake).hexdigest(),
                "filename": "Заява.pdf", "director": "Іван СУШКОВ", "director_dat": "Івану СУШКОВУ"}
    monkeypatch.setattr(r, "_call", ok, raising=False)
    assert await r.blank_pdf("zayava_vstup", STUDENT) == (fake, "Заява.pdf")
    assert reg._org_cache()["director_dat"] == "Івану СУШКОВУ"          # запам'ятали адресата

    async def down(op, **params):
        raise reg.RegistryError("SPILKA недоступний: ClientConnectorError")
    monkeypatch.setattr(r, "_call", down, raising=False)
    pdf, name = await r.blank_pdf("zayava_vstup", STUDENT)                 # той самий бланк локально
    assert pdf[:5] == b"%PDF-" and name == "Заява на вступ до Профспілки — Олена ПЕТРЕНКО.pdf"


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_document(self, chat_id, document, caption=None):
        from types import SimpleNamespace
        self.sent.append(document)
        fid = document if isinstance(document, str) else f"fid-{len(self.sent)}"
        return SimpleNamespace(document=SimpleNamespace(file_id=fid))


async def test_documents_pdf_and_file_id_cache():
    bot = _Bot()
    assert await documents.send_document(bot, 1, "statut_pponu", "📜 Статут ППОНУ")
    first = bot.sent[-1]
    assert first.filename == "Статут_ППОНУ_2020.pdf"
    assert await documents.send_document(bot, 1, "statut_pponu")
    assert isinstance(bot.sent[-1], str)                                    # удруге — за file_id
    assert all(f.endswith(".pdf") for f in documents.DOCUMENT_FILES.values())
    assert all((documents.DOCUMENTS_DIR / f).is_file() for f in documents.DOCUMENT_FILES.values())


async def test_documents_current_edition_from_spilka(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "REGISTRY_BACKEND", "spilka")
    monkeypatch.setattr(documents, "MAINDOCS_DIR", tmp_path)
    calls = []
    import hashlib
    new = b"%PDF-1.7 statut 2026"

    class R:
        async def main_document(self, key, have=None):
            calls.append((key, have))
            if have == hashlib.sha256(new).hexdigest():
                return {"unchanged": True, "sha256": have}
            return {"sha256": hashlib.sha256(new).hexdigest(), "filename": "Статут ППОНУ.pdf", "content": new}
    monkeypatch.setattr(reg, "_registry", R())
    path, name, sha = await documents.current_document("statut_pponu")
    assert path.read_bytes() == new and name == "Статут ППОНУ.pdf" and calls == [("statut", None)]
    await documents.current_document("statut_pponu")                       # у межах 10 хв — без запиту
    assert len(calls) == 1
    meta = documents._read_meta("statut_pponu")
    meta["checked"] = 0
    documents._write_meta("statut_pponu", meta)
    await documents.current_document("statut_pponu")
    assert calls[-1] == ("statut", sha)                                     # «без змін» — файл не перекачуємо
