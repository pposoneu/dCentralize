"""Ініціалізація SPILKA під час запуску контейнера (після міграцій і створення адміністратора):
  * Голова (CORP_DIRECTOR_EMAIL) — єдиний суперкористувач: права адміністратора й налаштування
    фундаментальних моментів лише в нього (інших суперкористувачів буде знижено до звичайних,
    якщо CORP_ENFORCE_SINGLE_ADMIN не вимкнено);
  * рівні доступу (corp/access.py): групи «ППОС · Профспілковий комітет» (повний доступ без налаштувань) і
    «ППОС · Гості» (перегляд і завантаження), службові групи профкому; група рівня для кожного облікового запису;
    одноразово — доступ профкому до всіх наявних документів і довідників архіву;
  * облікові записи для службових скриньок (без пароля — пароль задає Голова);
  * українська мова інтерфейсу за замовчуванням;
  * токен API Голови для рушія SPILKA (архівування документів і класифікація вхідних)."""
from __future__ import annotations

import os
from pathlib import Path

import httpx
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand

DIRECTOR = os.environ.get("CORP_DIRECTOR_EMAIL", "comitee@pposoneu.org").lower()
SHARED = Path(os.environ.get("CORP_SHARED_DIR", "/corp-shared"))
ENGINE = os.environ.get("CORP_ENGINE_URL", "http://docs-engine:8000").rstrip("/")
SECRET = os.environ.get("CORP_ENGINE_SECRET", "")

ROLE_USERS = [
    ("zahyst", "zahyst@pposoneu.org", "Голова КЗПС", "ППОС · Голови комісій"),
    ("finance", "finance@pposoneu.org", "Голова ФЕК", "ППОС · Голови комісій"),
    ("pr", "pr@pposoneu.org", "Голова КМК", "ППОС · Голови комісій"),
    ("events", "events@pposoneu.org", "Голова КМЗ", "ППОС · Голови комісій"),
    ("vstup", "vstup@pposoneu.org", "Заявки (функціональна скринька)", "ППОС · Функціональні скриньки"),
    ("fme.bureu", "fme.bureu@pposoneu.org", "Голова профбюро ФМЕ", "ППОС · Профбюро факультетів"),
    ("feup.bureu", "feup.bureu@pposoneu.org", "Голова профбюро ФЕУП", "ППОС · Профбюро факультетів"),
    ("fbd.bureu", "fbd.bureu@pposoneu.org", "Голова профбюро ФФБС", "ППОС · Профбюро факультетів"),
    ("fmoit.bureu", "fmoit.bureu@pposoneu.org", "Голова профбюро ФМОІТ", "ППОС · Профбюро факультетів"),
]


def _env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on", "так")


def _rename_titles(out) -> None:
    """Перейменування посад (20.11.2026): «Директор» → «Голова», «Фінансовий директор» → «Головний бухгалтер» —
    групи, імена службових облікових записів, теги, типи документів і поля Paperless (кореспондентів не чіпаємо)."""
    from ...titles import rename
    for g in Group.objects.all():
        new = rename(g.name)
        if new != g.name and not Group.objects.filter(name=new).exists():
            out(f"[SPILKA] група «{g.name}» → «{new}»")
            g.name = new
            g.save(update_fields=["name"])
    for u in User.objects.all():
        fields = [f for f in ("first_name", "last_name") if rename(getattr(u, f) or "") != (getattr(u, f) or "")]
        for f in fields:
            setattr(u, f, rename(getattr(u, f))[:150])
        if fields:
            u.save(update_fields=fields)
    try:
        from documents.models import CustomField, DocumentType, SavedView, Tag
        for model in (Tag, DocumentType, CustomField, SavedView):
            for obj in model.objects.all():
                new = rename(obj.name)
                if new != obj.name and not model.objects.filter(name=new).exists():
                    out(f"[SPILKA] {model.__name__} «{obj.name}» → «{new}»")
                    obj.name = new
                    obj.save(update_fields=["name"])
    except Exception as e:  # noqa: BLE001
        out(f"[SPILKA] перейменування посад у таксономії: {e}")


# Нові назви модулів (26.11.2026): «profDOC» → «SPILKA», «profPAY» → «VNESOK» — теги, поля, типи документів,
# збережені подання, групи й назва застосунку. Якщо рушій уже створив тег чи поле з новою назвою, старе зливається з ним.
BRAND = (("profDOC", "SPILKA"), ("profPAY", "VNESOK"))


def _brand(name: str) -> str:
    for old, new in BRAND:
        name = name.replace(old, new)
    return name


