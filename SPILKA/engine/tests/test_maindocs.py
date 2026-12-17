"""Реєстр основних документів (Статут, Положення, Інструкція) і статус чинності — з імітацією Paperless-ngx."""
import re

import pytest

from conftest import DIRECTOR, EDITOR


class FakePaperless:
    """Мінімальна імітація REST API Paperless-ngx: колекції, документи, нотатки, журнал змін, користувачі."""

    def __init__(self):
        self.coll = {"tags": {}, "document_types": {}, "custom_fields": {}, "storage_paths": {}, "correspondents": {}}
        self.docs, self.notes, self.history, self.files = {}, {}, {}, {}
        self.users = {1: {"id": 1, "username": "director", "is_superuser": True},
                      2: {"id": 2, "username": "events", "is_superuser": False}}
        self.seq = 100

    def nid(self):
        self.seq += 1
        return self.seq

    def ensure(self, coll, name):
        for o in self.coll[coll].values():
            if o["name"].lower() == name.lower():
                return o["id"]
        i = self.nid()
        self.coll[coll][i] = {"id": i, "name": name}
        return i

    def add_doc(self, title, type_name=None, tags=(), content=b"%PDF-1.4 fake", fname=None, mime="application/pdf"):
        i = self.nid()
        self.docs[i] = {"id": i, "title": title, "document_type": self.ensure("document_types", type_name) if type_name else None,
                        "tags": [self.ensure("tags", t) for t in tags], "custom_fields": [], "created": "2026-03-01",
                        "created_date": "2026-03-01", "original_file_name": fname or f"{title}.pdf", "mime_type": mime}
        self.files[i] = content
        return i

    def tag_names(self, doc_id):
        return {self.coll["tags"][t]["name"] for t in self.docs[doc_id]["tags"]}

    def req(self, method, path, **kw):
        params = kw.get("params") or {}
        body = kw.get("json") or {}
        m = re.match(r"^/api/(tags|document_types|custom_fields|storage_paths|correspondents)/(?:(\d+)/)?$", path)
        if m:
            coll, oid = m.group(1), m.group(2)
            if oid:
                return self.coll[coll][int(oid)]
            if method == "GET":
                items = list(self.coll[coll].values())
                if "name__iexact" in params:
                    items = [o for o in items if o["name"].lower() == str(params["name__iexact"]).lower()]
                return {"results": items, "next": None}
            i = self.nid()
            self.coll[coll][i] = {"id": i, **body}
            return self.coll[coll][i]
        m = re.match(r"^/api/documents/(\d+)/(notes|history|download)?/?$", path)
        if m:
            did, sub = int(m.group(1)), m.group(2)
            if sub == "notes":
                self.notes.setdefault(did, []).append(body.get("note"))
                return None
            if sub == "history":
                return self.history.get(did, [])
            if sub == "download":
                return self.files[did]
            if method == "PATCH":
                self.docs[did].update(body)
            return self.docs[did]
        if path == "/api/documents/":
            items = list(self.docs.values())
            if params.get("tags__id__in"):
                want = {int(x) for x in str(params["tags__id__in"]).split(",")}
                items = [d for d in items if want & set(d["tags"])]
            if params.get("document_type__id__in"):
                want = {int(x) for x in str(params["document_type__id__in"]).split(",")}
                items = [d for d in items if d["document_type"] in want]
            if params.get("title__icontains"):
                items = [d for d in items if params["title__icontains"].lower() in d["title"].lower()]
            return {"results": items, "next": None}
        m = re.match(r"^/api/users/(\d+)/$", path)
        if m:
            return self.users[int(m.group(1))]
        if path == "/api/ui_settings/":
            return {"user": {"username": "director", "is_superuser": True}}
        raise AssertionError(f"FakePaperless: {method} {path}")


