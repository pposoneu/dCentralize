"""HTTP API рушія (доступний лише з внутрішньої мережі Docker через проксі Firefly III)."""
from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from . import ai, analytics, articles as A, config, db, dues, expel, firefly as ff, inventory, ledger, link, notify, org, render, reports, riskdocs, risks, signing, sync, vault, wiki
from .categorize import DEFAULT_RULES, load_rules
from .periods import Period, zvit_period

log = logging.getLogger("corp.api")
app = FastAPI(title="Firefly III · ППОС ОНЕУ — корпоративний рушій", version="1.0.0")


# ------------------------------------------------------------------ доступ
class User(BaseModel):
    email: str
    role: str  # director | editor | viewer
    name: str = ""
    is_fd: bool = False  # Головний бухгалтер (за e-mail у «Підписантах») — веде ризик-аналітику


def current_user(x_corp_secret: str = Header(default=""), x_corp_user_email: str = Header(default=""),
                 x_corp_user_owner: str = Header(default="0"), x_corp_user_name: str = Header(default="")) -> User:
    secret = config.settings.engine_secret
    if not secret or not hmac.compare_digest(secret, x_corp_secret):
        raise HTTPException(401, "Доступ лише через VNESOK")
    email = (x_corp_user_email or "").lower()
    if email == config.settings.director_email:
        role = "director"
    elif email in editor_emails() or x_corp_user_owner == "1":
        role = "editor"
    else:
        role = "viewer"
    fd_email = (org.finance_director().get("email") or "").lower()
    return User(email=email, role=role, name=x_corp_user_name, is_fd=bool(email and email == fd_email))


def editor_emails() -> set[str]:
    """Редактори (квартальні документи ризик-менеджменту): CORP_EDITOR_EMAILS і власники динамічного права SPILKA
    «vnesok.quarterly» (передача й надання — SPILKA «Налаштування ППОС → Права»; оновлюється з реєстром щогодини).
    Голова й Головний бухгалтер у VNESOK мають закріплені права — вони не залежать від цього переліку."""
    r = ((db.kv_get("spilka_rights") or {}).get("rights") or {}).get("vnesok.quarterly") or {}
    return {e.lower() for e in config.settings.editor_emails} | {str(e).lower() for e in r.get("emails") or []}


def need(user: User, *roles: str) -> None:
    if user.role not in roles:
        raise HTTPException(403, "Недостатньо прав: дію виконує " + (" або ".join(
            {"director": "Голова", "editor": "редактор"}.get(r, r) for r in roles)))


def need_risk(user: User) -> None:
    """Ризик-аналітику веде Головний бухгалтер; Голова має ті самі права."""
    if not (user.role == "director" or user.is_fd):
        raise HTTPException(403, "Недостатньо прав: ризик-аналітику веде Головний бухгалтер (або Голова)")


FINANCE_KINDS = ("zvit", "kosht")
FINANCE_ONLY_MSG = "Звіт і Кошторис складають лише Голова або Головний бухгалтер"


def can_finance(user: User) -> bool:
    """Звіт і Кошторис на півріччя складають лише Голова й Головний бухгалтер (рішення 25.11.2026)."""
    return user.role == "director" or user.is_fd


def need_finance(user: User) -> None:
    if not can_finance(user):
        raise HTTPException(403, "Недостатньо прав: " + FINANCE_ONLY_MSG)


def need_doc(user: User, doc_ids: list[int] | int) -> None:
    """Звіт і Кошторис — лише Голова або Головний бухгалтер; квартальні документи ризик-менеджменту —
    Голова, редактор або Головний бухгалтер."""
    ids = doc_ids if isinstance(doc_ids, list) else [doc_ids]
    kinds = {(db.q1("SELECT kind FROM documents WHERE id=?", i) or {"kind": ""})["kind"] for i in ids}
    if kinds & set(FINANCE_KINDS) or not kinds <= set(reports.QUARTERLY):
        need_finance(user)
        return
    if user.role in ("director", "editor") or user.is_fd:
        return
    need(user, "director", "editor")


def _can_risk(user: User) -> bool:
    return user.role == "director" or user.is_fd


def _bg(fn, *a, **kw) -> None:
    threading.Thread(target=fn, args=a, kwargs=kw, daemon=True).start()


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ------------------------------------------------------------------ статус
@app.get("/api/status")
def status(u: User = Depends(current_user)):
    fd = org.finance_director()
    return {"user": u.model_dump(), "org": org.current(), "finance_director": fd,
            "ledger_source": ledger.source(), "mirror_refreshed_at": db.kv_get("mirror_refreshed_at"),
            "mono": {"last_sync": db.kv_get("mono_last_sync"), "next_sync": sync.next_mono_sync(),
                     "account": db.kv_get("mono_account"), "every_days": config.settings.mono_sync_days,
                     "token_configured": bool(config.settings.mono_token)},
            "oschad": db.kv_get("oschad_import"), "ai": ai.status(),
            "firefly": {"token": bool(db.kv_get("firefly_token") or config.settings.firefly_token), "url": config.settings.firefly_url},
            "monokep": signing.monokep_status() | {"public_pem": None}, "mail": bool(config.settings.smtp_host),
            "edr_error": db.kv_get("org_registry_error"), "edr_changes": db.kv_get("org_registry_changes"),
            "notify": notify.status(),
            # доступ: Голова й Головний бухгалтер — закріплено; редактори — CORP_EDITOR_EMAILS і динамічне право SPILKA
            "access": {"director": config.settings.director_email, "finance_director": (fd or {}).get("email") or "",
                       "finance_director_name": (fd or {}).get("full_name") or "", "editors": sorted(editor_emails()),
                       "env_editors": sorted(e.lower() for e in config.settings.editor_emails),
                       "rights_at": (db.kv_get("spilka_rights") or {}).get("generated_at")},
            "staging": {"total": db.q1("SELECT COUNT(*) n FROM staging")["n"],
                        "unpushed": db.q1("SELECT COUNT(*) n FROM staging WHERE ff_journal_id IS NULL AND linked_to IS NULL")["n"]}}