def _rename_brand(out) -> None:
    try:
        from documents.models import CustomField, CustomFieldInstance, DocumentType, SavedView, Tag
        for model in (Tag, DocumentType, CustomField, SavedView, Group):
            for obj in list(model.objects.all()):
                old, new = obj.name, _brand(obj.name)
                if new == old:
                    continue
                twin = model.objects.filter(name=new).first()
                if twin is None:
                    obj.name = new
                    obj.save(update_fields=["name"])
                elif model is Tag:
                    for doc in obj.documents.all():
                        doc.tags.add(twin)
                    obj.delete()
                elif model is CustomField:
                    for inst in CustomFieldInstance.objects.filter(field=obj):
                        if CustomFieldInstance.objects.filter(field=twin, document=inst.document).exists():
                            inst.delete()
                        else:
                            inst.field = twin
                            inst.save(update_fields=["field"])
                    obj.delete()
                else:
                    continue
                out(f"[SPILKA] {model.__name__} «{old}» → «{new}»")
    except Exception as e:  # noqa: BLE001
        out(f"[SPILKA] нові назви в таксономії: {e}")
    try:
        from paperless.models import ApplicationConfiguration
        cfg = ApplicationConfiguration.objects.first()
        if cfg is not None and cfg.app_title and _brand(cfg.app_title) != cfg.app_title:
            cfg.app_title = _brand(cfg.app_title)
            cfg.save(update_fields=["app_title"])
    except Exception as e:  # noqa: BLE001
        out(f"[SPILKA] назва застосунку: {e}")


class Command(BaseCommand):
    help = "Ініціалізація SPILKA (Голова, групи, токен рушія)"

    def handle(self, *args, **opts):
        out = self.stdout.write
        _rename_titles(out)
        _rename_brand(out)
        director = User.objects.filter(email__iexact=DIRECTOR).order_by("id").first()
        admin_name = os.environ.get("PAPERLESS_ADMIN_USER")
        if director is None and admin_name:
            director = User.objects.filter(username=admin_name).first()
        if director is None:
            out("[SPILKA] обліковий запис Голови ще не створено (PAPERLESS_ADMIN_USER / CORP_DIRECTOR_EMAIL)")
            return
        changed = False
        if (director.email or "").lower() != DIRECTOR:
            director.email = DIRECTOR
            changed = True
        if not director.is_superuser or not director.is_staff:
            director.is_superuser = director.is_staff = True
            changed = True
        if not director.first_name:
            director.first_name, director.last_name = "Голова", "ППОС ОНЕУ"
            changed = True
        if changed:
            director.save()
        out(f"[SPILKA] Голова: {director.username} <{director.email}>")
        if _env_bool("CORP_ENFORCE_SINGLE_ADMIN", True):
            for u in User.objects.filter(is_superuser=True).exclude(pk=director.pk):
                u.is_superuser = False
                u.is_staff = False
                u.save(update_fields=["is_superuser", "is_staff"])
                out(f"[SPILKA] {u.username}: права адміністратора знято (адміністратор — лише Голова)")
        from ... import access
        groups = access.ensure_groups()
        out(f"[SPILKA] рівні доступу: «{access.GROUP_MEMBER}» — повний без налаштувань, «{access.GROUP_GUEST}» — гостьовий")
        if _env_bool("CORP_CREATE_ROLE_USERS", True):
            for username, email, label, gname in ROLE_USERS:
                u = User.objects.filter(email__iexact=email).first() or User.objects.filter(username=username).first()
                if u is not None and (u.email or "").lower().endswith("@oneu-prof.org") and u.username == username:
                    out(f"[SPILKA] {username}: адресу {u.email} замінено на {email}")   # домену oneu-prof.org не існує
                    u.email = email
                    u.save(update_fields=["email"])
                if u is None:
                    u = User(username=username, email=email, first_name=label)
                    u.set_unusable_password()
                    u.save()
                    out(f"[SPILKA] створено обліковий запис {username} <{email}> (пароль задає Голова)")
                u.groups.add(groups[gname], groups[access.GROUP_MEMBER])
        try:
            st = access.sync_all()
            out(f"[SPILKA] рівні доступу: профком — {st['members']}, гості — {st['guests']}"
                + (f"; змінено: {', '.join(c['user'] + ' → ' + c['level'] for c in st['changed'])}" if st["changed"] else ""))
            bf = access.backfill()
            if bf.get("backfill") != "skipped":
                out(f"[SPILKA] профкому відкрито документів архіву: {bf['backfill']}")
        except Exception as e:  # noqa: BLE001
            out(f"[SPILKA] рівні доступу: {e}")
        try:
            from documents.models import UiSettings
            for u in User.objects.all():
                ui, _ = UiSettings.objects.get_or_create(user=u, defaults={"settings": {}})
                s = ui.settings or {}
                if not s.get("language"):
                    s["language"] = "uk-UA"
                    ui.settings = s
                    ui.save()
        except Exception as e:  # noqa: BLE001
            out(f"[SPILKA] мова інтерфейсу: {e}")
        from rest_framework.authtoken.models import Token
        tok, _ = Token.objects.get_or_create(user=director)
        try:
            SHARED.mkdir(parents=True, exist_ok=True)
            p = SHARED / "paperless_token"
            p.write_text(tok.key)
            p.chmod(0o640)
        except OSError as e:
            out(f"[SPILKA] не вдалося записати токен у {SHARED}: {e}")
        try:
            httpx.post(f"{ENGINE}/api/paperless/token", json={"token": tok.key}, headers={"X-Corp-Secret": SECRET}, timeout=5)
        except Exception:  # noqa: BLE001
            pass
        out("[SPILKA] ініціалізацію завершено")
