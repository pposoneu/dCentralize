"""monobank: виписка рахунку ППОС ОНЕУ.

Режими:
  * business — API для рахунків юросіб corp-api.monobank.ua (заголовок X-Token,
    токен із веб-кабінету https://web.monobank.ua/?modal=tokens). Ендпоінти:
    GET /ext/v1/accounts, GET /ext/v1/statement/{iban}/{from}/{to}?direction=DOWN&limit=N
  * personal — Open API api.monobank.ua (X-Token з https://api.monobank.ua/):
    /personal/client-info, /personal/statement/{account}/{from}/{to}
    (не більше 31 доби + 1 год за запит, 1 запит на 60 с).
  * auto — спершу business, якщо токен не підходить — personal.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

import httpx

from . import config
from .categorize import Txn, categorize

log = logging.getLogger("corp.mono")
KYIV = ZoneInfo("Europe/Kyiv")

BUSINESS_URL = "https://corp-api.monobank.ua"
PERSONAL_URL = "https://api.monobank.ua"


class MonoError(RuntimeError):
    pass


class MonoClient:
    def __init__(self, token: str | None = None, mode: str | None = None, timeout: float = 45.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        self.token = token or config.settings.mono_token
        if not self.token:
            raise MonoError("monobank не підключено")
        self.mode = (mode or config.settings.mono_api_mode or "auto").lower()
        self._http = httpx.Client(timeout=timeout, headers={"X-Token": self.token, "Accept": "application/json"},
                                  transport=transport)
        self._sleep = sleep
        self._last_personal_call = 0.0

    # ---------------- common ----------------
    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        for attempt in range(5):
            r = self._http.get(url, params=params)
            if r.status_code == 429:
                wait = float(r.headers.get("X-Rate-Limit-Retry-After-Seconds") or r.headers.get("Retry-After") or 61)
                log.info("monobank 429, очікування %.0f с", wait)
                self._sleep(min(wait, 120))
                continue
            return r
        return r

    def detect_mode(self) -> str:
        if self.mode in ("business", "personal"):
            return self.mode
        r = self._get(BUSINESS_URL + "/ext/v1/accounts")
        if r.status_code == 200:
            self.mode = "business"
            return self.mode
        r2 = self._get(PERSONAL_URL + "/personal/client-info")
        if r2.status_code == 200:
            self.mode = "personal"
            return self.mode
        raise MonoError(f"Токен monobank не прийнято ні corp-api ({r.status_code}), ні personal API ({r2.status_code}).")

    def accounts(self) -> list[dict]:
        """[{iban, id, balance (грн), currency}]"""
        mode = self.detect_mode()
        if mode == "business":
            r = self._get(BUSINESS_URL + "/ext/v1/accounts")
            if r.status_code != 200:
                raise MonoError(f"corp-api accounts: {r.status_code} {r.text[:200]}")
            return [{"iban": a["iban"], "id": a["iban"], "balance": float(a.get("balance") or 0),
                     "currency": a.get("currency")} for a in r.json()]
        self._respect_personal_limit()
        r = self._get(PERSONAL_URL + "/personal/client-info")
        if r.status_code != 200:
            raise MonoError(f"client-info: {r.status_code} {r.text[:200]}")
        out = []
        for a in r.json().get("accounts", []):
            out.append({"iban": a.get("iban"), "id": a["id"], "balance": (a.get("balance") or 0) / 100.0,
                        "currency": a.get("currencyCode")})
        return out

    def _respect_personal_limit(self) -> None:
        delta = time.monotonic() - self._last_personal_call
        if self._last_personal_call and delta < 61:
            self._sleep(61 - delta)
        self._last_personal_call = time.monotonic()

    # ---------------- statements ----------------
    def statement(self, account: dict, since: datetime, until: datetime | None = None) -> Iterator[dict]:
        until = until or datetime.now(timezone.utc)
        if self.detect_mode() == "business":
            yield from self._statement_business(account["iban"], since, until)
        else:
            yield from self._statement_personal(account["id"], since, until)

    def _statement_business(self, iban: str, since: datetime, until: datetime, page: int = 500) -> Iterator[dict]:
        cursor = int(until.timestamp())
        start = int(since.timestamp())
        seen: set[str] = set()
        while True:
            r = self._get(f"{BUSINESS_URL}/ext/v1/statement/{iban}/{start}/{cursor}",
                          params={"direction": "DOWN", "limit": page})
            if r.status_code == 400 and page > 100:
                page = 100  # якщо банк обмежує розмір сторінки
                continue
            if r.status_code != 200:
                raise MonoError(f"corp-api statement: {r.status_code} {r.text[:300]}")
            items = r.json() or []
            fresh = [i for i in items if i.get("id") not in seen]
            for it in fresh:
                seen.add(it["id"])
                yield self._norm_business(it)
            if len(items) < page or not fresh:
                break
            oldest = min(int(i["time"]) for i in items)
            # якщо вся сторінка в межах однієї секунди — не зсуваємо курсор, дублікати відсіюються через seen
            cursor = oldest if oldest < cursor else cursor
            if cursor <= start:
                break

    @staticmethod
    def _norm_business(it: dict) -> dict:
        amount = (it.get("amount") or 0)
        if isinstance(amount, dict):
            amount = amount.get("minor") or amount.get("amount") or 0
        return {
            "id": it["id"], "time": int(it["time"]), "amount": int(amount) / 100.0,
            "description": it.get("description") or "", "counter_name": it.get("counterName") or "",
            "counter_code": it.get("counterEdrpou") or "", "counter_iban": it.get("counterIban") or "",
            "mcc": it.get("mcc"), "status": it.get("status") or "DONE", "reverse": bool(it.get("reverse")),
            "comment": it.get("comment") or "", "raw": it,
        }

    def _statement_personal(self, account_id: str, since: datetime, until: datetime) -> Iterator[dict]:
        window = timedelta(days=31)
        frm = since
        while frm < until:
            to = min(frm + window, until)
            cursor_to = to
            while True:
                self._respect_personal_limit()
                r = self._get(f"{PERSONAL_URL}/personal/statement/{account_id}/{int(frm.timestamp())}/{int(cursor_to.timestamp())}")
                if r.status_code != 200:
                    raise MonoError(f"statement: {r.status_code} {r.text[:300]}")
                items = r.json() or []
                for it in items:
                    yield {
                        "id": it["id"], "time": int(it["time"]), "amount": int(it.get("amount") or 0) / 100.0,
                        "description": it.get("description") or "", "counter_name": it.get("counterName") or "",
                        "counter_code": it.get("counterEdrpou") or "", "counter_iban": it.get("counterIban") or "",
                        "mcc": it.get("mcc"), "status": "PENDING" if it.get("hold") else "DONE", "reverse": False,
                        "comment": it.get("comment") or "", "raw": it,
                    }
                if len(items) < 500:
                    break
                cursor_to = datetime.fromtimestamp(min(int(i["time"]) for i in items), tz=timezone.utc)
            frm = to


def to_txn(item: dict, rules=None) -> Txn | None:
    if item.get("status") not in (None, "DONE"):
        return None
    ts = datetime.fromtimestamp(item["time"], tz=timezone.utc).astimezone(KYIV).replace(tzinfo=None).isoformat()
    desc = item["description"]
    if item.get("comment"):
        desc = f"{desc} | {item['comment']}"
    t = Txn(ext_id=f"mono:{item['id']}", source="mono", account_key="mono", ts=ts, amount=round(item["amount"], 2),
            description=desc, counterparty=item.get("counter_name") or "", counterparty_code=item.get("counter_code") or "",
            counterparty_iban=item.get("counter_iban") or "", mcc=item.get("mcc"), raw=item.get("raw"))
    categorize(t, rules)
    if t.kind == "transfer":
        t.transfer_to = "oschad" if ("ощад" in desc.lower() or (t.counterparty_iban or "").startswith("UA07328845")) else "other_own"
    if item.get("reverse"):
        t.flags.append("Сторнування (reverse) у monobank")
    return t