# ------------------------------------------------------------------ вікі ППОС ОНЕУ (PPOSwiki)
# Зведені дані для вікі — лише захищеним каналом dcentralized link v1 (corp/wiki_link.py, POST /api/link/wiki).
from .wiki_link import router as _wiki_link_router  # noqa: E402

app.include_router(_wiki_link_router)

# ------------------------------------------------------------------ Телеграм-бот profBOT
# Витрати за місяцями, внески члена, списання підписки monobank — лише каналом link v1 (corp/bot_link.py, POST /api/link/bot).
from .bot_link import router as _bot_link_router  # noqa: E402

app.include_router(_bot_link_router)


# ------------------------------------------------------------------ дашборди
@app.get("/api/dashboard")
def dashboard(account: str | None = None, u: User = Depends(current_user)):
    return analytics.dashboard(account)


@app.get("/api/dashboard/month/{month}")
def dashboard_month(month: str, account: str | None = None, u: User = Depends(current_user)):
    if len(month) != 7:
        raise HTTPException(400, "Формат місяця YYYY-MM")
    es = ledger.entries()
    if account and account != "all":
        es = [e for e in es if e.account == account]
    return analytics.month_detail(month, account, es=es)


# ------------------------------------------------------------------ аналітика
def _plan_for(p: Period) -> dict | None:
    d = reports.best_doc("kosht", p)
    if not d:
        return None
    return {k: v.get("plan") for k, v in d["data"]["rows"].items() if v.get("plan") is not None}


@app.get("/api/analytics")
def analytics_view(period: str | None = None, u: User = Depends(current_user)):
    p = Period.parse(period) if period else zvit_period(date.today())[0]
    members = db.kv_get("members") or {}
    ind = analytics.indicators(p, _plan_for(p), members)
    es = ledger.entries()
    first = ledger.first_date(es)
    periods, cur = [], Period(1 if int(first[5:7]) <= 6 else 2, int(first[:4]))
    today_p = Period(1 if date.today().month <= 6 else 2, date.today().year)
    while (cur.year, cur.half) <= (today_p.year, today_p.half):
        f = analytics.period_facts(cur, es)
        periods.append({"period": cur.key, "label": cur.label, "income": f["income"], "expense": f["expense"],
                        "closing": f["closing"]})
        cur = cur.next()
    ind["history"] = periods
    ind["ai_status"] = ai.status()
    return ind


class AIReq(BaseModel):
    period: str | None = None
    force: bool = False


@app.post("/api/analytics/ai")
def analytics_ai(req: AIReq, u: User = Depends(current_user)):
    p = Period.parse(req.period) if req.period else zvit_period(date.today())[0]
    ind = analytics.indicators(p, _plan_for(p), db.kv_get("members") or {})
    return ai.analyze(ind, force=req.force)


@app.post("/api/ai/categories")
def ai_categories(u: User = Depends(current_user)):
    es = [e for e in ledger.entries() if e.article == "unallocated"][-40:]
    items = [{"ext_id": e.ext_id, "date": e.date, "amount": e.amount, "counterparty": e.counterparty,
              "description": e.description[:300]} for e in es]
    cats = A.INCOME_CATEGORIES + A.EXPENSE_CATEGORIES
    return {"suggestions": ai.suggest_categories(items, cats), "items": items}


# ------------------------------------------------------------------ звітність
@app.get("/api/reports")
def reports_list(u: User = Depends(current_user)):
    return {"documents": reports.list_docs(), "suggest": reports.suggested_periods(),
            "date_mode": db.kv_get("date_mode", "period"),
            "can_quarterly": u.role in ("director", "editor") or u.is_fd, "can_finance": can_finance(u)}


class GenReq(BaseModel):
    kind: str
    period: str | None = None
    conference: str | None = None
    new_version: bool = False
    on: str | None = None


@app.post("/api/reports/generate")
def reports_generate(req: GenReq, u: User = Depends(current_user)):
    if req.kind in reports.QUARTERLY:
        if not (u.role in ("director", "editor") or u.is_fd):
            raise HTTPException(403, "Недостатньо прав")
        try:
            d = reports.generate(req.kind, period_key=req.period, actor=u.email, force_new_version=req.new_version,
                                 on=date.fromisoformat(req.on) if req.on else None)
        except ValueError as e:
            raise HTTPException(400, str(e))
        try:
            render.render(d, u.email)
        except Exception as e:  # noqa: BLE001
            log.warning("render failed: %s", e)
        return {"documents": [reports.get_doc(d["id"])]}
    need_finance(u)
    if req.kind not in ("zvit", "kosht", "pair"):
        raise HTTPException(400, "kind: zvit | kosht | pair | compliance | bcp")
    on = date.fromisoformat(req.on) if req.on else date.today()
    kinds = ["kosht", "zvit"] if req.kind == "pair" else [req.kind]
    docs = []
    # спершу Звіт за минуле півріччя, далі Кошторис на наступне (щоб залишок узгодився)
    for k in sorted(kinds, key=lambda x: 0 if x == "zvit" else 1):
        d = reports.generate(k, on=on, period_key=req.period if req.kind != "pair" else None, actor=u.email,
                             conference=req.conference if k == "kosht" else None, force_new_version=req.new_version)
        try:
            render.render(d, u.email)
        except Exception as e:  # noqa: BLE001
            log.warning("render failed: %s", e)
        docs.append(reports.get_doc(d["id"]))
    return {"documents": docs}


