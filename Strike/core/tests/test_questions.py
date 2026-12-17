"""Питання до розгляду з SPILKA (заяви на вступ): посилання app:<id> у порядку денному, передача профбюро."""
import asyncio
from types import SimpleNamespace

import pytest

from strike_core.db import DB
from strike_core.meetings import Forbidden, Meetings
from strike_core.spilka import clean_ref, normalize_items

PROFKOM = {"unit_id": "02", "kind": "profkom", "name": "Профспілковий комітет", "short": "Профком", "meeting_id": "!pk"}
BUREAU = {"unit_id": "11-feup", "kind": "profburo", "name": "Профбюро ФЕУП", "short": "Профбюро ФЕУП", "meeting_id": "!feup"}


class Prov:
    last_directory = None

    def unit_for_room(self, room):
        return {"!pk": (PROFKOM, "meeting"), "!feup": (BUREAU, "meeting")}.get(room)

    def role_in_unit(self, unit_id, user):
        return {"@chair:s": "chair", "@member:s": "member"}.get(user)

    def can_manage(self, unit_id, user):
        return user == "@chair:s"

    def person(self, user):
        return {"name": "Іван СУШКОВ", "email": "comitee@pposoneu.org"} if user == "@chair:s" else None


class Mx:
    def __init__(self):
        self.sent = []

    async def send(self, room, content):
        self.sent.append((room, content))
        return "$e"

    async def put_state_if_changed(self, *a, **k):
        return None


class Spilka:
    def __init__(self):
        self.delegated = []

    async def questions(self, unit_id):
        return [{"ref": "app:7", "title": "Про заяву про вступ до Профспілки (Олена ПЕТРЕНКО, ФЕУП, гр. 38П; № 15-З від 26.11.2026)",
                 "delegable": unit_id == "02", "bureau": {"unit_id": "11-feup", "short": "Профбюро ФЕУП"}, "check": []}]

    async def delegate(self, ref, actor):
        self.delegated.append((ref, actor))
        return {"ref": ref, "status": "delegated", "unit_id": "11-feup", "unit_name": "профспілкове бюро ФЕУП"}


@pytest.fixture()
def m(tmp_path):
    settings = SimpleNamespace(spilka_public_url="")
    return Meetings(settings, DB(tmp_path / "s.db"), Mx(), Prov(), None, Spilka())


def test_refs_kept_only_in_known_format():
    assert clean_ref("app:12") == "app:12" and clean_ref("app:x") is None and clean_ref("javascript:1") is None
    items = normalize_items([{"title": "1. Про заяву", "ref": "app:3"}, {"title": "Про інше", "ref": "evil"}, "Різне"])
    assert items[0] == {"title": "Про заяву", "speaker": "", "ref": "app:3"}
    assert "ref" not in items[1] and items[2]["title"] == "Різне"


def test_convene_keeps_ref_and_questions_marked_planned(m):
    q = asyncio.run(m.questions("!pk", "@member:s"))
    assert q["items"][0]["ref"] == "app:7" and not q["items"][0]["planned"] and not q["can_manage"]
    with pytest.raises(Forbidden):
        asyncio.run(m.questions("!pk", "@stranger:s"))
    asyncio.run(m.convene("!pk", "@chair:s", {"date": "2026-12-03", "time": "18:00",
                                               "agenda": [{"title": q["items"][0]["title"], "ref": "app:7"},
                                                          {"title": "Про інше", "ref": "bad"}]}))
    row = m.db.one("SELECT agenda FROM meetings WHERE unit_id='02'")
    assert row["agenda"][0]["ref"] == "app:7" and "ref" not in row["agenda"][1]
    assert asyncio.run(m.questions("!pk", "@chair:s"))["items"][0]["planned"] is True


def test_delegate_only_profkom_managers(m):
    with pytest.raises(Forbidden):
        asyncio.run(m.delegate("!pk", "@member:s", {"ref": "app:7"}))
    with pytest.raises(ValueError):
        asyncio.run(m.delegate("!pk", "@chair:s", {"ref": "nope"}))
    res = asyncio.run(m.delegate("!pk", "@chair:s", {"ref": "app:7", "title": "Про заяву"}))
    assert res["unit_id"] == "11-feup" and m.spilka.delegated == [("app:7", {"name": "Іван СУШКОВ", "email": "comitee@pposoneu.org"})]
    assert "передано на розгляд: профспілкове бюро ФЕУП" in m.mx.sent[-1][1]["body"]
    assert asyncio.run(m.questions("!feup", "@chair:s"))["items"][0]["delegable"] is False
    with pytest.raises(Forbidden):
        asyncio.run(m.delegate("!feup", "@chair:s", {"ref": "app:7"}))
