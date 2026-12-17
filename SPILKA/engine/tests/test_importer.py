"""Імпорт архіву з import/<пакет>/manifest.json (Paperless-ngx замінено фальшивим клієнтом)."""
import json
from datetime import date

import pytest

from conftest import DIRECTOR, GUEST, MEMBER


class FakePaperless:
    def __init__(self):
        self.next_id = 500
        self.posted = []
        self.updated = []
        self.notes = []

    def post_document(self, data, filename, **kw):
        self.posted.append({"filename": filename, **kw})
        return f"task-{len(self.posted)}"

    def wait_task(self, task_id, wait=180):
        self.next_id += 1
        return self.next_id

    def update_document(self, doc_id, **kw):
        self.updated.append((doc_id, kw))
        return {}

    def add_note(self, doc_id, text):
        self.notes.append((doc_id, text))


@pytest.fixture()
def fake(monkeypatch, tmp_path):
    from corp import config, paperless
    fp = FakePaperless()
    for name in ("post_document", "wait_task", "update_document", "add_note"):
        monkeypatch.setattr(paperless, name, getattr(fp, name))
    monkeypatch.setattr(paperless, "taxonomy", lambda refresh=False: {"tags": {}, "types": {}, "fields": {}})
    monkeypatch.setattr(paperless, "configured", lambda: True)
    monkeypatch.setattr(config.settings, "import_dir", tmp_path)
    return fp, tmp_path


def _batch(root, name="2026-11-22-test"):
    b = root / name
    (b / "Протоколи" / "Профком").mkdir(parents=True)
    (b / "Заяви" / "ФМЕ").mkdir(parents=True)
    (b / "Протоколи" / "Профком" / "Протокол_14-2026_18.11.2026.pdf").write_bytes(b"%PDF-1.4 p14")
    (b / "Протоколи" / "Профком" / "Протокол_15-2026_19.11.2026.pdf").write_bytes(b"%PDF-1.4 p15")
    (b / "Заяви" / "ФМЕ" / "Заява_06.09.2026_ІМПОРТЕНКО.pdf").write_bytes(b"%PDF-1.4 z")
    (b / "Заяви" / "ФМЕ" / "Протокол перевірки КЕП_06.09.2026_ІМПОРТЕНКО.pdf").write_bytes(b"%PDF-1.4 r")
    (b / "Заяви" / "ФМЕ" / "Заява_06.09.2026_ІМПОРТЕНКО_КЕП.asice").write_bytes(b"PK asice")
    items = [
        {"key": "p14", "file": "Протоколи/Профком/Протокол_14-2026_18.11.2026.pdf", "title": "Протокол № 14/2026",
         "created": "2026-11-18", "doc_type": "Протокол засідання профспілкового комітету", "tags": ["Протоколи", "Профком"],
         "journal": {"key": "proto:02", "seq": 14, "date": "2026-11-18", "unit": "02", "case": "02-01"}},
        {"key": "p15", "file": "Протоколи/Профком/Протокол_15-2026_19.11.2026.pdf", "title": "Протокол № 15/2026",
         "created": "2026-11-19", "doc_type": "Протокол засідання профспілкового комітету", "tags": ["Протоколи", "Профком"],
         "journal": {"key": "proto:02", "seq": 15, "date": "2026-11-19", "unit": "02", "case": "02-01"}},
        {"key": "z1", "file": "Заяви/ФМЕ/Заява_06.09.2026_ІМПОРТЕНКО.pdf", "title": "Заява на вступ — ІМПОРТЕНКО Ольга",
         "created": "2026-09-06", "doc_type": "Заява на вступ до Профспілки", "tags": ["Членство"], "links": ["z1r"],
         "extras": ["Заяви/ФМЕ/Заява_06.09.2026_ІМПОРТЕНКО_КЕП.asice"],
         "member": {"name": "Імпортенко Ольга", "faculty": "ФМЕ", "kind": "Заява на вступ", "applied_at": "2026-09-06"}},
        {"key": "z1r", "file": "Заяви/ФМЕ/Протокол перевірки КЕП_06.09.2026_ІМПОРТЕНКО.pdf", "title": "Протокол перевірки КЕП",
         "created": "2026-09-06", "doc_type": "Протокол перевірки КЕП", "tags": ["Членство"], "restricted": True,
         "links": ["z1"], "member": {"name": "Імпортенко Ольга", "faculty": "ФМЕ", "kind": "Протокол перевірки КЕП"}},
    ]
    (b / "manifest.json").write_text(json.dumps({"version": 1, "batch": name, "title": "Тест", "items": items},
                                                ensure_ascii=False), encoding="utf-8")
    return b


