"""Телеграм-бот profBOT ↔ VNESOK: захищений канал dcentralized link v1 (серверна частина; клієнт — profBOT/linkproto.py).

Той самий протокол, що SPILKA ↔ VNESOK і вікі, плюс зашифрований запит (qe); відкритим дозволено лише «hello».
Рушій VNESOK назовні не відкритий; запит через Firefly III (заголовки користувача / службовий секрет) відхиляється.

Операції (q.op):
* expenses_monthly {months} — витрати за статтями кошторису по завершених місяцях + текст ШІ (corp/monthly.py);
* member_dues {member_id} — скільки член сплатив за обліком VNESOK і чи є борг (corp/dues.py, без імен і операцій);
* dues_charge {member_id, sub_id, amount_kop, charged_at, status, purpose} — списання підписки monobank → облік
  внесків (таблиця dues_charges): член на підписці не потрапляє в боржники через те, що еквайринг надходить
  на рахунок загальними сумами.

Спільний секрет виводиться з PROFBOT_PAY_SECRET (той самий рядок у .env бота). Ключ бота закріплюється під час першого
обміну (або явно: PROFBOT_LINK_PUBKEY). Відбитки ключів:
    docker compose exec corp-engine python -m corp.bot_link
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import config, db, dues, linkproto as lp, monthly

router = APIRouter()
CHANNEL = "profbot->vnesok"
_nonces = lp.NonceStore()


def secret() -> str:
    return lp.derived_secret(config.settings.profbot_secret, CHANNEL)


def static_key():
    return lp.load_or_create_key(config.settings.data_dir / "keys" / "link_bot.key")


def public_key() -> str:
    return lp.b64e(lp.pub_raw(static_key()))


def pinned_client() -> bytes | None:
    v = config.settings.profbot_link_pubkey or db.kv_get("bot_link_client_pub")
    return lp.b64d(v) if v else None


def info() -> dict:
    pin = pinned_client()
    return {"configured": bool(secret()), "fingerprint": lp.fingerprint(public_key()),
            "client_fingerprint": lp.fingerprint(pin) if pin else None,
            "client_pinned_by": "PROFBOT_LINK_PUBKEY" if config.settings.profbot_link_pubkey else ("перший обмін" if pin else None),
            "last": db.kv_get("bot_link_last")}


def _payload(q: dict) -> dict:
    op = q.get("op") or ""
    try:
        if op == "hello":
            return {"ok": True, "system": "VNESOK"}
        if op == "expenses_monthly":
            months = [str(m) for m in (q.get("months") or [])][:12]
            return {"months": monthly.export(months or None)}
        if op == "member_dues":
            return dues.member_summary(str(q.get("member_id") or ""))
        if op == "dues_charge":
            return dues.add_charge(str(q.get("member_id") or ""), str(q.get("sub_id") or ""), int(q.get("amount_kop") or 0),
                                   str(q.get("status") or ""), str(q.get("charged_at") or ""), str(q.get("purpose") or ""))
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    return {"error": "unknown_op"}


@router.post("/api/link/bot")
async def bot_link(request: Request):
    if request.headers.get("x-corp-user-email") or request.headers.get("x-corp-secret"):
        raise HTTPException(403, "Службовий маршрут")
    sec = secret()
    if not sec:
        raise HTTPException(404, "Канал profBOT не налаштовано (PROFBOT_PAY_SECRET)")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        raise HTTPException(400, "Запит не відповідає протоколу")
    pinned = pinned_client()
    try:
        resp, client_pub = await run_in_threadpool(
            lp.serve, body, CHANNEL, sec, static_key(), pinned, _payload, _nonces, None,
            lambda q: (q.get("op") or "") != "hello")
    except lp.LinkError as e:
        db.audit("profBOT", "link_denied", "bot", {"error": str(e)})
        raise HTTPException(403, str(e))
    if pinned is None:
        db.kv_set("bot_link_client_pub", lp.b64e(client_pub))
        db.audit("profBOT", "link_pinned", "bot", {"fingerprint": lp.fingerprint(client_pub)})
    db.kv_set("bot_link_last", {"at": db.now_iso()})
    return resp


if __name__ == "__main__":
    db.connect()
    i = info()
    print(f"VNESOK ↔ profBOT: канал {'налаштовано' if i['configured'] else 'НЕ налаштовано (PROFBOT_PAY_SECRET)'}")
    print(f"  відбиток ключа VNESOK:  {i['fingerprint']}")
    print(f"  відбиток ключа profBOT:  {i['client_fingerprint'] or 'ще не закріплено'}"
          + (f" ({i['client_pinned_by']})" if i["client_pinned_by"] else ""))
    print(f"  останній обмін:          {(i['last'] or {}).get('at') or '—'}")
