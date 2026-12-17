"""Реєстр членів: шифрування, імпорт Excel, доступ за рівнями, profBOT."""
import io
import json

import pytest

from conftest import DIRECTOR, GUEST, MEMBER


def _xlsx() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Кадри — ФМЕ"
    head = ["ID", "ФІО", "Номер тел", "Пошта", "Група", "Контракт/Бюджет", "Факультет", "Форма навчання", "Статус",
            "Дата подачі", "Посилання на документ 1", "Посилання на документ 2", "Хто підтвердив"]
    ws.append(head)
    ws.append(["1111111111", "Тестенко Олена Петрівна", "097 111 22 33", "olena@example.com", "25/1М", "Бюджет", "ФМЕ",
               "Очна", "Схвалено", "04.09.2026 16:58", "https://drive.example/1", None, "Оля"])
    ws.append([None, "Пробний Іван", "=+380671234567", None, "25/2М", "Контракт", "ФМЕ", None, None, None, None, None, None])
    ws.append(["2222222222", "Відмовна Ганна Іванівна", None, None, "43М", None, "ФМЕ", "Очна", "Відхилено",
               "12.09.2026 10:00", None, None, "olechka"])
    ws2 = wb.create_sheet("Кадри - ФЕУП")
    ws2.append(head)
    ws2.append([None, "Пробний Іван Іванович", None, None, "15П", None, "ФЕУП", None, None, None, None, None, None])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_crypto_roundtrip_and_aad():
    from corp import crypto
    t = crypto.encrypt("Тестенко Олена", "members:abc:name")
    assert t.startswith("e1.") and "Тестенко" not in t
    assert crypto.decrypt(t, "members:abc:name") == "Тестенко Олена"
    with pytest.raises(Exception):
        crypto.decrypt(t, "members:xyz:name")     # не переноситься в інший запис
    assert crypto.blind("Олена@Example.com", "email") == crypto.blind("олена@example.com", "email")
    assert crypto.blind("a", "email") != crypto.blind("a", "tg")


def test_sealed_box():
    from corp import crypto
    blob = crypto.seal(b'{"tg_id": "1"}', crypto.transport_public_b64())
    assert crypto.open_sealed(blob) == b'{"tg_id": "1"}'


def test_import_and_encryption_at_rest(client):
    r = client.post("/api/members/import", headers=DIRECTOR, files={"file": ("r.xlsx", _xlsx(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["created"] == 4 and res["sheets"] == {"Кадри — ФМЕ": 3, "Кадри - ФЕУП": 1}
    from corp import db
    dump = json.dumps([dict(x) for x in db.q("SELECT * FROM members")], ensure_ascii=False)
    for secret in ("Тестенко", "olena@example.com", "380971112233", "1111111111", "drive.example"):
        assert secret not in dump
    # повторний імпорт нічого не дублює
    r = client.post("/api/members/import", headers=DIRECTOR, files={"file": ("r.xlsx", _xlsx(), "application/octet-stream")})
    assert r.json()["created"] == 0


def test_levels_and_masking(client):
    assert client.post("/api/members/import", headers=MEMBER, files={"file": ("r.xlsx", _xlsx(), "x")}).status_code == 403
    assert client.get("/api/members", headers=GUEST).status_code == 403
    r = client.get("/api/members", headers=MEMBER)
    assert r.status_code == 200
    data = r.json()
    t = next(m for m in data["members"] if m["name"].startswith("Тестенко"))
    assert t["status"] == "member" and t["phone"].endswith("33") and "•" in t["phone"]
    assert t["email"] == "o•••@example.com" and t["tg"] == "•••111"
    assert data["stats"]["duplicates"] == 1            # «Пробний Іван» на двох факультетах — два записи
    assert sum(1 for m in data["members"] if m["dup"]) == 2
    rej = next(m for m in data["members"] if m["name"].startswith("Відмовна"))
    assert rej["status"] == "rejected"
    full = client.post(f"/api/members/{t['id']}/reveal", headers=MEMBER, json={"reason": "дзвінок"}).json()
    assert full["phone"] == "+380971112233" and full["email"] == "olena@example.com" and full["links"]
    ev = client.get(f"/api/members/{t['id']}/events", headers=DIRECTOR).json()["events"]
    assert ev[0]["action"] == "reveal" and ev[0]["actor"] == "events@pposoneu.org"
    assert client.get("/api/members/export", headers=MEMBER).status_code == 403
    x = client.get("/api/members/export", headers=DIRECTOR)
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_patch_and_delete(client):
    lst = client.get("/api/members", headers=DIRECTOR).json()["members"]
    pid = next(m for m in lst if m["grp"] == "25/2М")["id"]
    r = client.patch(f"/api/members/{pid}", headers=MEMBER, json={"status": "left", "email": "ivan@example.com"})
    assert r.status_code == 200 and set(r.json()["changed"]) == {"status", "email"}
    assert client.delete(f"/api/members/{pid}", headers=MEMBER).status_code == 403


def test_rewrap_after_rotation(client, monkeypatch):
    import base64
    import os
    from corp import crypto, members
    old = base64.b64encode(crypto._load_master()[0]).decode()
    new = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv("CORP_DATA_KEY", new)
    monkeypatch.setenv("CORP_DATA_KEY_OLD", old)
    crypto.reset()
    try:
        assert any(m["name"].startswith("Тестенко") for m in members.listing())   # старий ключ читає
        r = client.post("/api/members/rewrap", headers=DIRECTOR).json()
        assert r["rows"] >= 4
        monkeypatch.delenv("CORP_DATA_KEY_OLD")
        crypto.reset()
        assert any(m["name"].startswith("Тестенко") for m in members.listing())   # уже без старого ключа
        assert members.find(tg="1111111111")
    finally:  # повернути ключ із файлу для інших тестів
        monkeypatch.delenv("CORP_DATA_KEY")
        monkeypatch.setenv("CORP_DATA_KEY_OLD", new)
        crypto.reset()
        members.rewrap("test")
        monkeypatch.undo()
        crypto.reset()


def test_wiki_export_counts_without_personal_data(client, monkeypatch):
    """Вікі отримує лише кількості з реєстру й факультет/групу посадових осіб — без імен і контактів членів."""
    from corp import config, members
    monkeypatch.setattr(config.settings, "wiki_token", "wiki-test-token-0123456789")
    members.create({"name": "Вікієнко Марта Олегівна", "faculty": "ФФБС", "grp": "31Ф", "status": "member",
                    "email": "marta@example.com"}, "test")
    members.create({"name": "Заявко Петро", "faculty": "ФФБС", "status": "applied"}, "test")
    import wikilink
    r, ex = wikilink.call(client, {"op": "export"})
    assert r.status_code == 200, r.text
    s = members.stats()
    m = ex["members"]
    assert m["count"] == s["members"] and m["system"] == "SPILKA" and m["source"] == "registry" and m["applied"] >= 1
    assert sum(b["count"] for b in m["by_bureau"]) == m["count"] and any(b["code"] == "ФФБС" for b in m["by_bureau"])
    assert isinstance(ex["registry"], dict)
    # посадова особа у форматі «Ім'я ПРІЗВИЩЕ» знаходиться; заявник (ще не член) — ні
    assert members.wiki_people([{"name": "Марта ВІКІЄНКО"}, {"name": "Петро Заявко"}]) == \
        {"Марта ВІКІЄНКО": {"faculty": "ФФБС", "group": "31Ф"}}
    dump = json.dumps({"members": m, "registry": ex["registry"]}, ensure_ascii=False)
    for secret in ("Вікієнко", "marta@example.com", "Заявко"):
        assert secret not in dump
