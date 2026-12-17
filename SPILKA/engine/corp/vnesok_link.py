"""Реєстр членів → VNESOK: захищений канал dcentralized link v1 (серверна частина; клієнт — VNESOK corp/link.py).

VNESOK (фінанси, облік внесків, ризик-аналітика) раз на годину забирає реєстр звідси. Захист — у corp/linkproto.py
(однаковий файл в обох модулях): X25519 з одноразовими ключами обох сторін (пряма секретність), спільний секрет,
AES-256-GCM, ±300 с і одноразові nonce, закріплення ключів обох сторін. Маршрут /api/link/ проксі Paperless-ngx
не пропускає (paperless/corp/views.py: INTERNAL) — лише спільна мережа Docker dcentralized-link.

Що передається (мінімізація даних): ідентифікатор запису (uid), ПІБ, факультет, група, статус (лише «член» і
«вибув»; заявники й відхилені — ні), дати вступу й вибуття, ознака «внески зі стипендії» (за прив'язаною заявою
про відрахування) і посада в профбюро (з «Налаштувань ППОС → Посадові особи»). Телефон, e-mail, Telegram ID,
посилання й примітки НЕ передаються. Окремо — чинні власники динамічних прав VNESOK (`rights`, лише e-mail
посадових осіб, corp/rights.py).

Спільний секрет: VNESOK_LINK_SECRET; якщо порожньо — виводиться з VNESOK_ENGINE_SECRET (той самий, що й для
«Звіту» та «Кошторису» з VNESOK), окремою міткою каналу. Відбиток ключа SPILKA для звірки з VNESOK:
    docker compose exec docs-engine python -m corp.vnesok_link
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request

from . import config, db, linkproto as lp, members, org

router = APIRouter()
CHANNEL = "spilka->vnesok/registry"
OFFICIAL_TITLES = {"unit_dir": "Голова профбюро", "unit_secretary": "Секретар профбюро"}
_nonces = lp.NonceStore()


def secret() -> str:
    s = config.settings
    return s.vnesok_link_secret or lp.derived_secret(s.vnesok_secret, CHANNEL)


def static_key():
    return lp.load_or_create_key(config.settings.data_dir / "keys" / "link_vnesok.key")


def public_key() -> str:
    return lp.b64e(lp.pub_raw(static_key()))


def pinned_client() -> bytes | None:
    v = config.settings.vnesok_link_pubkey or db.kv_get("vnesok_link_client_pub")
    return lp.b64d(v) if v else None


def info() -> dict:
    pin = pinned_client()
    return {"configured": bool(secret()), "fingerprint": lp.fingerprint(public_key()),
            "client_fingerprint": lp.fingerprint(pin) if pin else None,
            "client_pinned_by": "VNESOK_LINK_PUBKEY" if config.settings.vnesok_link_pubkey else ("перший обмін" if pin else None),
            "last": db.kv_get("vnesok_link_last")}


def _date(v) -> str | None:
    t = str(v or "")[:10]
    return t if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) else None


def _left_on(member_id: int, updated_at: str | None) -> str | None:
    r = db.q1("SELECT ts FROM member_events WHERE member_id=? AND action='update' AND details LIKE ? ORDER BY id DESC LIMIT 1",
              member_id, '%"status"%')
    return _date(r["ts"] if r else updated_at)


def registry() -> tuple[list[dict], list[dict]]:
    """(члени, посадові особи профбюро, яких не вдалося зіставити з реєстром)."""
    out: list[dict] = []
    by_key: dict[tuple, list[dict]] = {}
    for r in [dict(x) for x in db.q("SELECT * FROM members WHERE status IN ('member','left')")]:
        name = members._dec(r, "name") or ""
        if not name:
            continue
        docs = json.loads(r.get("docs") or "[]")
        stipend = any("стипенд" in f"{d.get('kind') or ''} {d.get('title') or ''}".lower() and "припин" not in
                      f"{d.get('kind') or ''} {d.get('title') or ''}".lower() for d in docs)
        item = {"uid": r["uid"], "full_name": name, "faculty": r.get("faculty"), "group": r.get("grp"), "status": r["status"],
                "joined_on": _date(r.get("decided_at")) or _date(r.get("applied_at")),
                "left_on": _left_on(r["id"], r.get("updated_at")) if r["status"] == "left" else None,
                "pay_hint": "stipend" if stipend else None, "position": None}
        out.append(item)
        by_key.setdefault((members.name_key(name), r.get("faculty")), []).append(item)
    officials: list[dict] = []
    fac_by_unit = {v: k for k, v in members.FACULTIES.items()}
    for role, p in org.people().items():
        kind, _, unit = role.partition(":")
        if kind not in OFFICIAL_TITLES or unit not in fac_by_unit or not (p.get("name") or "").strip():
            continue
        fac = fac_by_unit[unit]
        hit = [x for x in by_key.get((members.name_key(p["name"], "fps"), fac), []) if x["status"] == "member"]
        if len(hit) == 1 and not hit[0]["position"]:
            hit[0]["position"] = OFFICIAL_TITLES[kind]
        else:
            officials.append({"faculty": fac, "position": OFFICIAL_TITLES[kind], "name": p["name"].strip()})
    return out, officials


def _payload(_query: dict) -> dict:
    from . import rights
    rows, officials = registry()
    # динамічні права VNESOK (corp/rights.py) — чинні власники; Голова й Головний бухгалтер у VNESOK закріплені
    return {"members": rows, "officials": officials, "count": len(rows), "generated_at": db.now_iso(), "source": "SPILKA",
            "rights": rights.snapshot("vnesok.")}


@router.post("/api/link/vnesok/registry")
async def vnesok_registry(request: Request):
    if request.headers.get("x-corp-user-email"):
        raise HTTPException(403, "Службовий маршрут")
    sec = secret()
    if not sec:
        raise HTTPException(404, "Канал VNESOK не налаштовано (VNESOK_LINK_SECRET або VNESOK_ENGINE_SECRET)")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        raise HTTPException(400, "Запит не відповідає протоколу")
    pinned = pinned_client()
    try:
        resp, client_pub = lp.serve(body, CHANNEL, sec, static_key(), pinned, _payload, _nonces)
    except lp.LinkError as e:
        db.audit("VNESOK", "link_denied", "vnesok", {"error": str(e)})
        raise HTTPException(403, str(e))
    if pinned is None:
        db.kv_set("vnesok_link_client_pub", lp.b64e(client_pub))
        db.audit("VNESOK", "link_pinned", "vnesok", {"fingerprint": lp.fingerprint(client_pub)})
    db.kv_set("vnesok_link_last", {"at": db.now_iso()})
    db.audit("VNESOK", "link_registry", "vnesok", {})
    return resp


if __name__ == "__main__":
    db.connect()
    i = info()
    print(f"SPILKA → VNESOK (реєстр членів): канал {'налаштовано' if i['configured'] else 'НЕ налаштовано'}")
    print(f"  відбиток ключа SPILKA:  {i['fingerprint']}")
    print(f"  відбиток ключа VNESOK:  {i['client_fingerprint'] or 'ще не закріплено'}"
          + (f" ({i['client_pinned_by']})" if i["client_pinned_by"] else ""))
    print(f"  останній обмін:          {(i['last'] or {}).get('at') or '—'}")
