"""Довідник посадових осіб і підрозділів, який віддає SPILKA (формат strike-directory v1).

Приклад:
{
  "version": 1,
  "organization": {"name": "Первинна профспілкова організація студентів ОНЕУ", "short": "ППОС ОНЕУ"},
  "head": {"email": "comitee@pposoneu.org"},
  "credentials_to": ["comitee@pposoneu.org"],
  "officials": [{"email": "...", "name": "Прізвище Ім'я По батькові", "positions": ["Голова ППОС ОНЕУ"]}],
  "units": [{"id": "profkom", "kind": "profkom", "name": "Профспілковий комітет", "short": "Профком",
             "members": [{"email": "...", "role": "chair|secretary|member", "title": "Голова профкому",
                          "manage": true}]}]
}
«manage» — динамічне право SPILKA «Керування засіданнями підрозділу» (corp/rights.py): хто скликає, оголошує й
записує засідання. Якщо поля немає — як раніше: голова й секретар.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .util import normalize_email, signed_headers

UNIT_KINDS = {
    "profkom": ("Профспілковий комітет", 1),
    "profburo": ("Профбюро", 2),
    "commission": ("Постійна комісія", 3),
    "temp_commission": ("Тимчасова комісія", 4),
    "working_group": ("Робоча група", 5),
}
ROLES = {"chair", "secretary", "member"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
UNIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,63}$")


class DirectoryError(ValueError):
    pass


@dataclass
class Official:
    email: str
    name: str
    positions: list[str] = field(default_factory=list)


@dataclass
class UnitMember:
    email: str
    role: str
    title: str = ""
    manage: bool | None = None          # право керувати засіданнями (None — за роллю: голова, секретар)

    @property
    def can_manage(self) -> bool:
        return self.manage if self.manage is not None else self.role in ("chair", "secretary")


@dataclass
class Unit:
    id: str
    kind: str
    name: str
    short: str
    members: list[UnitMember]
    valid_until: str | None = None

    @property
    def order(self) -> str:
        return f"{UNIT_KINDS.get(self.kind, ('', 9))[1]}-{self.short or self.name}"

    def emails(self, *roles: str) -> list[str]:
        return [m.email for m in self.members if not roles or m.role in roles]

    def managers(self) -> list[str]:
        """Хто керує засіданнями: власники права SPILKA «Керування засіданнями» (або голова й секретар)."""
        return [m.email for m in self.members if m.can_manage]


@dataclass
class Directory:
    org_name: str
    org_short: str
    head_email: str
    officials: dict[str, Official]
    units: list[Unit]
    credentials_to: list[str]
    warnings: list[str] = field(default_factory=list)

    def positions_of(self, email: str) -> list[str]:
        off = self.officials.get(email)
        result = list(off.positions) if off else []
        for u in self.units:
            for m in u.members:
                if m.email == email and m.title and m.title not in result:
                    result.append(m.title)
        return result

    def unit(self, unit_id: str) -> Unit | None:
        return next((u for u in self.units if u.id == unit_id), None)


def parse(data: dict, fallback_head: str = "") -> Directory:
    if not isinstance(data, dict):
        raise DirectoryError("Довідник має бути JSON-об'єктом")
    if int(data.get("version", 1)) != 1:
        raise DirectoryError(f"Непідтримувана версія довідника: {data.get('version')}")
    warnings: list[str] = []
    org = data.get("organization") or {}
    officials: dict[str, Official] = {}
    for raw in data.get("officials") or []:
        email = normalize_email(raw.get("email", ""))
        name = " ".join(str(raw.get("name", "")).split())
        if not EMAIL_RE.match(email):
            warnings.append(f"Пропущено посадову особу без коректного e-mail: {name or raw}")
            continue
        if not name:
            warnings.append(f"Пропущено {email}: немає ПІБ")
            continue
        positions = [" ".join(str(p).split()) for p in (raw.get("positions") or []) if str(p).strip()]
        if email in officials:
            for p in positions:
                if p not in officials[email].positions:
                    officials[email].positions.append(p)
            continue
        officials[email] = Official(email=email, name=name, positions=positions)

    units: list[Unit] = []
    seen_ids: set[str] = set()
    for raw in data.get("units") or []:
        uid = str(raw.get("id", "")).strip().lower()
        kind = str(raw.get("kind", "")).strip()
        name = " ".join(str(raw.get("name", "")).split())
        if not UNIT_ID_RE.match(uid):
            warnings.append(f"Пропущено підрозділ з некоректним id: {raw.get('id')!r}")
            continue
        if uid in seen_ids:
            warnings.append(f"Повторний id підрозділу {uid} — пропущено")
            continue
        if kind not in UNIT_KINDS:
            warnings.append(f"Підрозділ {uid}: невідомий вид «{kind}», вважаю постійною комісією")
            kind = "commission"
        if not name:
            warnings.append(f"Підрозділ {uid} без назви — пропущено")
            continue
        members: list[UnitMember] = []
        seen_member: set[str] = set()
        for m in raw.get("members") or []:
            email = normalize_email(m.get("email", ""))
            role = str(m.get("role", "member")).strip().lower()
            if role not in ROLES:
                role = "member"
            if email not in officials:
                warnings.append(f"{uid}: {email or m} немає серед посадових осіб — пропущено")
                continue
            manage = m.get("manage")
            manage = bool(manage) if isinstance(manage, bool) else None
            if email in seen_member:
                # підвищуємо роль, якщо особа вказана двічі
                prev = next(x for x in members if x.email == email)
                if role in ("chair", "secretary") and prev.role == "member":
                    prev.role = role
                if manage is not None:
                    prev.manage = bool(prev.manage) or manage
                continue
            seen_member.add(email)
            members.append(UnitMember(email=email, role=role, title=" ".join(str(m.get("title", "")).split()),
                                      manage=manage))
        seen_ids.add(uid)
        units.append(Unit(id=uid, kind=kind, name=name, short=" ".join(str(raw.get("short", "")).split()) or name,
                          members=members, valid_until=raw.get("valid_until")))

    head_email = normalize_email((data.get("head") or {}).get("email", "") or fallback_head)
    if head_email not in officials:
        raise DirectoryError(f"Голови ({head_email or 'не вказано'}) немає серед посадових осіб — синхронізацію зупинено")
    if not officials:
        raise DirectoryError("Порожній список посадових осіб — синхронізацію зупинено")
    creds = [normalize_email(e) for e in (data.get("credentials_to") or []) if EMAIL_RE.match(normalize_email(e))]
    return Directory(
        org_name=" ".join(str(org.get("name", "")).split()) or "ППОС ОНЕУ",
        org_short=" ".join(str(org.get("short", "")).split()) or "ППОС ОНЕУ",
        head_email=head_email, officials=officials, units=units, credentials_to=creds, warnings=warnings,
    )


async def fetch(settings, http: httpx.AsyncClient | None = None) -> Directory:
    """Тягне довідник з SPILKA (підписаний запит) або з файлу STRIKE_DIRECTORY_FILE."""
    if settings.directory_file:
        data = json.loads(Path(settings.directory_file).read_text(encoding="utf-8"))
        return parse(data, settings.head_email)
    if not settings.spilka_url:
        raise DirectoryError("Не задано SPILKA_URL або STRIKE_DIRECTORY_FILE")
    own = http is None
    http = http or httpx.AsyncClient(timeout=30)
    try:
        path = settings.directory_path
        r = await http.get(settings.spilka_url + path, headers=signed_headers(settings.shared_secret, "GET", path))
        if r.status_code != 200:
            raise DirectoryError(f"SPILKA відповів {r.status_code}: {r.text[:200]}")
        return parse(r.json(), settings.head_email)
    finally:
        if own:
            await http.aclose()
