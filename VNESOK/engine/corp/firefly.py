"""Клієнт REST API Firefly III (v6.x) + локальна імітація для тестів/демо.

Рушій записує операції у Firefly III (джерело істини для обліку) і зчитує
їх назад у «дзеркало» для аналітики й звітності — так ручні виправлення
категорій у Firefly III автоматично потрапляють у дашборди та звіти.
"""
from __future__ import annotations

import itertools
import logging
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterator, Protocol

import httpx

from . import config

log = logging.getLogger("corp.firefly")


class FireflyError(RuntimeError):
    pass


class DuplicateTransaction(FireflyError):
    pass


@dataclass
class AccountSpec:
    key: str
    name: str
    iban: str | None = None
    opening_balance: float | None = None
    opening_date: str | None = None
    notes: str = ""
    active: bool = True


class FireflyAPI(Protocol):
    def ping(self) -> dict: ...
    def ensure_currency_uah(self) -> None: ...
    def ensure_asset_account(self, spec: AccountSpec) -> str: ...
    def ensure_category(self, name: str) -> str: ...
    def set_opening_balance(self, account_id: str, amount: float, day: str) -> None: ...
    def create_transaction(self, payload: dict) -> str: ...
    def iter_transactions(self, start: str, end: str) -> Iterator[dict]: ...
    def find_by_external_id(self, external_id: str) -> str | None: ...


class FireflyClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 60.0):
        self.base = (base_url or config.settings.firefly_url).rstrip("/") + "/api/v1"
        self.token = token or config.settings.firefly_token
        self._http = httpx.Client(timeout=timeout, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.api+json",
            "Content-Type": "application/json",
        })
        self._accounts: dict[str, str] | None = None
        self._categories: dict[str, str] | None = None

    # --- low level ---
    def _req(self, method: str, path: str, **kw) -> Any:
        last: Exception | None = None
        for attempt in range(4):
            try:
                r = self._http.request(method, self.base + path, **kw)
            except httpx.HTTPError as e:
                last = e
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code in (429, 502, 503, 504):
                time.sleep(2.0 * (attempt + 1))
                last = FireflyError(f"{r.status_code} {r.text[:200]}")
                continue
            if r.status_code == 401:
                raise FireflyError("VNESOK відхилив токен доступу (401). Оновіть Personal Access Token.")
            if r.status_code == 422 and "uplicate" in r.text:
                raise DuplicateTransaction(r.text[:500])
            if r.status_code >= 400:
                raise FireflyError(f"VNESOK {method} {path}: {r.status_code} {r.text[:500]}")
            return r.json() if r.content else {}
        raise FireflyError(f"VNESOK недоступний: {last}")

    def _paged(self, path: str, params: dict | None = None) -> Iterator[dict]:
        params = dict(params or {})
        params.setdefault("limit", 200)
        for page in itertools.count(1):
            params["page"] = page
            data = self._req("GET", path, params=params)
            for item in data.get("data", []):
                yield item
            meta = (data.get("meta") or {}).get("pagination") or {}
            if page >= int(meta.get("total_pages") or 1):
                break

    # --- API ---
    def ping(self) -> dict:
        about = self._req("GET", "/about")
        user = self._req("GET", "/about/user")
        return {"version": (about.get("data") or {}).get("version"),
                "user": ((user.get("data") or {}).get("attributes") or {}).get("email")}

    def ensure_currency_uah(self) -> None:
        try:
            self._req("POST", "/currencies/UAH/enable")
        except FireflyError as e:
            log.info("UAH enable: %s", e)
        try:
            self._req("POST", "/currencies/UAH/primary")
        except FireflyError as e:
            log.info("UAH primary: %s", e)

    def _load_accounts(self) -> dict[str, str]:
        if self._accounts is None:
            self._accounts = {}
            for item in self._paged("/accounts", {"type": "asset"}):
                a = item["attributes"]
                self._accounts[a["name"]] = item["id"]
                if a.get("iban"):
                    self._accounts["iban:" + a["iban"].replace(" ", "")] = item["id"]
        return self._accounts

    def ensure_asset_account(self, spec: AccountSpec) -> str:
        accs = self._load_accounts()
        if spec.iban and ("iban:" + spec.iban) in accs:
            return accs["iban:" + spec.iban]
        if spec.name in accs:
            return accs[spec.name]
        body: dict[str, Any] = {"name": spec.name, "type": "asset", "account_role": "defaultAsset",
                                "currency_code": "UAH", "include_net_worth": True, "active": spec.active,
                                "notes": spec.notes or None}
        if spec.iban:
            body["iban"] = spec.iban
        if spec.opening_balance is not None and spec.opening_date:
            body["opening_balance"] = f"{spec.opening_balance:.2f}"
            body["opening_balance_date"] = spec.opening_date
        data = self._req("POST", "/accounts", json=body)
        acc_id = data["data"]["id"]
        accs[spec.name] = acc_id
        if spec.iban:
            accs["iban:" + spec.iban] = acc_id
        return acc_id

    def set_opening_balance(self, account_id: str, amount: float, day: str) -> None:
        self._req("PUT", f"/accounts/{account_id}", json={"opening_balance": f"{amount:.2f}", "opening_balance_date": day})

    def ensure_category(self, name: str) -> str:
        if self._categories is None:
            self._categories = {item["attributes"]["name"]: item["id"] for item in self._paged("/categories")}
        if name in self._categories:
            return self._categories[name]
        data = self._req("POST", "/categories", json={"name": name})
        self._categories[name] = data["data"]["id"]
        return self._categories[name]

    def create_transaction(self, payload: dict) -> str:
        body = {"error_if_duplicate_hash": True, "apply_rules": False, "fire_webhooks": False,
                "transactions": [payload]}
        data = self._req("POST", "/transactions", json=body)
        return data["data"]["id"]

    def iter_transactions(self, start: str, end: str) -> Iterator[dict]:
        for item in self._paged("/transactions", {"start": start, "end": end, "type": "all"}):
            for split in item["attributes"]["transactions"]:
                yield {
                    "ff_id": split["transaction_journal_id"], "group_id": item["id"],
                    "date": split["date"][:19], "type": split["type"], "amount": abs(float(split["amount"])),
                    "source_name": split.get("source_name"), "destination_name": split.get("destination_name"),
                    "source_id": split.get("source_id"), "destination_id": split.get("destination_id"),
                    "category": split.get("category_name"), "description": split.get("description"),
                    "external_id": split.get("external_id"), "tags": ",".join(split.get("tags") or []),
                    "source_type": split.get("source_type"), "destination_type": split.get("destination_type"),
                }

    def find_by_external_id(self, external_id: str) -> str | None:
        data = self._req("GET", "/search/transactions", params={"query": f'external_id_is:"{external_id}"', "limit": 5})
        for item in data.get("data", []):
            return item["id"]
        return None