@pytest.fixture()
def fake(client, monkeypatch):
    from corp import config, db, paperless
    fp = FakePaperless()
    monkeypatch.setattr(paperless, "token", lambda: "fake-token")
    monkeypatch.setattr(paperless, "_req", fp.req)
    monkeypatch.setattr(config.settings, "wiki_token", "wiki-test-token-0123456789")
    for k in ("paperless_taxonomy", "maindocs_taxonomy"):
        db.ex("DELETE FROM kv WHERE key=?", k)
    db.connect().executescript("DELETE FROM main_docs WHERE kind<>'instruktsiia';")
    return fp


def test_seed_instruction_is_current(client):
    r = client.get("/api/maindocs", headers=DIRECTOR)
    assert r.status_code == 200, r.text
    k = {x["key"]: x for x in r.json()["kinds"]}
    cur = k["instruktsiia"]["current"]
    assert cur and cur["status"] == "current"
    assert "08.02.2026" in cur["approved_by"] and cur["approved_on"] == "2026-02-08"
    assert k["polozhennia-kmz"]["current"] is None
    # файл чинної Інструкції віддається зі сховища SPILKA
    f = client.get(f"/api/maindocs/{cur['id']}/file", headers=EDITOR)
    assert f.status_code == 200 and f.content[:4] == b"%PDF"


def test_approve_replaces_previous_edition(client, fake):
    a = fake.add_doc("Положення про КМЗ ППОС ОНЕУ", "Положення")
    b = fake.add_doc("Положення про КМЗ ППОС ОНЕУ (нова редакція)", "Положення")
    r = client.post("/api/maindocs/register", json={"paperless_id": a, "kind": "polozhennia-kmz", "make_current": True,
                                                    "approved_on": "15.09.2026", "approved_by": "постанова профкому від 15.09.2026 № 9"},
                    headers=DIRECTOR)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["status"] == "current" and first["approved_on"] == "2026-09-15"
    assert {"Чинна редакція", "Основні документи"} <= fake.tag_names(a)
    # редактор не затверджує
    r = client.post("/api/maindocs/register", json={"paperless_id": b, "kind": "polozhennia-kmz"}, headers=EDITOR)
    assert r.status_code == 403
    r = client.post("/api/maindocs/register", json={"paperless_id": b, "kind": "polozhennia-kmz"}, headers=DIRECTOR)
    second = r.json()
    assert second["status"] == "draft"
    # без реквізитів рішення затвердити не можна
    r = client.post(f"/api/maindocs/{second['id']}/approve", json={"approved_on": "2026-11-10"}, headers=DIRECTOR)
    assert r.status_code == 400 and "рішення" in r.json()["detail"]
    r = client.post(f"/api/maindocs/{second['id']}/approve",
                    json={"approved_on": "2026-11-10", "approved_by": "постанова профкому від 10.11.2026 № 14"}, headers=DIRECTOR)
    assert r.status_code == 200, r.text
    assert "Чинна редакція" in fake.tag_names(b) and "Втратила чинність" not in fake.tag_names(b)
    assert "Втратила чинність" in fake.tag_names(a) and "Чинна редакція" not in fake.tag_names(a)
    k = {x["key"]: x for x in client.get("/api/maindocs", headers=DIRECTOR).json()["kinds"]}["polozhennia-kmz"]
    assert k["current"]["id"] == second["id"]
    old = next(e for e in k["editions"] if e["id"] == first["id"])
    assert old["status"] == "obsolete" and old["obsolete_on"] == "2026-11-10"
    # чинну редакцію не можна прибрати з реєстру
    assert client.delete(f"/api/maindocs/{second['id']}", headers=DIRECTOR).status_code == 400


def test_status_tags_only_for_main_documents(client, fake):
    z = fake.add_doc("Заява на вступ до Профспілки — Петренко", "Заява")
    r = client.post("/api/maindocs/register", json={"paperless_id": z, "kind": "polozhennia-kmz"}, headers=DIRECTOR)
    assert r.status_code == 400
    assert "лише до основних документів" in r.json()["detail"]
    s = fake.add_doc("Статут ППОНУ 2020", "Статут")
    r = client.post("/api/maindocs/register", json={"paperless_id": s, "kind": "polozhennia-kmz"}, headers=DIRECTOR)
    assert r.status_code == 400 and "не відповідає" in r.json()["detail"]