def test_register_with_known_seq(client):
    from corp import numbering
    r = numbering.register("proto:09", date(2026, 9, 26), direction="int", unit="09", seq=1)
    assert r["reg_number"] == "1/2026"
    assert numbering.peek("proto:09", date(2026, 10, 1), "09") == "2/2026"
    with pytest.raises(ValueError):
        numbering.register("proto:09", date(2026, 9, 27), direction="int", unit="09", seq=1)


def test_import_batch(client, fake):
    from corp import importer, numbering
    fp, root = fake
    b = _batch(root)
    assert [p.name for p in importer.pending()] == [b.name]
    out = importer.run_batch(b, "test")
    assert out["summary"]["done"] == 4 and not out["summary"]["errors"]
    # теги: «Імпорт» і «Архів» завжди; «Обмежений доступ» — протокол перевірки КЕП
    by = {p["filename"]: p for p in fp.posted}
    assert {"Імпорт", "Архів"} <= set(by["Заява_06.09.2026_ІМПОРТЕНКО.pdf"]["tags"])
    assert "Обмежений доступ" not in by["Заява_06.09.2026_ІМПОРТЕНКО.pdf"]["tags"]
    assert "Обмежений доступ" in by["Протокол перевірки КЕП_06.09.2026_ІМПОРТЕНКО.pdf"]["tags"]
    # журнал: справжні номери, наступний автоматичний — 16/2026
    assert sorted(out["summary"]["journal"]) == ["14/2026", "15/2026"]
    assert numbering.peek("proto:02", date(2026, 11, 25), "02") == "16/2026"
    # посилання в обидва боки
    linked = [kw["custom"]["Пов'язані документи"] for _, kw in fp.updated if "Пов'язані документи" in (kw.get("custom") or {})]
    assert len(linked) == 2
    # реєстр членів: запис створено (заяву подано), документи прив'язано, контейнер КЕП збережено
    lst = client.get("/api/members", headers=DIRECTOR, params={"q": "імпортенко"}).json()["members"]
    assert len(lst) == 1 and lst[0]["status"] == "applied" and lst[0]["applied_at"] == "2026-09-06"
    kinds = {d["kind"] for d in lst[0]["docs"]}
    assert {"Заява на вступ", "Протокол перевірки КЕП", "Контейнер КЕП (ASiC-E)"} <= kinds
    asice = next(d for d in lst[0]["docs"] if d["kind"].startswith("Контейнер"))
    url = f"/api/members/{lst[0]['id']}/file"
    params = {"batch": asice["batch"], "file": asice["file"]}
    assert client.get(url, headers=MEMBER, params=params).status_code == 403
    r = client.get(url, headers=DIRECTOR, params=params)
    assert r.status_code == 200 and r.content == b"PK asice"
    # повторний запуск нічого не надсилає вдруге
    n = len(fp.posted)
    assert importer.pending() == []
    importer.run_batch(b, "test")
    assert len(fp.posted) == n


def test_import_api_levels(client, fake):
    assert client.get("/api/import", headers=GUEST).status_code == 403
    assert client.get("/api/import", headers=MEMBER).status_code == 200
    assert client.post("/api/import/run", headers=MEMBER, json={}).status_code == 403
    st = client.get("/api/import", headers=DIRECTOR).json()
    assert st["available"] is True
