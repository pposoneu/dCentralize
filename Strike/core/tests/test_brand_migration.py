"""Нові назви модулів (26.11.2026): стовпець посилання на протокол у модулі діловодства перейменовується без втрат."""
import sqlite3

from strike_core.db import DB, SCHEMA


def test_meetings_ref_column_renamed(tmp_path):
    path = tmp_path / "strike.db"
    legacy = sqlite3.connect(path)
    legacy.executescript(SCHEMA.replace("spilka_ref", "profdoc_ref"))
    legacy.execute("INSERT INTO meetings(id, unit_id, room_id, status, profdoc_ref, created_at, updated_at) VALUES('m1', 'u1', '!r', 'done', 'doc:7', 0, 0)")
    legacy.commit()
    legacy.close()
    db = DB(path)
    assert db.one("SELECT spilka_ref FROM meetings WHERE id='m1'")["spilka_ref"] == "doc:7"
    DB(path)                                      # повторне відкриття — без змін і помилок
