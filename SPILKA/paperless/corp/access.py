"""Рівні доступу SPILKA у Paperless-ngx: групи, дозволи, доступ до архіву.

  1. Голова (CORP_DIRECTOR_EMAIL) — єдиний суперкористувач: усе, зокрема налаштування.
  2. Профком — група «ППОС · Профспілковий комітет» (і службові групи ППОС): документи, теги, кореспонденти, типи,
     нотатки, посилання для поширення, збережені подання, історія — без налаштувань (користувачі й групи, пошта,
     процеси, конфігурація). Бачить і змінює всі документи архіву: група отримує дозвіл на кожен документ.
  3. Гість — група «ППОС · Гості» (будь-який інший обліковий запис): лише перегляд і завантаження документів, які
     йому відкрито (власні підписані документи, поширені членами профкому), без завантаження в архів.

Документи з тегом «Обмежений доступ» (протоколи перевірки КЕП з РНОКПП, анкети й особові листки делегатів тощо)
група профкому не отримує: їх бачить лише Голова (власник) і ті, кому Голова відкрив документ вручну. Якщо тег
додати пізніше, дозволи профкому на документ знімаються; якщо прибрати — відкриваються.

Хто член профкому, вирішують «Налаштування ППОС» у SPILKA (e-mail посадових осіб, підрозділів і скриньок): рушій
передає цей перелік сюди (corp/internal/access-sync) після змін і раз на 10 хвилин; новий обліковий запис
одразу отримує групу свого рівня.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import httpx
from django.contrib.auth.models import Group, Permission, User

log = logging.getLogger("paperless.corp")

DIRECTOR = os.environ.get("CORP_DIRECTOR_EMAIL", "comitee@pposoneu.org").lower()
ENGINE = os.environ.get("CORP_ENGINE_URL", "http://docs-engine:8000").rstrip("/")
SECRET = os.environ.get("CORP_ENGINE_SECRET", "")
SHARED = Path(os.environ.get("CORP_SHARED_DIR", "/corp-shared"))

GROUP_MEMBER = "ППОС · Профспілковий комітет"
GROUP_GUEST = "ППОС · Гості"
LEGACY_MEMBER_GROUPS = ("ППОС · Голови комісій", "ППОС · Профбюро факультетів", "ППОС · Функціональні скриньки")
MEMBER_GROUPS = (GROUP_MEMBER, *LEGACY_MEMBER_GROUPS)
# скриньки профкому, якщо рушій ще не відповідає (усі вони є в «Налаштуваннях ППОС» за замовчуванням)
FALLBACK_MEMBER_EMAILS = {"zahyst@pposoneu.org", "finance@pposoneu.org", "pr@pposoneu.org", "events@pposoneu.org",
                          "vstup@pposoneu.org", "fme.bureu@pposoneu.org", "feup.bureu@pposoneu.org",
                          "fbd.bureu@pposoneu.org", "fmoit.bureu@pposoneu.org"}


def _crud(model: str) -> list[str]:
    return [f"{a}_{model}" for a in ("view", "add", "change", "delete")]


MEMBER_PERMS = (_crud("document") + _crud("tag") + _crud("correspondent") + _crud("documenttype")
                + ["view_storagepath", "view_customfield"] + _crud("savedview") + _crud("note") + _crud("sharelink")
                + ["view_sharelinkbundle", "add_sharelinkbundle", "delete_sharelinkbundle",
                   "view_uisettings", "add_uisettings", "change_uisettings", "view_paperlesstask", "change_paperlesstask",
                   "view_logentry", "view_global_statistics"])
GUEST_PERMS = (["view_document", "view_tag", "view_documenttype", "view_storagepath", "view_customfield"]
               + _crud("savedview") + ["view_note", "view_uisettings", "add_uisettings", "change_uisettings"])
APP_LABELS = ("documents", "paperless", "auditlog")
BACKFILL_MARK = "access-backfill-v1"
RESTRICTED_TAG = "Обмежений доступ"


# ------------------------------------------------------------------ групи
def ensure_groups() -> dict[str, Group]:
    groups = {}
    for name in MEMBER_GROUPS + (GROUP_GUEST,):
        g, _ = Group.objects.get_or_create(name=name)
        perms = GUEST_PERMS if name == GROUP_GUEST else MEMBER_PERMS
        g.permissions.set(Permission.objects.filter(codename__in=perms, content_type__app_label__in=APP_LABELS))
        groups[name] = g
    return groups


def member_emails() -> set[str]:
    try:
        r = httpx.get(f"{ENGINE}/api/access/members", headers={"X-Corp-Secret": SECRET}, timeout=5)
        if r.status_code < 400:
            return {e.lower() for e in r.json().get("member_emails") or []}
    except Exception as e:  # noqa: BLE001
        log.info("SPILKA access: рушій недоступний (%s) — типовий перелік скриньок", e)
    return set(FALLBACK_MEMBER_EMAILS)


def level(user: User, emails: set[str] | None = None) -> str:
    email = (user.email or "").lower()
    if user.is_superuser or (email and email == DIRECTOR):
        return "director"
    names = set(user.groups.values_list("name", flat=True))
    if names & set(MEMBER_GROUPS) or (email and email in (emails if emails is not None else member_emails())):
        return "member"
    return "guest"


def sync_user(user: User, emails: set[str], groups: dict[str, Group]) -> str | None:
    """Група рівня для облікового запису. Повертає, що змінено (або None)."""
    if user.is_superuser:
        return None
    email = (user.email or "").lower()
    names = set(user.groups.values_list("name", flat=True))
    changed = None
    if (email and email in emails) or names & set(LEGACY_MEMBER_GROUPS):
        if GROUP_MEMBER not in names:
            user.groups.add(groups[GROUP_MEMBER])
            names.add(GROUP_MEMBER)
            changed = "member"
    if names & set(MEMBER_GROUPS):
        if GROUP_GUEST in names:
            user.groups.remove(groups[GROUP_GUEST])
            changed = changed or "member"
    elif GROUP_GUEST not in names:
        user.groups.add(groups[GROUP_GUEST])
        changed = "guest"
    return changed


def sync_all(emails: set[str] | None = None) -> dict:
    groups = ensure_groups()
    emails = member_emails() if emails is None else {e.lower() for e in emails}
    stats = {"members": 0, "guests": 0, "changed": []}
    for u in User.objects.all().prefetch_related("groups"):
        ch = sync_user(u, emails, groups)
        if ch:
            stats["changed"].append({"user": u.username, "level": ch})
        lv = level(u, emails)
        if lv == "member":
            stats["members"] += 1
        elif lv == "guest":
            stats["guests"] += 1
    return stats


def sync_new_user(user_id: int) -> None:
    u = User.objects.filter(pk=user_id).first()
    if u is not None:
        try:
            sync_user(u, member_emails(), ensure_groups())
        except Exception as e:  # noqa: BLE001
            log.warning("SPILKA access: новий обліковий запис %s: %s", user_id, e)


# ------------------------------------------------------------------ доступ до об'єктів архіву
def _grant(model, pks, spec: dict) -> None:
    pks = list(pks)
    if not pks:
        return
    try:
        from documents.permissions import set_permissions_for_objects
        set_permissions_for_objects(spec, model, pks, merge=True)
        return
    except ImportError:
        pass
    from guardian.shortcuts import assign_perm  # запасний шлях для інших версій Paperless-ngx
    name = model.__name__.lower()
    qs = model.objects.filter(pk__in=pks)
    for action, entry in spec.items():
        for gid in entry.get("groups", []):
            g = Group.objects.get(pk=gid)
            assign_perm(f"{action}_{name}", g, qs)
            if action == "change":
                assign_perm(f"view_{name}", g, qs)


def _gid(name: str) -> int | None:
    g = Group.objects.filter(name=name).first()
    return g.pk if g else None


def restricted_ids(pks) -> set[int]:
    from documents.models import Document
    return set(Document.objects.filter(pk__in=list(pks), tags__name=RESTRICTED_TAG).values_list("pk", flat=True))


def grant_documents(pks) -> None:
    gm = _gid(GROUP_MEMBER)
    if gm:
        from documents.models import Document
        pks = list(pks)
        skip = restricted_ids(pks)
        _grant(Document, [p for p in pks if p not in skip], {"view": {"groups": [gm]}, "change": {"groups": [gm]}})


def revoke_documents(pks) -> None:
    """Зняти дозволи профкому (і службових груп ППОС) з документів — для тегу «Обмежений доступ»."""
    from documents.models import Document
    from guardian.shortcuts import remove_perm
    qs = Document.objects.filter(pk__in=list(pks))
    if not qs.exists():
        return
    for name in MEMBER_GROUPS:
        g = Group.objects.filter(name=name).first()
        if not g:
            continue
        for perm in ("view_document", "change_document", "delete_document"):
            try:
                remove_perm(perm, g, qs)
            except Exception as e:  # noqa: BLE001
                log.info("SPILKA access: зняття %s: %s", perm, e)


def enforce_restricted() -> int:
    """Документи з тегом «Обмежений доступ»: профком не має на них дозволів (викликається під час access-sync)."""
    from documents.models import Document
    pks = list(Document.objects.filter(tags__name=RESTRICTED_TAG).values_list("pk", flat=True))
    for i in range(0, len(pks), 500):
        revoke_documents(pks[i:i + 500])
    return len(pks)


def on_tags_changed(document_pk: int, action: str, tag_pks) -> None:
    """m2m Document.tags: «Обмежений доступ» додано — профком втрачає доступ, прибрано — отримує."""
    from documents.models import Tag
    if not Tag.objects.filter(pk__in=list(tag_pks or []), name=RESTRICTED_TAG).exists():
        return
    if action == "post_add":
        revoke_documents([document_pk])
    elif action == "post_remove":
        grant_documents([document_pk])


def grant_taxonomy(model, pks) -> None:
    """Теги, кореспонденти, типи документів, шляхи: профком — перегляд і зміна; гості — перегляд
    (крім кореспондентів: серед них імена заявників)."""
    gm, gg = _gid(GROUP_MEMBER), _gid(GROUP_GUEST)
    name = model.__name__
    spec = {}
    if gm:
        spec["view"] = {"groups": [gm]}
        if name != "StoragePath":
            spec["change"] = {"groups": [gm]}
    if gg and name in ("Tag", "DocumentType", "StoragePath"):
        spec.setdefault("view", {"groups": []})["groups"].append(gg)
    if spec:
        _grant(model, pks, spec)


def backfill(force: bool = False) -> dict:
    """Один раз (або на вимогу Голови): профкому — доступ до всіх наявних документів і довідників архіву."""
    mark = SHARED / BACKFILL_MARK
    if mark.exists() and not force:
        return {"backfill": "skipped"}
    from documents.models import Correspondent, Document, DocumentType, StoragePath, Tag
    n = 0
    ids = list(Document.objects.values_list("pk", flat=True))
    for i in range(0, len(ids), 500):
        grant_documents(ids[i:i + 500])
    n += len(ids)
    for model in (Tag, Correspondent, DocumentType, StoragePath):
        grant_taxonomy(model, model.objects.values_list("pk", flat=True))
    try:
        SHARED.mkdir(parents=True, exist_ok=True)
        mark.write_text("1")
    except OSError as e:
        log.info("SPILKA access: позначка backfill: %s", e)
    return {"backfill": n}
