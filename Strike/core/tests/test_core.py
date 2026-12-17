"""Модульні тести strike-core (без Synapse): паролі, логіни, підписи, довідник, архів."""
import csv
import io
import string
import time

import pyzipper
import pytest

from strike_core import util
from strike_core.credentials import Credential, build_archive
from strike_core.directory import DirectoryError, parse


def test_password_max_complexity():
    for _ in range(50):
        p = util.generate_password(127)
        assert len(p) == 127
        assert set(p) <= set(util.ALPHABET)
        assert any(c in string.ascii_lowercase for c in p)
        assert any(c in string.ascii_uppercase for c in p)
        assert any(c in string.digits for c in p)
        assert any(c in util.SYMBOLS for c in p)
    assert len(util.ALPHABET) == 94
    assert len({util.generate_password(127) for _ in range(100)}) == 100


def test_localparts():
    assert util.localpart_from_email("comitee@pposoneu.org") == "comitee"
    assert util.localpart_from_email("Ivan.Member+x@gmail.com") == "ivan.member_x"
    assert util.localpart_from_email("олена@укр.нет") == "olena"
    cands = list(util.localpart_candidates("ivan@gmail.com"))[:3]
    assert cands == ["ivan", "ivan.gmail", "ivan2"]


def test_signature_and_replay():
    h = util.signed_headers("s3cret", "POST", "/strike/api/sync", b'{"a":1}')
    g = util.ReplayGuard()
    args = ("s3cret", "POST", "/strike/api/sync", b'{"a":1}', h["X-Strike-Timestamp"], h["X-Strike-Signature"], h["X-Strike-Nonce"])
    assert g.check(*args)
    assert not g.check(*args)  # повтор
    h2 = util.signed_headers("s3cret", "POST", "/strike/api/sync", b'{"a":1}')
    assert g.check("s3cret", "POST", "/strike/api/sync", b'{"a":1}', h2["X-Strike-Timestamp"], h2["X-Strike-Signature"],
                   h2["X-Strike-Nonce"])  # той самий запит з новим nonce — дозволено
    assert not g.check("s3cret", "POST", "/strike/api/other", b'{"a":1}', h2["X-Strike-Timestamp"],
                       h2["X-Strike-Signature"], h2["X-Strike-Nonce"])
    ts, sig = util.sign("s3cret", "GET", "/x", b"", int(time.time()) - 1000)
    assert not g.check("s3cret", "GET", "/x", b"", ts, sig)


def test_session_tokens():
    t = util.make_session("k", "@a:b", ttl=60)
    assert util.read_session("k", t) == "@a:b"
    assert util.read_session("other", t) is None
    assert util.read_session("k", util.make_session("k", "@a:b", ttl=-1)) is None


def test_livekit_alias_matches_lk_jwt_service_test_vector():
    # тестовий вектор з element-hq/lk-jwt-service (MSC4195)
    assert util.livekit_room_alias("!roomid:example.com", "slot1234") == "O8437W3+jmzMVjoIP3tNwbm+XxHQk2iKpOA7aqw3qSc"


DIR = {
    "version": 1,
    "head": {"email": "Head@x.org"},
    "officials": [
        {"email": "head@x.org", "name": "Голова  Перший", "positions": ["Голова ППОС"]},
        {"email": "a@x.org", "name": "А А", "positions": []},
        {"email": "bad-email", "name": "Без пошти"},
    ],
    "units": [
        {"id": "profkom", "kind": "profkom", "name": "Профком", "members": [
            {"email": "head@x.org", "role": "chair", "title": "Голова профкому"},
            {"email": "a@x.org", "role": "secretary", "title": "Секретар"},
            {"email": "ghost@x.org", "role": "member"}]},
        {"id": "Bad Id", "kind": "commission", "name": "X"},
        {"id": "wg1", "kind": "unknown", "name": "Робоча група 1", "members": []},
    ],
}


def test_directory_parse():
    d = parse(DIR)
    assert d.head_email == "head@x.org"
    assert d.officials["head@x.org"].name == "Голова Перший"
    assert [u.id for u in d.units] == ["profkom", "wg1"]
    assert d.unit("wg1").kind == "commission"
    assert d.positions_of("head@x.org") == ["Голова ППОС", "Голова профкому"]
    assert d.unit("profkom").emails("chair", "secretary") == ["head@x.org", "a@x.org"]
    assert any("ghost@x.org" in w for w in d.warnings)
    assert any("bad-email" in w or "Без пошти" in w for w in d.warnings)


def test_directory_requires_head():
    bad = dict(DIR, head={"email": "nobody@x.org"})
    with pytest.raises(DirectoryError):
        parse(bad)