@app.get("/api/reports/{doc_id}")
def report_get(doc_id: int, u: User = Depends(current_user)):
    d = reports.get_doc(doc_id)
    if not d:
        raise HTTPException(404, "Документ не знайдено")
    d["articles"] = [{"key": a.key, "code": a.code if d["kind"] == "zvit" else a.kosht_code, "title": a.title_kosht,
                      "side": a.side, "nsbo": a.nsbo} for a in A.ALL]
    d["audit"] = [dict(r) for r in db.q("SELECT ts, actor, action, details FROM audit WHERE object=? ORDER BY id DESC LIMIT 50", f"doc:{doc_id}")]
    d["quarterly"] = d["kind"] in reports.QUARTERLY
    d["can_edit"] = (u.role in ("director", "editor") or u.is_fd) if d["quarterly"] else can_finance(u)
    return d


class EditReq(BaseModel):
    changes: dict[str, Any]
    rerender: bool = True


@app.patch("/api/reports/{doc_id}")
def report_edit(doc_id: int, req: EditReq, u: User = Depends(current_user)):
    need_doc(u, doc_id)
    try:
        d = reports.edit(doc_id, req.changes, u.email)
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    if req.rerender:
        try:
            render.render(d, u.email)
        except Exception as e:  # noqa: BLE001
            log.warning("render: %s", e)
    return reports.get_doc(doc_id)


@app.post("/api/reports/{doc_id}/render")
def report_render(doc_id: int, u: User = Depends(current_user)):
    need_doc(u, doc_id)
    d = reports.get_doc(doc_id)
    if d["status"] in reports.LOCKED:
        raise HTTPException(409, "Документ на підписі/підписаний")
    files = render.render(d, u.email)
    if d["status"] == "draft":
        reports.set_status(doc_id, "generated", u.email)
    return {"files": files, "document": reports.get_doc(doc_id)}


@app.get("/api/reports/{doc_id}/files/{file_id}")
def report_file(doc_id: int, file_id: int, u: User = Depends(current_user)):
    r = db.q1("SELECT * FROM doc_files WHERE id=? AND doc_id=?", file_id, doc_id)
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404, "Файл не знайдено")
    media = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             "xls": "application/vnd.ms-excel", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "p7s": "application/pkcs7-signature"}.get(r["fmt"], "application/octet-stream")
    return FileResponse(r["path"], media_type=media, filename=r["filename"])


@app.get("/api/reports/{doc_id}/preview.png")
def report_preview(doc_id: int, page: int = 1, u: User = Depends(current_user)):
    r = db.q1("SELECT path FROM doc_files WHERE doc_id=? AND fmt='pdf' ORDER BY id DESC", doc_id)
    if not r:
        raise HTTPException(404, "Немає PDF")
    return Response(render.pdf_preview_png(Path(r["path"]), page), media_type="image/png")


@app.post("/api/reports/{doc_id}/upload")
async def report_upload(doc_id: int, file: UploadFile = File(...), u: User = Depends(current_user)):
    """Ручна заміна згенерованого файлу (якщо щось пішло не так)."""
    need_doc(u, doc_id)
    d = reports.get_doc(doc_id)
    if d["status"] in reports.LOCKED:
        raise HTTPException(409, "Документ на підписі/підписаний")
    content = await file.read()
    f = render.store_upload(doc_id, file.filename or "document", content, "manual", u.email)
    db.audit(u.email, "manual_file", f"doc:{doc_id}", {"file": f["filename"]})
    return {"file": f, "document": reports.get_doc(doc_id)}


class SignReq(BaseModel):
    doc_ids: list[int]
    method: str = "monokep"


@app.post("/api/reports/sign")
def reports_sign(req: SignReq, u: User = Depends(current_user)):
    need_doc(u, list(req.doc_ids))
    try:
        return signing.send_for_signing(req.doc_ids, req.method, u.email)
    except signing.SigningError as e:
        raise HTTPException(409, str(e))


@app.post("/api/reports/{doc_id}/signatures/check")
def reports_sign_check(doc_id: int, u: User = Depends(current_user)):
    return {"result": signing.poll(doc_id), "document": reports.get_doc(doc_id)}


@app.post("/api/reports/{doc_id}/signatures/upload")
async def reports_sign_upload(doc_id: int, role: str = Form(...), signer_name: str = Form(""), file: UploadFile = File(...),
                              u: User = Depends(current_user)):
    need_doc(u, doc_id)
    content = await file.read()
    try:
        signing.upload_signed(doc_id, role, file.filename or "signed", content, u.email, signer_name)
    except signing.SigningError as e:
        raise HTTPException(400, str(e))
    return reports.get_doc(doc_id)


