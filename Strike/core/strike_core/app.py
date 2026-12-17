"""HTTP-сервіс strike-core: API для SPILKA (підписані запити) і для віджета «Засідання» (OpenID)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, directory
from .broadcast import Broadcaster, Notifier
from .db import DB
from .livekit import LiveKit
from .matrix import MatrixError, Synapse
from .meetings import Conflict, Forbidden, Meetings
from .spilka import Spilka
from .provision import Provisioner, SyncAborted
from .signdesk import NoAccount, SignDesk
from .util import ReplayGuard, make_session, normalize_email, read_session

log = logging.getLogger("strike")
WIDGET_DIR = Path(__file__).parent / "widget"


class Core:
    def __init__(self):
        self.s = config.load()
        self.db = DB(self.s.data_dir / "strike.db")
        self.mx = Synapse(self.s.homeserver_url, self.s.server_name, self.s.bot_localpart, self.s.registration_secret,
                          self.s.secrets_dir, self.s.bot_displayname)
        self.prov = Provisioner(self.s, self.db, self.mx)
        self.lk = LiveKit(self.s.livekit_url, self.s.livekit_key, self.s.livekit_secret)
        self.spilka = Spilka(self.s)
        self.meetings = Meetings(self.s, self.db, self.mx, self.prov, self.lk, self.spilka)
        self.signdesk = SignDesk(self.s, self.db, self.mx, self.spilka)
        self.prov.on_holder_change = self.signdesk.holder_changed
        self.broadcaster = Broadcaster(self.s, self.db, self.mx)
        self.notifier = Notifier(self.s, self.db, self.mx)
        self.prov.dm_send = self.notifier.send
        self.guard = ReplayGuard()
        self.tasks: list[asyncio.Task] = []
        raw = self.db.get_kv("directory_raw")
        if raw:
            try:
                self.prov.last_directory = directory.parse(json.loads(raw), self.s.head_email)
            except Exception as e:  # noqa: BLE001
                log.warning("Збережений довідник не читається: %s", e)

    async def get_directory(self, pushed: dict | None = None) -> directory.Directory:
        if pushed is not None:
            d = directory.parse(pushed, self.s.head_email)
            raw = pushed
        else:
            d = await directory.fetch(self.s)
            raw = None
        self.db.set_kv("directory_raw", json.dumps(raw if raw is not None else _dump_directory(d), ensure_ascii=False))
        self.prov.last_directory = d
        return d

    async def sync(self, pushed: dict | None = None, force: bool = False, actor: str = "sync") -> dict:
        d = await self.get_directory(pushed)
        return await self.prov.reconcile(d, force=force, actor=actor)

    async def loop_sync(self) -> None:
        await asyncio.sleep(2)
        while True:
            try:
                await self.mx.wait_ready()
                await self.mx.ensure_bot()
                if self.s.spilka_url or self.s.directory_file:
                    report = await self.sync(actor="schedule")
                    log.info("Синхронізація: +%d акаунтів, %d підрозділів", len(report["created"]),
                             len(report["units_created"]) + len(report["units_updated"]))
            except SyncAborted as e:
                log.error("%s", e)
            except Exception as e:  # noqa: BLE001
                log.error("Синхронізація з SPILKA не вдалася: %s", e)
            await asyncio.sleep(self.s.sync_interval)

    async def loop_outbox(self) -> None:
        while True:
            await asyncio.sleep(60)
            for fn in (self.meetings.retry_outbox, self.signdesk.retry_outbox):
                try:
                    await fn()
                except Exception as e:  # noqa: BLE001
                    log.error("Черга доставки: %s", e)


def _dump_directory(d: directory.Directory) -> dict:
    return {
        "version": 1, "organization": {"name": d.org_name, "short": d.org_short}, "head": {"email": d.head_email},
        "credentials_to": d.credentials_to,
        "officials": [{"email": o.email, "name": o.name, "positions": o.positions} for o in d.officials.values()],
        "units": [{"id": u.id, "kind": u.kind, "name": u.name, "short": u.short, "valid_until": u.valid_until,
                   "members": [{"email": m.email, "role": m.role, "title": m.title, "manage": m.can_manage}
                               for m in u.members]}
                  for u in d.units],
    }


core: Core | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global core
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    core = Core()
    try:
        await core.mx.wait_ready()
        await core.mx.ensure_bot()
        await core.meetings.resume()
    except Exception as e:  # noqa: BLE001
        log.error("Старт: %s", e)
    core.tasks = [asyncio.create_task(core.loop_sync()), asyncio.create_task(core.loop_outbox()),
                  asyncio.create_task(core.signdesk.loop())]
    yield
    for t in core.tasks:
        t.cancel()
    await core.mx.close()


app = FastAPI(title="Strike core", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/strike/widget", StaticFiles(directory=WIDGET_DIR, html=True), name="widget")


# ------------------------------------------------------------------ авторизація
async def service_auth(request: Request) -> bytes:
    body = await request.body()
    ok = core.guard.check(core.s.shared_secret, request.method, request.url.path, body,
                          request.headers.get("x-strike-timestamp", ""), request.headers.get("x-strike-signature", ""),
                          request.headers.get("x-strike-nonce", ""))
    if not ok:
        raise HTTPException(401, "Невірний або прострочений підпис запиту")
    return body


async def service_auth_multipart(request: Request) -> tuple[dict, dict[str, tuple[str, bytes, str]]]:
    """multipart від SPILKA: підпис покриває байти частини meta, а meta містить sha256 кожного файлу."""
    try:
        form = await request.form(max_part_size=16 * 1048576)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Очікується multipart/form-data: {e}") from e
    part = form.get("meta")
    meta_bytes = await part.read() if hasattr(part, "read") else (part or "").encode()
    ok = core.guard.check(core.s.shared_secret, request.method, request.url.path, meta_bytes,
                          request.headers.get("x-strike-timestamp", ""), request.headers.get("x-strike-signature", ""),
                          request.headers.get("x-strike-nonce", ""))
    if not ok:
        raise HTTPException(401, "Невірний або прострочений підпис запиту")
    try:
        meta = json.loads(meta_bytes)
    except ValueError as e:
        raise HTTPException(400, "meta — не JSON") from e
    declared = meta.get("files") or {}
    files: dict[str, tuple[str, bytes, str]] = {}
    for key, val in form.multi_items():
        if key == "meta" or not hasattr(val, "read"):
            continue
        data = await val.read()
        want = (declared.get(key) or {}).get("sha256")
        if not want or hashlib.sha256(data).hexdigest() != want:
            raise HTTPException(400, f"Файл {key}: контрольна сума не збігається з підписаними даними")
        files[key] = (val.filename or key, data, val.content_type or "application/octet-stream")
    return meta, files


def user_auth(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    uid = read_session(core.s.session_secret, auth[7:]) if auth.lower().startswith("bearer ") else None
    if not uid:
        raise HTTPException(401, "Сесія недійсна — перезавантажте панель")
    return uid


def _err(e: Exception) -> HTTPException:
    if isinstance(e, Forbidden):
        return HTTPException(403, str(e))
    if isinstance(e, Conflict):
        return HTTPException(409, str(e))
    if isinstance(e, KeyError):
        return HTTPException(404, "Не знайдено (кімната не належить жодному підрозділу Strike)")
    if isinstance(e, ValueError):
        return HTTPException(400, str(e))
    if isinstance(e, RuntimeError):
        log.warning("%s", e)
        return HTTPException(503, str(e))
    log.exception("Помилка", exc_info=e)
    return HTTPException(502, str(e))


# ------------------------------------------------------------------ загальне
@app.get("/strike/api/health")
async def health():
    return {"ok": True, "server_name": core.s.server_name, "time": time.time()}


# ------------------------------------------------------------------ API для SPILKA
@app.post("/strike/api/sync")
async def api_sync(request: Request):
    body = await service_auth(request)
    payload = json.loads(body) if body else {}
    try:
        report = await core.sync(payload.get("directory"), bool(payload.get("force")), actor="spilka")
    except directory.DirectoryError as e:
        raise HTTPException(400, str(e)) from e
    except SyncAborted as e:
        raise HTTPException(409, str(e)) from e
    except MatrixError as e:
        raise HTTPException(502, f"Synapse: {e}") from e
    return report


@app.get("/strike/api/status")
async def api_status(request: Request):
    await service_auth(request)
    accounts = core.db.q("SELECT email, user_id, name, positions, active, created_at, password_set_at FROM accounts "
                         "ORDER BY name")
    units = core.db.q("SELECT * FROM units ORDER BY active DESC, kind, name")
    base = core.s.public_url.rstrip("/")
    for u in units:
        u["links"] = {k: f"{base}/#/room/{u[k + '_id']}" for k in ("space", "meeting") if u.get(k + "_id")}
    last = core.db.get_kv("last_sync")
    return {
        "server_name": core.s.server_name, "public_url": core.s.public_url, "accounts": accounts, "units": units,
        "last_sync": json.loads(last) if last else None,
        "outbox": core.db.q("SELECT id, kind, ref, attempts, last_error FROM outbox WHERE done=0"),
        "meetings": core.db.q("SELECT id, unit_id, status, date, time, started_at, ended_at, spilka_ref, error "
                              "FROM meetings ORDER BY created_at DESC LIMIT 50"),
        "sign_requests": core.db.q("SELECT status, COUNT(*) AS n FROM sign_requests GROUP BY status"),
        "broadcasts": core.db.q("SELECT id, doc_id, title, actor, created_at FROM broadcasts "
                                "ORDER BY created_at DESC LIMIT 20"),
        "notify_clients": sorted(core.s.notify_clients),
    }


@app.post("/strike/api/accounts/regenerate")
async def api_regenerate(request: Request):
    body = await service_auth(request)
    payload = json.loads(body or b"{}")
    emails = [normalize_email(e) for e in payload.get("emails") or ([payload["email"]] if payload.get("email") else [])]
    if payload.get("all"):
        if payload.get("confirm") != "ТАК":
            raise HTTPException(400, "Для нових паролів усім передайте confirm=\"ТАК\"")
        d = core.prov.last_directory or await core.get_directory()
        emails = list(d.officials)
    if not emails:
        raise HTTPException(400, "Не вказано e-mail")
    d = await core.get_directory(payload.get("directory")) if (core.s.spilka_url or payload.get("directory")
                                                                or core.s.directory_file) else core.prov.last_directory
    recipients = [normalize_email(e) for e in payload.get("recipients") or []] or None
    try:
        return await core.prov.regenerate(emails, d, actor="spilka", recipients=recipients)
    except MatrixError as e:
        raise HTTPException(502, f"Synapse: {e}") from e


@app.delete("/strike/api/units/{unit_id}")
async def api_delete_unit(unit_id: str, request: Request):
    await service_auth(request)
    try:
        d = await core.get_directory()
        if d.unit(unit_id):
            raise HTTPException(409, "Підрозділ ще є в SPILKA — спершу видаліть його там")
    except directory.DirectoryError:
        pass
    try:
        return await core.prov.delete_unit(unit_id)
    except KeyError as e:
        raise HTTPException(404, "Такого підрозділу в Strike немає") from e


@app.get("/strike/api/meetings")
async def api_meetings(request: Request, unit_id: str = ""):
    await service_auth(request)
    sql = "SELECT * FROM meetings" + (" WHERE unit_id=?" if unit_id else "") + " ORDER BY created_at DESC LIMIT 200"
    return [core.meetings.public(m) | {"unit_id": m["unit_id"]} for m in core.db.q(sql, (unit_id,) if unit_id else ())]


@app.get("/strike/api/meetings/{meeting_id}/{kind}")
async def api_meeting_file(meeting_id: str, kind: str, request: Request):
    await service_auth(request)
    if kind not in ("recording", "audio"):
        raise HTTPException(404)
    path = core.meetings.recording_file(meeting_id, kind)
    if not path:
        raise HTTPException(404, "Файлу немає")
    return FileResponse(path, filename=path.name)


# ------------------------------------------------------------------ підписання в особистих повідомленнях
@app.post("/strike/api/sign/requests")
async def api_sign_request(request: Request):
    """SPILKA: документ на підпис посадовій особі → особисті повідомлення Strike (текст + PDF)."""
    meta, files = await service_auth_multipart(request)
    if "file" not in files:
        raise HTTPException(400, "Немає PDF документа (поле file)")
    for k in ("doc_id", "sig_id", "email"):
        if not meta.get(k):
            raise HTTPException(400, f"Не вказано {k}")
    name, data, _mime = files["file"]
    try:
        return await core.signdesk.request(meta, data, name)
    except NoAccount as e:
        raise HTTPException(404, str(e)) from e
    except MatrixError as e:
        raise HTTPException(502, f"Synapse: {e}") from e


@app.post("/strike/api/sign/close")
async def api_sign_close(request: Request):
    body = await service_auth(request)
    p = json.loads(body or b"{}")
    if not p.get("doc_id"):
        raise HTTPException(400, "Не вказано doc_id")
    return await core.signdesk.close(int(p["doc_id"]), p.get("sig_ids"), str(p.get("reason") or "closed"),
                                     str(p.get("note") or "")[:500])


@app.get("/strike/api/sign/requests")
async def api_sign_list(request: Request, doc_id: int = 0):
    await service_auth(request)
    return core.signdesk.list(doc_id or None)


# ------------------------------------------------------------------ розсилка документів у групи
@app.get("/strike/api/broadcast/targets")
async def api_broadcast_targets(request: Request):
    await service_auth(request)
    return core.broadcaster.targets()


@app.post("/strike/api/broadcast")
async def api_broadcast(request: Request):
    meta, files = await service_auth_multipart(request)
    try:
        return await core.broadcaster.send(meta, list(files.values()))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except MatrixError as e:
        raise HTTPException(502, f"Synapse: {e}") from e


# ------------------------------------------------------------------ сповіщення модулів (VNESOK) від бота Strike
def _notify_client(request: Request, body: bytes) -> str | None:
    """Хто підписав запит: SPILKA (спільний секрет) або модуль зі своїм секретом (лише для сповіщень)."""
    h = request.headers
    args = (request.method, request.url.path, body, h.get("x-strike-timestamp", ""), h.get("x-strike-signature", ""),
            h.get("x-strike-nonce", ""))
    for client, sec in core.s.notify_secrets.items():
        if sec and core.guard.check(sec, *args):
            return client
    if core.guard.check(core.s.shared_secret, *args):
        return "spilka"
    return None


@app.post("/strike/api/notify")
async def api_notify(request: Request):
    """Сповіщення в особисті повідомлення від бота Strike. JSON {source, to[], text, html?, ref?} або multipart:
    meta (той самий JSON + files{sha256}) і файли. Підпис — секретом модуля (secrets/notify_<модуль>_secret)."""
    if request.headers.get("content-type", "").startswith("multipart/"):
        form = await request.form(max_part_size=16 * 1048576)
        part = form.get("meta")
        raw = await part.read() if hasattr(part, "read") else str(part or "").encode()
        client = _notify_client(request, raw)
        if not client:
            raise HTTPException(401, "Невірний або прострочений підпис запиту")
        meta = json.loads(raw)
        files = []
        for key, val in form.multi_items():
            if key == "meta" or not hasattr(val, "read"):
                continue
            data = await val.read()
            if hashlib.sha256(data).hexdigest() != ((meta.get("files") or {}).get(key) or {}).get("sha256"):
                raise HTTPException(400, f"Файл {key}: контрольна сума не збігається з підписаними даними")
            files.append((val.filename or key, data, val.content_type or "application/octet-stream"))
    else:
        raw = await request.body()
        client = _notify_client(request, raw)
        if not client:
            raise HTTPException(401, "Невірний або прострочений підпис запиту")
        meta, files = json.loads(raw or b"{}"), []
    label = core.s.notify_clients.get(client) or ("SPILKA" if client == "spilka" else client)
    try:
        return await core.notifier.send(label, meta, files)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except MatrixError as e:
        raise HTTPException(502, f"Synapse: {e}") from e


# ------------------------------------------------------------------ API для віджета «Засідання»
@app.post("/strike/api/ui/session")
async def ui_session(request: Request):
    data = await request.json()
    token = (data.get("openid") or {}).get("access_token") or data.get("access_token")
    if not token:
        raise HTTPException(400, "Немає OpenID-токена")
    uid = await core.mx.openid_userinfo(token)
    if not uid or not uid.endswith(":" + core.s.server_name):
        raise HTTPException(401, "Не вдалося підтвердити особу через Matrix")
    person = core.prov.person(uid)
    return {"token": make_session(core.s.session_secret, uid), "user_id": uid,
            "name": person["name"] if person else uid}


@app.get("/strike/api/ui/rooms/{room_id}")
async def ui_room(room_id: str, request: Request):
    uid = user_auth(request)
    try:
        ctx = core.meetings.context(room_id, uid)
    except Exception as e:  # noqa: BLE001
        raise _err(e) from e
    if ctx["role"] is None:
        raise HTTPException(403, "Ви не входите до складу цього підрозділу")
    return ctx


async def _ui_action(request: Request, room_id: str, fn):
    uid = user_auth(request)
    try:
        data = await request.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    try:
        return await fn(room_id, uid, data)
    except Exception as e:  # noqa: BLE001
        raise _err(e) from e


@app.post("/strike/api/ui/rooms/{room_id}/agenda-draft")
async def ui_agenda(room_id: str, request: Request):
    return await _ui_action(request, room_id, core.meetings.agenda_draft)


@app.post("/strike/api/ui/rooms/{room_id}/convene")
async def ui_convene(room_id: str, request: Request):
    return await _ui_action(request, room_id, core.meetings.convene)


@app.post("/strike/api/ui/rooms/{room_id}/announce")
async def ui_announce(room_id: str, request: Request):
    return await _ui_action(request, room_id,
                            lambda r, u, d: core.meetings.announce(r, u, d.get("meeting_id")))


@app.post("/strike/api/ui/rooms/{room_id}/start")
async def ui_start(room_id: str, request: Request):
    return await _ui_action(request, room_id, lambda r, u, d: core.meetings.start(r, u, d.get("meeting_id")))


@app.post("/strike/api/ui/rooms/{room_id}/stop")
async def ui_stop(room_id: str, request: Request):
    return await _ui_action(request, room_id, lambda r, u, d: core.meetings.stop(r, u, d.get("meeting_id")))


@app.post("/strike/api/ui/rooms/{room_id}/cancel")
async def ui_cancel(room_id: str, request: Request):
    return await _ui_action(request, room_id, lambda r, u, d: core.meetings.cancel(d.get("meeting_id", ""), u))


@app.get("/strike/api/ui/rooms/{room_id}/questions")
async def ui_questions(room_id: str, request: Request):
    uid = user_auth(request)
    try:
        return await core.meetings.questions(room_id, uid)
    except Exception as e:  # noqa: BLE001
        raise _err(e) from e


@app.post("/strike/api/ui/rooms/{room_id}/delegate")
async def ui_delegate(room_id: str, request: Request):
    return await _ui_action(request, room_id, core.meetings.delegate)


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
