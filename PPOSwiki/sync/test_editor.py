"""Редактор сторінок вікі: вхід через SPILKA, сеанс, збереження з живими блоками й властивостями, конфлікти, HTTP."""
import urllib.parse
import json
import threading
import urllib.error
import urllib.request

import pytest

import editor as E

NOTE = """---
тип: орган
лого: "[[Профспілковий комітет.png]]"
---
# Профком

Текст про профком.

%% ppos:roster unit="02" %%
| Голова | Іван СУШКОВ |
%% /ppos:roster %%

Кінець.
"""


class Spilka:
    def __init__(self):
        self.can = True
        self.calls = []

    def __call__(self, q):
        self.calls.append(q["op"])
        if q["op"] == "wiki_login":
            ok = q["email"] == "pr@pposoneu.org" and q["password"] == "Kmk-wiki-2026!"
            return {"ok": ok, "email": q["email"], "name": "Голова КМК"} if ok else {"ok": False}
        if q["op"] == "wiki_can_edit":
            return {"ok": self.can}
        return {"error": "unknown_op"}


@pytest.fixture()
def ed(tmp_path):
    (tmp_path / "vault" / "Вікі" / "Органи").mkdir(parents=True)
    (tmp_path / "vault" / "Вікі" / "Шаблони").mkdir()
    (tmp_path / "vault" / "Вікі" / "Органи" / "Профспілковий комітет.md").write_text(NOTE, encoding="utf-8")
    (tmp_path / "vault" / "Вікі" / "Шаблони" / "Шаблон.md").write_text("x", encoding="utf-8")
    built = []
    e = E.Editor(tmp_path / "vault", tmp_path / "keys", Spilka(), lambda: built.append(1))
    e.built = built
    return e


def test_login_session_and_rate_limit(ed):
    with pytest.raises(E.EditError) as x:
        ed.login("pr@pposoneu.org", "wrong", "1.2.3.4")
    assert x.value.status == 401
    who = ed.login("PR@pposoneu.org", "Kmk-wiki-2026!", "1.2.3.4")
    tok = ed.issue(who["email"], who["name"])
    assert ed.session(tok)["e"] == "pr@pposoneu.org" and ed.session(tok + "x") is None and ed.session("") is None
    for _ in range(5):
        with pytest.raises(E.EditError):
            ed.login("evil@example.com", "x", "9.9.9.9")
    with pytest.raises(E.EditError) as x:
        ed.login("evil@example.com", "x", "9.9.9.9")
    assert x.value.status == 429


def test_save_keeps_properties_and_live_blocks(ed):
    who = {"e": "pr@pposoneu.org", "n": "Голова КМК"}
    assert "Шаблон" not in ed.notes()
    n = ed.get("Профспілковий комітет")
    assert n["blocks"] == ["roster"] and n["has_properties"] and not n["body"].startswith("---")
    body = n["body"].replace("Текст про профком.", "Новий текст.").replace("| Голова | Іван СУШКОВ |", "| підробка |")
    r = ed.save("Профспілковий комітет", body, n["sha"], who)
    assert r["changed"]
    text = (ed.vault / "Вікі" / "Органи" / "Профспілковий комітет.md").read_text(encoding="utf-8")
    assert text.startswith("---\nтип: орган") and "Новий текст." in text
    assert "| Голова | Іван СУШКОВ |" in text and "підробка" not in text          # живий блок не змінено
    assert len(list((ed.vault / ".ppos" / "history" / "Профспілковий комітет").glob("*.md"))) == 1
    assert json.loads((ed.vault / ".ppos" / "edits.log").read_text(encoding="utf-8").splitlines()[-1])["action"] == "save"
    # застарілий геш — конфлікт; видалений службовий блок — помилка
    with pytest.raises(E.EditError) as x:
        ed.save("Профспілковий комітет", body, n["sha"], who)
    assert x.value.status == 409
    cur = ed.get("Профспілковий комітет")
    with pytest.raises(E.EditError) as x:
        ed.save("Профспілковий комітет", "# Профком\nбез блоку\n", cur["sha"], who)
    assert x.value.status == 400 and "ppos:roster" in str(x.value)
    # право передано в SPILKA — запис заборонено
    ed.spilka.can = False
    with pytest.raises(E.EditError) as x:
        ed.save("Профспілковий комітет", cur["body"] + "x\n", cur["sha"], who)
    assert x.value.status == 403


def test_http_routes(ed):
    srv = E.serve(ed, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}/edit/api/"

    def call(path, method="GET", data=None, headers=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read()), r.headers.get("Set-Cookie")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), None

    try:
        assert call("ping")[0] == 200
        assert call("login", "POST", {"email": "pr@pposoneu.org", "password": "Kmk-wiki-2026!"})[0] == 403   # без X-PPOS-Edit
        st, d, cookie = call("login", "POST", {"email": "pr@pposoneu.org", "password": "Kmk-wiki-2026!"}, {"X-PPOS-Edit": "1"})
        assert st == 200 and "HttpOnly" in cookie and "SameSite=Strict" in cookie
        sess = {"Cookie": cookie.split(";")[0]}
        assert call("me")[0] == 401 and call("me", headers=sess)[1]["email"] == "pr@pposoneu.org"
        st, n, _ = call("note?id=" + urllib.parse.quote("Профспілковий комітет"), headers=sess)
        assert st == 200 and n["blocks"] == ["roster"]
        st, r, _ = call("note", "PUT", {"id": n["id"], "body": n["body"] + "Додано.\n", "sha": n["sha"]},
                        {**sess, "X-PPOS-Edit": "1"})
        assert st == 200 and r["changed"]
        assert call("note?id=" + urllib.parse.quote("Немає"), headers=sess)[0] == 404
    finally:
        srv.shutdown()
