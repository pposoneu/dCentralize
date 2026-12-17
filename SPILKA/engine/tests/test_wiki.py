"""Вікі ППОС ОНЕУ (PPOSwiki) як джерело «ШІ-діловода»: розбір нотаток Obsidian, строки повноважень, живі дані."""
import json
from datetime import date

import pytest
from conftest import EDITOR

NOTE_TERMS = """---
title: Терміни легітимності
aliases: [Строки повноважень, Легітимність]
тип: огляд
---

![[LogoPPOSlightФОН.png|logo]]

Повноваження органу легітимні, коли строк не сплив і є кворум.

<!-- ppos:calculator -->

## Строки повноважень

| Орган / посада | Хто обирає | Строк | Підстава |
|---|---|---|---|
| [[Профспілковий комітет]] | [[Профспілкова конференція\\|конференція]] | до 5 років | [[Положення про ППОС ОНЕУ#^p2-7-3\\|п. 2.7.3]] |

> [!note] «До 5 років» і «5 років»
> На практиці 5 років – це **верхня межа** ([[Положення про ППОС ОНЕУ#^p2-6|п. 2.6]]).

## Кворум і голосування

| Орган | Кворум |
|---|---|
| Профспілкова конференція | не менше 2/3 делегатів |
"""

NOTE_POL = """---
title: Положення про ППОС ОНЕУ
тип: документ
затверджено: 2025-10-20
протокол: "№ 22"
---

## 2. Органи

2.7.3. Профспілковий комітет і голову обирають профспілкові збори терміном до 5 років. ^p2-7-3

2.8. Голова Профспілки організовує роботу профспілкового комітету. ^p2-8
"""

NOTE_SKLAD = """---
title: Склад профспілкового комітету
---

%% ppos:people unit="pk" %%
| Ім’я | Посада | Строк повноважень |
|---|---|---|
| **Іван Сушков**<br>Сушков Іван Олегович | Голова ППОС ОНЕУ | з 29.04.2025 до 28.04.2030 |
%% /ppos:people %%
"""

TERMS_YAML = """# строки за протоколами
особи:
  Іван Сушков:        {з: 2025-04-29, до: 2030-04-28, підстава: "протокол конференції № 1"}
  Даніїл Гордієнко:   {з: , до: , підстава: ""}
"""

LIVE = {
    "version": 1, "generated_at": "2026-11-19T23:30:00+02:00",
    "members": {"count": 1234, "as_of": "2026-11-19", "source": "Реєстр членів VNESOK"},
    "people": [
        {"name": "СУШКОВ ІВАН ОЛЕГОВИЧ", "display": "Іван Сушков", "position": "Голова ППОС ОНЕУ та профспілкового комітету"},
        {"name": "Даніїл ГОРДІЄНКО", "display": "Даніїл Гордієнко", "position": "Головний секретар"},
        {"name": "Ольга ДАНИЛКО", "display": "Ольга Данилко", "position": "Голова комісії масових заходів"},
    ],
    "news": [{"id": 2, "date": "2026-11-17T18:48:51+00:00", "title": "Настільний вечір у профкомі", "text": "", "link": "https://t.me/pposoneu/2"},
             {"id": 1, "date": "2026-11-08T08:08:45+00:00", "title": "СТУДОСІНЬ 2026 — вже скоро", "text": "", "link": "https://t.me/pposoneu/1"}],
}


