"""Динамічні права SPILKA для бота (рішення від 03.12.2026; corp/rights.py у SPILKA).

* «profbot.broadcast» — розсилки, «profbot.documents» — документи для ознайомлення.
* Закріплені — Telegram ID з .env (BOT_ADMIN_IDS, BROADCAST_ADMIN_IDS, DOCUMENTS_ADMIN_IDS): Голова.
* Решту власників Голова чи поточний власник передає або надає в SPILKA («Налаштування ППОС → Права»); бот
  забирає чинних власників каналом link v1 (оп «rights») під час старту й кожні 10 хвилин.
"""
from __future__ import annotations

import logging

import config
from registry import RegistryError, registry

log = logging.getLogger("profbot.rights")

FIXED = {"profbot.broadcast": config.BROADCAST_ADMIN_IDS, "profbot.documents": config.DOCUMENTS_ADMIN_IDS}
_dynamic: dict[str, set[int]] = {}


def allowed(key: str, user_id: int | None) -> bool:
    if not user_id:
        return False
    return user_id in FIXED.get(key, set()) or user_id in _dynamic.get(key, set())


def holders(key: str) -> set[int]:
    return set(FIXED.get(key, set())) | _dynamic.get(key, set())


async def refresh() -> int:
    """Оновлює власників прав із SPILKA. Без SPILKA (тестовий режим) — лише закріплені ID з .env."""
    global _dynamic
    reg = registry()
    if not getattr(reg, "reviews", False) or not hasattr(reg, "rights"):
        return 0
    try:
        res = await reg.rights()
    except RegistryError as e:
        log.warning("Права SPILKA: %s — лишаються попередні", e)
        return -1
    data = (res or {}).get("rights") or {}
    _dynamic = {k: {int(x) for x in (v or {}).get("tg") or [] if str(x).isdigit()} for k, v in data.items()
                if k in FIXED}
    return sum(len(v) for v in _dynamic.values())


def set_dynamic(data: dict[str, set[int]]) -> None:
    """Для тестів."""
    global _dynamic
    _dynamic = {k: set(v) for k, v in data.items()}