def test_archive_roundtrip(tmp_path):
    pw = util.generate_password(127)
    creds = [Credential("Тест Тестович", ["Голова"], "t@x.org", "@t:x.org", pw, "created")]
    path = build_archive(creds, tmp_path, "archive-pass", "https://strike.x", "x.org")
    with pyzipper.AESZipFile(path) as z:
        z.setpassword(b"archive-pass")
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        rows = list(csv.reader(io.StringIO(z.read(name).decode("utf-8-sig")), delimiter=";"))
    assert rows[1][0] == "Тест Тестович" and rows[1][3] == "t" and rows[1][5] == pw
    with pyzipper.AESZipFile(path) as z, pytest.raises(RuntimeError):
        z.setpassword(b"wrong")
        z.read(name)


def test_same_person_on_position():
    from strike_core.provision import same_person
    # виправлення: регістр, апостроф, порядок слів, одна літера — та сама особа (лише нове ім'я в профілі)
    assert same_person("Ольга МУСІЄНКО", "ольга мусієнко")
    assert same_person("Ольга МУСІЕНКО", "Ольга МУСІЄНКО")
    assert same_person("Дар'я КОВАЛЬ", "Дарʼя КОВАЛЬ")
    assert same_person("МУСІЄНКО Ольга", "Ольга МУСІЄНКО")
    assert same_person("", "Ольга МУСІЄНКО")
    # інша людина — новий пароль, акаунт передається
    assert not same_person("Ольга МУСІЄНКО", "Петро КОВАЛЕНКО")
    assert not same_person("Анна ЛИСЕНКО", "Анна ПЕТРЕНКО")
    assert not same_person("Олег ІВАНОВ", "Олена ІВАНОВА")
    assert not same_person("Петро КОВАЛЬ", "Петро КОВАЛЕНКО")
    assert not same_person("Іван ПЕТРЕНКО", "Іван ПЕТРЕНКО-ШЕВЧУК")


def test_deliver_archive_to_strike_without_smtp(tmp_path):
    """Пошти немає: архів — Голові в особисті повідомлення від бота Strike, копія — у export/credentials."""
    import asyncio
    from types import SimpleNamespace
    from strike_core.credentials import deliver
    s = SimpleNamespace(export_dir=tmp_path, archive_password="archive-pass", public_url="https://strike.x",
                        server_name="x.org", smtp_host="")
    creds = [Credential("Тест Тестович", ["Голова"], "t@x.org", "@t:x.org", util.generate_password(127), "created")]
    sent = []

    async def dm(label, meta, files):
        sent.append((label, meta, files))
        return {"sent": [{"to": t} for t in meta["to"]], "unknown": []}
    res = asyncio.run(deliver(s, creds, ["comitee@x.org"], "(тест)", dm=dm))
    assert res["sent_to_strike"] == ["comitee@x.org"] and res["emailed_to"] == [] and res["count"] == 1
    label, meta, files = sent[0]
    assert files[0][0].endswith(".zip") and files[0][2] == "application/zip" and files[0][1][:2] == b"PK"
    assert creds[0].password not in meta["text"] and "Тест Тестович" in meta["text"]   # пароль — лише в зашифрованому архіві
    assert (tmp_path / "credentials").exists() and any((tmp_path / "credentials").iterdir())

    async def nobody(label, meta, files):
        raise LookupError("Жоден адресат не має активного акаунта Strike")
    res = asyncio.run(deliver(s, creds, ["comitee@x.org"], "(тест)", dm=nobody))
    assert res["sent_to_strike"] == [] and res["archive"]                   # найперший архів — лише з теки export


def test_render_replaces_docker_made_dirs(tmp_path):
    """Docker створює порожню теку на місці ще не згенерованого файлу — init її прибирає; тека з файлами — зрозуміла помилка."""
    from strike_core.render import free_file_path
    d = tmp_path / "element" / "config.json"
    d.mkdir(parents=True)
    free_file_path(d)
    assert not d.exists()
    d.mkdir()
    (d / "x").write_text("1")
    with pytest.raises(SystemExit, match="тека з вмістом"):
        free_file_path(d)
    f = tmp_path / "ok.yaml"
    f.write_text("a")
    free_file_path(f)                                   # звичайний файл не чіпається
    assert f.read_text() == "a"


