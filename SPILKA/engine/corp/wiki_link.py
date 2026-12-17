"""Вікі ППОС ОНЕУ (PPOSwiki) ← SPILKA: захищений канал dcentralized link v1 (серверна частина; клієнт — PPOSwiki
sync/sync.py). З 25.11.2026 замінює відкритий токен у заголовку (/api/wiki/*).

Захист — corp/linkproto.py (той самий файл, що в VNESOK і PPOSwiki): X25519 з одноразовими ключами обох сторін
(пряма секретність), спільний секрет, AES-256-GCM, ±300 с і одноразові nonce, закріплення ключів обох сторін.
Маршрут /api/link/ проксі Paperless-ngx не пропускає (paperless/corp/views.py: INTERNAL) — лише мережа dcentralized-link;
запит із заголовком користувача (x-corp-user-email) відхиляється.

Що передається — лише те, що вікі показує публічно: Голова з ЄДР, посадові особи (ім'я й посада, без e-mail),
чинні редакції основних документів (без проєктів), кількість членів (без персональних даних) і факультет/група
лише посадових осіб. Реєстр членів, контакти, паролі й ключі сюди не потрапляють.

Спільний секрет виводиться з CORP_WIKI_TOKEN (= SPILKA_WIKI_TOKEN у .env PPOSwiki) окремою міткою каналу.
Ключ PPOSwiki закріплюється під час першого обміну (або явно: PPOSWIKI_LINK_PUBKEY). Відбитки ключів:
    docker compose exec docs-engine python -m corp.wiki_link
"""
from __future__ import annotations

import hashlib
import json
import logging

from fastapi import APIRouter, HTTPException, Request

from . import config, db, linkproto as lp, maindocs, members, org

log = logging.getLogger("corp.wiki_link")
router = APIRouter()
CHANNEL = "spilka->wiki"
_nonces = lp.NonceStore()


def secret() -> str:
    return lp.derived_secret(config.settings.wiki_token, CHANNEL)


def static_key():
    return lp.load_or_create_key(config.settings.data_dir / "keys" / "link_wiki.key")


def public_key() -> str:
    return lp.b64e(lp.pub_raw(static_key()))


def pinned_client() -> bytes | None:
    v = config.settings.wiki_link_pubkey or db.kv_get("wiki_link_client_pub")
    return lp.b64d(v) if v else None


def info() -> dict:
    pin = pinned_client()
    return {"configured": bool(secret()), "fingerprint": lp.fingerprint(public_key()),
            "client_fingerprint": lp.fingerprint(pin) if pin else None,
            "client_pinned_by": "PPOSWIKI_LINK_PUBKEY" if config.settings.wiki_link_pubkey else ("перший обмін" if pin else None),
            "last": db.kv_get("wiki_link_last")}


# ------------------------------------------------------------------ дані для вікі
def _registry(officials: list[dict], head_raw: str | None) -> dict:
    """Реєстр членів для вікі: лічильник (без персональних даних) і факультет/група лише посадових осіб."""
    fac_by_unit = {v: k for k, v in members.FACULTIES.items()}
    ask = [{"name": p["name"], "faculty": fac_by_unit.get((p.get("role") or "").partition(":")[2], "")} for p in officials]
    if head_raw:
        ask.append({"name": head_raw, "faculty": ""})
    try:
        return {"members": members.wiki_summary(), "registry": members.wiki_people(ask)}
    except Exception as e:  # noqa: BLE001 — реєстр недоступний (ключ шифрування тощо): решта експорту працює
        log.warning("реєстр для вікі: %s", e)
        return {}


def export() -> dict:
    """Те, що вікі показує публічно: Голова (ЄДР), посадові особи (без e-mail), чинні редакції основних документів."""
    o = org.current()
    officials = [{"role": p.get("role"), "title": p.get("title"), "name": p.get("name")}
                 for p in org.people_list() if p.get("name") and p.get("role") not in ("rector", "intake")]
    return {"source": "SPILKA", "generated_at": db.now_iso(),
            "org": {"edrpou": o.get("edrpou"), "name": o.get("name_doc"), "short": o.get("short"),
                    "director": o.get("director_display"), "director_raw": o.get("head_raw"),
                    "director_role": o.get("head_role"), "director_since": o.get("head_since"),
                    "source": o.get("source"), "checked_at": o.get("checked_at"), "address": o.get("address_short")},
            "officials": officials, "documents": maindocs.export(),
            "tags": {"current": maindocs.TAG_CURRENT, "obsolete": maindocs.TAG_OBSOLETE},
            **_registry(officials, o.get("head_raw"))}


def maindoc_file(row_id: int, original: bool = True) -> dict:
    """Файл чинної (або такої, що втратила чинність) редакції; проєкти не публікуються."""
    try:
        row = maindocs.get(row_id)
    except Exception:  # noqa: BLE001
        return {"error": "not_found"}
    if not row or row.get("status") == "draft":
        return {"error": "not_found"}
    content, name, mime = maindocs.file(row_id, original)
    return {"name": name, "mime": mime, "sha256": hashlib.sha256(content).hexdigest(), "content": lp.b64e(content)}


def _payload(q: dict) -> dict:
    op = q.get("op") or "export"
    if op == "export":
        return export()
    if op in ("wiki_login", "wiki_can_edit"):    # редактор вікі: право wiki.edit (corp/rights.py) + пароль від Голови
        from . import rights
        if op == "wiki_login":
            return rights.wiki_login(str(q.get("email") or ""), str(q.get("password") or ""))
        e = str(q.get("email") or "")
        return {"ok": rights.has("wiki.edit", e) and e.strip().lower() in rights.wiki_passwords()}
    if op == "maindoc":
        try:
            return maindoc_file(int(q.get("id")), bool(q.get("original", True)))
        except (TypeError, ValueError):
            return {"error": "bad_request"}
    return {"error": "unknown_op"}


@router.post("/api/link/wiki")
async def wiki_link(request: Request):
    if request.headers.get("x-corp-user-email"):
        raise HTTPException(403, "Службовий маршрут")
    sec = secret()
    if not sec:
        raise HTTPException(404, "Канал вікі не налаштовано (CORP_WIKI_TOKEN)")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        raise HTTPException(400, "Запит не відповідає протоколу")
    pinned = pinned_client()
    try:
        resp, client_pub = lp.serve(body, CHANNEL, sec, static_key(), pinned, _payload, _nonces)
    except lp.LinkError as e:
        db.audit("PPOSwiki", "link_denied", "wiki", {"error": str(e)})
        raise HTTPException(403, str(e))
    if pinned is None:
        db.kv_set("wiki_link_client_pub", lp.b64e(client_pub))
        db.audit("PPOSwiki", "link_pinned", "wiki", {"fingerprint": lp.fingerprint(client_pub)})
    db.kv_set("wiki_link_last", {"at": db.now_iso()})
    return resp


if __name__ == "__main__":
    db.connect()
    i = info()
    print(f"SPILKA → PPOSwiki: канал {'налаштовано' if i['configured'] else 'НЕ налаштовано (CORP_WIKI_TOKEN)'}")
    print(f"  відбиток ключа SPILKA:   {i['fingerprint']}")
    print(f"  відбиток ключа PPOSwiki:  {i['client_fingerprint'] or 'ще не закріплено'}"
          + (f" ({i['client_pinned_by']})" if i["client_pinned_by"] else ""))
    print(f"  останній обмін:           {(i['last'] or {}).get('at') or '—'}")
