"""Модуль Synapse для Strike: кімнати й простори створює лише бот Strike (за командою SPILKA).

Користувачам дозволено лише особисті розмови (DM): is_direct=true, не простір, не більше 1 запрошеного.
Особисті розмови між людьми — з наскрізним шифруванням (E2EE) від першого повідомлення, навіть якщо співрозмовник
ще жодного разу не входив (Element тоді створив би нешифровану розмову). Не шифруються розмови з ботом Strike: бот
має читати файли (підписи, заяви), а кімнати підрозділів створює бот — «Засідання» записуються на сервері.
Підключення в homeserver.yaml:

modules:
  - module: strike_guard.StrikeGuard
    config:
      bot_user_id: "@strike:strike.pposoneu.org"
      allow_admins: false
      encrypt_dms: true
"""
from __future__ import annotations

import logging
from typing import Any, Literal

from synapse.module_api import ModuleApi
from synapse.module_api.errors import Codes

ENCRYPTION = {"type": "m.room.encryption", "state_key": "", "content": {"algorithm": "m.megolm.v1.aes-sha2"}}

logger = logging.getLogger(__name__)

DENY_MESSAGE = ("Кімнати Strike створюються лише через SPILKA (сторінка посадових осіб). "
                "Для особистої розмови скористайтеся «Почати чат».")


class StrikeGuard:
    def __init__(self, config: dict[str, Any], api: ModuleApi):
        self.api = api
        self.bot = config["bot_user_id"]
        self.allow_admins = bool(config.get("allow_admins", False))
        self.encrypt_dms = str(config.get("encrypt_dms", True)).lower() in ("1", "true", "yes")
        api.register_spam_checker_callbacks(user_may_create_room=self.user_may_create_room)
        api.register_third_party_rules_callbacks(on_create_room=self.on_create_room)

    @staticmethod
    def parse_config(config: dict[str, Any]) -> dict[str, Any]:
        if "bot_user_id" not in config:
            raise ValueError("strike_guard: потрібен bot_user_id")
        return config

    async def on_create_room(self, requester: Any, config: dict, is_requester_admin: bool) -> None:
        """Особиста розмова, яку створює людина, — одразу зашифрована (m.room.encryption в initial_state)."""
        if not self.encrypt_dms:
            return
        user_id = getattr(requester, "user_id", None)
        if not isinstance(user_id, str):
            user_id = requester.user.to_string()
        if user_id == self.bot or (config.get("creation_content") or {}).get("type") == "m.space":
            return
        if self.bot in (config.get("invite") or []):
            return                                   # службова розмова з ботом Strike — нешифрована (бот читає файли)
        initial = config.setdefault("initial_state", [])
        if any(isinstance(e, dict) and e.get("type") == "m.room.encryption" for e in initial):
            return
        initial.append(dict(ENCRYPTION, content=dict(ENCRYPTION["content"])))
        logger.info("strike_guard: розмова %s — з наскрізним шифруванням", user_id)

    async def user_may_create_room(self, user_id: str, room_config: dict | None = None
                                   ) -> Literal["NOT_SPAM"] | tuple[Codes, dict]:
        if user_id == self.bot:
            return "NOT_SPAM"
        if self.allow_admins and await self.api.is_user_admin(user_id):
            return "NOT_SPAM"
        cfg = room_config or {}
        creation = cfg.get("creation_content") or {}
        invites = cfg.get("invite") or []
        is_dm = bool(cfg.get("is_direct")) and creation.get("type") != "m.space" and len(invites) <= 1 \
            and not cfg.get("room_alias_name") and cfg.get("visibility", "private") == "private"
        if is_dm:
            return "NOT_SPAM"
        logger.info("strike_guard: %s не може створювати кімнати (не DM)", user_id)
        return Codes.FORBIDDEN, {"error": DENY_MESSAGE}
