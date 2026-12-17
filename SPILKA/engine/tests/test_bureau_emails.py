"""Адреси профбюро: oneu-prof.org (домену не існує) → pposoneu.org у збережених налаштуваннях (25.11.2026)."""
import json


def test_bureau_emails_migration(client):
    from corp import db, org
    conn = db.connect()
    people = [{"email": "feup.bureu@oneu-prof.org", "name": "Т"}, {"email": "zahyst@pposoneu.org"}]
    conn.execute("INSERT OR REPLACE INTO kv(key,value,updated_at) VALUES('people',?,?)", (json.dumps(people), db.now_iso()))
    conn.execute("INSERT INTO signatures(doc_id, role, email, status) VALUES(999001, 'signer', 'fbd.bureu@oneu-prof.org', 'sent')")
    conn.execute("INSERT INTO signatures(doc_id, role, email, status) VALUES(999001, 'signer', 'fmoit.bureu@oneu-prof.org', 'signed')")
    conn.execute("DELETE FROM kv WHERE key=?", (db._EMAILS_FLAG,))
    db._migrate_bureau_emails(conn)
    stored = json.loads(conn.execute("SELECT value FROM kv WHERE key='people'").fetchone()["value"])
    assert stored[0]["email"] == "feup.bureu@pposoneu.org" and stored[1]["email"] == "zahyst@pposoneu.org"
    rows = {r["status"]: r["email"] for r in conn.execute("SELECT status, email FROM signatures WHERE doc_id=999001")}
    assert rows == {"sent": "fbd.bureu@pposoneu.org", "signed": "fmoit.bureu@oneu-prof.org"}   # підписане не змінюється
    conn.execute("DELETE FROM signatures WHERE doc_id=999001")
    conn.execute("DELETE FROM kv WHERE key='people'")
    # типові скриньки й підрозділи — уже на pposoneu.org
    assert "oneu-prof.org" not in json.dumps([org.DEFAULTS, org.MAILBOXES], ensure_ascii=False, default=str)
