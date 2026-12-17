"""Нові назви модулів (26.11.2026): база, ключ каналу й стан, збережені під попередніми назвами, переймаються."""
import json
import sqlite3


def test_legacy_files_and_kv_adopted(tmp_path):
    from corp import db
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / "link_profpay.key").write_text("KEY")
    legacy = sqlite3.connect(tmp_path / "profdoc.db")
    legacy.executescript("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT);")
    legacy.execute("INSERT INTO kv VALUES('profpay_link_client_pub', ?, '')", (json.dumps("PUB"),))
    legacy.execute("INSERT INTO kv VALUES('paperless_taxonomy', ?, '')", (json.dumps({"tags": {"profDOC": 1}}),))
    legacy.commit()
    legacy.close()

    db._adopt_legacy_files(tmp_path)
    assert (tmp_path / "spilka.db").exists() and not (tmp_path / "profdoc.db").exists()
    assert (tmp_path / "keys" / "link_vnesok.key").read_text() == "KEY"
    conn = sqlite3.connect(tmp_path / "spilka.db")
    conn.row_factory = sqlite3.Row
    db._migrate_brand(conn)
    keys = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM kv")}
    assert json.loads(keys["vnesok_link_client_pub"]) == "PUB"
    assert "profpay_link_client_pub" not in keys and "paperless_taxonomy" not in keys
    db._migrate_brand(conn)                       # повторний запуск нічого не змінює
    assert json.loads(conn.execute("SELECT value FROM kv WHERE key='vnesok_link_client_pub'").fetchone()[0]) == "PUB"
