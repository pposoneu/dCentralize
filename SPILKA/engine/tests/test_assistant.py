"""«ШІ-діловод»: підбір бланків під подію, пошук рішень і пунктів Інструкції, Довідник, права на архів, діалоги."""
from conftest import DIRECTOR, EDITOR


def test_overview_and_kits(client):
    r = client.get("/api/assistant", headers=EDITOR)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["examples"] and d["kits"] and d["kb"]["editable"] is False
    assert client.get("/api/assistant", headers=DIRECTOR).json()["kb"]["editable"] is True
    # набори бланків посилаються лише на наявні бланки
    from corp import assistant, catalog
    for k in assistant.KITS:
        for no in k["blanks"]:
            assert no in catalog.BY_NO, (k["key"], no)


def test_blank_set_for_event_without_ai(client):
    r = client.post("/api/assistant/chat", json={"message": "Які бланки потрібні для засідання профкому?"}, headers=EDITOR)
    assert r.status_code == 200, r.text
    d = r.json()
    m = d["message"]
    assert m["provider"] == "rules"
    assert "Засідання профспілкового комітету" in [k["title"] for k in m["kits"]]
    nos = [b["no"] for b in m["blanks"]]
    assert "16" in nos and "18" in nos and "11" in nos
    assert "бланк 16" in m["content"]
    chat_id = d["chat"]["id"]
    # продовження діалогу: коротке уточнення шукається разом із попереднім питанням
    r = client.post("/api/assistant/chat", json={"message": "А хто його підписує?", "chat_id": chat_id}, headers=EDITOR)
    assert r.status_code == 200, r.text
    ch = client.get(f"/api/assistant/chats/{chat_id}", headers=EDITOR).json()
    assert [x["role"] for x in ch["messages"]] == ["user", "assistant", "user", "assistant"]
    # діалоги належать користувачу
    assert client.get(f"/api/assistant/chats/{chat_id}", headers=DIRECTOR).status_code == 400
    assert any(c["id"] == chat_id for c in client.get("/api/assistant", headers=EDITOR).json()["chats"])
    client.delete(f"/api/assistant/chats/{chat_id}", headers=EDITOR)
    assert not any(c["id"] == chat_id for c in client.get("/api/assistant", headers=EDITOR).json()["chats"])


def test_event_kit_for_party(client):
    m = client.post("/api/assistant/chat", json={"message": "Ми проводимо новорічний вечір для першокурсників — що оформити?"},
                    headers=EDITOR).json()["message"]
    nos = [b["no"] for b in m["blanks"]]
    assert "50" in nos and "44.1" in nos


def test_decision_found_in_documents_and_instruction(client):
    d = client.post("/api/docs", json={"blank": "11"}, headers=DIRECTOR).json()
    client.patch(f"/api/docs/{d['id']}", json={"changes": {
        "f1": "затвердження положення про студентський медіацентр",
        "g1": ["Затвердити положення про студентський медіацентр."]}}, headers=DIRECTOR)
    m = client.post("/api/assistant/chat", json={"message": "Коли ухвалили рішення про студентський медіацентр?"},
                    headers=EDITOR).json()["message"]
    assert any(s["type"] == "doc" and s["url"] == f"corp/blanky?doc={d['id']}" for s in m["sources"]), m["sources"]
    m = client.post("/api/assistant/chat", json={"message": "Як оформити додаток до протоколу і де ставити позначку додатка?"},
                    headers=EDITOR).json()["message"]
    assert any(s["type"] == "instruction" for s in m["sources"])


def test_knowledge_base(client):
    assert client.put("/api/assistant/kb", json={"text": "x"}, headers=EDITOR).status_code == 403
    kb = "## Строки повноважень\n- Профспілковий комітет обрано 08.02.2026 (протокол № 3/2026) строком на один рік — до 08.02.2027."
    r = client.put("/api/assistant/kb", json={"text": kb}, headers=DIRECTOR)
    assert r.status_code == 200 and r.json()["is_default"] is False
    m = client.post("/api/assistant/chat", json={"message": "Який строк повноважень чинного профкому?"},
                    headers=EDITOR).json()["message"]
    assert any(s["type"] == "kb" for s in m["sources"]), m["sources"]
    assert "08.02.2027" in m["content"]


def test_llm_answer_cites_sources_and_blanks(client, monkeypatch):
    from corp import ai
    seen = {}

    def fake_chat(messages, system, max_tokens=1600, temperature=0.2):
        seen["messages"] = messages
        seen["system"] = system
        return "Підготуйте бланк 18 — реєстр присутніх і бланк 16 [2]. Постанову оформіть на бланку 11. Див. також [99]."
    monkeypatch.setattr(ai, "provider", lambda: "openai")
    monkeypatch.setattr(ai, "chat", fake_chat)
    m = client.post("/api/assistant/chat", json={"message": "Що потрібно для засідання профкому?"}, headers=EDITOR).json()["message"]
    assert m["provider"] == "openai"
    assert [s["n"] for s in m["sources"]] == [2]               # лише процитовані (неіснуючий [99] ігнорується)
    assert {"16", "18", "11"} <= {b["no"] for b in m["blanks"]}
    last = seen["messages"][-1]["content"]
    assert last.startswith("Джерела:\n[1]") and "Питання: Що потрібно для засідання профкому?" in last
    assert "Голова" in seen["system"]
    # модель недоступна → відповідь із джерелами, а не помилка
    monkeypatch.setattr(ai, "chat", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("timeout")))
    m = client.post("/api/assistant/chat", json={"message": "Що потрібно для засідання профкому?"}, headers=EDITOR).json()["message"]
    assert m["provider"] == "rules" and "Мовна модель недоступна" in m["content"]


def test_archive_respects_paperless_permissions(client, monkeypatch):
    from corp import assistant, paperless
    docs = [
        {"id": 1, "title": "Протокол звітно-виборної конференції", "owner": None, "permissions": {}, "content": "обрано профком"},
        {"id": 2, "title": "Протокол засідання профкому мій", "owner": 5, "permissions": {}, "content": "профком"},
        {"id": 3, "title": "Протокол поділений зі мною", "owner": 7, "permissions": {"view": {"users": [5], "groups": []}},
         "content": "профком"},
        {"id": 4, "title": "Протокол для групи", "owner": 7, "permissions": {"view": {"users": [], "groups": [2]}}, "content": "профком"},
        {"id": 5, "title": "Протокол чужий", "owner": 7, "permissions": {"view": {"users": [9], "groups": [3]}}, "content": "профком"},
        {"id": 6, "title": "Без даних про права", "content": "профком"},
    ]
    monkeypatch.setattr(paperless, "configured", lambda: True)
    monkeypatch.setattr(paperless, "get", lambda path, **kw: {"results": docs})
    user = {"uid": 5, "groups": [2], "superuser": False, "can_view": True}
    got, note = assistant._src_archive("протокол засідання профкому", {"протокол", "засідан", "профком"}, user, set())
    assert sorted(s["paperless_id"] for s in got) == [1, 2, 3, 4]
    got, _ = assistant._src_archive("протокол профкому", {"протокол", "профком"}, {**user, "superuser": True}, set())
    assert len(got) == 5                                        # не більше 5 джерел з архіву
    got, _ = assistant._src_archive("протокол профкому", {"протокол", "профком"}, {**user, "can_view": False}, set())
    assert got == []
    assert assistant._archive_query("Коли обрали профком і хто голова?") == "обрали OR профком OR голова"