@app.post("/api/reports/{doc_id}/approve-paper")
async def reports_approve_paper(doc_id: int, note: str = Form(""), file: UploadFile | None = File(None),
                                u: User = Depends(current_user)):
    """Затвердити документ, підписаний на папері (напр. Кошторис минулого періоду, введений вручну)."""
    need(u, "director")
    d = reports.get_doc(doc_id)
    if not d:
        raise HTTPException(404, "Документ не знайдено")
    path = None
    if file is not None:
        f = render.store_upload(doc_id, file.filename or "scan.pdf", await file.read(), "signed", u.email)
        path = db.q1("SELECT path FROM doc_files WHERE id=?", f["id"])["path"]
    db.ex("UPDATE signatures SET status='canceled', updated_at=? WHERE doc_id=? AND status='pending'", db.now_iso(), doc_id)
    for role in signing.ROLES:
        db.ex("INSERT INTO signatures(doc_id,role,method,status,signature_path,signer_name,signed_at,created_at,updated_at,raw) "
              "VALUES(?,?,?,?,?,?,?,?,?,?)", doc_id, role, "paper", "signed", path,
              d["data"].get("signers", {}).get(role, {}).get("name", ""), db.now_iso(), db.now_iso(), db.now_iso(),
              json.dumps({"note": note}, ensure_ascii=False))
    reports.set_status(doc_id, "signed", u.email)
    db.audit(u.email, "approved_paper", f"doc:{doc_id}", {"note": note})
    reports._propagate(d["kind"], Period(d["half"], d["year"]), u.email)
    return reports.get_doc(doc_id)


@app.post("/api/reports/{doc_id}/cancel-signing")
def reports_cancel(doc_id: int, u: User = Depends(current_user)):
    need(u, "director")
    signing.cancel(doc_id, u.email)
    return reports.get_doc(doc_id)


@app.post("/api/reports/{doc_id}/new-version")
def reports_new_version(doc_id: int, u: User = Depends(current_user)):
    need_doc(u, doc_id)
    return reports.new_version(doc_id, u.email)


@app.post("/api/reports/{doc_id}/void")
def reports_void(doc_id: int, u: User = Depends(current_user)):
    need(u, "director")
    d = reports.get_doc(doc_id)
    if d["status"] in ("signed", "archived"):
        raise HTTPException(409, "Підписаний документ не можна анулювати — створіть нову редакцію")
    reports.set_status(doc_id, "void", u.email)
    return {"ok": True}


@app.get("/api/archive")
def archive(u: User = Depends(current_user)):
    docs = [d for d in reports.list_docs() if d["status"] in ("signed", "archived")]
    for d in docs:
        d["files"] = [dict(f) for f in db.q("SELECT id, fmt, role, filename, created_at FROM doc_files WHERE doc_id=? ORDER BY id", d["id"])]
        d["signatures"] = [dict(s) for s in db.q("SELECT role, method, status, signer_name, signed_at FROM signatures WHERE doc_id=? AND status='signed'", d["id"])]
    return {"documents": docs, "can_finance": can_finance(u)}


@app.post("/api/archive/upload")
async def archive_upload(kind: str = Form(...), period: str = Form(...), note: str = Form(""),
                         file: UploadFile = File(...), u: User = Depends(current_user)):
    """Додати до архіву вже затверджений і підписаний документ (напр. за минулі роки)."""
    need_finance(u)
    if kind not in ("zvit", "kosht"):
        raise HTTPException(400, "kind: zvit | kosht")
    p = Period.parse(period)
    data = {"kind": kind, "period": p.key, "half": p.half, "year": p.year, "label": p.label, "legacy": True, "note": note,
            "rows": {}, "opening": {}, "closing": {}, "totals": {}, "checks": [], "warnings": []}
    v = (db.q1("SELECT MAX(version) v FROM documents WHERE kind=? AND half=? AND year=?", kind, p.half, p.year)["v"] or 0) + 1
    doc_id = db.ex("INSERT INTO documents(kind,half,year,version,status,data,overrides,created_at,updated_at,created_by,updated_by,legacy) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,1)", kind, p.half, p.year, v, "archived", json.dumps(data, ensure_ascii=False), "{}",
                   db.now_iso(), db.now_iso(), u.email, u.email)
    render.store_upload(doc_id, file.filename or "archive", await file.read(), "legacy", u.email)
    db.audit(u.email, "archive_upload", f"doc:{doc_id}", {"note": note})
    return reports.get_doc(doc_id)