def test_strike_guard_encrypts_dms_between_people(monkeypatch):
    """strike_guard: особиста розмова людини — з E2EE; розмова з ботом, простори й кімнати бота — без змін."""
    import importlib.util
    import sys
    import types
    from pathlib import Path
    api_mod = types.ModuleType("synapse.module_api")
    api_mod.ModuleApi = object
    err_mod = types.ModuleType("synapse.module_api.errors")
    err_mod.Codes = types.SimpleNamespace(FORBIDDEN="M_FORBIDDEN")
    for name, mod in (("synapse", types.ModuleType("synapse")), ("synapse.module_api", api_mod),
                      ("synapse.module_api.errors", err_mod)):
        monkeypatch.setitem(sys.modules, name, mod)
    spec = importlib.util.spec_from_file_location("strike_guard", Path(__file__).parents[2] / "synapse/strike_guard.py")
    sg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sg)

    class Api:
        def __init__(self):
            self.cb = {}

        def register_spam_checker_callbacks(self, **kw):
            self.cb.update(kw)

        def register_third_party_rules_callbacks(self, **kw):
            self.cb.update(kw)

    def req(uid):
        return types.SimpleNamespace(user=types.SimpleNamespace(to_string=lambda: uid))

    import asyncio
    guard = sg.StrikeGuard({"bot_user_id": "@strike:t"}, Api())
    dm = {"is_direct": True, "invite": ["@b:t"], "preset": "trusted_private_chat"}
    asyncio.run(guard.on_create_room(req("@a:t"), dm, False))
    assert [e["type"] for e in dm["initial_state"]] == ["m.room.encryption"]
    asyncio.run(guard.on_create_room(req("@a:t"), dm, False))                     # не дублюється
    assert len(dm["initial_state"]) == 1
    for uid, cfg in (("@a:t", {"is_direct": True, "invite": ["@strike:t"]}),       # службова розмова з ботом
                     ("@strike:t", {"preset": "private_chat"}),                    # кімнати підрозділів створює бот
                     ("@a:t", {"creation_content": {"type": "m.space"}})):
        asyncio.run(guard.on_create_room(req(uid), cfg, False))
        assert "initial_state" not in cfg, (uid, cfg)
    off = sg.StrikeGuard({"bot_user_id": "@strike:t", "encrypt_dms": "false"}, Api())
    cfg = {"is_direct": True, "invite": ["@b:t"]}
    asyncio.run(off.on_create_room(req("@a:t"), cfg, False))
    assert "initial_state" not in cfg


def test_directory_manage_flag_from_spilka_rights():
    """Право SPILKA «Керування засіданнями» (manage): передане секретарем іншій особі — та керує, секретар — ні."""
    from strike_core.directory import parse
    d = parse({"head": {"email": "head@x.org"},
               "officials": [{"email": e, "name": n} for e, n in (("head@x.org", "Голова"), ("c@x.org", "Голова КМЗ"),
                                                                    ("s@x.org", "Секретар"), ("d@x.org", "Член"))],
               "units": [{"id": "06", "kind": "commission", "name": "КМЗ", "members": [
                   {"email": "c@x.org", "role": "chair", "manage": True},
                   {"email": "s@x.org", "role": "secretary", "manage": False},
                   {"email": "d@x.org", "role": "member", "manage": True}]},
                         {"id": "07", "kind": "commission", "name": "КМК", "members": [
                   {"email": "c@x.org", "role": "chair"}, {"email": "s@x.org", "role": "secretary"},
                   {"email": "d@x.org", "role": "member"}]}]})
    assert d.unit("06").managers() == ["c@x.org", "d@x.org"]
    assert d.unit("07").managers() == ["c@x.org", "s@x.org"]          # без поля — як раніше, за роллю


