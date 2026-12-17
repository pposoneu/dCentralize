"""Нові назви модулів (26.11.2026): ідентифікатори членів, джерело реєстру, списання внесків і стан каналу,
збережені під попередньою назвою модуля діловодства, переймаються; ПІБ лишається читабельним."""
import json


def test_members_and_link_state_adopted(env):
    from corp import db, vault
    conn = db.connect()
    old_ext = "profdoc:u42"
    name = vault.enc("Олена ПЕТРЕНКО", vault.member_aad(old_ext))
    conn.execute("INSERT INTO members(ext_id, full_name, source, updated_at) VALUES(?,?,?,?)", (old_ext, name, "profdoc", db.now_iso()))
    conn.execute("INSERT INTO dues_charges(member_ext,sub_id,amount,status,charged_at,purpose,created_at) VALUES(?,?,?,?,?,?,?)",
                 (old_ext, "s1", 10.0, "success", "2026-11-01", "", db.now_iso()))
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES('profdoc_sync',?,'')", (json.dumps({"ok": True}),))
    conn.execute("DELETE FROM kv WHERE key=?", (db._BRAND_FLAG,))
    db._migrate_brand(conn)
    m = conn.execute("SELECT * FROM members WHERE ext_id='spilka:u42'").fetchone()
    assert m and m["source"] == "spilka" and vault.member_name(m) == "Олена ПЕТРЕНКО"
    assert conn.execute("SELECT member_ext FROM dues_charges WHERE sub_id='s1'").fetchone()[0] == "spilka:u42"
    assert db.kv_get("spilka_sync") == {"ok": True} and db.kv_get("profdoc_sync") is None
    assert not conn.execute("SELECT 1 FROM members WHERE ext_id LIKE 'profdoc:%' OR source='profdoc'").fetchone()


def test_legacy_link_key_adopted(tmp_path):
    from corp import db
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / "link_profdoc.key").write_text("KEY")
    db._adopt_legacy_files(tmp_path)
    assert (tmp_path / "keys" / "link_spilka.key").read_text() == "KEY"
    assert not (tmp_path / "keys" / "link_profdoc.key").exists()
