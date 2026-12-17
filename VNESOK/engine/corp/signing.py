"""Підписання Звіту/Кошторису Головою і Головним бухгалтером.

Для архіву приймається лише підписаний PDF у форматі PAdES-B-LTA (ДСТУ EN 319 142-1, «е-підпис для тривалого
(архівного) зберігання»): підпис усередині PDF, позначка часу, дані для перевірки (DSS) і архівна позначка часу
документа. Перевірка — kep.pades() (та сама, що й у SPILKA): рівень B-LTA, саме той PDF, що надіслано на підпис
(kep.based_on), КЕП саме тієї посадової особи (прізвище або РНОКПП).

1) monoКЕП через Corporate Open API monobank (ВИМКНЕНО — MONOKEP_API_ENABLED): API підписує геш документа
   і повертає CAdES-підпис окремим файлом, тобто не PAdES-B-LTA; вмикати, лише якщо monobank додасть PAdES-B-LTA (якщо ППОС ОНЕУ зареєстровано як
   провайдера і є ECDSA-ключ secp256k1):
     POST https://api.monobank.ua/personal/signature/create
       {documents:[{name, hash(HEX, ДСТУ 7564 «Купина-256»), hashType:"Dstu256", type:"pdf"}], oneSigner:false}
       → {requestId, deeplink}; підписанти відкривають deeplink у застосунку monobank
     GET  /personal/signature/status?requestId=… → статус і дані підписантів (підпис base64)
     DELETE /personal/signature/cancel?requestId=…
   Заголовки: X-Key-Id (SHA1 від некомпресованого публічного ключа), X-Time, X-Sign =
   base64(DER ECDSA(SHA256(X-Time + X-Request-Id/X-Permissions + шлях))).
   Запит дійсний 72 години.
2) Основний режим: PDF надсилається на e-mail і в Strike, посадова особа підписує його на czo.gov.ua/sign або
   id.gov.ua/sign (формат PAdES, тип «PAdES-B-LTA») і завантажує підписаний PDF у «Звітність». Другий підписант
   може підписати вже підписаний першим PDF — тоді в архіві один файл з обома підписами.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from pathlib import Path

import httpx

from . import config, db, mailer, org, reports

log = logging.getLogger("corp.signing")
ROLES = {"director": "Голова", "finance_director": "Головний бухгалтер"}
REQUIRED_LEVEL = "B-LTA"
MONOKEP_API_ENABLED = False
PADES_HELP = ("Потрібен підписаний PDF у форматі PAdES-B-LTA: відкрийте czo.gov.ua/sign (або id.gov.ua/sign), "
              "оберіть ключ, завантажте PDF, що надійшов на підпис, оберіть формат PAdES і тип "
              "«PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання» та завантажте отриманий PDF. Файли .p7s/.asice і PDF без архівної позначки часу не приймаються.")
MONOKEP_OFF = ("monoКЕП через API monobank підписує геш документа й повертає окремий CAdES-підпис — це не PAdES-B-LTA, "
               "тож для архіву він не підходить. Надішліть документ «На підпис (PAdES-B-LTA)»: посадові особи "
               "підпишуть PDF на czo.gov.ua/sign або id.gov.ua/sign.")


class SigningError(RuntimeError):
    pass


# ------------------------------------------------------------------ ключі monoКЕП
def _load_key():
    from cryptography.hazmat.primitives import serialization
    p = config.settings.monokep_private_key_path
    if not p.exists():
        return None
    return serialization.load_pem_private_key(p.read_bytes(), password=None)


def key_id(priv) -> str:
    from cryptography.hazmat.primitives import serialization
    raw = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return hashlib.sha1(raw).hexdigest()


def generate_key() -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    p = config.settings.monokep_private_key_path
    if p.exists():
        raise SigningError("Ключ уже існує — видаліть його вручну, якщо справді потрібен новий.")
    priv = ec.generate_private_key(ec.SECP256K1())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                     serialization.NoEncryption()))
    p.chmod(0o600)
    return {"key_id": key_id(priv), "public_pem": public_pem(priv)}


def public_pem(priv=None) -> str:
    from cryptography.hazmat.primitives import serialization
    priv = priv or _load_key()
    return priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _sign_headers(path: str, actor: str = "") -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = _load_key()
    if priv is None:
        raise SigningError("Немає ключа monoКЕП (MONOKEP_PRIVATE_KEY).")
    ts = str(int(time.time()))
    sig = priv.sign((ts + actor + path).encode(), ec.ECDSA(hashes.SHA256()))
    return {"X-Key-Id": key_id(priv), "X-Time": ts, "X-Sign": base64.b64encode(sig).decode(), "Content-Type": "application/json"}


def _api(method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    headers = _sign_headers(path)
    r = httpx.request(method, config.settings.monokep_api_url + path, params=params, json=body, headers=headers, timeout=60)
    if r.status_code >= 400:
        raise SigningError(f"monobank {path}: {r.status_code} {r.text[:400]}")
    return r.json() if r.content else {}


def monokep_status() -> dict:
    priv = _load_key()
    reg = db.kv_get("monokep_registration") or {}
    return {"has_key": priv is not None, "key_id": key_id(priv) if priv else None, "registration": reg,
            "ready": bool(priv is not None and reg.get("status") in ("Approved", "approved", "Active", "active")),
            "public_pem": public_pem(priv) if priv else None}


def monokep_register(info: dict, logo: bytes | None, actor: str) -> dict:
    priv = _load_key()
    if priv is None:
        raise SigningError("Спершу згенеруйте ключ.")
    body = {"pubkey": base64.b64encode(public_pem(priv).encode()).decode(), "name": info.get("name") or "ППОС ОНЕУ",
            "description": info.get("description") or "Підписання фінансової звітності ППОС ОНЕУ через monoКЕП",
            "contactPerson": info.get("contactPerson") or "", "phone": info.get("phone") or "", "email": info.get("email") or "",
            "logo": base64.b64encode(logo or b"").decode()}
    res = _api("POST", "/personal/auth/registration", body=body)
    db.kv_set("monokep_registration", {"status": res.get("status"), "at": db.now_iso(), "by": actor})
    return res


def monokep_check_registration() -> dict:
    priv = _load_key()
    body = {"pubkey": base64.b64encode(public_pem(priv).encode()).decode()}
    res = _api("POST", "/personal/auth/registration/status", body=body)
    reg = db.kv_get("monokep_registration") or {}
    reg.update({"status": res.get("status"), "keyId": res.get("keyId"), "checked_at": db.now_iso()})
    db.kv_set("monokep_registration", reg)
    return reg


# ------------------------------------------------------------------ відправка на підпис
def _pdf_files(doc: dict) -> list[dict]:
    files = [f for f in doc["files"] if f["fmt"] == "pdf" and f["role"] in ("generated", "manual")]
    if not files:
        raise SigningError("Спершу сформуйте файли документа (PDF).")
    return [files[-1]]


def send_for_signing(doc_ids: list[int], method: str, actor: str) -> dict:
    docs = [reports.get_doc(i) for i in doc_ids]
    if any(d is None for d in docs):
        raise SigningError("Документ не знайдено")
    for d in docs:
        if d["status"] in ("signing", "partially_signed", "signed"):
            raise SigningError(f"{reports.KINDS[d['kind']]} уже на підписі або підписаний")
        errors = [c for c in d["data"].get("checks", []) if not c["ok"] and c["level"] == "error"]
        if errors:
            raise SigningError(f"{reports.KINDS[d['kind']]}: виправте помилки перед підписанням — " + "; ".join(c["name"] for c in errors))
    fd = org.finance_director()
    recipients = {"director": org.director_email(), "finance_director": fd.get("email", "")}
    result = {"method": method, "documents": []}
    if method == "monokep" and not MONOKEP_API_ENABLED:
        raise SigningError(MONOKEP_OFF)
    if method == "monokep":
        st = monokep_status()
        if not st["has_key"]:
            raise SigningError("monoКЕП не підключено: згенеруйте ключ і подайте заявку на реєстрацію (вкладка «Підписанти»).")
        documents = []
        for d in docs:
            f = _pdf_files(d)[0]
            documents.append({"name": f["filename"], "hash": f["kupyna"], "hashType": "Dstu256", "type": "pdf"})
        callback = None
        if config.settings.public_url.startswith("https://"):
            callback = config.settings.public_url.rstrip("/") + "/corp-callback/monokep"
        body = {"documents": documents, "oneSigner": False}
        if callback:
            body["callbackUrl"] = callback
        res = _api("POST", "/personal/signature/create", body=body)
        req_id, link = res.get("requestId"), res.get("deeplink")
        for d in docs:
            for role in ROLES:
                db.ex("INSERT INTO signatures(doc_id,role,method,status,request_id,deeplink,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                      d["id"], role, "monokep", "pending", req_id, link, db.now_iso(), db.now_iso())
            reports.set_status(d["id"], "signing", actor)
        result.update({"request_id": req_id, "deeplink": link})
        body_txt = ("Вітаємо!\n\nНа підпис через monoКЕП надіслано документи ППОС ОНЕУ:\n" +
                    "\n".join(f"• {reports.KINDS[d['kind']]} — {d['data']['label']}" for d in docs) +
                    f"\n\nВідкрийте посилання на телефоні з застосунком monobank і підпишіть:\n{link}\n\n"
                    "Посилання дійсне 72 години. Після підписання обома підписантами документи автоматично потраплять до архіву «Звітність».")
        for role, email in recipients.items():
            if email:
                mailer.send(email, "Підпис документів ППОС ОНЕУ через monoКЕП", body_txt)
        _to_strike("Підпис документів ППОС ОНЕУ через monoКЕП\n" + body_txt, [], recipients, docs, result)
    else:
        for d in docs:
            for role in ROLES:
                db.ex("INSERT INTO signatures(doc_id,role,method,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      d["id"], role, "manual", "pending", db.now_iso(), db.now_iso())
            reports.set_status(d["id"], "signing", actor)
        atts = []
        for d in docs:
            f = _pdf_files(d)[0]
            path = db.q1("SELECT path FROM doc_files WHERE id=?", f["id"])["path"]
            atts.append((f["filename"], Path(path).read_bytes(), "application/pdf"))
        body_txt = ("Вітаємо!\n\nУ вкладенні — документи ППОС ОНЕУ на підпис:\n" +
                    "\n".join(f"• {reports.KINDS[d['kind']]} — {d['data']['label']}" for d in docs) +
                    "\n\nЯк підписати: czo.gov.ua/sign або id.gov.ua/sign → ключ (файловий, хмарний чи Дія.Підпис) → "
                    "завантажте PDF → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання» → «Підписати». "
                    "Підписаний PDF завантажте у VNESOK → «Звітність» (другий підписант може підписати вже підписаний "
                    "першим PDF). Файли .p7s/.asice і підпис у застосунку monobank для архіву не підходять — потрібен "
                    "саме PAdES-B-LTA.")
        for role, email in recipients.items():
            if email:
                mailer.send(email, "Документи ППОС ОНЕУ на підпис", body_txt, atts)
        files = [{"path": db.q1("SELECT path FROM doc_files WHERE id=?", _pdf_files(d)[0]["id"])["path"],
                  "name": _pdf_files(d)[0]["filename"], "mime": "application/pdf"} for d in docs]
        _to_strike("Документи ППОС ОНЕУ на підпис\n" + body_txt.replace("У вкладенні", "Нижче"), files, recipients, docs, result)
    for d in docs:
        result["documents"].append({"id": d["id"], "kind": d["kind"]})
        db.audit(actor, "send_for_signing", f"doc:{d['id']}", {"method": method})
    result["mail"] = mailer.configured()
    return result


def _to_strike(text: str, files: list[dict], recipients: dict, docs: list[dict], result: dict) -> None:
    """Те саме — в особисті повідомлення від бота Strike (основний канал; пошта — лише якщо налаштована)."""
    from . import notify
    to = [e for e in recipients.values() if e]
    result["strike"] = to if (to and notify.strike_configured()) else []
    if not result["strike"]:
        return
    notify.enqueue("strike", text, files=files, ref="sign:" + ",".join(str(d["id"]) for d in docs), to=to)
    notify.flush_bg()


def _expected_names() -> dict:
    o = org.current()
    fd = org.finance_director()
    return {"director": (o.get("head_raw") or "").upper(), "finance_director": (fd.get("full_name") or "").upper(),
            "finance_director_tin": fd.get("tin")}


def poll(doc_id: int | None = None) -> list[dict]:
    """Перевірка статусу запитів monoКЕП."""
    sql = "SELECT DISTINCT request_id FROM signatures WHERE method='monokep' AND status='pending' AND request_id IS NOT NULL"
    args: tuple = ()
    if doc_id:
        sql += " AND doc_id=?"
        args = (doc_id,)
    out = []
    for r in db.q(sql, *args):
        try:
            res = _api("GET", "/personal/signature/status", params={"requestId": r["request_id"]})
        except SigningError as e:
            out.append({"request_id": r["request_id"], "error": str(e)})
            continue
        _apply_status(r["request_id"], res)
        out.append({"request_id": r["request_id"], "documents": res.get("documents")})
    return out


def _apply_status(request_id: str, res: dict) -> None:
    exp = _expected_names()
    for docinfo in res.get("documents", []):
        frow = db.q1("SELECT doc_id FROM doc_files WHERE filename=? ORDER BY id DESC", docinfo.get("name"))
        if not frow:
            continue
        doc_id = frow["doc_id"]
        st = docinfo.get("status")
        for s in docinfo.get("signers") or []:
            name = (s.get("name") or "").upper()
            role = "director" if exp["director"] and exp["director"].split(" ")[0] in name else \
                "finance_director" if (exp["finance_director"] and exp["finance_director"].split(" ")[0] in name) or \
                (exp["finance_director_tin"] and s.get("tin") == exp["finance_director_tin"]) else None
            if role is None:
                db.audit("system", "unknown_signer", f"doc:{doc_id}", {"name": s.get("name")})
                continue
            sig_dir = config.settings.files_dir / f"doc_{doc_id}" / "signatures"
            sig_dir.mkdir(parents=True, exist_ok=True)
            p = sig_dir / f"{role}_{s.get('certSerial', 'cert')}.p7s"
            p.write_bytes(base64.b64decode(s.get("signature") or b""))
            db.ex("""UPDATE signatures SET status='signed', signer_name=?, signer_tin=?, cert_serial=?, signature_path=?, signed_at=?,
                     updated_at=?, raw=? WHERE doc_id=? AND role=? AND request_id=?""",
                  s.get("name"), s.get("tin"), s.get("certSerial"), str(p), s.get("date"), db.now_iso(),
                  json.dumps(s, ensure_ascii=False), doc_id, role, request_id)
        if st in ("canceled", "expired"):
            db.ex("UPDATE signatures SET status=?, updated_at=? WHERE doc_id=? AND request_id=? AND status='pending'",
                  st, db.now_iso(), doc_id, request_id)
        _update_doc_status(doc_id)


def _update_doc_status(doc_id: int) -> None:
    sigs = db.q("SELECT role, status FROM signatures WHERE doc_id=? AND status IN ('pending','signed') ORDER BY id DESC", doc_id)
    latest = {}
    for s in sigs:
        latest.setdefault(s["role"], s["status"])
    signed = [r for r, st in latest.items() if st == "signed"]
    if len(signed) == len(ROLES):
        reports.set_status(doc_id, "signed", "system")
        db.audit("system", "approved", f"doc:{doc_id}")
    elif signed:
        reports.set_status(doc_id, "partially_signed", "system")
    elif not latest:
        reports.set_status(doc_id, "generated", "system")


def _name_ok(role: str, signer: dict) -> bool | None:
    """True — прізвище (або РНОКПП) у сертифікаті збігається з посадовою особою; None — нема з чим порівняти."""
    exp = _expected_names()
    want = (exp.get(role) or "").split()
    tin = exp.get("finance_director_tin") if role == "finance_director" else None
    if tin and signer.get("tax_id_tail") and str(tin).endswith(signer["tax_id_tail"]):
        return True
    if not want:
        return None
    name = (signer.get("name") or "").upper().replace("’", "'")
    return any(w.replace("’", "'") in name for w in want if len(w) > 2)


def verify_signed_pdf(doc_id: int, role: str, filename: str, content: bytes) -> dict:
    """PAdES-B-LTA, той самий PDF, що надіслано на підпис, КЕП посадової особи цієї ролі."""
    from . import kep
    if content[:4] != b"%PDF":
        raise SigningError("Це не PDF. " + PADES_HELP)
    r = kep.inspect(filename, content)
    pv = r.get("pades") or {}
    if not r["signed"]:
        raise SigningError("У PDF немає електронного підпису. " + PADES_HELP)
    if pv.get("level") != REQUIRED_LEVEL:
        raise SigningError(f"Підпис {kep.PADES_LABELS.get(pv.get('level'), r['format'])}. " + PADES_HELP)
    doc = reports.get_doc(doc_id)
    base = _pdf_files(doc)[0]
    orig = Path(db.q1("SELECT path FROM doc_files WHERE id=?", base["id"])["path"]).read_bytes()
    if not kep.based_on(content, orig):
        raise SigningError("Підписано інший документ: потрібен саме той PDF, що надійшов на підпис "
                           "(підпис додається до файлу, файл не можна пересохраняти чи змінювати).")
    if any(s.get("binding") != "ok" for s in r["signers"]):
        raise SigningError("Документ змінено після підписання — підпишіть ще раз.")
    sg = r["signers"][-1]
    if _name_ok(role, sg) is False:
        raise SigningError(f"PDF підписано КЕП іншої особи ({sg.get('name')}), а підписант — {ROLES[role]}.")
    return {"signer": sg.get("name") or "", "archive_ts": pv.get("archive_ts"),
            "signers": [s.get("name") for s in r["signers"]]}


def upload_signed(doc_id: int, role: str, filename: str, content: bytes, actor: str, signer_name: str = "") -> dict:
    from . import render
    if role not in ROLES:
        raise SigningError("Невідома роль підписанта")
    if not content:
        raise SigningError("Порожній файл")
    check = verify_signed_pdf(doc_id, role, filename, content)
    signer_name = check["signer"] or signer_name
    if not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    f = render.store_upload(doc_id, filename, content, "signature", actor)
    path = db.q1("SELECT path FROM doc_files WHERE id=?", f["id"])["path"]
    row = db.q1("SELECT id FROM signatures WHERE doc_id=? AND role=? AND status='pending' ORDER BY id DESC", doc_id, role)
    if row:
        db.ex("UPDATE signatures SET status='signed', method='manual', signature_path=?, signer_name=?, signed_at=?, updated_at=? WHERE id=?",
              path, signer_name, db.now_iso(), db.now_iso(), row["id"])
    else:
        db.ex("INSERT INTO signatures(doc_id,role,method,status,signature_path,signer_name,signed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
              doc_id, role, "manual", "signed", path, signer_name, db.now_iso(), db.now_iso(), db.now_iso())
    db.audit(actor, "signature_uploaded", f"doc:{doc_id}", {"role": role, "file": f["filename"], "format": "PAdES-B-LTA",
                                                           "archive_ts": check.get("archive_ts")})
    _update_doc_status(doc_id)
    return f


def cancel(doc_id: int, actor: str) -> None:
    rows = db.q("SELECT DISTINCT request_id FROM signatures WHERE doc_id=? AND status='pending' AND method='monokep'", doc_id)
    for r in rows:
        try:
            _api("DELETE", "/personal/signature/cancel", params={"requestId": r["request_id"]})
        except SigningError as e:
            log.warning("cancel: %s", e)
    db.ex("UPDATE signatures SET status='canceled', updated_at=? WHERE doc_id=? AND status='pending'", db.now_iso(), doc_id)
    reports.set_status(doc_id, "draft", actor)
    db.audit(actor, "signing_canceled", f"doc:{doc_id}")