def test_avatars_from_wiki(tmp_path):
    """Аватарки з вікі: знак підрозділу (профком — «Сонце», тимчасові — годинник), фото посадових осіб профкому."""
    import asyncio
    import json as _json
    from types import SimpleNamespace
    from PIL import Image
    from strike_core import avatars
    from strike_core.db import DB
    from strike_core.directory import parse
    from strike_core.provision import Provisioner
    icons = tmp_path / "vault" / "Матеріали" / "Іконки"
    icons.mkdir(parents=True)
    (tmp_path / "vault" / "Матеріали" / "Лого").mkdir()
    (tmp_path / "vault" / "Матеріали" / "Фото").mkdir()
    Image.new("RGBA", (300, 200), (238, 130, 7, 255)).save(icons / "Профком.png")
    Image.new("RGBA", (64, 64), (52, 32, 103, 255)).save(icons / "іконка-терміни легітимності.png")
    Image.new("RGBA", (64, 64), (173, 120, 224, 255)).save(tmp_path / "vault" / "Матеріали" / "Лого" / "LogoPPOSlightФОН.png")
    Image.new("RGB", (400, 600), (10, 20, 30)).save(tmp_path / "vault" / "Матеріали" / "Фото" / "ivan.webp")
    (tmp_path / "vault" / ".ppos").mkdir()
    (tmp_path / "vault" / ".ppos" / "live.json").write_text(_json.dumps({"people": [
        {"name": "Іван СУШКОВ", "units": ["director", "pk"], "photo": "Матеріали/Фото/ivan.webp"},
        {"name": "Сторонній", "units": ["11-feup"], "photo": "Матеріали/Фото/ivan.webp"}]}), encoding="utf-8")
    assert avatars.unit_image(tmp_path, "02", "profkom").name == "Профком.png"
    assert avatars.unit_image(tmp_path, "13-x", "temp_commission").name == "іконка-терміни легітимності.png"
    Image.new("RGBA", (64, 64), (238, 130, 7, 255)).save(icons / "емблема-годинник.png")
    assert avatars.unit_image(tmp_path, "13-x", "working_group").name == "емблема-годинник.png"   # новий годинник
    assert avatars.unit_image(tmp_path, "04", "commission").name == "LogoPPOSlightФОН.png"   # без власного знака
    for unit, f in avatars.BUREAU_IMAGES.items():                 # профбюро — логотипи на своєму тлі, на всю аватарку
        img = avatars.unit_image(tmp_path, unit, "profburo")
        assert img == avatars.ASSETS / f
        px = Image.open(__import__("io").BytesIO(avatars.render(img))).getpixel((3, 3))[:3]
        assert px == Image.open(img).convert("RGB").resize((512, 512)).getpixel((3, 3))
    assert set(avatars.profkom_photos(tmp_path)) == {"іван сушков"}
    png = avatars.render(icons / "Профком.png")
    im = Image.open(__import__("io").BytesIO(png))
    assert im.size == (512, 512) and im.getpixel((5, 5))[:3] == (52, 32, 103)            # темно-фіолетове тло брендбуку
    assert im.getpixel((256, 256))[:3] == (238, 130, 7)                                   # помаранчевий знак — без змін
    glyph = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    glyph.paste((52, 32, 103, 255), (20, 20, 80, 80))
    glyph.save(icons / "іконка-профбюро феуп.png")
    im = Image.open(__import__("io").BytesIO(avatars.render(icons / "іконка-профбюро феуп.png")))
    assert im.getpixel((256, 256))[:3] == (173, 120, 224) and im.getpixel((5, 5))[:3] == (52, 32, 103)  # контраст
    im = Image.open(__import__("io").BytesIO(avatars.render(tmp_path / "vault" / "Матеріали" / "Лого" / "LogoPPOSlightФОН.png")))
    assert im.getpixel((2, 2))[:3] == (173, 120, 224)                                     # знак зі своїм тлом — на всю

    class Mx:
        bot_user_id = "@strike:t"

        def __init__(self):
            self.state, self.users, self.up = [], {}, 0

        async def upload_bytes(self, data, mime, name):
            self.up += 1
            return f"mxc://t/{self.up}"

        async def put_state(self, rid, typ, content, key=""):
            self.state.append((rid, typ, content["url"]))

        async def put_user(self, uid, **f):
            self.users[uid] = f

    db = DB(tmp_path / "s.db")
    db.upsert("units", "unit_id", {"unit_id": "02", "kind": "profkom", "name": "Профком", "short": "ПК", "space_id": "!s",
                                   "meeting_id": "!m", "active": 1, "created_at": 0, "updated_at": 0})
    db.upsert("accounts", "email", {"email": "head@x.org", "user_id": "@head:t", "name": "Іван СУШКОВ", "positions": "",
                                    "active": 1, "created_at": 0, "updated_at": 0})
    d = parse({"head": {"email": "head@x.org"}, "officials": [{"email": "head@x.org", "name": "Іван СУШКОВ"}],
               "units": [{"id": "02", "kind": "profkom", "name": "Профком", "members": [{"email": "head@x.org", "role": "chair"}]}]})
    mx = Mx()
    p = Provisioner(SimpleNamespace(wiki_dir=tmp_path), db, mx)
    rep = {"warnings": []}
    db.set_kv("dm:@head:t", "!dm")
    asyncio.run(p._sync_avatars(d, "!top", rep))
    assert {r for r, _t, _u in mx.state} == {"!top", "!s", "!m", "!dm"} and mx.users["@head:t"]["avatar_url"]
    assert mx.users["@strike:t"]["avatar_url"] and db.get_kv("avatar_bot_uri")           # бот Strike — знак на чорному
    n_up = mx.up
    asyncio.run(p._sync_avatars(d, "!top", {"warnings": []}))      # нічого не змінилося — без повторних завантажень
    assert mx.up == n_up
