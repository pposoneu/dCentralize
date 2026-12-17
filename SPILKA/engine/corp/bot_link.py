"""Телеграм-бот profBOT ↔ SPILKA: захищений канал dcentralized link v1 (серверна частина; клієнт — profBOT/linkproto.py).

Замінює ранній маршрут /api/bot/* (HMAC + «sealed» лише для запиту). Тепер — той самий протокол, що VNESOK і
PPOSwiki: X25519 з одноразовими ключами обох сторін, спільний секрет, AES-256-GCM, ±300 с і одноразові nonce,
закріплення ключів обох сторін; плюс **зашифрований запит** (qe): ПІБ, телефон і файли заяв не йдуть відкрито навіть
усередині мережі Docker. Відкритим дозволено лише «hello» (обмін ключами, без даних).

Маршрут /api/link/ проксі Paperless-ngx не пропускає (paperless/corp/views.py: INTERNAL) — лише мережа dcentralized-link;
запит із заголовком користувача (x-corp-user-email) відхиляється.

Спільний секрет виводиться з PROFBOT_SECRET (той самий рядок у .env бота). Ключ бота закріплюється під час першого
обміну (або явно: PROFBOT_LINK_PUBKEY). Відбитки ключів:
    docker compose exec docs-engine python -m corp.bot_link

Операції (q.op): hello · find · upsert · status · bind_tg · document_add · content_list · content_media ·
blank_pdf (заява за офіційним бланком → PDF, не зберігається) · maindoc_pdf (чинна редакція Статуту/Положення → PDF) ·
application_submit (підписана заява на вступ → перевірка ШІ-агентом, реєстрація, профком у Strike) · application_status ·
kep_check (чи підписаний файл у форматі PAdES-B-LTA — для заяв на вихід і про стипендію) ·
application_review_queue / application_review_posted / application_review_decide (екстрений режим:
розгляд заяв на вступ у Telegram-групі замість Strike).
Що віддається боту: службові поля запису реєстру; ПІБ і контакти — лише для особи, підтвердженої Telegram ID або
номером, яким вона поділилася в Telegram (збіг за ПІБ — без контактів, прив'язку підтверджує профбюро).
"""
from __future__ import annotations

import base64
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import botblanks, botcontent, botdocs, config, crypto, db, linkproto as lp, members

log = logging.getLogger("corp.bot_link")
router = APIRouter()
CHANNEL = "profbot->spilka"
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
            "last": db.kv_get("bot_link_last"), "documents": botdocs.status()}


def _actor(q: dict) -> str:
    a = " ".join(str(q.get("actor") or "").split())[:80]
    return f"profBOT: {a}" if a and not a.startswith("profBOT") else (a or "profBOT")


def _payload(q: dict) -> dict:
    op = q.get("op") or ""
    try:
        if op == "hello":
            return {"ok": True, "system": "SPILKA"}
        if op == "find":
            m = members.bot_find(q)
            return {"found": bool(m), "member": m}
        if op == "upsert":
            return members.bot_save(q, _actor(q))
        if op == "status":
            return members.bot_status(str(q.get("member_id") or ""), str(q.get("status") or ""), _actor(q), str(q.get("note") or ""))
        if op == "bind_tg":
            return members.bot_bind_tg(str(q.get("member_id") or ""), str(q.get("tg_id") or ""), _actor(q))
        if op == "document_add":
            content = base64.b64decode(q.get("content_b64") or "")
            return botdocs.add(str(q.get("member_id") or ""), str(q.get("kind") or ""), str(q.get("filename") or "file"),
                               str(q.get("mime") or ""), content, str(q.get("sha256") or ""), q.get("meta") or {}, _actor(q))
        if op == "rights":                         # динамічні права бота (corp/rights.py): Telegram ID власників
            from . import rights
            return rights.snapshot("profbot.")
        if op == "chats_report":                   # групи, у яких є бот (corp/botchats.py)
            from . import botchats
            return botchats.report(q.get("chats") or [], _actor(q))
        if op == "chats_config":                   # службові чати, призначені в SPILKA
            from . import botchats
            return botchats.config_for_bot()
        if op == "content_list":
            return {"items": botcontent.for_bot(str(q.get("kind") or ""))}
        if op == "content_media":
            data, mime = botcontent.media(str(q.get("id") or ""))
            import hashlib
            return {"mime": mime, "sha256": hashlib.sha256(data).hexdigest(), "content_b64": base64.b64encode(data).decode()}
        if op == "blank_pdf":
            return botblanks.blank_payload(q)
        if op == "maindoc_pdf":
            return botblanks.maindoc_payload(q)
        if op == "kep_check":
            from . import applications
            return applications.archive_format(str(q.get("filename") or "file"), base64.b64decode(q.get("content_b64") or ""))
        if op == "application_submit":
            from . import applications
            return applications.submit({k: v for k, v in q.items() if k != "_sync"}, _actor(q))
        if op == "application_review_queue":
            from . import applications
            return applications.review_queue(int(q.get("limit") or applications.TG_LIMIT))
        if op == "application_review_posted":
            from . import applications
            return applications.review_posted(int(q.get("application_id") or 0), str(q.get("chat") or ""), _actor(q))
        if op == "application_review_decide":
            from . import applications
            return applications.review_decide(int(q.get("application_id") or 0), str(q.get("decision") or ""),
                                              str(q.get("actor") or ""), str(q.get("comment") or ""))
        if op == "application_status":
            from . import applications
            return applications.status(int(q.get("application_id") or 0), str(q.get("member_id") or ""))
    except RuntimeError as e:            # LibreOffice
        log.warning("profBOT: PDF не сформовано: %s", e)
        return {"error": "PDF тимчасово не формується"}
    except (members.MemberError, botdocs.DocError, botcontent.ContentError, ValueError) as e:
        return {"error": str(e)}
    except crypto.CryptoError as e:
        log.warning("profBOT: шифрування реєстру: %s", e)
        return {"error": "Реєстр тимчасово недоступний (ключ шифрування)"}
    return {"error": "unknown_op"}


@router.post("/api/link/bot")
async def bot_link(request: Request):
    if request.headers.get("x-corp-user-email"):
        raise HTTPException(403, "Службовий маршрут")
    sec = secret()
    if not sec:
        raise HTTPException(404, "Канал profBOT не налаштовано (PROFBOT_SECRET)")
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
    print(f"SPILKA ↔ profBOT: канал {'налаштовано' if i['configured'] else 'НЕ налаштовано (PROFBOT_SECRET)'}")
    print(f"  відбиток ключа SPILKA:  {i['fingerprint']}")
    print(f"  відбиток ключа profBOT:  {i['client_fingerprint'] or 'ще не закріплено'}"
          + (f" ({i['client_pinned_by']})" if i["client_pinned_by"] else ""))
    print(f"  останній обмін:          {(i['last'] or {}).get('at') or '—'}")
    print(f"  заяви в черзі:           {i['documents']['counts']}")