def test_reconcile_tags_set_in_paperless(client, fake):
    from corp import maindocs
    tax = maindocs.taxonomy()
    cur_tag = tax["tags"]["Чинна редакція"]
    # заява з тегом «Чинна редакція» — тег знімається
    z = fake.add_doc("Заява на матеріальну допомогу", "Заява", tags=("Чинна редакція",))
    # Положення про КЗПС: тег поставив Голова (суперкористувач) — приймається
    k = fake.add_doc("Положення про КЗПС ППОС ОНЕУ", "Положення", tags=("Чинна редакція",))
    fake.docs[k]["custom_fields"] = [{"field": tax["fields"]["Дата затвердження"], "value": "2026-10-01"},
                                     {"field": tax["fields"]["Затверджено (рішення)"], "value": "постанова профкому від 01.10.2026 № 11"}]
    fake.history[k] = [{"timestamp": "2026-11-01T10:00:00Z", "actor": {"id": 1, "username": "director"},
                        "changes": {"tags": {"type": "m2m", "operation": "add", "objects": ["Чинна редакція"]}}}]
    # Положення про виплати: тег поставив не Голова — відхиляється
    v = fake.add_doc("Положення про виплати ППОС ОНЕУ", "Положення", tags=("Чинна редакція",))
    fake.history[v] = [{"timestamp": "2026-11-01T10:00:00Z", "actor": {"id": 2, "username": "events"},
                        "changes": {"tags": {"type": "m2m", "operation": "add", "objects": ["Чинна редакція"]}}}]
    r = client.post("/api/maindocs/reconcile", headers=DIRECTOR)
    assert r.status_code == 200, r.text
    res = r.json()
    assert z in res["stripped"] and k in res["accepted"] and v in res["rejected"]
    assert cur_tag not in fake.docs[z]["tags"] and cur_tag not in fake.docs[v]["tags"]
    assert any("лише до основних" in n for n in fake.notes[z])
    kinds = {x["key"]: x for x in client.get("/api/maindocs", headers=DIRECTOR).json()["kinds"]}
    assert kinds["polozhennia-kzps"]["current"]["paperless_id"] == k
    assert kinds["polozhennia-kzps"]["current"]["approved_on"] == "2026-10-01"
    assert kinds["polozhennia-vyplaty"]["current"] is None
    # хтось зняв тег із чинної редакції в обхід правил — повертається
    fake.docs[k]["tags"] = [t for t in fake.docs[k]["tags"] if t != cur_tag]
    r = client.post("/api/maindocs/reconcile", headers=DIRECTOR).json()
    assert k in r["restored"] and cur_tag in fake.docs[k]["tags"]


def test_guess_kind():
    from corp.maindocs import guess_kind
    assert guess_kind("Положення про комісію масових заходів ППОС ОНЕУ", "Положення") == "polozhennia-kmz"
    assert guess_kind("Положення про КЗПС", "Положення") == "polozhennia-kzps"
    assert guess_kind("Положення про Первинну профспілкову організацію студентів ОНЕУ", "Положення") == "polozhennia-ppos"
    assert guess_kind("Положення про порядок та умови надання профспілкової виплати", "Положення") == "polozhennia-vyplaty"
    assert guess_kind("Інструкція з діловодства ППОС ОНЕУ", None) == "instruktsiia"
    assert guess_kind("Статут ППОНУ", "Статут") == "statut"
    assert guess_kind("Протокол № 5", "Протокол") is None