# ------------------------------------------------------------------ інвентар
def _inv(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except inventory.InventoryError as e:
        raise HTTPException(400, str(e))


@app.get("/api/inventory")
def inventory_get(u: User = Depends(current_user)):
    return inventory.journal()


@app.get("/api/inventory/items/{item_id}")
def inventory_item(item_id: int, u: User = Depends(current_user)):
    return _inv(inventory.get_item, item_id)


@app.post("/api/inventory/items")
def inventory_add(body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    source = "manual"
    if body.get("source_ext_id"):
        source = "bank:" + str(body["source_ext_id"])
    return _inv(inventory.add_item, body, u.email, source)


@app.patch("/api/inventory/items/{item_id}")
def inventory_edit(item_id: int, body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    return _inv(inventory.update_item, item_id, body, u.email)


@app.post("/api/inventory/bulk")
def inventory_bulk(body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    n = _inv(inventory.bulk_update, body.get("changes") or {}, u.email)
    return {"updated": n, "journal": inventory.journal()}


@app.post("/api/inventory/items/{item_id}/writeoff")
def inventory_writeoff(item_id: int, body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    return _inv(inventory.write_off, item_id, body.get("date") or "", body.get("basis") or "", u.email)


@app.post("/api/inventory/items/{item_id}/restore")
def inventory_restore(item_id: int, u: User = Depends(current_user)):
    need(u, "director")
    return _inv(inventory.restore, item_id, u.email)


@app.post("/api/inventory/items/{item_id}/move")
def inventory_move(item_id: int, body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    _inv(inventory.move, item_id, int(body.get("direction") or 1), u.email)
    return {"ok": True}


@app.delete("/api/inventory/items/{item_id}")
def inventory_delete(item_id: int, u: User = Depends(current_user)):
    need(u, "director")
    _inv(inventory.delete_item, item_id, u.email)
    return {"ok": True}


@app.put("/api/inventory/meta")
def inventory_meta(body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    return _inv(inventory.set_meta, body, u.email)


@app.post("/api/inventory/groups")
def inventory_group_add(body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    return _inv(inventory.add_group, body.get("name") or "", body.get("code"), u.email)


@app.patch("/api/inventory/groups/{gid}")
def inventory_group_edit(gid: int, body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    return _inv(inventory.update_group, gid, body, u.email)


@app.delete("/api/inventory/groups/{gid}")
def inventory_group_delete(gid: int, u: User = Depends(current_user)):
    need(u, "director")
    _inv(inventory.delete_group, gid, u.email)
    return {"ok": True}


@app.get("/api/inventory/suggestions")
def inventory_suggestions(u: User = Depends(current_user)):
    return {"suggestions": inventory.suggestions()}


@app.post("/api/inventory/suggestions/dismiss")
def inventory_dismiss(body: dict, u: User = Depends(current_user)):
    need(u, "director", "editor")
    ext_id = str(body.get("ext_id") or "").strip()
    if not ext_id:
        raise HTTPException(400, "Не вказано операцію")
    inventory.dismiss(ext_id, u.email)
    return {"ok": True}


@app.get("/api/inventory/export/{fmt}")
def inventory_export(fmt: str, u: User = Depends(current_user)):
    path = _inv(inventory.export, fmt)
    media = "application/pdf" if fmt == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return FileResponse(path, media_type=media, filename=path.name)


@app.get("/api/inventory/preview.png")
def inventory_preview(page: int = 1, u: User = Depends(current_user)):
    path = _inv(inventory.export, "pdf")
    return Response(render.pdf_preview_png(path, page, dpi=80), media_type="image/png")


@app.post("/api/inventory/import")
async def inventory_import(replace: str = Form("0"), file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, "director")
    import tempfile as _tf
    with _tf.NamedTemporaryFile(suffix=".xlsx", delete=False) as t:
        t.write(await file.read())
    return _inv(inventory.import_xlsx, Path(t.name), u.email, replace == "1")


@app.post("/api/inventory/template")
async def inventory_template(file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, "director")
    _inv(inventory.save_template, await file.read())
    return {"ok": True}


# ------------------------------------------------------------------ організація і підписанти
@app.get("/api/org")
def org_get(u: User = Depends(current_user)):
    snaps = [dict(r) for r in db.q("SELECT ts, source, changed FROM edr_snapshots ORDER BY id DESC LIMIT 10")]
    fd = org.finance_director()
    return {"org": org.current(), "snapshots": snaps, "error": db.kv_get("org_registry_error"),
            "finance_director": fd, "finance_director_display": org.format_name(fd.get("full_name", "")) if fd else ""}


@app.post("/api/org/refresh")
def org_refresh(u: User = Depends(current_user)):
    return org.refresh(u.email)


@app.put("/api/org/manual")
def org_manual(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    allowed = {k: str(v or "").strip() for k, v in body.items() if k in ("director_name", "address", "phone", "iban", "bank", "name_short_doc")}
    db.kv_set("org_manual", allowed)
    db.audit(u.email, "org_manual", "org", allowed)
    return org.current()


@app.put("/api/signers/finance-director")
def fd_set(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    try:
        return org.set_finance_director(body, u.email)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ синхронізація
@app.get("/api/sync")
def sync_status(u: User = Depends(current_user)):
    return {"runs": sync.last_runs(), "mono": db.kv_get("mono_last_sync"), "next": sync.next_mono_sync(),
            "oschad": db.kv_get("oschad_import"), "account": db.kv_get("mono_account"),
            "opening": db.kv_get("mono_opening_balance"), "balance_diff": db.kv_get("mono_balance_diff")}


@app.post("/api/sync/mono")
def sync_mono(u: User = Depends(current_user)):
    need(u, "director", "editor")
    _bg(sync.sync_mono, "manual")
    return {"status": "started"}


@app.post("/api/sync/oschad")
def sync_oschad(u: User = Depends(current_user)):
    need(u, "director", "editor")
    res = sync.import_oschad(trigger="manual")
    _bg(_push_and_mirror)
    return res


def _push_and_mirror() -> dict:
    try:
        res = sync.push_to_firefly()
        n = sync.refresh_mirror()
        return {**res, "mirror": n}
    except ff.FireflyError as e:
        log.warning("push: %s", e)
        return {"error": str(e)}


@app.post("/api/sync/firefly")
def sync_firefly(u: User = Depends(current_user)):
    return _push_and_mirror()


class TokenReq(BaseModel):
    token: str


@app.post("/api/firefly/token")
def firefly_token(req: TokenReq, u: User = Depends(current_user)):
    need(u, "director", "editor")
    if len(req.token) < 40:
        raise HTTPException(400, "Схоже, це не Personal Access Token VNESOK")
    client = ff.FireflyClient(token=req.token)
    try:
        info = client.ping()
    except ff.FireflyError as e:
        raise HTTPException(400, f"VNESOK не прийняв токен: {e}")
    db.kv_set("firefly_token", req.token)
    ff.set_client(None)
    db.audit(u.email, "firefly_token", "firefly", {"user": info.get("user")})
    _bg(_push_and_mirror)
    return {"ok": True, "firefly": info}


# ------------------------------------------------------------------ правила і налаштування
@app.get("/api/rules")
def rules_get(u: User = Depends(current_user)):
    return {"rules": load_rules(), "default": DEFAULT_RULES, "category_map": ledger.category_map(),
            "categories": {"income": A.INCOME_CATEGORIES, "expense": A.EXPENSE_CATEGORIES,
                           "special": [A.CATEGORY_UNALLOCATED, A.CATEGORY_ERRONEOUS]},
            "articles": [{"key": a.key, "code": a.code, "title": a.title_kosht, "side": a.side} for a in A.ALL]}


@app.put("/api/rules")
def rules_put(body: dict, u: User = Depends(current_user)):
    need(u, "director")
    import re as _re
    rules = body.get("rules")
    if rules is not None:
        if not isinstance(rules, list):
            raise HTTPException(400, "rules має бути списком")
        for r in rules:
            for k in ("text", "cp_code"):
                if k in r:
                    try:
                        _re.compile(r[k])
                    except _re.error as e:
                        raise HTTPException(400, f"Правило {r.get('id')}: помилка регулярного виразу {k}: {e}")
        db.kv_set("categorization_rules", rules)
    if "category_map" in body:
        db.kv_set("category_map", body["category_map"])
    db.audit(u.email, "rules", "rules", {"count": len(rules or [])})
    return rules_get(u)


@app.post("/api/rules/recategorize")
def rules_recat(u: User = Depends(current_user)):
    need(u, "director")
    n = sync.recategorize_staging(only_unpushed=True)
    return {"changed_unpushed": n, "note": "Операції, вже записані у VNESOK, змінюйте там (масове редагування або правила Firefly)."}


@app.get("/api/settings")
def settings_get(u: User = Depends(current_user)):
    return {"members": db.kv_get("members") or {}, "members_working": db.kv_get("members_working", 0),
            "dues_distribution": db.kv_get("dues_distribution") or {}, "date_mode": db.kv_get("date_mode", "period"),
            "can_finance": can_finance(u)}


@app.put("/api/settings")
def settings_put(body: dict, u: User = Depends(current_user)):
    need_finance(u)                 # параметри Звіту: кількість членів, розподіл внесків, дати
    for k in ("members", "members_working", "dues_distribution", "date_mode"):
        if k in body:
            db.kv_set(k, body[k])
    db.audit(u.email, "settings", "settings", body)
    return settings_get(u)


@app.post("/api/templates/{kind}")
async def template_upload(kind: str, file: UploadFile = File(...), u: User = Depends(current_user)):
    need(u, "director")
    if kind not in ("zvit", "kosht"):
        raise HTTPException(400, "kind: zvit | kosht")
    name = "zvit.xls" if kind == "zvit" else "kosht.docx"
    content = await file.read()
    if kind == "zvit" and (file.filename or "").lower().endswith(".xlsx"):
        name = "zvit.xlsx"
    dst = config.settings.data_dir / "templates" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(content)
    db.audit(u.email, "template", kind, {"file": file.filename})
    return {"ok": True, "path": str(dst)}


# ------------------------------------------------------------------ monoКЕП
@app.get("/api/monokep")
def monokep_get(u: User = Depends(current_user)):
    return signing.monokep_status()


@app.post("/api/monokep/keygen")
def monokep_keygen(u: User = Depends(current_user)):
    need(u, "director")
    try:
        return signing.generate_key()
    except signing.SigningError as e:
        raise HTTPException(409, str(e))


@app.post("/api/monokep/register")
async def monokep_register(name: str = Form(...), description: str = Form(""), contactPerson: str = Form(...),
                           phone: str = Form(...), email: str = Form(...), logo: UploadFile | None = File(None),
                           u: User = Depends(current_user)):
    need(u, "director")
    try:
        return signing.monokep_register({"name": name, "description": description, "contactPerson": contactPerson,
                                         "phone": phone, "email": email}, await logo.read() if logo else None, u.email)
    except signing.SigningError as e:
        raise HTTPException(400, str(e))


@app.post("/api/monokep/check")
def monokep_check(u: User = Depends(current_user)):
    try:
        return signing.monokep_check_registration()
    except signing.SigningError as e:
        raise HTTPException(400, str(e))


@app.post("/api/monokep/callback")
async def monokep_callback(request: Request, u: User = Depends(current_user)):
    # monobank лише сповіщає про зміну — актуальний стан беремо запитом status
    _bg(signing.poll)
    return {"ok": True}


@app.get("/api/qr")
def qr_svg(text: str, u: User = Depends(current_user)):
    import io
    import qrcode
    import qrcode.image.svg
    if len(text) > 1500:
        raise HTTPException(400, "Задовгий текст")
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/api/audit")
def audit_list(u: User = Depends(current_user)):
    return [dict(r) for r in db.q("SELECT * FROM audit ORDER BY id DESC LIMIT 200")]


@app.exception_handler(ff.FireflyError)
async def ff_error(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=502)


# ------------------------------------------------------------------ фонові задачі
def startup_tasks() -> None:
    try:
        inventory.import_initial()
    except Exception as e:  # noqa: BLE001
        log.warning("inventory import: %s", e)
    try:
        if not db.kv_get("oschad_import") and (config.settings.import_dir / "oschad").exists():
            sync.import_oschad(trigger="startup")
    except Exception as e:  # noqa: BLE001
        log.warning("oschad import: %s", e)
    try:
        if db.kv_get("firefly_token") or config.settings.firefly_token or config.settings.firefly_url == "fake":
            _push_and_mirror()
    except Exception as e:  # noqa: BLE001
        log.warning("push: %s", e)


def scheduler_loop() -> None:
    tick = 0
    while True:
        try:
            if config.settings.mono_token and sync.mono_due():
                sync.sync_mono("schedule")
            if org.due():
                org.refresh("schedule")
            if db.q1("SELECT 1 FROM signatures WHERE status='pending' AND method='monokep'"):
                signing.poll()
            if link.due():
                try:
                    link.sync("schedule")
                except Exception as e:  # noqa: BLE001
                    log.warning("SPILKA: %s", e)
            if expel.due():
                expel.run("schedule")
            notify.flush()
            if tick % 4 == 0 and (db.kv_get("firefly_token") or config.settings.firefly_token):
                unpushed = db.q1("SELECT COUNT(*) n FROM staging WHERE ff_journal_id IS NULL AND linked_to IS NULL")["n"]
                if unpushed:
                    sync.push_to_firefly()
                sync.refresh_mirror()
        except Exception as e:  # noqa: BLE001
            log.warning("scheduler: %s", e)
        tick += 1
        time.sleep(15 * 60)


@app.on_event("startup")
def _on_startup() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config.settings.files_dir.mkdir(parents=True, exist_ok=True)
    db.connect()
    _bg(startup_tasks)
    if config.settings.scheduler_enabled:
        _bg(scheduler_loop)


# ------------------------------------------------------------------ ризик-аналітика
def _risk_err(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/risk")
def risk_registry(u: User = Depends(current_user)):
    reg = risks.registry()
    reg["can_edit"] = _can_risk(u)
    reg["compliance_since"] = risks.compliance_since()
    reg["is_fd"] = u.is_fd
    return reg


@app.get("/api/risk/items/{rid}")
def risk_get(rid: int, u: User = Depends(current_user)):
    return _risk_err(risks.get_risk, rid)


@app.post("/api/risk/items")
def risk_create(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.create_manual, body, u.email)


@app.patch("/api/risk/items/{rid}")
def risk_update(rid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.update_risk, rid, body, u.email)


@app.delete("/api/risk/items/{rid}")
def risk_delete(rid: int, u: User = Depends(current_user)):
    need_risk(u)
    _risk_err(risks.delete_manual, rid, u.email)
    return {"ok": True}


@app.get("/api/risk/data")
def risk_data(u: User = Depends(current_user)):
    return {"moves": risks.moves_table(), "positions": risks.positions(), "staff": risks.staff(),
            "bureaus": risks.bureaus(False), "dues": risks.dues_base(), "can_edit": _can_risk(u),
            "members_count": (db.q1("SELECT COUNT(*) n FROM members")["n"]),
            "members_active": (db.q1("SELECT COUNT(*) n FROM members WHERE left_on IS NULL")["n"]),
            "spilka": {k: v for k, v in link.status().items() if k in ("configured", "at", "ok", "error", "received", "members", "active")}}


@app.post("/api/risk/bureaus")
def risk_bureau_add(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_bureau, body, u.email)


@app.patch("/api/risk/bureaus/{bid}")
def risk_bureau_update(bid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_bureau, body, u.email, bid)


class MovesReq(BaseModel):
    bureau_id: int
    quarter: str
    values: dict[str, Any]


@app.put("/api/risk/moves")
def risk_moves(req: MovesReq, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.set_moves, req.bureau_id, req.quarter, req.values, u.email)


@app.post("/api/risk/positions")
def risk_position_add(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_position, body, u.email)


@app.patch("/api/risk/positions/{pid}")
def risk_position_update(pid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_position, body, u.email, pid)


@app.delete("/api/risk/positions/{pid}")
def risk_position_delete(pid: int, u: User = Depends(current_user)):
    need_risk(u)
    risks.delete_position(pid, u.email)
    return {"ok": True}


@app.post("/api/risk/staff")
def risk_staff_add(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_staff, body, u.email)


@app.patch("/api/risk/staff/{sid}")
def risk_staff_update(sid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_staff, body, u.email, sid)


@app.delete("/api/risk/staff/{sid}")
def risk_staff_delete(sid: int, u: User = Depends(current_user)):
    need_risk(u)
    risks.delete_staff(sid, u.email)
    return {"ok": True}


@app.post("/api/risk/registry/import")
async def risk_registry_import(file: UploadFile = File(...), replace: str = Form("1"), u: User = Depends(current_user)):
    need_risk(u)
    suffix = Path(file.filename or "reg.xlsx").suffix.lower()
    if suffix not in (".xlsx", ".csv", ".txt"):
        raise HTTPException(400, "Підтримуються файли .xlsx і .csv")
    tmp = config.settings.data_dir / "tmp" / f"registry_{int(time.time())}{suffix}"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(await file.read())
    try:
        return _risk_err(risks.import_registry, tmp, u.email, replace in ("1", "true", "on"))
    finally:
        tmp.unlink(missing_ok=True)


@app.get("/api/risk/registry/template")
def risk_registry_template(u: User = Depends(current_user)):
    out = risks.registry_template(config.settings.data_dir / "tmp" / "Reiestr_chleniv_shablon.xlsx")
    return FileResponse(out, filename="Реєстр членів — шаблон.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/risk/members")
def risk_members(u: User = Depends(current_user)):
    need_risk(u)   # персональні дані членів — лише Голові й Головному бухгалтеру
    return {"members": risks.members_list()}


@app.get("/api/risk/compliance")
def risk_compliance(u: User = Depends(current_user)):
    return {"events": risks.events(), "items": risks.compliance_items(), "since": risks.compliance_since(),
            "groups": risks.GROUP_LABELS, "can_edit": _can_risk(u)}


@app.patch("/api/risk/compliance/events/{eid}")
def risk_event(eid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.set_event, eid, body, u.email)


@app.post("/api/risk/compliance/items")
def risk_item_add(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_item, body, u.email)


@app.patch("/api/risk/compliance/items/{iid}")
def risk_item_update(iid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(risks.save_item, body, u.email, iid)


@app.delete("/api/risk/compliance/items/{iid}")
def risk_item_delete(iid: int, u: User = Depends(current_user)):
    need_risk(u)
    _risk_err(risks.delete_item, iid, u.email)
    return {"ok": True}


@app.put("/api/risk/settings")
def risk_settings(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    if body.get("compliance_since"):
        _risk_err(risks.set_compliance_since, body.pop("compliance_since"), u.email)
    return _risk_err(risks.set_settings, body, u.email)


# ------------------------------------------------------------------ члени та внески, справи про виключення
@app.get("/api/risk/dues")
def risk_dues(u: User = Depends(current_user)):
    need_risk(u)   # ПІБ і борги — лише Голові й Головному бухгалтеру
    r = dues.compute()
    open_cases = {c["member_id"]: c for c in expel.cases() if c["open"]}
    rows = []
    for m in risks.members_list():
        if m.get("left_on") or (m.get("status") and m["status"] != "member"):
            continue
        d = r["members"].get(m["id"]) or {}
        c = open_cases.get(m["id"])
        rows.append({"id": m["id"], "full_name": m["full_name"], "bureau_id": m["bureau_id"], "bureau": m.get("bureau_code") or m.get("bureau"),
                     "course": m.get("course"), "grp": m.get("grp"), "joined_on": m.get("joined_on"), "source": m.get("source"),
                     "position": m.get("position"), "pay_note": m.get("pay_note"),
                     **{k: d.get(k) for k in ("method", "method_set", "method_hint", "paid_until", "debt_months", "debt_list", "debt_amount", "reliable",
                                              "category", "last_payment", "payments", "start")},
                     "case": {"id": c["id"], "status": c["status"], "status_label": c["status_label"]} if c else None})
    return {"members": rows, "totals": r["totals"], "by_bureau": r["by_bureau"], "as_of": r["as_of"], "eval_month": r["eval_month"],
            "eval_label": r["eval_label"], "stale": r["stale"], "fee": r["fee"], "since": r["since"], "settings": r["settings"],
            "unmatched": r["unmatched"][:200], "ambiguous": r["ambiguous"][:200], "stipend_months": r["stipend_months"][-12:],
            "acquiring": r.get("acquiring", [])[:20],
            "methods": dues.METHODS, "bureaus": risks.bureaus(False)}


@app.put("/api/risk/dues/settings")
def risk_dues_settings(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(dues.set_settings, body, u.email)


@app.put("/api/risk/dues/members/{mid}/method")
def risk_dues_method(mid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    _risk_err(dues.set_method, mid, str(body.get("method") or "auto"), body.get("note"), u.email)
    return {"ok": True}


@app.post("/api/risk/dues/assign")
def risk_dues_assign(body: dict, u: User = Depends(current_user)):
    need_risk(u)
    ext = str(body.get("ext_id") or "")
    if not ext:
        raise HTTPException(400, "Не вказано платіж")
    if body.get("clear"):
        dues.unassign(ext, u.email)
    else:
        mid = body.get("member_id")
        _risk_err(dues.assign, ext, int(mid) if mid not in (None, "", 0, "0") else None, u.email)
    return {"ok": True}


@app.get("/api/risk/expel")
def risk_expel(u: User = Depends(current_user)):
    need_risk(u)
    return {"cases": expel.cases(), "last_run": db.kv_get("expel_last_run"), "recipients": config.settings.expel_emails,
            "mail": mailer_configured(), "notify": notify.status(), "ai_local": ai.is_local(), "ai": ai.status(),
            "statuses": expel.STATUS}


def mailer_configured() -> bool:
    from . import mailer
    return mailer.configured()


@app.post("/api/risk/expel/run")
def risk_expel_run(u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(expel.run, u.email)


@app.post("/api/risk/expel/release")
def risk_expel_release(u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(expel.release_held, u.email)


@app.post("/api/risk/expel/{cid}/send")
def risk_expel_send(cid: int, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(expel.send, cid, u.email)


@app.post("/api/risk/expel/{cid}/regenerate")
def risk_expel_regen(cid: int, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(expel.regenerate, cid, u.email)


@app.put("/api/risk/expel/{cid}/status")
def risk_expel_status(cid: int, body: dict, u: User = Depends(current_user)):
    need_risk(u)
    return _risk_err(expel.set_status, cid, str(body.get("status") or ""), body.get("note"), u.email)


@app.get("/api/risk/expel/{cid}/files/{idx}")
def risk_expel_file(cid: int, idx: int, u: User = Depends(current_user)):
    need_risk(u)
    p = _risk_err(expel.file_path, cid, idx)
    if not p.exists():
        raise HTTPException(404, "Файл не знайдено")
    media = "application/pdf" if p.suffix == ".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(p, media_type=media, filename=p.name)


# ------------------------------------------------------------------ зв'язок із SPILKA, шифрування, Strike
@app.get("/api/link/status")
def link_status(u: User = Depends(current_user)):
    need_risk(u)
    return {"spilka": link.status(), "vault": vault.status(db.connect()), "strike": notify.status()}


@app.post("/api/link/sync")
def link_sync_now(u: User = Depends(current_user)):
    need_risk(u)
    try:
        res = link.sync(u.email)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e))
    try:
        expel.run(u.email)
    except Exception as e:  # noqa: BLE001
        log.warning("expel: %s", e)
    return res


@app.post("/api/link/strike/flush")
def link_strike_flush(body: dict | None = None, u: User = Depends(current_user)):
    need_risk(u)
    if (body or {}).get("retry"):
        notify.retry_failed()
    return notify.flush()


@app.post("/api/link/vault/rewrap")
def link_vault_rewrap(u: User = Depends(current_user)):
    need(u, "director")
    n = vault.migrate(db.connect())
    db.audit(u.email, "vault_rewrap", "members", {"records": n})
    return {"rewrapped": n}
