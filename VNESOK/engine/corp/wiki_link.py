"""Вікі ППОС ОНЕУ (PPOSwiki) ← VNESOK: захищений канал dcentralized link v1 (серверна частина; клієнт — PPOSwiki
sync/sync.py). З 25.11.2026 замінює відкритий токен у заголовку (/api/wiki/export).

Захист — corp/linkproto.py (той самий файл, що в SPILKA і PPOSwiki): X25519 з одноразовими ключами обох сторін
(пряма секретність), спільний секрет, AES-256-GCM, ±300 с і одноразові nonce, закріплення ключів обох сторін.
Рушій VNESOK назовні не відкритий; запит, що прийшов через Firefly III (із заголовком користувача), відхиляється.

Що передається — лише зведені дані для вікі (corp/wiki.py): фінанси за півріччями за статтями, кількість членів
за профбюро (без імен) і факультет/група лише для переданих імен посадових осіб. Банківські токени, рахунки,
операції, реєстр членів і ключі сюди не потрапляють.

Спільний секрет виводиться з CORP_WIKI_TOKEN (= VNESOK_WIKI_TOKEN у .env PPOSwiki) окремою міткою каналу.
Ключ PPOSwiki закріплюється під час першого обміну (або явно: PPOSWIKI_LINK_PUBKEY). Відбитки ключів:
    docker compose exec corp-engine python -m corp.wiki_link
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request

from . import config, db, linkproto as lp, wiki

router = APIRouter()
CHANNEL = "vnesok->wiki"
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


def _payload(q: dict) -> dict:
    if (q.get("op") or "export") != "export":
        return {"error": "unknown_op"}
    names = [str(n) for n in (q.get("names") or []) if n][:200]
    return wiki.export(names) if names else wiki.export()


@router.post("/api/link/wiki")
async def wiki_link(request: Request):
    if request.headers.get("x-corp-user-email") or request.headers.get("x-corp-secret"):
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
    print(f"VNESOK → PPOSwiki: канал {'налаштовано' if i['configured'] else 'НЕ налаштовано (CORP_WIKI_TOKEN)'}")
    print(f"  відбиток ключа VNESOK:   {i['fingerprint']}")
    print(f"  відбиток ключа PPOSwiki:  {i['client_fingerprint'] or 'ще не закріплено'}"
          + (f" ({i['client_pinned_by']})" if i["client_pinned_by"] else ""))
    print(f"  останній обмін:           {(i['last'] or {}).get('at') or '—'}")