def test_wiki_export_and_files(client, fake):
    a = fake.add_doc("Положення про ППОС ОНЕУ", "Положення", content=b"%PDF-1.4 polozhennia")
    row = client.post("/api/maindocs/register", json={"paperless_id": a, "kind": "polozhennia-ppos", "make_current": True,
                                                      "approved_on": "2025-10-20", "approved_by": "протокол засідання профкому від 20.10.2025 № 22"},
                      headers=DIRECTOR).json()
    d = fake.add_doc("Положення про ППОС ОНЕУ (проєкт)", "Положення")
    draft = client.post("/api/maindocs/register", json={"paperless_id": d, "kind": "polozhennia-ppos"}, headers=DIRECTOR).json()
    import base64
    import hashlib
    from corp import linkproto as lp
    import wikilink
    # відкритих маршрутів більше немає; чужий секрет, запит через проксі користувача — відмова
    assert client.get("/api/wiki/export", headers={"X-Wiki-Token": "wiki-test-token-0123456789"}).status_code == 404
    assert wikilink.call(client, {"op": "export"}, token="wrong-token-wrong-token")[0].status_code == 403
    body, _ = lp.client_request("spilka->wiki", lp.derived_secret("wiki-test-token-0123456789", "spilka->wiki"), lp.new_private(), {})
    assert client.post("/api/link/wiki", json=body, headers={"X-Corp-User-Email": "x@y.z"}).status_code == 403
    r, ex = wikilink.call(client, {"op": "export"})
    assert r.status_code == 200, r.text
    assert "org" not in r.text and "Положення" not in r.text           # усе зашифровано
    assert ex["org"]["edrpou"] == "35991611" and ex["org"]["director"]
    docs = {x["key"]: x for x in ex["documents"]}
    assert docs["polozhennia-ppos"]["current"]["id"] == row["id"]
    assert docs["polozhennia-ppos"]["note"] == "Положення про ППОС ОНЕУ"
    assert all(e["status"] != "draft" for x in ex["documents"] for e in x["history"])
    assert not any("email" in o for o in ex["officials"])
    _, f = wikilink.call(client, {"op": "maindoc", "id": row["id"]})
    content = base64.b64decode(f["content"])
    assert content == b"%PDF-1.4 polozhennia" and f["sha256"] == hashlib.sha256(content).hexdigest()
    assert wikilink.call(client, {"op": "maindoc", "id": draft["id"]})[1]["error"] == "not_found"
    # інший ключ клієнта після закріплення — відмова (захист від підміни PPOSwiki)
    assert wikilink.call(client, {"op": "export"}, static=lp.new_private())[0].status_code == 403


def test_instruction_edition_becomes_instruction_page(client, fake):
    from corp import instruction
    pdf = instruction.default_pdf().read_bytes() + b"\n% edition 2027\n"  # інший файл (інший sha256)
    i = fake.add_doc("Інструкція з діловодства ППОС ОНЕУ (редакція 2027)", "Інструкція з діловодства", content=pdf,
                     fname="Інструкція 2027.pdf")
    before = client.get("/api/maindocs", headers=DIRECTOR).json()
    old = {x["key"]: x for x in before["kinds"]}["instruktsiia"]["current"]
    r = client.post("/api/maindocs/register", json={"paperless_id": i, "kind": "instruktsiia", "make_current": True,
                                                    "approved_on": "2027-01-15", "approved_by": "протокол засідання профкому від 15.01.2027 № 1/2027"},
                    headers=DIRECTOR)
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["status"] == "current" and new["instruction_version"]
    act = instruction.active()
    assert act["id"] == new["instruction_version"]
    kinds = {x["key"]: x for x in client.get("/api/maindocs", headers=DIRECTOR).json()["kinds"]}
    assert kinds["instruktsiia"]["current"]["id"] == new["id"]
    assert next(e for e in kinds["instruktsiia"]["editions"] if e["id"] == old["id"])["status"] == "obsolete"
    # зворотний шлях: на сторінці «Інструкція» зробили чинною стару версію → реєстр слідом
    r = client.post(f"/api/instruction/{old['instruction_version']}/activate", headers=DIRECTOR)
    assert r.status_code == 200
    kinds = {x["key"]: x for x in client.get("/api/maindocs", headers=DIRECTOR).json()["kinds"]}
    assert kinds["instruktsiia"]["current"]["id"] == old["id"]
