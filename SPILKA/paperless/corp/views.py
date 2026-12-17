"""Проксі між інтерфейсом Paperless-ngx і рушієм SPILKA (corp-engine).

Рушій не має відкритого порту: усі запити йдуть через Paperless-ngx (сесія користувача +
спільний секрет CORP_ENGINE_SECRET). Рівень доступу (Голова, профком, гість — див. access.py) рушій
визначає за e-mail, ознакою суперкористувача і групами облікового запису."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
from urllib.parse import quote

import httpx
from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

log = logging.getLogger("paperless.corp")

ENGINE = os.environ.get("CORP_ENGINE_URL", "http://docs-engine:8000").rstrip("/")
SECRET = os.environ.get("CORP_ENGINE_SECRET", "")
DIRECTOR = os.environ.get("CORP_DIRECTOR_EMAIL", "comitee@pposoneu.org").lower()
PASS_HEADERS = ("content-type", "content-disposition", "cache-control")
INTERNAL = re.compile(r"^(paperless/token|hooks/|access/members|wiki/|bot/|link/|strike-link/)")  # bot/ — profBOT, link/ — VNESOK, strike-link/ — Strike: лише мережа Docker


def _user_headers(user) -> dict:
    full = (user.get_full_name() or "").strip()
    return {
        "X-Corp-Secret": SECRET,
        "X-Corp-User-Email": (user.email or "").lower(),
        "X-Corp-User-Superuser": "1" if user.is_superuser else "0",
        "X-Corp-User-Name": quote(full),
        "X-Corp-User-Username": quote(user.username),
        "X-Corp-User-Can-Add": "1" if user.has_perm("documents.add_document") else "0",
        # для «ШІ-діловода»: пошук в архіві лише серед документів, доступних користувачу в Paperless-ngx
        "X-Corp-User-Id": str(user.pk),
        "X-Corp-User-Groups": ",".join(str(g) for g in user.groups.values_list("id", flat=True)),
        "X-Corp-User-Can-View": "1" if user.has_perm("documents.view_document") else "0",
        # рівень доступу: група «ППОС · Профспілковий комітет» (та службові групи ППОС) — профком
        "X-Corp-User-Group-Names": quote(",".join(user.groups.values_list("name", flat=True))),
    }


def _ensure_engine_token(user) -> None:
    """Передає рушію токен API Голови (одноразово на процес), щоб він міг архівувати документи."""
    if not user.is_superuser or getattr(_ensure_engine_token, "done", False):
        return
    try:
        from rest_framework.authtoken.models import Token
        tok, _ = Token.objects.get_or_create(user=user)
        r = httpx.post(f"{ENGINE}/api/paperless/token", json={"token": tok.key}, headers={"X-Corp-Secret": SECRET}, timeout=10)
        if r.status_code < 400:
            _ensure_engine_token.done = True
    except Exception as e:  # noqa: BLE001
        log.warning("corp-engine token: %s", e)


def _response(r: httpx.Response) -> HttpResponse:
    resp = HttpResponse(r.content, status=r.status_code)
    for h in PASS_HEADERS:
        if h in r.headers:
            resp[h] = r.headers[h]
    resp["Cache-Control"] = "no-store"
    if r.headers.get("content-type", "").startswith(("application/pdf", "image/")):
        resp["X-Frame-Options"] = "SAMEORIGIN"  # перегляд PDF Інструкції у вбудованому вікні
    return resp


def proxy(request, path: str):
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"detail": "Потрібно увійти в систему"}, status=401)
    if ".." in path:
        return JsonResponse({"detail": "Некоректний шлях"}, status=400)
    if INTERNAL.match(path):                       # службові маршрути рушія — лише для контейнерів збірки
        return JsonResponse({"detail": "Не знайдено"}, status=404)
    _ensure_engine_token(user)
    url = f"{ENGINE}/api/{path}"
    headers = _user_headers(user)
    headers["Accept"] = request.headers.get("Accept", "application/json")
    try:
        with httpx.Client(timeout=600) as c:
            if request.method in ("GET", "HEAD"):
                r = c.get(url, params=request.GET, headers=headers)
            elif (request.content_type or "").startswith("multipart/"):
                files = []
                for name, flist in request.FILES.lists():
                    for f in flist:
                        files.append((name, (f.name, f.read(), f.content_type or "application/octet-stream")))
                data = {k: v for k, v in request.POST.items() if k != "csrfmiddlewaretoken"}
                r = c.request(request.method, url, params=request.GET, data=data, files=files, headers=headers)
            else:
                headers["Content-Type"] = request.content_type or "application/json"
                r = c.request(request.method, url, params=request.GET, content=request.body, headers=headers)
    except httpx.HTTPError as e:
        log.error("corp-engine proxy: %s", e)
        return JsonResponse({"detail": f"Рушій SPILKA недоступний: {e}"}, status=502)
    return _response(r)


@csrf_exempt
def public_sign(request, token: str):
    """Сторінка для підписанта за персональним посиланням із листа (без входу в систему)."""
    url = f"{ENGINE}/public/sign/{token}"
    h = {"X-Corp-Secret": SECRET}
    try:
        if request.method == "POST":
            files = []
            for name, flist in request.FILES.lists():
                for f in flist:
                    files.append((name, (f.name, f.read(), f.content_type or "application/octet-stream")))
            r = httpx.post(url, data=request.POST.dict(), files=files or None, headers=h, timeout=120)
        else:
            r = httpx.get(url, headers=h, timeout=60)
    except httpx.HTTPError as e:
        return HttpResponse(f"Сервіс тимчасово недоступний: {e}", status=502, content_type="text/plain; charset=utf-8")
    return _response(r)


def public_sign_file(request, token: str):
    try:
        r = httpx.get(f"{ENGINE}/public/sign/{token}/file", headers={"X-Corp-Secret": SECRET}, timeout=120)
    except httpx.HTTPError as e:
        return HttpResponse(f"Сервіс тимчасово недоступний: {e}", status=502, content_type="text/plain; charset=utf-8")
    return _response(r)


@csrf_exempt
def access_sync(request):
    """Рушій SPILKA передає перелік e-mail членів профкому — оновлюються групи облікових записів (лише зі спільним
    секретом; backfill — повторно відкрити профкому всі документи архіву)."""
    if request.method != "POST":
        return JsonResponse({"detail": "POST"}, status=405)
    if not SECRET or not hmac.compare_digest(request.headers.get("X-Corp-Secret", ""), SECRET):
        return JsonResponse({"detail": "forbidden"}, status=401)
    from . import access
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"detail": "bad json"}, status=400)
    emails = body.get("member_emails")
    res = access.sync_all(set(emails) if isinstance(emails, list) else None)
    if body.get("backfill"):
        try:
            res.update(access.backfill(force=True))
        except Exception as e:  # noqa: BLE001 — групи вже оновлено; про дозволи на документи повідомляємо окремо
            log.warning("SPILKA access backfill: %s", e)
            res["backfill_error"] = str(e)[:300]
    try:  # «Обмежений доступ», доданий груповим редагуванням (без сигналів m2m), — зняти дозволи профкому
        res["restricted"] = access.enforce_restricted()
    except Exception as e:  # noqa: BLE001
        log.info("SPILKA access restricted: %s", e)
    return JsonResponse({"ok": True, **res})