class FakeFirefly:
    """Імітація Firefly III у пам'яті: для тестів і для демо-режиму без Firefly."""

    def __init__(self) -> None:
        self.accounts: dict[str, dict] = {}
        self.categories: dict[str, str] = {}
        self.journals: list[dict] = []
        self.hashes: set[str] = set()
        self._ids = itertools.count(1)

    def ping(self) -> dict:
        return {"version": "fake", "user": "demo@local"}

    def ensure_currency_uah(self) -> None:
        return None

    def ensure_asset_account(self, spec: AccountSpec) -> str:
        for aid, a in self.accounts.items():
            if a["name"] == spec.name or (spec.iban and a.get("iban") == spec.iban):
                return aid
        aid = str(next(self._ids))
        self.accounts[aid] = {"name": spec.name, "iban": spec.iban}
        if spec.opening_balance:
            self.set_opening_balance(aid, spec.opening_balance, spec.opening_date)
        return aid

    def ensure_category(self, name: str) -> str:
        return self.categories.setdefault(name, str(next(self._ids)))

    # Як справжній Firefly III з мовою користувача uk_UA: службовий рахунок має локалізовану назву,
    # тому розпізнавати бік операції за словами «initial balance» не можна — лише за типом рахунку.
    IB_NAME = "Початковий баланс для «{}»"

    def set_opening_balance(self, account_id: str, amount: float, day: str) -> None:
        self.journals = [j for j in self.journals if j["group_id"] != "ob" + account_id]
        name = self.accounts[account_id]["name"]
        ib = self.IB_NAME.format(name)
        pos = amount >= 0
        self.journals.append({"ff_id": str(next(self._ids)), "group_id": "ob" + account_id, "date": day + "T00:00:00",
                              "type": "opening balance", "amount": abs(amount),
                              "source_name": ib if pos else name, "destination_name": name if pos else ib,
                              "source_id": None if pos else account_id, "destination_id": account_id if pos else None,
                              "source_type": "Initial balance account" if pos else "Asset account",
                              "destination_type": "Asset account" if pos else "Initial balance account",
                              "category": None, "description": "Початковий залишок", "external_id": None, "tags": ""})

    def create_transaction(self, p: dict) -> str:
        h = f"{p['type']}|{p['date']}|{p['amount']}|{p.get('external_id')}"
        if h in self.hashes:
            raise DuplicateTransaction("Duplicate of transaction")
        self.hashes.add(h)
        gid = str(next(self._ids))
        name = lambda i: self.accounts.get(str(i), {}).get("name") if i else None  # noqa: E731
        self.journals.append({
            "ff_id": gid, "group_id": gid, "date": p["date"][:19], "type": p["type"], "amount": float(p["amount"]),
            "source_name": p.get("source_name") or name(p.get("source_id")),
            "destination_name": p.get("destination_name") or name(p.get("destination_id")),
            "source_id": p.get("source_id"), "destination_id": p.get("destination_id"),
            "category": p.get("category_name"), "description": p.get("description"),
            "external_id": p.get("external_id"), "tags": ",".join(p.get("tags") or []),
        })
        return gid

    def iter_transactions(self, start: str, end: str) -> Iterator[dict]:
        for j in self.journals:
            if start <= j["date"][:10] <= end:
                yield dict(j)

    def find_by_external_id(self, external_id: str) -> str | None:
        for j in self.journals:
            if j.get("external_id") == external_id:
                return j["group_id"]
        return None


_client: FireflyAPI | None = None


def get_client() -> FireflyAPI:
    global _client
    if _client is None:
        if config.settings.firefly_url == "fake":
            _client = FakeFirefly()
        else:
            from . import db
            token = db.kv_get("firefly_token") or config.settings.firefly_token
            if not token:
                raise FireflyError("Не налаштовано токен доступу до VNESOK (FIREFLY_PAT або автоматичне підключення).")
            _client = FireflyClient(token=token)
    return _client


def set_client(c: FireflyAPI | None) -> None:
    global _client
    _client = c


def today() -> str:
    return date.today().isoformat()