@pytest.fixture()
def wiki_dir(tmp_path, monkeypatch):
    from corp import config
    w = tmp_path / "PPOSwiki"
    notes = w / "vault" / "Вікі"
    for rel, text in {"ППОС ОНЕУ/Терміни легітимності.md": NOTE_TERMS, "Документи/Положення про ППОС ОНЕУ.md": NOTE_POL,
                      "Склад/Склад профспілкового комітету.md": NOTE_SKLAD,
                      "Документи/Інструкція з діловодства.md": "## 1\n\nКворум строк повноважень профкому — дубль Інструкції.\n",
                      "Шаблони/Шаблон – документ.md": "Шаблон: строк повноважень профкому, кворум конференції.\n"}.items():
        p = notes / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (w / "data").mkdir()
    (w / "data" / "строки-повноважень.yaml").write_text(TERMS_YAML, encoding="utf-8")
    (w / "vault" / ".ppos").mkdir()
    (w / "vault" / ".ppos" / "live.json").write_text(json.dumps(LIVE, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(config.settings, "pposwiki_dir", str(w))
    return w


def test_parse_obsidian_note():
    from corp import wiki
    ch = wiki.parse_note("Терміни легітимності", "ППОС ОНЕУ", NOTE_TERMS)
    text = "\n".join(c.text for c in ch)
    assert "[[" not in text and "LogoPPOS" not in text and "ppos:calculator" not in text and "**" not in text
    row = next(c for c in ch if c.heading == "Строки повноважень")
    assert row.anchor == "строки-повноважень"
    assert "Профспілковий комітет | конференція | до 5 років | п. 2.7.3" in row.text   # «\|» у вікі-посиланні в таблиці
    assert "«До 5 років» і «5 років»" in row.text and "верхня межа (п. 2.6)" in row.text
    assert row.aliases == ["Строки повноважень", "Легітимність"]
    pol = wiki.parse_note("Положення про ППОС ОНЕУ", "Документи", NOTE_POL)
    assert pol[0].anchor == "^p2-7-3" and "^p2" not in pol[0].text and pol[0].meta == "затверджено 20.10.2025, № 22"
    sk = wiki.parse_note("Склад профспілкового комітету", "Склад", NOTE_SKLAD)
    assert "ppos:people" not in sk[0].text and "Іван Сушков; Сушков Іван Олегович" in sk[0].text
    assert wiki.link("Терміни легітимності", "^p2-7-3").startswith("wiki:#/%D0%A2") and wiki.link("A", "^p1").endswith("/%5Ep1")
    # живі блоки: навігація й стрічка новин не індексуються; заголовки всередині блоку складу — не якорі (у HTML там віджет)
    nav = wiki.parse_note("Новини", "ППОС ОНЕУ", "## Останні новини\n\n%% ppos:news-feed limit=\"12\" %%\n### Вечір настолок\nТекст\n"
                          "%% /ppos:news-feed %%\n\n## Куди далі\n\n%% ppos:nav %%\n- [[Головна]]\n%% /ppos:nav %%\n")
    assert nav == []
    sk2 = wiki.parse_note("Профбюро ФЕУП", "Склад", "## Склад\n\n%% ppos:people unit=\"feup\" %%\n### Голова\nОльга Данилко ^x1\n"
                          "%% /ppos:people %%\n")
    assert len(sk2) == 1 and sk2[0].anchor == "склад" and "Голова\nОльга Данилко" in sk2[0].text


def test_index_search_terms_and_status(wiki_dir):
    from corp import wiki
    idx = wiki.index()
    nids = {c.nid for c in idx["chunks"]}
    assert idx["notes"] == 3 and "Інструкція з діловодства" not in nids and "Шаблон – документ" not in nids
    found = wiki.search("строк повноважень профкому", {"строк", "повноважен", "профком"})
    assert found and found[0]["nid"] == "Терміни легітимності" and found[0]["url"].startswith("wiki:#/")
    q = wiki.search("Який кворум конференції?", {"кворум", "конференці"})
    assert q[0]["nid"] == "Терміни легітимності" and q[0]["anchor"] == "кворум-і-голосування"
    ts = {t["name"]: t for t in wiki.terms()}
    assert ts["Іван Сушков"]["from"] == date(2025, 4, 29) and ts["Іван Сушков"]["position"].startswith("Голова")
    assert "Ольга Данилко" in ts                       # є у складі (live.json), але не у файлі строків
    line = wiki.term_line(ts["Іван Сушков"], today=date(2026, 11, 21))
    assert "з 29.04.2025 до 28.04.2030 (протокол конференції № 1)" in line and "діють ще" in line
    assert "строк сплив" in wiki.term_line(ts["Іван Сушков"], today=date(2030, 5, 1))
    assert "не внесено" in wiki.term_line(ts["Даніїл Гордієнко"])
    st = wiki.status()
    assert st["enabled"] and st["notes"] == 3 and st["terms_filled"] == 1 and st["terms_total"] == 3


def test_assistant_uses_wiki(client, wiki_dir):
    d = client.get("/api/assistant", headers=EDITOR).json()
    assert d["wiki"]["enabled"] is True and d["wiki"]["notes"] == 3
    m = client.post("/api/assistant/chat", json={"message": "Який строк повноважень чинного профспілкового комітету?"},
                    headers=EDITOR).json()["message"]
    types = {s["type"] for s in m["sources"]}
    assert "terms" in types and "wiki" in types, m["sources"]
    assert not m["kits"]                                # питання про строки, а не про бланки
    assert "29.04.2025" in m["content"] and "28.04.2030" in m["content"]
    assert any(s["url"].startswith("wiki:#/") for s in m["sources"] if s["type"] == "wiki")
    m = client.post("/api/assistant/chat", json={"message": "До якого числа повноваження Гордієнка?"}, headers=EDITOR).json()["message"]
    assert "Гордієнко" in m["content"] and "не внесено" in m["content"] and "Сушков — " not in m["content"]
    m = client.post("/api/assistant/chat", json={"message": "Скільки членів у профспілці?"}, headers=EDITOR).json()["message"]
    assert "1234" in m["content"]
    m = client.post("/api/assistant/chat", json={"message": "Які останні новини?"}, headers=EDITOR).json()["message"]
    assert "Настільний вечір" in m["content"] and any(s["type"] == "news" for s in m["sources"])


def test_llm_gets_wiki_sources(client, wiki_dir, monkeypatch):
    from corp import ai, assistant
    seen = {}

    def fake_chat(msgs, system="", max_tokens=0, temperature=0.2):
        seen["prompt"] = msgs[-1]["content"]
        return "Профком обирають на строк до 5 років [2]."
    monkeypatch.setattr(ai, "provider", lambda: "openai")
    monkeypatch.setattr(ai, "chat", fake_chat)
    g = assistant.gather("Який кворум профспілкової конференції?", {"email": "x", "uid": 2})
    assert any(s["type"] == "wiki" and "2/3 делегатів" in s["text"] for s in g["sources"])
    r = assistant.answer("Який строк повноважень профкому?", [], {"email": "x", "uid": 2})
    assert "Вікі ППОС ОНЕУ, сторінка «Терміни легітимності»" in seen["prompt"]
    assert "Строки повноважень складу ППОС ОНЕУ" in seen["prompt"] and r["provider"] == "openai"


def test_wiki_disabled(client, monkeypatch):
    from corp import assistant, config, wiki
    monkeypatch.setattr(config.settings, "pposwiki_dir", "")
    assert wiki.status()["enabled"] is False and wiki.search("строк", {"строк"}) == [] and wiki.terms() == []
    g = assistant.gather("Який строк повноважень профкому?", {"email": "x", "uid": 2})
    assert not any(s["type"] in ("wiki", "terms", "news") for s in g["sources"])
    assert client.get("/api/assistant", headers=EDITOR).json()["wiki"]["enabled"] is False
