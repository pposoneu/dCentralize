"""HTTP API рушія SPILKA (лише внутрішня мережа Docker; доступ — через проксі Paperless-ngx
із сесією користувача та спільним секретом)."""
from __future__ import annotations

import hmac
import json
import re
import logging
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from . import (access, ai, archive, assistant, botcontent, botdocs, catalog, checks, classify, config, crypto, db, docs, finance, importer, instruction,
               maindocs, mailer, members, numbering, org, paperless, render, signing, strike)
from .access import DIRECTOR, GUEST, MEMBER
from .blanks import template

log = logging.getLogger("corp.api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = FastAPI(title="SPILKA · ППОС ОНЕУ — рушій діловодства", version="1.0.0")


# ------------------------------------------------------------------ доступ (три рівні — див. access.py)
class User(BaseModel):
    email: str
    role: str  # director (Голова) | member (профком, без налаштувань) | guest (гостьовий)
    name: str = ""
    username: str = ""
    uid: int = 0                  # id користувача Paperless-ngx (для прав на документи архіву)
    groups: list[int] = []
    superuser: bool = False
    can_view: bool = True
    group_names: list[str] = []
    level_label: str = ""


def _secret_ok(x: str) -> bool:
    s = config.settings.engine_secret
    return bool(s) and hmac.compare_digest(s, x or "")


def _internal_ok(x_corp_secret: str, x_corp_user_email: str) -> None:
    """Службові маршрути (токен Paperless, хук надходження, перелік профкому) — лише для контейнерів збірки:
    проксі інтерфейсу завжди додає дані користувача, тож такі запити від користувачів відхиляються."""
    if not _secret_ok(x_corp_secret):
        raise HTTPException(401, "")
    if x_corp_user_email:
        raise HTTPException(403, "Службовий маршрут")


def current_user(x_corp_secret: str = Header(default=""), x_corp_user_email: str = Header(default=""),
                 x_corp_user_superuser: str = Header(default="0"), x_corp_user_name: str = Header(default=""),
                 x_corp_user_username: str = Header(default=""), x_corp_user_can_add: str = Header(default="0"),
                 x_corp_user_id: str = Header(default=""), x_corp_user_groups: str = Header(default=""),
                 x_corp_user_can_view: str = Header(default="1"), x_corp_user_group_names: str = Header(default="")) -> User:
    if not _secret_ok(x_corp_secret):
        raise HTTPException(401, "Доступ лише через Paperless-ngx")
    email = (x_corp_user_email or "").lower()
    from urllib.parse import unquote
    name = unquote(x_corp_user_name or "")
    group_names = [g.strip() for g in unquote(x_corp_user_group_names or "").split(",") if g.strip()]
    superuser = x_corp_user_superuser == "1"
    role = access.level(email, superuser, group_names)
    uid = int(x_corp_user_id) if (x_corp_user_id or "").isdigit() else 0
    access.remember_uid(email, uid)
    return User(email=email, role=role, name=name, username=unquote(x_corp_user_username or ""), uid=uid,
                groups=[int(g) for g in (x_corp_user_groups or "").split(",") if g.strip().isdigit()],
                superuser=superuser, can_view=x_corp_user_can_view != "0", group_names=group_names,
                level_label=access.LABELS[role])


def need(u: User, *roles: str) -> None:
    if u.role not in roles:
        who = {DIRECTOR: "Голова", MEMBER: "член профкому"}
        raise HTTPException(403, "Недостатньо прав: дію виконує " + " або ".join(who.get(r, r) for r in roles)
                            + (" (у вас гостьовий доступ)" if u.role == GUEST else ""))


def staff(u: User) -> None:
    """Голова або член профкому (рівні 1–2)."""
    need(u, DIRECTOR, MEMBER)


def guard(u: User, doc_id: int) -> None:
    """Гість відкриває й змінює лише власні документи; Голова і профком — усі."""
    r = db.q1("SELECT created_by FROM docs WHERE id=?", doc_id)
    if not r:
        raise HTTPException(404, f"Документ {doc_id} не знайдено")
    if u.role == GUEST and (r["created_by"] or "").lower() != _actor(u).lower():
        raise HTTPException(403, "Гостьовий доступ: можна відкривати лише власні документи")


def _actor(u: User) -> str:
    return u.email or u.username or "user"


def _err(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (docs.DocError, maindocs.MainDocError, ValueError, KeyError) as e:
        raise HTTPException(400, str(e).strip("'"))
    except paperless.PaperlessError as e:
        raise HTTPException(502, str(e))


@app.exception_handler(docs.DocError)
async def doc_error(_req: Request, exc: docs.DocError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.on_event("startup")
def startup():
    db.connect()
    try:
        instruction.ensure_default()
    except Exception as e:  # noqa: BLE001
        log.warning("instruction init: %s", e)
    try:
        maindocs.ensure_seed()
    except Exception as e:  # noqa: BLE001
        log.warning("maindocs init: %s", e)
    try:
        res = botcontent.import_cards()   # import/bot-cards — перше заповнення карток комісій для бота
        if res["text"] or res["image"]:
            log.info("Картки комісій з import/bot-cards: текст %s, картинки %s", res["text"], res["image"])
    except Exception as e:  # noqa: BLE001
        log.warning("bot-cards: %s", e)
    if config.settings.scheduler_enabled:
        threading.Thread(target=_scheduler, daemon=True).start()


def _scheduler():
    time.sleep(20)
    while True:
        try:
            if paperless.configured() and not db.kv_get("paperless_taxonomy"):
                paperless.taxonomy(refresh=True)
            if org.due():
                org.refresh("schedule")
            access.push_sync()
            signing.remind_due()
            strike.flush_outbox()          # сповіщення, які не пішли, поки Strike був недоступний
            archive.retry_pending()
            if paperless.configured():
                maindocs.reconcile("schedule")
            for r in db.q("SELECT paperless_id FROM incoming WHERE status IN ('pending','error') AND updated_at < ?",
                          db.now_iso()[:13]):
                classify.on_consumed(r["paperless_id"], force=True)
            importer.run_pending("import")  # пакети import/<пакет>/manifest.json — у фоновому потоці
            botcontent.import_cards()       # import/bot-cards/cards.json — лише порожні картки, той самий файл — один раз
            botdocs.process_pending()       # заяви з profBOT → Paperless-ngx / реєстр (повтор, якщо Paperless був недоступний)
            from . import applications
            applications.retry()            # заяви на вступ: зависла перевірка; питання, що не дійшли до Strike
        except Exception as e:  # noqa: BLE001
            log.warning("scheduler: %s", e)
        time.sleep(600)


# ------------------------------------------------------------------ статус
@app.get("/api/status")
def status(u: User = Depends(current_user)):
    act = instruction.active()
    return {"user": u.model_dump(), "org": org.current(), "ai": ai.status(), "mail": mailer.configured(),
            "paperless": {"token": paperless.configured(), "url": config.settings.public_url},
            "vnesok": finance.vnesok_configured(), "strike": strike.configured(),
            "instruction": {"id": act["id"], "label": act["label"], "uploaded_at": act["uploaded_at"]},
            "counts": {r["status"]: r["n"] for r in (db.q("SELECT status, COUNT(*) n FROM docs WHERE created_by=? GROUP BY status", _actor(u))
                                                     if u.role == GUEST else db.q("SELECT status, COUNT(*) n FROM docs GROUP BY status"))},
            "access": {"role": u.role, "label": access.LABELS[u.role], "name": access.LEVEL_NAMES[u.role]}}


# ------------------------------------------------------------------ бланки
@app.get("/api/blanks")
def blanks_list(u: User = Depends(current_user)):
    return docs.catalog_view()


@app.get("/api/blanks/{no}")
def blank_get(no: str, u: User = Depends(current_user)):
    b = _err(docs.blank, no)
    return {"no": b.no, "title": b.title, "cat": b.cat, "kind": b.kind, "model": docs.model(b), "journal": b.journal,
            "case": b.case, "approve": b.approve, "linked": list(b.linked)}


def _clean_blank(b: catalog.Blank) -> tuple[bytes, Path]:
    """Чистий бланк: без приміток і бланків «Додатків», з нумерацією сторінок."""
    import hashlib
    if b.kind in ("zvit", "kosht"):
        p = finance.template_path(b.kind)
        return p.read_bytes(), p
    src = docs.template_path(b)
    sha = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    cache = config.settings.data_dir / "cache" / "blanks"
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / f"{b.no}_{sha}_{template.PREPARE_REV}.docx"
    if not out.exists():
        out.write_bytes(template.render(src, {}, units=org.units(), blank_no=b.number))
    return out.read_bytes(), out


@app.get("/api/blanks/{no}/download")
def blank_download(no: str, u: User = Depends(current_user)):
    b = _err(docs.blank, no)
    if catalog.vnesok_only(b):
        raise HTTPException(403, catalog.VNESOK_ONLY_MSG)
    data, p = _clean_blank(b)
    ext = p.suffix
    return Response(data, media_type=_mime(ext),
                    headers={"Content-Disposition": _cd(f"Додаток {b.no} — {b.title}{ext}")})


@app.get("/api/blanks/{no}/preview.png")
def blank_preview(no: str, page: int = 1, u: User = Depends(current_user)):
    b = _err(docs.blank, no)
    data, p = _clean_blank(b)
    pdf = p.with_suffix(".pdf")
    if not pdf.exists():
        pdf = render.lo_convert(p, "pdf", p.parent)
    return Response(render.pdf_preview_png(pdf, page, 60), media_type="image/png")


@app.post("/api/blanks/{no}/template")
async def blank_template(no: str, file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, "director")
    b = _err(docs.blank, no)
    if catalog.vnesok_only(b):
        raise HTTPException(403, catalog.VNESOK_ONLY_MSG)
    content = await file.read()
    if b.kind in ("zvit", "kosht"):
        d = config.settings.data_dir / "templates" / "finance"
        d.mkdir(parents=True, exist_ok=True)
        (d / ("zvit.xls" if b.kind == "zvit" else "kosht.docx")).write_bytes(content)
    else:
        if not file.filename.lower().endswith(".docx"):
            raise HTTPException(400, "Бланк приймається у форматі .docx")
        try:
            template.analyze(content, b.number)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Не вдалося розібрати бланк: {e}")
        d = config.settings.data_dir / "templates" / "blanks"
        d.mkdir(parents=True, exist_ok=True)
        (d / b.file).write_bytes(content)
    db.audit(_actor(u), "blank_template", f"blank:{no}", {"file": file.filename})
    return {"ok": True}


@app.delete("/api/blanks/{no}/template")
def blank_template_reset(no: str, u: User = Depends(current_user)):
    need(u, "director")
    b = _err(docs.blank, no)
    p = config.settings.data_dir / "templates" / "blanks" / b.file
    if p.exists():
        p.unlink()
    db.audit(_actor(u), "blank_template_reset", f"blank:{no}")
    return {"ok": True}



# ------------------------------------------------------------------ Звіт і Кошторис — лише в VNESOK
# Будь-яка зміна документа за бланками 44/45 відхиляється; лишаються перегляд, анулювання, видалення чернетки,
# скасування підписання і розсилка вже підписаного в Strike.
_DOC_ACTION = re.compile(r"^/api/docs/(\d+)(?:/(.+))?$")
_FIN_ALLOWED = {"void", "cancel-signing", "strike/broadcast"}


@app.middleware("http")
async def _vnesok_only_guard(request: Request, call_next):
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        m = _DOC_ACTION.match(request.url.path)
        if m and m.group(2) not in _FIN_ALLOWED and not (m.group(2) is None and request.method == "DELETE"):
            row = db.q1("SELECT blank_no FROM docs WHERE id=?", int(m.group(1)))
            if row is not None and catalog.vnesok_only(row["blank_no"]):
                return JSONResponse({"detail": catalog.VNESOK_ONLY_MSG}, status_code=403)
    return await call_next(request)


# ------------------------------------------------------------------ документи
class CreateReq(BaseModel):
    blank: str
    unit: str | None = None
    values: dict | None = None
    attach_to: int | None = None
    attach_id: int | None = None


@app.get("/api/docs")
def docs_list(status: str | None = None, q: str | None = None, mine: bool = False, u: User = Depends(current_user)):
    return {"documents": docs.list_docs(status, q, _actor(u) if (mine or u.role == GUEST) else None)}


@app.post("/api/docs")
def docs_create(req: CreateReq, u: User = Depends(current_user)):
    if catalog.vnesok_only(_err(docs.blank, req.blank)):
        raise HTTPException(403, catalog.VNESOK_ONLY_MSG)
    if u.role == GUEST:
        if req.attach_to:
            guard(u, req.attach_to)
    d = _err(docs.create, req.blank, _actor(u), {"name": u.name, "email": u.email, "guest": u.role == GUEST}, req.unit,
             req.values, req.attach_to)
    if req.attach_to:
        b = docs.blank(req.blank)
        _err(docs.link_attachment, req.attach_to, d["id"], b.title, _actor(u), req.attach_id)
        d = docs.get(d["id"])
    return d


@app.get("/api/docs/{doc_id}")
def docs_get(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    return _err(docs.get, doc_id)


class EditReq(BaseModel):
    changes: dict


@app.patch("/api/docs/{doc_id}")
def docs_edit(doc_id: int, req: EditReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    d = _err(docs.get, doc_id)
    if d["kind"] in ("zvit", "kosht"):
        fin = {k: v for k, v in req.changes.items() if "|" in k}
        if fin:
            vals = finance.apply_changes(d["values"], fin)
            return _err(docs.update, doc_id, {k: vals[k] for k in vals}, _actor(u))
    return _err(docs.update, doc_id, req.changes, _actor(u))


@app.post("/api/docs/{doc_id}/render")
def docs_render(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    res = _err(docs.render_doc, doc_id, _actor(u))
    res["checks"] = checks.run(doc_id)
    return res


@app.get("/api/docs/{doc_id}/files/{file_id}")
def docs_file(doc_id: int, file_id: int, inline: bool = False, u: User = Depends(current_user)):
    guard(u, doc_id)
    p, name = _err(docs.file_path, doc_id, file_id)
    return FileResponse(p, media_type=_mime(p.suffix), headers={"Content-Disposition": _cd(name, inline)})


@app.get("/api/docs/{doc_id}/preview.png")
def docs_preview(doc_id: int, page: int = 1, package: bool = False, u: User = Depends(current_user)):
    guard(u, doc_id)
    got = docs.signing_pdf(doc_id) if package else None
    if not got:
        r = db.q1("SELECT path FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='pdf' ORDER BY id DESC LIMIT 1", doc_id)
        if not r:
            raise HTTPException(404, "Ще не сформовано")
        data = Path(r["path"]).read_bytes()
    else:
        data = got[0]
    return Response(render.pdf_preview_png(data, page, 72), media_type="image/png")


@app.post("/api/docs/{doc_id}/checks")
def docs_checks(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    return {"checks": checks.run(doc_id)}


class AIFillReq(BaseModel):
    description: str
    overwrite: bool = False
    apply: bool = True


@app.post("/api/docs/{doc_id}/ai/fill")
def docs_ai_fill(doc_id: int, req: AIFillReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    d = _err(docs.get, doc_id)
    res = ai.fill(d, req.description, req.overwrite)
    if req.apply and res["values"]:
        _err(docs.update, doc_id, res["values"], _actor(u) + " (ШІ)")
    return res


class AIReviewReq(BaseModel):
    force: bool = False


@app.post("/api/docs/{doc_id}/ai/review")
def docs_ai_review(doc_id: int, req: AIReviewReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    d = _err(docs.get, doc_id)
    b = docs.blank(d["blank_no"])
    if b.kind in ("zvit", "kosht"):
        text = finance.subject(d["values"]) + "\n" + json.dumps(d["values"].get("totals"), ensure_ascii=False)
    else:
        text = template.plain_text(docs.build_docx(d))
    res = ai.review(d, text, req.force)
    db.ex("UPDATE docs SET ai_review=? WHERE id=?", json.dumps(res, ensure_ascii=False), doc_id)
    return res


class FillFromReq(BaseModel):
    source: str
    params: dict = {}


@app.post("/api/docs/{doc_id}/fill-from")
def docs_fill_from(doc_id: int, req: FillFromReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    if u.role == GUEST:
        if req.source in ("registry", "appeals_stats"):
            raise HTTPException(403, "Гостьовий доступ: журнали реєстрації доступні лише профкому")
        if req.params.get("doc_id"):
            guard(u, int(req.params["doc_id"]))
    return _err(docs.fill_from, doc_id, req.source, req.params, _actor(u))


@app.get("/api/related")
def related(kind: str = "protocol", u: User = Depends(current_user)):
    return {"documents": docs.related_choices(kind, _actor(u) if u.role == GUEST else None)}


@app.post("/api/docs/{doc_id}/new-version")
def docs_new_version(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    return _err(docs.new_version, doc_id, _actor(u))


class VoidReq(BaseModel):
    reason: str = ""


@app.post("/api/docs/{doc_id}/void")
def docs_void(doc_id: int, req: VoidReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    _err(docs.void, doc_id, _actor(u), req.reason)
    return {"ok": True}


@app.delete("/api/docs/{doc_id}")
def docs_delete(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    _err(docs.delete_draft, doc_id, _actor(u))
    return {"ok": True}


class RegReq(BaseModel):
    manual_number: str | None = None


@app.post("/api/docs/{doc_id}/register")
def docs_register(doc_id: int, req: RegReq, u: User = Depends(current_user)):
    staff(u)                                       # гостьові документи реєструються під час надсилання на підпис
    return _err(docs.register, doc_id, _actor(u), req.manual_number)


# ---- фінансові документи (Звіт/Кошторис VNESOK)
@app.get("/api/finance/vnesok")
def finance_vnesok(kind: str, u: User = Depends(current_user)):
    staff(u)
    try:
        return {"configured": finance.vnesok_configured(), "documents": finance.vnesok_list(kind)}
    except Exception as e:  # noqa: BLE001
        return {"configured": finance.vnesok_configured(), "documents": [], "error": str(e)}


class ImportReq(BaseModel):
    vnesok_id: int


@app.post("/api/docs/{doc_id}/finance/import")
def finance_import(doc_id: int, req: ImportReq, u: User = Depends(current_user)):
    staff(u)
    d = _err(docs.get, doc_id)
    try:
        vals = finance.import_vnesok(d["values"], req.vnesok_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"VNESOK: {e}")
    return _err(docs.update, doc_id, vals, _actor(u))


@app.get("/api/finance/articles")
def finance_articles(u: User = Depends(current_user)):
    from . import articles as A
    return {"articles": [{"key": a.key, "code": a.code, "title": a.title_zvit.strip(), "side": a.side} for a in A.ALL]}


# ---- додатки
@app.post("/api/docs/{doc_id}/attachments")
async def att_add(doc_id: int, file: UploadFile = File(...), name: str = Form(""), att_id: int | None = Form(None),
                  copies: int = Form(1), stapled: bool = Form(False), u: User = Depends(current_user)):
    guard(u, doc_id)
    content = await file.read()
    if len(content) > 60 * 1024 * 1024:
        raise HTTPException(400, "Файл завеликий (понад 60 МБ)")
    return _err(docs.add_attachment, doc_id, name, file.filename, content, _actor(u), att_id, copies, stapled)


class LinkReq(BaseModel):
    doc_id: int
    name: str = ""
    att_id: int | None = None


@app.post("/api/docs/{doc_id}/attachments/link")
def att_link(doc_id: int, req: LinkReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    guard(u, req.doc_id)
    return _err(docs.link_attachment, doc_id, req.doc_id, req.name, _actor(u), req.att_id)


@app.patch("/api/docs/{doc_id}/attachments/{att_id}")
def att_edit(doc_id: int, att_id: int, body: dict, u: User = Depends(current_user)):
    guard(u, doc_id)
    _err(docs.edit_attachment, doc_id, att_id, body, _actor(u))
    return {"ok": True}


class OrderReq(BaseModel):
    order: list[int]


@app.post("/api/docs/{doc_id}/attachments/order")
def att_order(doc_id: int, req: OrderReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    docs.reorder_attachments(doc_id, req.order, _actor(u))
    return {"ok": True}


@app.delete("/api/docs/{doc_id}/attachments/{att_id}")
def att_delete(doc_id: int, att_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    _err(docs.delete_attachment, doc_id, att_id, _actor(u))
    return {"ok": True}


@app.get("/api/docs/{doc_id}/attachments/{att_id}/file")
def att_file(doc_id: int, att_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    a = db.q1("SELECT * FROM attachments WHERE id=? AND doc_id=?", att_id, doc_id)
    if not a or not a["pdf_path"]:
        raise HTTPException(404, "Файл додатка не знайдено")
    return FileResponse(a["pdf_path"], media_type="application/pdf", headers={"Content-Disposition": _cd(f"{a['name']}.pdf", True)})


# ---- підписання
@app.get("/api/docs/{doc_id}/signers")
def signers_get(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    d = _err(docs.get, doc_id)
    if u.role == GUEST:
        return {"current": d["signatures"], "proposed": _err(signing.guest_proposed, doc_id, u.email), "guest": True,
                "max": signing.GUEST_MAX_SIGNERS}
    return {"current": d["signatures"], "proposed": signing.proposed(doc_id, u.email), "guest": False}


class SignersReq(BaseModel):
    signers: list[dict]


@app.put("/api/docs/{doc_id}/signers")
def signers_put(doc_id: int, req: SignersReq, u: User = Depends(current_user)):
    guard(u, doc_id)
    signers = _err(signing.guest_signers, doc_id, u.email, req.signers) if u.role == GUEST else req.signers
    return {"signatures": _err(signing.set_signers, doc_id, signers, _actor(u))}


@app.post("/api/docs/{doc_id}/sign")
def sign_send(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    if u.role == GUEST:
        from datetime import datetime, timedelta, timezone
        since = (datetime.now(timezone.utc).astimezone() - timedelta(days=1)).isoformat(timespec="seconds")
        n = db.q1("SELECT COUNT(*) n FROM audit WHERE actor=? AND action='sign_send' AND ts>=?", _actor(u), since)["n"]
        if n >= config.settings.guest_sign_per_day:
            raise HTTPException(429, f"Гостьовий доступ: не більше {config.settings.guest_sign_per_day} надсилань на підпис "
                                     "за добу. Спробуйте пізніше або зверніться до профкому.")
    return _err(signing.send, doc_id, _actor(u), u.email, guest=u.role == GUEST)


@app.post("/api/docs/{doc_id}/signatures/{sig_id}/upload")
async def sign_upload(doc_id: int, sig_id: int, file: UploadFile = File(...), signer_name: str = Form(""),
                      u: User = Depends(current_user)):
    guard(u, doc_id)
    if u.role == GUEST:
        s = db.q1("SELECT email FROM signatures WHERE id=? AND doc_id=?", sig_id, doc_id)
        if not s or (s["email"] or "").lower() != u.email:
            raise HTTPException(403, "Гостьовий доступ: завантажити можна лише власний підпис — інші підписанти "
                                     "підписують за посиланням із листа")
    content = await file.read()
    return _err(signing.upload_signature, doc_id, sig_id, file.filename, content, _actor(u), signer_name)


class PaperReq(BaseModel):
    note: str = ""


@app.post("/api/docs/{doc_id}/signatures/{sig_id}/paper")
def sign_paper(doc_id: int, sig_id: int, req: PaperReq, u: User = Depends(current_user)):
    staff(u)
    return _err(signing.mark_paper, doc_id, sig_id, _actor(u), req.note)


@app.post("/api/docs/{doc_id}/signatures/{sig_id}/resend")
def sign_resend(doc_id: int, sig_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    return {"ok": _err(signing.resend, doc_id, sig_id, _actor(u)), "mail_configured": mailer.configured()}


@app.post("/api/docs/{doc_id}/cancel-signing")
def sign_cancel(doc_id: int, u: User = Depends(current_user)):
    guard(u, doc_id)
    signing.cancel(doc_id, _actor(u))
    return {"ok": True}


@app.post("/api/docs/{doc_id}/archive")
def doc_archive(doc_id: int, u: User = Depends(current_user)):
    staff(u)
    return _err(archive.archive, doc_id, _actor(u))


# ------------------------------------------------------------------ реєстрація
@app.get("/api/registry")
def registry(direction: str | None = None, date_from: str | None = None, date_to: str | None = None, u: User = Depends(current_user)):
    staff(u)
    rows = numbering.entries(direction, date_from, date_to)
    for r in rows:
        r["journal_label"] = numbering.journal_label(r["journal"])
    return {"entries": rows[::-1], "incoming": classify.recent(30)}


@app.post("/api/registry/{reg_id}/cancel")
def registry_cancel(reg_id: int, u: User = Depends(current_user)):
    staff(u)
    numbering.cancel(reg_id, _actor(u))
    return {"ok": True}


# ------------------------------------------------------------------ журнали реєстрації (corp/journals.py)
class JournalEntryBody(BaseModel):
    journal: str = ""
    fields: dict = {}
    manual_number: str = ""
    reg_number: str = ""
    reason: str = ""


class JournalDocBody(BaseModel):
    date_from: str = ""
    date_to: str = ""


def _jerr(fn, *a, **kw):
    from . import journals
    try:
        return fn(*a, **kw)
    except (journals.JournalError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/journals/{kind}")
def journals_view(kind: str, year: str | None = None, status: str = "active", u: User = Depends(current_user)):
    staff(u)
    from . import journals
    v = _jerr(journals.view, kind, year, status)
    v["can_renumber"] = u.role == DIRECTOR
    v["can_restore"] = u.role == DIRECTOR
    if kind == "in":
        v["incoming"] = classify.recent(40)
    return v


@app.get("/api/journals/{kind}/export.xlsx")
def journals_export(kind: str, year: str | None = None, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    data = _jerr(journals.export_xlsx, kind, year)
    title = journals.KINDS[kind]["title"]
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": _cd(f"{title} {year or date.today().year}.xlsx")})


@app.post("/api/journals/{kind}/entries")
def journals_add(kind: str, body: JournalEntryBody, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    return _jerr(journals.add, kind, body.journal, body.fields, _actor(u), body.manual_number)


@app.post("/api/journals/{kind}/document")
def journals_document(kind: str, body: JournalDocBody, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    return _jerr(journals.make_document, kind, body.date_from, body.date_to, _actor(u),
                 {"name": u.name, "email": u.email, "guest": False})


@app.get("/api/journals/entries/{rid}")
def journals_entry(rid: int, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    return _jerr(journals.get, rid)


@app.patch("/api/journals/entries/{rid}")
def journals_edit(rid: int, body: JournalEntryBody, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    fields = dict(body.fields)
    if body.reg_number:
        fields["reg_number"] = body.reg_number
    return _jerr(journals.update, rid, fields, _actor(u), u.role == DIRECTOR)


@app.post("/api/journals/entries/{rid}/cancel")
def journals_cancel(rid: int, body: JournalEntryBody, u: User = Depends(current_user)):
    staff(u)
    from . import journals
    return _jerr(journals.cancel, rid, _actor(u), body.reason)


@app.post("/api/journals/entries/{rid}/restore")
def journals_restore(rid: int, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    from . import journals
    return _jerr(journals.restore, rid, _actor(u))


@app.post("/api/journals/classify/{paperless_id}")
def journals_classify(paperless_id: int, u: User = Depends(current_user)):
    """ШІ-діловод: класифікувати документ архіву ще раз (після помилки чи пропуску); уже внесений — не дублюється."""
    staff(u)
    db.ex("INSERT OR IGNORE INTO incoming(paperless_id,status,created_at,updated_at) VALUES(?,?,?,?)",
          paperless_id, "pending", db.now_iso(), db.now_iso())
    threading.Thread(target=classify.on_consumed, args=(paperless_id, True), daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------------ Інструкція
@app.get("/api/instruction")
def instr_get(u: User = Depends(current_user)):
    act = instruction.active()
    data = act.pop("data")
    act.pop("file_path", None)
    act.pop("data_path", None)
    # прив'язка переліку додатків до бланків
    for g in data.get("appendix", []):
        for it in g["items"]:
            b = catalog.BY_NO.get(it["no"])
            it["blank"] = b.no if b else None
    return {"active": act, "sections": data["sections"], "appendix": data["appendix"], "meta": data.get("meta"),
            "versions": instruction.versions()}


@app.get("/api/instruction/pdf")
def instr_pdf(version: int | None = None, u: User = Depends(current_user)):
    v = instruction.get_version(version) if version else instruction.active()
    return FileResponse(v["file_path"], media_type="application/pdf",
                        headers={"Content-Disposition": _cd(v.get("file_name") or "Інструкція.pdf", True)})


@app.post("/api/instruction")
async def instr_upload(file: UploadFile = File(...), label: str = Form(""), note: str = Form(""), u: User = Depends(current_user)):
    need(u, "director")
    import tempfile
    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".pdf", ".docx", ".doc", ".odt"):
        raise HTTPException(400, "Інструкція приймається у форматі PDF або DOCX")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / f"upload{suffix}"
        p.write_bytes(await file.read())
        v = _err(instruction.add_version, p, file.filename, _actor(u), label or None, note)
    # копія в архів Paperless
    try:
        if paperless.configured():
            pid = paperless.upload(Path(v["file_path"]).read_bytes(), v["file_name"] if v["file_name"].lower().endswith(".pdf") else
                                   Path(v["file_name"]).stem + ".pdf", title=f"Інструкція з діловодства — {v['label']}",
                                   created=date.today().isoformat(), tags=["Інструкція з діловодства", "Номенклатура і архів"],
                                   doc_type="Інструкція з діловодства", custom={"Індекс справи": "04-01",
                                                                                 "Строк зберігання": "До припинення діяльності"})
            if pid:
                db.ex("UPDATE instruction_versions SET paperless_id=? WHERE id=?", pid, v["id"])
                maindocs.attach_paperless(v["id"], pid, _actor(u))
    except Exception as e:  # noqa: BLE001
        log.warning("instruction → paperless: %s", e)
    return v


@app.post("/api/instruction/{vid}/activate")
def instr_activate(vid: int, u: User = Depends(current_user)):
    need(u, "director")
    instruction.set_active(vid, _actor(u))
    return {"ok": True}


class AskReq(BaseModel):
    question: str


@app.post("/api/instruction/ask")
def instr_ask(req: AskReq, u: User = Depends(current_user)):
    return ai.ask(req.question)


# ------------------------------------------------------------------ основні документи (Статут, Положення, Інструкція)
@app.get("/api/maindocs")
def maindocs_list(u: User = Depends(current_user)):
    return {"kinds": maindocs.overview(), "types": list(maindocs.MAIN_TYPES), "status_labels": maindocs.STATUS_LABELS,
            "tags": {"current": maindocs.TAG_CURRENT, "obsolete": maindocs.TAG_OBSOLETE, "main": maindocs.TAG_MAIN},
            "reconciled": db.kv_get("maindocs_reconciled"), "can_edit": u.role == "director",
            "paperless": paperless.configured()}


@app.get("/api/maindocs/links")
def maindocs_links(u: User = Depends(current_user)):
    """Чинні редакції основних документів для бічного меню (крім Інструкції — у неї окрема сторінка)."""
    out = []
    for k in maindocs.overview():
        cur = k.get("current")
        if cur and k["key"] != "instruktsiia" and (cur.get("paperless_id") or cur.get("local_path")):
            out.append({"id": cur["id"], "kind": k["key"], "short": k.get("short") or k.get("title") or ""})
    return out


@app.get("/api/maindocs/candidates")
def maindocs_candidates(kind: str | None = None, q: str = "", u: User = Depends(current_user)):
    need(u, "director")
    return {"documents": _err(maindocs.candidates, kind or None, q)}


class MainRegReq(BaseModel):
    paperless_id: int
    kind: str
    edition: str = ""
    approved_on: str | None = None
    approved_by: str = ""
    make_current: bool = False


@app.post("/api/maindocs/register")
def maindocs_register(req: MainRegReq, u: User = Depends(current_user)):
    need(u, "director")
    row = _err(maindocs.register, req.paperless_id, req.kind, _actor(u), req.edition, req.approved_on, req.approved_by)
    if req.make_current:
        row = _err(maindocs.approve, row["id"], _actor(u), approved_on=req.approved_on, approved_by=req.approved_by or None)
    return row


@app.post("/api/maindocs/upload")
async def maindocs_upload(file: UploadFile = File(...), kind: str = Form(...), edition: str = Form(""),
                          approved_on: str = Form(""), approved_by: str = Form(""), make_current: str = Form("0"),
                          effective_from: str = Form(""), u: User = Depends(current_user)):
    need(u, "director")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".pdf", ".docx", ".doc", ".odt"):
        raise HTTPException(400, "Редакцію приймаємо у форматі PDF або DOCX")
    content = await file.read()
    return _err(maindocs.upload, content, file.filename, kind, _actor(u), edition=edition, approved_on=approved_on or None,
                approved_by=approved_by, make_current=make_current in ("1", "true", "on"), effective_from=effective_from or None)


class MainApproveReq(BaseModel):
    approved_on: str | None = None
    approved_by: str | None = None
    effective_from: str | None = None


@app.post("/api/maindocs/{row_id}/approve")
def maindocs_approve(row_id: int, req: MainApproveReq, u: User = Depends(current_user)):
    need(u, "director")
    return _err(maindocs.approve, row_id, _actor(u), approved_on=req.approved_on, approved_by=req.approved_by,
                effective_from=req.effective_from)


class MainRevokeReq(BaseModel):
    obsolete_on: str | None = None
    reason: str = ""


@app.post("/api/maindocs/{row_id}/revoke")
def maindocs_revoke(row_id: int, req: MainRevokeReq, u: User = Depends(current_user)):
    need(u, "director")
    return _err(maindocs.revoke, row_id, _actor(u), obsolete_on=req.obsolete_on, reason=req.reason)


@app.patch("/api/maindocs/{row_id}")
def maindocs_edit(row_id: int, body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _err(maindocs.edit, row_id, body, _actor(u))


@app.delete("/api/maindocs/{row_id}")
def maindocs_delete(row_id: int, u: User = Depends(current_user)):
    need(u, "director")
    _err(maindocs.unregister, row_id, _actor(u))
    return {"ok": True}


@app.post("/api/maindocs/kinds")
def maindocs_kind_add(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _err(maindocs.add_kind, body, _actor(u))


@app.post("/api/maindocs/reconcile")
def maindocs_reconcile(u: User = Depends(current_user)):
    need(u, "director")
    return _err(maindocs.reconcile, _actor(u))


@app.get("/api/maindocs/{row_id}/file")
def maindocs_file(row_id: int, original: bool = True, inline: bool = False, u: User = Depends(current_user)):
    content, name, mime = _err(maindocs.file, row_id, original)
    return Response(content, media_type=mime, headers={"Content-Disposition": _cd(name, inline)})


# ------------------------------------------------------------------ «ШІ-діловод» (діалоговий ШІ-довідник)
class AssistReq(BaseModel):
    message: str
    chat_id: int | None = None


class KbReq(BaseModel):
    text: str


def _owner(u: User) -> str:
    return u.email or u.username or "anonymous"


@app.get("/api/assistant")
def assistant_overview(u: User = Depends(current_user)):
    return assistant.overview(_owner(u), u.role)


@app.post("/api/assistant/chat")
def assistant_chat(req: AssistReq, u: User = Depends(current_user)):
    user = {"email": u.email, "uid": u.uid, "groups": u.groups, "superuser": u.superuser, "can_view": u.can_view, "role": u.role}
    return _err(assistant.send, _owner(u), req.message, req.chat_id, user)


@app.get("/api/assistant/chats/{chat_id}")
def assistant_chat_get(chat_id: int, u: User = Depends(current_user)):
    return _err(assistant.chat_get, chat_id, _owner(u))


@app.delete("/api/assistant/chats/{chat_id}")
def assistant_chat_delete(chat_id: int, u: User = Depends(current_user)):
    assistant.chat_delete(chat_id, _owner(u))
    return {"chats": assistant.chats(_owner(u))}


@app.get("/api/assistant/kb")
def assistant_kb(u: User = Depends(current_user)):
    staff(u)                                       # Довідник — робочі нотатки Голови для профкому
    return assistant.kb_get()


@app.put("/api/assistant/kb")
def assistant_kb_put(req: KbReq, u: User = Depends(current_user)):
    need(u, "director")
    return _err(assistant.kb_set, req.text, _actor(u))


# ------------------------------------------------------------------ налаштування (Голова)
@app.get("/api/settings")
def settings_get(u: User = Depends(current_user)):
    if u.role != DIRECTOR:
        # профкому й гостям — лише довідники для заповнення документів (без налаштувань пошти, ШІ, архіву)
        people = org.people()
        if u.role == GUEST:
            people = {k: {kk: vv for kk, vv in v.items() if kk not in ("phone", "tin")} for k, v in people.items()}
        return {"people": people, "units": org.units(), "role_titles": template.ROLE_TITLES,
                "nomenclature": docs.nomenclature() if u.role == MEMBER else [], "org": org.current(), "limited": True}
    return {"people": org.people(), "people_list": org.people_list(), "units": org.units(), "mailboxes": org.mailboxes(),
            "protected_units": sorted(org.PROTECTED_UNITS), "people_removed": db.kv_get("people_removed") or [],
            "nomenclature": docs.nomenclature(),
            "ai": ai.status(), "mail": {"configured": mailer.configured(), "from": config.settings.smtp_from,
                                         "host": config.settings.smtp_host},
            "paperless": paperless.status(), "vnesok": finance.vnesok_configured(), "org": org.current(),
            "role_titles": template.ROLE_TITLES, "edr_error": db.kv_get("org_registry_error"),
            "mail_accounts": db.kv_get("mail_accounts_done") or []}


def _synced(res):
    """Після змін посадових осіб, підрозділів чи скриньок — оновити групи доступу в Paperless-ngx і Strike."""
    access.notify_sync()
    strike.notify_sync()
    return res


# ---- рівні доступу
@app.get("/api/access")
def access_get(u: User = Depends(current_user)):
    need(u, "director")
    return {**access.sync_payload(), "groups": {"member": access.GROUP_MEMBER, "guest": access.GROUP_GUEST,
                                               "member_groups": list(access.MEMBER_GROUPS)},
            "last_sync": db.kv_get("access_sync"), "labels": access.LABELS, "names": access.LEVEL_NAMES}


@app.post("/api/access/sync")
def access_sync(u: User = Depends(current_user)):
    need(u, "director")
    res = access.push_sync(timeout=120, backfill=True)
    if res is None:
        raise HTTPException(502, "Paperless-ngx не відповів на синхронізацію груп — спробуйте пізніше")
    db.audit(_actor(u), "access_sync", "settings", res)
    return {**res, "last_sync": db.kv_get("access_sync")}


@app.get("/api/access/members")
def access_members(x_corp_secret: str = Header(default=""), x_corp_user_email: str = Header(default="")):
    """Для застосунку corp у Paperless-ngx: e-mail членів профкому (лише зі спільним секретом)."""
    _internal_ok(x_corp_secret, x_corp_user_email)
    return access.sync_payload()


@app.put("/api/settings/people")
def settings_people(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _synced(_err(org.set_people, body, _actor(u)))


@app.post("/api/settings/people")
def settings_people_add(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _synced(_err(org.add_person, body, _actor(u)))


@app.post("/api/settings/people/restore")
def settings_people_restore(u: User = Depends(current_user)):
    need(u, "director")
    return _synced({"people_list": org.restore_people(_actor(u))})


@app.delete("/api/settings/people/{role}")
def settings_people_remove(role: str, u: User = Depends(current_user)):
    need(u, "director")
    return _synced({"people_list": _err(org.remove_person, role, _actor(u))})


@app.put("/api/settings/units")
def settings_units(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _synced(_err(org.set_units, body, _actor(u)))


@app.post("/api/settings/units")
def settings_units_add(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _synced(_err(org.add_unit, body, _actor(u)))


@app.delete("/api/settings/units/{code}")
def settings_units_remove(code: str, u: User = Depends(current_user)):
    need(u, "director")
    res = _err(org.remove_unit, code, _actor(u))
    allm = db.kv_get("unit_members") or {}
    if allm.pop(code, None) is not None:
        db.kv_set("unit_members", allm)
    res["strike"] = None
    try:
        res["strike"] = strike.delete_unit(code, _actor(u))       # кімнати підрозділу в Strike (історія — в архів)
    except strike.StrikeError as e:
        res["strike_error"] = str(e)
    return _synced(res)


@app.get("/api/settings/units/{code}/members")
def settings_unit_members(code: str, u: User = Depends(current_user)):
    need(u, "director")
    return {"members": strike.unit_members(code)}


@app.put("/api/settings/units/{code}/members")
def settings_unit_members_put(code: str, body: dict, u: User = Depends(current_user)):
    need(u, "director")
    members_ = _err(strike.set_unit_members, code, body.get("members") or [], _actor(u))
    access.notify_sync()
    return {"members": members_}


@app.put("/api/settings/mailboxes")
def settings_mailboxes(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return _synced({"mailboxes": _err(org.set_mailboxes, body.get("mailboxes") or [], _actor(u))})


@app.get("/api/settings/mail-accounts")
def settings_mail_list(u: User = Depends(current_user)):
    need(u, "director")
    try:
        return {"accounts": paperless.mail_accounts()}
    except paperless.PaperlessError as e:
        return {"accounts": [], "error": str(e)}


@app.delete("/api/settings/mail-accounts/{account_id}")
def settings_mail_remove(account_id: int, u: User = Depends(current_user)):
    need(u, "director")
    accs = {a["id"]: a for a in _err(paperless.mail_accounts)}
    if account_id not in accs:
        raise HTTPException(404, "Скриньку не знайдено в Paperless-ngx")
    _err(paperless.delete_mail_account, account_id, _actor(u))
    email = accs[account_id]["email"]
    db.kv_set("mail_accounts_done", [x for x in db.kv_get("mail_accounts_done") or [] if x.get("email") != email])
    return {"accounts": _err(paperless.mail_accounts)}


@app.put("/api/settings/nomenclature")
def settings_nomenclature(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    items = [(str(x[0]).strip(), str(x[1]).strip(), str(x[2]).strip()) for x in body.get("items", []) if x and str(x[0]).strip()]
    db.kv_set("nomenclature", items)
    db.audit(_actor(u), "nomenclature", "settings", {"count": len(items)})
    return {"nomenclature": items}


class MailAccountsReq(BaseModel):
    accounts: list[dict]


@app.post("/api/settings/mail-accounts")
def settings_mail(req: MailAccountsReq, u: User = Depends(current_user)):
    need(u, "director")
    tags = {m["email"]: m.get("tags") or [] for m in org.mailboxes()}
    accs = []
    for a in req.accounts:
        if not a.get("email") or not a.get("imap_server"):
            continue
        a["email"] = a["email"].strip().lower()
        a["tags"] = a.get("tags") or tags.get(a["email"], [])
        if isinstance(a["tags"], str):
            a["tags"] = [t.strip() for t in a["tags"].split(",") if t.strip()]
        accs.append(a)
    res = _err(paperless.setup_mail, accs, _actor(u))
    done = {x["email"] for x in db.kv_get("mail_accounts_done") or []}
    db.kv_set("mail_accounts_done", [{"email": e} for e in sorted(done | {r["email"] for r in res})])
    return {"configured": res}


@app.post("/api/paperless/taxonomy")
def paperless_taxonomy(u: User = Depends(current_user)):
    need(u, "director")
    return _err(paperless.taxonomy, True)


class TokenReq(BaseModel):
    token: str


@app.post("/api/paperless/token")
def paperless_token(req: TokenReq, x_corp_secret: str = Header(default=""), x_corp_user_email: str = Header(default="")):
    _internal_ok(x_corp_secret, x_corp_user_email)
    if req.token and req.token != db.kv_get("paperless_token"):
        db.kv_set("paperless_token", req.token)
        db.audit("paperless", "token", "paperless")
    return {"ok": True}


@app.get("/api/org")
def org_get(u: User = Depends(current_user)):
    return {"org": org.current(), "error": db.kv_get("org_registry_error")}


@app.post("/api/org/refresh")
def org_refresh(u: User = Depends(current_user)):
    need(u, "director")
    return org.refresh(_actor(u))


@app.put("/api/org/manual")
def org_manual(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    clean = {k: str(body.get(k) or "").strip() for k in ("director_name", "address", "phone", "iban", "bank", "email")}
    db.kv_set("org_manual", clean)
    db.audit(_actor(u), "org_manual", "org", clean)
    return {"org": org.current()}


@app.get("/api/audit")
def audit(u: User = Depends(current_user)):
    need(u, "director")
    return {"audit": [dict(r) for r in db.q("SELECT * FROM audit ORDER BY id DESC LIMIT 300")]}


# ------------------------------------------------------------------ реєстр членів Профспілки (зашифрований)
# ------------------------------------------------------------------ Strike (робочий простір на Matrix)
def _serr(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except strike.StrikeError as e:
        raise HTTPException(502, str(e))
    except (docs.DocError, ValueError, KeyError) as e:
        raise HTTPException(400, str(e).strip("'"))


@app.get("/api/strike/status")
def strike_status(fresh: bool = False, u: User = Depends(current_user)):
    staff(u)
    st = strike.status(fresh)
    if u.role != DIRECTOR:
        return {k: st.get(k) for k in ("configured", "ok", "public_url")}
    d = _serr(strike.directory)
    return {**st, "settings": strike.settings(), "last_push": db.kv_get("strike_last_push"),
            "directory": {"officials": d["officials"], "units": [{"id": x["id"], "kind": x["kind"], "name": x["name"],
                                                                  "members": len(x["members"])} for x in d["units"]],
                          **d["spilka"]}, "kinds": strike.KINDS}


@app.post("/api/strike/sync")
def strike_sync(body: dict | None = None, u: User = Depends(current_user)):
    need(u, "director")
    res = _serr(strike.push_sync, bool((body or {}).get("force")))
    db.audit(_actor(u), "strike_sync", "settings", {"created": len(res.get("created") or []),
                                                    "warnings": len(res.get("warnings") or [])})
    return res


@app.post("/api/strike/accounts")
def strike_accounts(body: dict, u: User = Depends(current_user)):
    """«Згенерувати акаунт Strike»: новий акаунт або новий пароль (архів — Голові на пошту)."""
    need(u, "director")
    emails = body.get("emails") or ([body["email"]] if body.get("email") else [])
    return _serr(strike.regenerate, emails, _actor(u))


@app.put("/api/strike/settings")
def strike_settings_put(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    return strike.set_settings(body, _actor(u))


# ------------------------------------------------------------------ динамічні права (corp/rights.py)
class GrantBody(BaseModel):
    key: str
    mode: str = "add"
    holder: str
    holder_name: str = ""
    from_holder: str = ""
    until: str = ""
    note: str = ""


class WikiPasswordBody(BaseModel):
    email: str
    password: str


def _rerr(fn, *a, **kw):
    from . import rights
    try:
        return fn(*a, **kw)
    except rights.RightsError as e:
        raise HTTPException(400, str(e))


@app.get("/api/rights")
def rights_overview(u: User = Depends(current_user)):
    """Права: Голова бачить і змінює все; інші — свої права (передати, надати ще комусь) і свої надання."""
    from . import rights
    r = rights.overview(_actor(u))
    if u.role != DIRECTOR:
        r["items"] = [i for i in r["items"] if i["mine"] or i["grants"]]
    try:
        r["officials"] = [{"email": o["email"], "name": o["name"], "positions": o["positions"]}
                          for o in strike.directory()["officials"]]
    except Exception:  # noqa: BLE001
        r["officials"] = []
    if u.role == DIRECTOR:
        r["wiki"] = rights.wiki_status()
        r["wiki_url"] = config.settings.pposwiki_url or None
    return r


@app.post("/api/rights/grant")
def rights_grant(body: GrantBody, u: User = Depends(current_user)):
    from . import rights
    return _rerr(rights.grant, body.key, body.mode, body.holder, _actor(u), holder_name=body.holder_name,
                 from_holder=body.from_holder, until=body.until, note=body.note)


class RightStateBody(BaseModel):
    key: str
    action: str
    note: str = ""


@app.post("/api/rights/state")
def rights_state(body: RightStateBody, u: User = Depends(current_user)):
    from . import rights
    return _rerr(rights.set_state, body.key, body.action, _actor(u), body.note)


@app.post("/api/rights/{gid}/revoke")
def rights_revoke(gid: int, u: User = Depends(current_user)):
    from . import rights
    return _rerr(rights.revoke, gid, _actor(u))


@app.put("/api/rights/wiki-password")
def rights_wiki_password(body: WikiPasswordBody, u: User = Depends(current_user)):
    """Голова задає пароль редактору вікі; бот Strike надсилає його отримувачу в особисті повідомлення."""
    need(u, DIRECTOR)
    from . import rights
    return _rerr(rights.set_wiki_password, body.email, body.password, _actor(u))


@app.delete("/api/rights/wiki-password/{email}")
def rights_wiki_password_clear(email: str, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    from . import rights
    _rerr(rights.clear_wiki_password, email, _actor(u))
    return {"ok": True}


@app.get("/api/docs/{doc_id}/strike")
def doc_strike(doc_id: int, u: User = Depends(current_user)):
    staff(u)
    d = _err(docs.get, doc_id)
    out = {"configured": strike.configured(), "allowed": d["status"] in strike.BROADCAST_STATUSES,
           "history": strike.broadcast_history(doc_id), "targets": []}
    if strike.configured():
        try:
            out["targets"] = strike.broadcast_targets()
        except strike.StrikeError as e:
            out["error"] = str(e)
    return out


class BroadcastReq(BaseModel):
    units: list[str] | None = None
    note: str = ""
    mention_all: bool = True


@app.post("/api/docs/{doc_id}/strike/broadcast")
def doc_strike_broadcast(doc_id: int, req: BroadcastReq, u: User = Depends(current_user)):
    """Розіслати готовий документ у групи Strike (усі або обрані) одним кліком."""
    staff(u)
    return _serr(strike.broadcast, doc_id, req.units, req.note, req.mention_all, _actor(u), u.name)


# ---- службові маршрути для strike-core (мережа dcentralized-link; проксі Paperless їх не пропускає)
async def _strike_link(request: Request) -> bytes:
    if request.headers.get("x-corp-user-email"):
        raise HTTPException(403, "Службовий маршрут")
    body = await request.body()
    if not strike.verify(request.method, request.url.path, body, request.headers.get("x-strike-timestamp", ""),
                         request.headers.get("x-strike-nonce", ""), request.headers.get("x-strike-signature", "")):
        raise HTTPException(401, "Невірний підпис запиту Strike")
    return body


async def _strike_link_files(request: Request) -> tuple[dict, dict[str, tuple[str, bytes]]]:
    import hashlib
    if request.headers.get("x-corp-user-email"):
        raise HTTPException(403, "Службовий маршрут")
    form = await request.form()
    part = form.get("meta")
    mb = await part.read() if hasattr(part, "read") else str(part or "").encode()
    if not strike.verify(request.method, request.url.path, mb, request.headers.get("x-strike-timestamp", ""),
                         request.headers.get("x-strike-nonce", ""), request.headers.get("x-strike-signature", "")):
        raise HTTPException(401, "Невірний підпис запиту Strike")
    try:
        meta = json.loads(mb)
    except ValueError:
        raise HTTPException(400, "meta — не JSON")
    declared = meta.get("files") or {}
    files = {}
    for key, val in form.multi_items():
        if key == "meta" or not hasattr(val, "read"):
            continue
        data = await val.read()
        if hashlib.sha256(data).hexdigest() != (declared.get(key) or {}).get("sha256"):
            raise HTTPException(400, f"Файл {key}: контрольна сума не збігається")
        files[key] = (val.filename or key, data)
    return meta, files


@app.get("/api/strike-link/directory")
async def strike_link_directory(request: Request):
    await _strike_link(request)
    return strike.directory()


@app.post("/api/strike-link/agenda")
async def strike_link_agenda(request: Request):
    body = await _strike_link(request)
    try:
        return await run_in_threadpool(strike.agenda, json.loads(body or b"{}"))
    except strike.StrikeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"ШІ SPILKA: {e}")


@app.post("/api/strike-link/meetings")
async def strike_link_meetings(request: Request):
    meta, files = await _strike_link_files(request)
    return await run_in_threadpool(_serr, strike.meeting_protocol, meta, files)


@app.post("/api/strike-link/signatures/{sig_id}")
async def strike_link_signature(sig_id: int, request: Request):
    meta, files = await _strike_link_files(request)
    if "file" not in files:
        raise HTTPException(400, "Немає файлу підпису")
    name, data = files["file"]
    return await run_in_threadpool(_serr, strike.receive_signature, sig_id, meta, meta.get("filename") or name, data)


@app.post("/api/strike-link/signatures/{sig_id}/paper")
async def strike_link_paper(sig_id: int, request: Request):
    body = await _strike_link(request)
    return await run_in_threadpool(_serr, strike.receive_paper, sig_id, json.loads(body or b"{}"))


@app.post("/api/strike-link/questions")
async def strike_link_questions(request: Request):
    body = await _strike_link(request)
    return await run_in_threadpool(_serr, strike.questions, json.loads(body or b"{}"))


@app.post("/api/strike-link/questions/delegate")
async def strike_link_delegate(request: Request):
    body = await _strike_link(request)
    from . import applications
    try:
        return await run_in_threadpool(strike.delegate, json.loads(body or b"{}"))
    except (applications.AppError, members.MemberError) as e:
        raise HTTPException(409, str(e))


@app.post("/api/strike-link/signatures/{sig_id}/reject")
async def strike_link_reject(sig_id: int, request: Request):
    body = await _strike_link(request)
    return await run_in_threadpool(_serr, strike.receive_reject, sig_id, json.loads(body or b"{}"))


def _merr(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except members.MemberError as e:
        raise HTTPException(400, str(e))
    except crypto.CryptoError as e:
        raise HTTPException(500, f"Шифрування реєстру: {e}")


class MemberBody(BaseModel):
    name: str | None = None
    faculty: str | None = None
    grp: str | None = None
    funding: str | None = None
    study_form: str | None = None
    status: str | None = None
    applied_at: str | None = None
    decided_at: str | None = None
    confirmed_by: str | None = None
    phone: str | None = None
    email: str | None = None
    tg: str | None = None
    note: str | None = None


# ------------------------------------------------------------------ заяви на вступ із profBOT (applications)
class DecideBody(BaseModel):
    decision: str
    protocol_number: str = ""
    protocol_date: str = ""


def _aerr(fn, *a, **kw):
    from . import applications
    try:
        return fn(*a, **kw)
    except (applications.AppError, members.MemberError, docs.DocError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/applications")
def applications_list(status: str = "open", u: User = Depends(current_user)):
    staff(u)
    from . import applications
    return {"items": _aerr(applications.listing, status), "statuses": applications.STATUSES,
            "can_decide": u.role == DIRECTOR, "strike": strike.configured(), "review": applications.review_mode(),
            "channels": applications.CHANNELS}


class ReviewModeBody(BaseModel):
    channel: str
    reason: str = ""


@app.put("/api/applications/review-mode")
def applications_review_mode(body: ReviewModeBody, u: User = Depends(current_user)):
    """Екстрений режим: заяви на вступ розглядає Telegram-група замість Strike (перемикає лише Голова)."""
    need(u, DIRECTOR)
    from . import applications
    return _aerr(applications.set_review_mode, body.channel, _actor(u), body.reason)


@app.post("/api/applications/{aid}/decide")
def applications_decide(aid: int, body: DecideBody, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    from . import applications
    return _aerr(applications.decide, aid, body.decision, body.protocol_number, body.protocol_date, _actor(u))


@app.post("/api/applications/{aid}/recheck")
def applications_recheck(aid: int, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    from . import applications
    return _aerr(applications.recheck, aid, _actor(u))


@app.post("/api/applications/{aid}/post")
def applications_post(aid: int, u: User = Depends(current_user)):
    staff(u)
    from . import applications
    try:
        applications._post(aid)
    except (applications.AppError, strike.StrikeError) as e:
        raise HTTPException(502, str(e))
    return applications.status(aid)


@app.get("/api/applications/{aid}/files/{fid}")
def applications_file(aid: int, fid: int, u: User = Depends(current_user)):
    """Файл заявника (підписана заява, контейнер КЕП) — лише Голова (персональні дані, сертифікат підписувача)."""
    need(u, DIRECTOR)
    from urllib.parse import quote
    from . import applications
    data, name, mime = _aerr(applications.file, aid, fid)
    return Response(data, media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                                                    "Cache-Control": "no-store"})


@app.get("/api/members")
def members_list(q: str = "", faculty: str = "", status: str = "", u: User = Depends(current_user)):
    staff(u)
    return {"members": _merr(members.listing, q, faculty, status), "stats": _merr(members.stats),
            "can_manage": u.role == DIRECTOR, "faculties": list(members.FACULTIES)}


@app.get("/api/members/export")
def members_export(u: User = Depends(current_user)):
    need(u, DIRECTOR)
    data = _merr(members.export_xlsx, _actor(u))
    from urllib.parse import quote
    fn = f"Реєстр членів ППОС ОНЕУ_{date.today().strftime('%d.%m.%Y')}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}", "Cache-Control": "no-store"})


@app.post("/api/members/import")
async def members_import(file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, DIRECTOR)
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(400, "Файл завеликий (до 20 МБ)")
    return _merr(members.import_xlsx, data, _actor(u), "xlsx")


@app.post("/api/members/rewrap")
def members_rewrap(u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _merr(members.rewrap, _actor(u))


@app.post("/api/members")
def members_create(body: MemberBody, u: User = Depends(current_user)):
    staff(u)
    mid = _merr(members.create, body.model_dump(exclude_none=True), _actor(u))
    return members.get(mid)


@app.get("/api/members/{mid}")
def members_get(mid: int, u: User = Depends(current_user)):
    staff(u)
    return _merr(members.get, mid)


class RevealBody(BaseModel):
    reason: str = ""


@app.post("/api/members/{mid}/reveal")
def members_reveal(mid: int, body: RevealBody | None = None, u: User = Depends(current_user)):
    staff(u)
    return _merr(members.get, mid, True, _actor(u), (body.reason if body else ""))


@app.patch("/api/members/{mid}")
def members_patch(mid: int, body: MemberBody, u: User = Depends(current_user)):
    staff(u)
    changed = _merr(members.update, mid, body.model_dump(exclude_none=True), _actor(u))
    return {"changed": changed, "member": members.get(mid)}


@app.delete("/api/members/{mid}")
def members_delete(mid: int, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    _merr(members.delete, mid, _actor(u))
    return {"ok": True}


@app.get("/api/members/{mid}/events")
def members_events(mid: int, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return {"events": [dict(r) for r in db.q("SELECT ts,actor,action,details FROM member_events WHERE member_id=? "
                                             "ORDER BY id DESC LIMIT 200", mid)]}


@app.get("/api/members/{mid}/file")
def members_file(mid: int, batch: str, file: str, u: User = Depends(current_user)):
    """Файл підпису (ASiC-E, XAdES) з імпортованого архіву — лише Голова (містить сертифікат підписувача)."""
    need(u, DIRECTOR)
    m = _merr(members.get, mid)
    if not any(d.get("batch") == batch and d.get("file") == file for d in m["docs"]):
        raise HTTPException(404, "Файл не належить цьому запису")
    try:
        p = importer.extra_path(batch, file)
    except importer.ImportError_ as e:
        raise HTTPException(404, str(e))
    db.audit(_actor(u), "member_file", f"member:{mid}", {"file": Path(file).name})
    return FileResponse(p, filename=p.name, headers={"Cache-Control": "no-store"})


# ---- імпорт архіву (import/<пакет>/manifest.json)
@app.get("/api/import")
def import_status(u: User = Depends(current_user)):
    staff(u)
    return importer.status()


class ImportRun(BaseModel):
    batch: str | None = None


@app.post("/api/import/run")
def import_run(body: ImportRun | None = None, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    if not paperless.configured():
        raise HTTPException(409, "Paperless-ngx ще не видав токен рушію — імпорт запуститься автоматично пізніше")
    started = importer.run_pending(_actor(u), only=(body.batch if body else None))
    db.audit(_actor(u), "import_run", (body.batch if body else "") or "*", {"started": started})
    return {"started": started, **importer.status()}


# ---- Телеграм-бот profBOT: канал link v1 (/api/link/bot, лише мережа Docker) і картки для бота (Голова)
from .bot_link import router as _bot_link_router  # noqa: E402

app.include_router(_bot_link_router)


def _cerr(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except botcontent.ContentError as e:
        raise HTTPException(400, str(e))


@app.get("/api/profbot")
def profbot_info(u: User = Depends(current_user)):
    need(u, DIRECTOR)
    from . import bot_link
    units = {code: botcontent.unit_card(code) for code, x in org.units().items() if botcontent.is_commission(code, x)}
    return {"link": bot_link.info(), "units": units, "clubs": botcontent.clubs(all_=True),
            "links": botcontent.links(all_=True), "links_default": botcontent.links_are_default()}


# Службові чати бота: Голова або власник права «Чати Телеграм-бота» (corp/botchats.py)
def _need_bot_chats(u: User) -> None:
    from . import botchats, rights
    if not rights.has(botchats.RIGHT, u.email):
        raise HTTPException(403, "Недостатньо прав: чати Телеграм-бота призначає Голова або власник права «Чати Телеграм-бота»")


@app.get("/api/profbot/chats")
def profbot_chats(u: User = Depends(current_user)):
    _need_bot_chats(u)
    from . import botchats
    return botchats.view()


class BotChatsBody(BaseModel):
    roles: dict[str, int | str | None] = {}
    faculty: dict[str, int | str | None] = {}


@app.put("/api/profbot/chats")
def profbot_chats_set(body: BotChatsBody, u: User = Depends(current_user)):
    _need_bot_chats(u)
    from . import botchats
    try:
        return botchats.set_roles(body.roles, body.faculty, _actor(u))
    except botchats.BotChatsError as e:
        raise HTTPException(400, str(e))


class BotText(BaseModel):
    text: str = ""


@app.put("/api/profbot/units/{code}")
def profbot_unit_text(code: str, body: BotText, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _cerr(botcontent.set_unit, code, body.text, _actor(u))


@app.post("/api/profbot/units/{code}/image")
async def profbot_unit_image(code: str, file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, DIRECTOR)
    data = await file.read()
    return await run_in_threadpool(_cerr, botcontent.set_unit_image, code, data, file.filename or "", _actor(u))


@app.delete("/api/profbot/units/{code}/image")
def profbot_unit_image_del(code: str, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _cerr(botcontent.set_unit_image, code, None, "", _actor(u))


class BotClub(BaseModel):
    name: str
    text: str = ""
    order: int = 0
    active: bool = True


@app.post("/api/profbot/clubs")
def profbot_club_add(body: BotClub, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _cerr(botcontent.save_club, body.model_dump(), _actor(u))


@app.put("/api/profbot/clubs/{key}")
def profbot_club_put(key: str, body: BotClub, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _cerr(botcontent.save_club, body.model_dump(), _actor(u), key)


@app.delete("/api/profbot/clubs/{key}")
def profbot_club_del(key: str, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    _cerr(botcontent.delete_club, key, _actor(u))
    return {"ok": True}


@app.post("/api/profbot/clubs/{key}/image")
async def profbot_club_image(key: str, file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, DIRECTOR)
    data = await file.read()
    return await run_in_threadpool(_cerr, botcontent.set_club_image, key, data, file.filename or "", _actor(u))


@app.delete("/api/profbot/clubs/{key}/image")
def profbot_club_image_del(key: str, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return _cerr(botcontent.set_club_image, key, None, "", _actor(u))


class BotLink(BaseModel):
    group: str = ""
    title: str = ""
    url: str = ""
    order: int = 0
    active: bool = True


class BotLinks(BaseModel):
    items: list[BotLink]


@app.put("/api/profbot/links")
def profbot_links_put(body: BotLinks, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return {"links": _cerr(botcontent.save_links, [i.model_dump() for i in body.items], _actor(u))}


@app.delete("/api/profbot/links")
def profbot_links_reset(u: User = Depends(current_user)):
    need(u, DIRECTOR)
    return {"links": botcontent.reset_links(_actor(u))}


@app.get("/api/profbot/media/{image_id}")
def profbot_media(image_id: str, u: User = Depends(current_user)):
    need(u, DIRECTOR)
    data, mime = _cerr(botcontent.media, image_id)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/profbot/documents/retry")
def profbot_docs_retry(u: User = Depends(current_user)):
    need(u, DIRECTOR)
    db.ex("UPDATE bot_docs SET attempts=0 WHERE status='error'")
    return botdocs.process_pending()


# ---- VNESOK: реєстр членів захищеним каналом dcentralized link v1 (лише мережа Docker; проксі не пропускає link/)
from .vnesok_link import router as _vnesok_link_router  # noqa: E402

app.include_router(_vnesok_link_router)

# ---- PPOSwiki: публічні дані для вікі тим самим захищеним каналом (з 25.11.2026 замість відкритого токена /api/wiki/*)
from .wiki_link import router as _wiki_link_router  # noqa: E402

app.include_router(_wiki_link_router)


# ------------------------------------------------------------------ хук Paperless (post-consume)
class HookReq(BaseModel):
    document_id: int


@app.post("/api/hooks/consumed")
def hook_consumed(req: HookReq, x_corp_secret: str = Header(default=""), x_corp_user_email: str = Header(default="")):
    _internal_ok(x_corp_secret, x_corp_user_email)
    db.ex("INSERT OR IGNORE INTO incoming(paperless_id,status,created_at,updated_at) VALUES(?,?,?,?)",
          req.document_id, "pending", db.now_iso(), db.now_iso())
    threading.Thread(target=classify.on_consumed, args=(req.document_id,), daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------------ публічна сторінка підписанта
def _public_ok(x_corp_secret: str) -> None:
    if not _secret_ok(x_corp_secret):
        raise HTTPException(401, "")


@app.get("/public/sign/{token}", response_class=HTMLResponse)
def public_sign(token: str, x_corp_secret: str = Header(default="")):
    _public_ok(x_corp_secret)
    return HTMLResponse(signing.public_page(token))


@app.get("/public/sign/{token}/file")
def public_sign_file(token: str, x_corp_secret: str = Header(default="")):
    _public_ok(x_corp_secret)
    s = _err(signing.by_token, token)
    got = docs.signing_pdf(s["doc_id"])
    if not got:
        raise HTTPException(404, "Файл не знайдено")
    return Response(got[0], media_type="application/pdf", headers={"Content-Disposition": _cd(got[1], True)})


@app.post("/public/sign/{token}", response_class=HTMLResponse)
async def public_sign_post(token: str, action: str = Form("sign"), signer_name: str = Form(""), comment: str = Form(""),
                           file: UploadFile | None = File(None), x_corp_secret: str = Header(default="")):
    _public_ok(x_corp_secret)
    content = await file.read() if file is not None else b""
    return HTMLResponse(signing.public_submit(token, action, file.filename if file else "", content, signer_name, comment))


_MIME = {".pdf": "application/pdf", ".png": "image/png",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         ".xls": "application/vnd.ms-excel", ".p7s": "application/pkcs7-signature", ".asice": "application/vnd.etsi.asic-e+zip"}


def _mime(ext: str) -> str:
    return _MIME.get((ext or "").lower(), "application/octet-stream")


def _cd(name: str, inline: bool = False) -> str:
    from urllib.parse import quote
    ascii_name = name.encode("ascii", "ignore").decode().strip(" _-—") or "document"
    if "." not in ascii_name and "." in name:
        ascii_name += name[name.rfind("."):]
    return f"{'inline' if inline else 'attachment'}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"
