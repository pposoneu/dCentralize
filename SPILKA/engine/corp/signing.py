"""Підписання: автоматичне надсилання документа на підпис на пошту посадових осіб і в Strike.

Підписанти визначаються з бланка (реквізит «Підпис», гриф ЗАТВЕРДЖУЮ, ПОГОДЖЕНО) і довідника
посадових осіб/службових скриньок. Кожен підписант отримує лист із PDF (документ разом із
додатками — п. 14.7 Інструкції) і персональне посилання, де можна завантажити підписаний PDF
(лише PAdES-B-LTA — «е-підпис для тривалого (архівного) зберігання», ДСТУ EN 319 142-1; див. verify_signed_pdf),
позначити «підписано на папері» чи повернути із зауваженнями.
Якщо в підписанта є акаунт Strike, той самий PDF приходить йому в особисті повідомлення Strike, і там
можна відповісти файлом підпису, «власноруч» або «повернути: …» (див. strike.py).
Після останнього підпису документ автоматично реєструється в архіві Paperless-ngx з тегами."""
from __future__ import annotations

import html
import json
import logging
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from . import config, db, docs, mailer, org, strike, words
from .blanks import template

log = logging.getLogger("corp.signing")

LAST_ROLES = ("director",)          # затверджує/підписує останнім
VISA_ROLES = ("finance_director", "legal_director")
SELF_ROLES = ("applicant", "representative", "author", "executor")   # той, хто складає документ (гість — сам)
GUEST_MAX_SIGNERS = 5


def _people_email(role: str, unit: str | None) -> str:
    return (org.person(role, unit) or {}).get("email", "")


def proposed(doc_id: int, actor_email: str = "") -> list[dict]:
    d = docs.get(doc_id)
    b = docs.blank(d["blank_no"])
    vals = d["values"]
    unit = d.get("unit")
    out = []
    roles = [s["role"] for s in d["model"].get("signers", [])]
    if b.kind in ("zvit", "kosht"):
        roles = ["finance_director", "director"]
    for role in roles:
        key = f"role:{role}"
        name = vals.get(key) or (org.person(role, unit) or {}).get("name", "")
        if role in ("applicant", "representative"):
            email = vals.get("applicant_email", "")
        elif role in ("author", "executor"):
            email = d.get("created_by") or actor_email
        elif role.startswith("unit_dir") or role in ("director", "chief_secretary", "finance_director", "legal_director",
                                                     "hr_officer", "records_officer", "unit_secretary", "rector"):
            email = _people_email(role, unit)
        else:
            email = ""
        if not email and name:  # головуючий, секретар зборів тощо — за збігом імені з посадовими особами
            email = next((p.get("email") for p in org.people().values()
                          if p.get("email") and (p.get("name") or "").strip().lower() == name.strip().lower()), "")
        if b.kind in ("zvit", "kosht"):
            name = (vals.get("signers", {}).get(role) or {}).get("name") or name
        position = template.role_title(role, org.units())
        if role in ("unit_dir", "unit_secretary") and unit:
            u = org.units().get(unit) or {}
            position = ("Голова " if role == "unit_dir" else "Секретар ") + u.get("gen", "")
        out.append({"role": role, "name": name, "email": email, "position": position, "method": "email"})
    # візування головним бухгалтером документів із фінансовими наслідками (п. 5.6.2, 13.8)
    if any(c.get("clause", "").startswith("5.6.2") and not c["ok"] for c in d.get("checks") or []) and \
            not any(s["role"] == "finance_director" for s in out):
        p = org.person("finance_director")
        out.insert(0, {"role": "finance_director", "name": p.get("name", ""), "email": p.get("email", ""),
                       "position": "Головний бухгалтер (віза)", "method": "email"})
    # Голова, що затверджує, — останнім
    out.sort(key=lambda s: 1 if s["role"] in LAST_ROLES and (b.approve == "director" or b.kind in ("zvit", "kosht")) else 0)
    seen, uniq = set(), []
    for s in out:
        k = (s["role"], s["name"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(s)
    return uniq


def _clean_email(e: str | None) -> str:
    return (e or "").strip().lower()


def guest_proposed(doc_id: int, guest_email: str) -> list[dict]:
    """Підписанти для документа гостя: він сам (заявник, автор) і член профкому, якого стосується документ, —
    адресат («Голові Профспілки», «Голові КЗПС», голові обраної комісії), посадові особи з бланка або голова
    підрозділу документа; якщо нікого не визначено — Голова."""
    from . import access
    d = docs.get(doc_id)
    vals = d["values"]
    unit = d.get("unit")
    members = access.member_emails() | {_clean_email(config.settings.director_email)}
    out: list[dict] = []

    def add(s: dict) -> None:
        e = _clean_email(s.get("email"))
        if e and all(_clean_email(x["email"]) != e for x in out):
            out.append({**s, "email": e, "method": "email"})

    for s in proposed(doc_id, guest_email):
        if s["role"] in SELF_ROLES:
            add({**s, "email": s.get("email") or guest_email})
        elif _clean_email(s.get("email")) in members:
            add(s)
    for key, f in d["model"].get("fields", {}).items():           # адресат документа
        role = f.get("role") or key[5:]
        if not key.startswith("role:") or "адресат" not in (f.get("note") or "") or role in access.NOT_MEMBERS:
            continue
        p = org.person(role, unit)
        if _clean_email(p.get("email")) in members:
            position = template.role_title(role, org.units())
            if role in ("unit_dir", "unit_secretary") and unit:
                position = ("Голова " if role == "unit_dir" else "Секретар ") + (org.units().get(unit) or {}).get("gen", "")
            add({"role": role, "name": vals.get(key) or p.get("name", ""), "email": p["email"], "position": position})
    if not any(_clean_email(s["email"]) in members for s in out):
        p = org.person("unit_dir", unit) if unit else {}
        role = "unit_dir" if _clean_email(p.get("email")) in members else "director"
        p = p if role == "unit_dir" else org.person("director")
        add({"role": role, "name": p.get("name", ""), "email": p.get("email", ""),
             "position": template.role_title(role, org.units())})
    # хто складає — першим, член профкому — останнім
    out.sort(key=lambda s: 0 if s["role"] in SELF_ROLES else 1)
    return out


def guest_signers(doc_id: int, guest_email: str, submitted: list[dict]) -> list[dict]:
    """Гість може надіслати документ лише запропонованим підписантам (собі й члену профкому, якого він стосується)
    або на вказаний вручну e-mail; посади й імена запропонованих підписантів не змінюються."""
    allowed = {_clean_email(s["email"]): s for s in guest_proposed(doc_id, guest_email) if s.get("email")}
    out = []
    for s in submitted or []:
        email = _clean_email(s.get("email"))
        if not email:
            continue
        if email in allowed:
            out.append({**allowed[email], "method": "email"})
        else:
            out.append({"role": "external", "position": (s.get("position") or "").strip()[:120] or "Підписант",
                        "name": (s.get("name") or "").strip()[:120], "email": email, "method": "email"})
    if not out:
        raise docs.DocError("Вкажіть хоча б одного підписанта з e-mail")
    if len(out) > GUEST_MAX_SIGNERS:
        raise docs.DocError(f"Не більше {GUEST_MAX_SIGNERS} підписантів")
    return out


def set_signers(doc_id: int, signers: list[dict], actor: str) -> list[dict]:
    d = docs.get(doc_id)
    if d["status"] in docs.LOCKED:
        raise docs.DocError("Документ уже на підписі — скасуйте підписання, щоб змінити підписантів.")
    db.ex("DELETE FROM signatures WHERE doc_id=? AND status IN ('pending','canceled')", doc_id)
    for i, s in enumerate(signers):
        email = (s.get("email") or "").strip()
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise docs.DocError(f"Некоректний e-mail: {email}")
        db.ex("INSERT INTO signatures(doc_id,ord,role,position,name,email,method,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
              doc_id, i, s.get("role") or "signer", s.get("position") or "", (s.get("name") or "").strip(), email,
              s.get("method") or "email", "pending", db.now_iso(), db.now_iso())
    db.audit(actor, "signers_set", f"doc:{doc_id}", [{"role": s.get("role"), "email": s.get("email")} for s in signers])
    return docs.get(doc_id)["signatures"]


def _link(token: str) -> str:
    return f"{config.settings.public_url}/corp/sign/{token}"


def _mail(sig: dict, d: dict, pdf: bytes, fname: str, reminder: bool = False) -> bool:
    b = docs.blank(d["blank_no"])
    subj_doc = f"{b.title} № {d.get('reg_number') or '—'} від {words.date_numeric(d['values'].get('doc_date')) or '—'}"
    subject = ("Нагадування: " if reminder else "") + f"На підпис: {subj_doc}"
    summary = docs.subject(d, d["values"])
    link = _link(sig["token"])
    text = (f"Добрий день{', ' + sig['name'] if sig.get('name') else ''}!\n\n"
            f"Просимо підписати документ Первинної профспілкової організації студентів ОНЕУ:\n"
            f"«{subj_doc}»{(' — ' + summary) if summary else ''}.\n"
            f"Ваша роль: {sig.get('position') or sig['role']}.\n\n"
            "PDF документа (разом із додатками) — у вкладенні. Підпишіть його кваліфікованим електронним підписом "
            "у форматі PAdES-B-LTA: czo.gov.ua/sign або id.gov.ua/sign → ключ (файловий, хмарний чи Дія.Підпис) → "
            "завантажте цей PDF → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання». "
            "Отриманий підписаний PDF завантажте за посиланням:\n"
            f"{link}\n\nФайли .p7s/.asice і PDF без архівної позначки часу не приймаються — документи зберігаються "
            "в архіві довгостроково, і підпис має залишатися перевірним через роки.\n\n"
            "За цим самим посиланням можна повернути документ із зауваженнями або позначити, що його підписано власноруч.\n"
            f"Посилання дійсне до {sig['token_expires'][:10]}.\n\n— SPILKA · ППОС ОНЕУ")
    h = (f"<p>Добрий день{', ' + html.escape(sig['name']) if sig.get('name') else ''}!</p>"
         f"<p>Просимо підписати документ: <b>{html.escape(subj_doc)}</b>{(' — ' + html.escape(summary)) if summary else ''}.<br>"
         f"Ваша роль: {html.escape(sig.get('position') or sig['role'])}.</p>"
         "<p>PDF (разом із додатками) — у вкладенні. Підпишіть його КЕП у форматі <b>PAdES-B-LTA</b>: "
         "czo.gov.ua/sign або id.gov.ua/sign → завантажте цей PDF → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання» "
         f"— і завантажте підписаний PDF:</p><p><a href=\"{html.escape(link)}\" style=\"background:#7b4bb3;color:#fff;"
         "padding:10px 16px;text-decoration:none\">Відкрити документ і підписати</a></p>"
         f"<p style=\"color:#666\">Посилання дійсне до {html.escape(sig['token_expires'][:10])}.</p><p>— SPILKA · ППОС ОНЕУ</p>")
    return mailer.send(sig["email"], subject, text, [(fname, pdf, "application/pdf")], html=h,
                       reply_to=config.settings.director_email)


def send(doc_id: int, actor: str, actor_email: str = "", guest: bool = False) -> dict:
    d = docs.get(doc_id)
    if d["status"] in ("signing", "partially_signed", "signed", "archived", "void"):
        raise docs.DocError("Документ уже на підписі або підписаний.")
    from . import checks
    res = checks.run(doc_id)
    errors = [c for c in res if not c["ok"] and c["level"] == "error"]
    if errors:
        raise docs.DocError("Перед надсиланням виправте: " + "; ".join(c["name"] + (f" ({c['detail']})" if c["detail"] else "")
                                                                         for c in errors[:5]))
    docs.register(doc_id, actor)
    docs.render_doc(doc_id, actor)
    d = docs.get(doc_id)
    if not d["signatures"]:
        set_signers(doc_id, guest_proposed(doc_id, actor_email) if guest else proposed(doc_id, actor_email), actor)
        d = docs.get(doc_id)
    got = docs.signing_pdf(doc_id)
    if not got:
        raise docs.DocError("Не вдалося сформувати PDF для підпису (перевірте LibreOffice в контейнері рушія).")
    pdf, fname = got
    sent, no_mail, in_strike, links = 0, [], [], []
    me = (actor_email or actor or "").strip().lower()
    expires = (datetime.now().astimezone() + timedelta(days=config.settings.sign_link_days)).isoformat(timespec="seconds")
    for s in db.q("SELECT * FROM signatures WHERE doc_id=? AND status='pending' ORDER BY ord", doc_id):
        tok = secrets.token_urlsafe(24)
        db.ex("UPDATE signatures SET token=?, token_expires=?, updated_at=? WHERE id=?", tok, expires, db.now_iso(), s["id"])
        sig = dict(db.q1("SELECT * FROM signatures WHERE id=?", s["id"]))
        if sig.get("email") and sig["method"] == "email":
            try:
                ok = _mail(sig, d, pdf, fname)
            except Exception as e:  # noqa: BLE001
                log.warning("mail %s: %s", sig["email"], e)
                ok = False
            dm = _strike(sig, d, pdf, fname)
            if dm:
                in_strike.append(sig.get("name") or sig["email"])
            if ok or dm:
                sent += 1
                db.ex("UPDATE signatures SET status='sent', sent_at=? WHERE id=?", db.now_iso(), s["id"])
            else:
                # ні Strike, ні пошти: посилання на підпис передають вручну. Гостю — лише для підписанта, якого він
                # вказав сам (зовнішній e-mail), або для себе; посилання посадових осіб гостю не показуються.
                no_mail.append(sig.get("name") or sig.get("email"))
                if not guest or sig.get("role") == "external" or (sig.get("email") or "").lower() == me:
                    links.append({"name": sig.get("name") or "", "email": sig.get("email") or "",
                                  "position": sig.get("position") or sig.get("role") or "", "link": _link(tok)})
        else:
            no_mail.append(sig.get("position") or sig["role"])
    db.ex("UPDATE docs SET status='signing', updated_at=? WHERE id=?", db.now_iso(), doc_id)
    _set_paperless_status(doc_id)
    db.audit(actor, "sign_send", f"doc:{doc_id}", {"sent": sent, "not_sent": no_mail, "strike": in_strike,
                                                     "links": len(links)})
    return {"sent": sent, "not_sent": no_mail, "mail_configured": mailer.configured(), "strike": in_strike,
            "strike_configured": strike.configured(), "links": links}


def _strike(sig: dict, d: dict, pdf: bytes, fname: str, reminder: bool = False) -> bool:
    """Той самий PDF — в особисті повідомлення Strike (якщо в підписанта є акаунт)."""
    try:
        res = strike.sign_request(sig, d, pdf, fname, link=_link(sig["token"]) if sig.get("token") else "",
                                  reminder=reminder)
    except Exception as e:  # noqa: BLE001
        log.warning("strike %s: %s", sig.get("email"), e)
        return False
    if res and res.get("ok"):
        db.ex("UPDATE signatures SET deeplink=? WHERE id=?", f"strike:{res.get('room_id', '')}", sig["id"])
        return True
    return False


def _sig_dir(doc_id: int) -> Path:
    p = config.settings.files_dir / f"doc_{doc_id}" / "signatures"
    p.mkdir(parents=True, exist_ok=True)
    return p


PADES_HELP = ("Потрібен підписаний PDF у форматі PAdES-B-LTA: відкрийте czo.gov.ua/sign (або id.gov.ua/sign), "
              "оберіть ключ, завантажте PDF, який надійшов на підпис, оберіть формат PAdES і тип "
              "«PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання» та надішліть отриманий PDF. Файли .p7s/.asice і PDF без архівної позначки часу не приймаються.")


def verify_signed_pdf(doc_id: int, sig: dict, filename: str, content: bytes) -> dict:
    """Підпис посадової особи: PAdES-B-LTA, саме на надісланий PDF, КЕП тієї самої особи."""
    from . import applications, kep
    if content[:4] != b"%PDF":
        raise docs.DocError("Це не PDF. " + PADES_HELP)
    r = kep.inspect(filename, content)
    pv = r.get("pades") or {}
    if not r["signed"]:
        raise docs.DocError("У PDF немає електронного підпису. " + PADES_HELP)
    if pv.get("level") != "B-LTA":
        raise docs.DocError(f"Підпис {kep.PADES_LABELS.get(pv.get('level'), r['format'])}. " + PADES_HELP)
    base = docs.signing_pdf(doc_id)
    if base and not kep.based_on(content, base[0]):
        raise docs.DocError("Підписано інший документ: потрібен саме той PDF, що надійшов на підпис "
                            "(підпис додається до файлу, файл не можна пересохраняти чи змінювати).")
    sg = r["signers"][-1]
    if sg.get("binding") != "ok":
        raise docs.DocError("Документ змінено після підписання — підпишіть ще раз.")
    comment = f"PAdES-B-LTA перевірено; архівна позначка часу {(pv.get('archive_ts') or '')[:10]}"
    expected = (sig.get("name") or "").strip()
    if expected:
        nm = applications.name_match(expected, sg)
        if nm == "mismatch":
            raise docs.DocError(f"PDF підписано КЕП іншої особи ({sg.get('name')}), а підписант — {expected}.")
        if nm == "partial":
            comment += f"; ПІБ у сертифікаті: {sg.get('name')}"
    return {"signer": sg.get("name") or "", "comment": comment, "level": pv.get("level")}


def upload_signature(doc_id: int, sig_id: int, filename: str, content: bytes, actor: str, signer_name: str = "") -> dict:
    s = db.q1("SELECT * FROM signatures WHERE id=? AND doc_id=?", sig_id, doc_id)
    if not s:
        raise docs.DocError("Підписанта не знайдено")
    if s["status"] == "signed":
        raise docs.DocError("Цей підпис уже отримано")
    if not content:
        raise docs.DocError("Порожній файл")
    ext = Path(filename).suffix.lower()
    check = verify_signed_pdf(doc_id, dict(s), filename, content)
    ext = ".pdf"
    safe = re.sub(r"[^\w.\-() ]+", "_", filename)[:96]
    if not safe.lower().endswith(".pdf"):
        safe += ".pdf"
    p = _sig_dir(doc_id) / f"{sig_id}_{db.now_iso()[:19].replace(':', '')}_{safe}"
    p.write_bytes(content)
    db.ex("UPDATE signatures SET status='signed', signed_at=?, signature_path=?, signature_name=?, method=CASE WHEN method='paper' "
          "THEN 'paper' ELSE method END, comment=?, updated_at=? WHERE id=?", db.now_iso(), str(p),
          check.get("signer") or signer_name or s["name"], check.get("comment") or "", db.now_iso(), sig_id)
    db.ex("INSERT INTO doc_files(doc_id,role,fmt,path,filename,created_at,created_by) VALUES(?,?,?,?,?,?,?)", doc_id, "signature",
          ext.lstrip("."), str(p), safe, db.now_iso(), actor)
    db.audit(actor, "sign_upload", f"doc:{doc_id}", {"signer": s["role"], "file": safe})
    if not actor.startswith("strike:"):
        strike.sign_close(doc_id, "signed", [sig_id])
    return _after_sign(doc_id, actor)


def mark_paper(doc_id: int, sig_id: int, actor: str, note: str = "") -> dict:
    db.ex("UPDATE signatures SET status='signed', method='paper', signed_at=?, comment=?, updated_at=? WHERE id=? AND doc_id=?",
          db.now_iso(), note, db.now_iso(), sig_id, doc_id)
    db.audit(actor, "sign_paper", f"doc:{doc_id}", {"sig": sig_id, "note": note})
    if not actor.startswith("strike:"):
        strike.sign_close(doc_id, "paper", [sig_id])
    return _after_sign(doc_id, actor)


def reject(doc_id: int, sig_id: int, comment: str, actor: str) -> None:
    db.ex("UPDATE signatures SET status='rejected', comment=?, updated_at=? WHERE id=? AND doc_id=?", comment, db.now_iso(), sig_id, doc_id)
    db.ex("UPDATE docs SET status='ready', updated_at=? WHERE id=?", db.now_iso(), doc_id)
    db.ex("UPDATE signatures SET status='canceled' WHERE doc_id=? AND status IN ('pending','sent')", doc_id)
    d = docs.get(doc_id)
    db.audit(actor, "sign_reject", f"doc:{doc_id}", {"sig": sig_id, "comment": comment})
    others = [r["id"] for r in db.q("SELECT id FROM signatures WHERE doc_id=?", doc_id)
              if not (actor.startswith("strike:") and r["id"] == sig_id)]
    strike.sign_close(doc_id, "rejected", others, comment.split("\n\n— ")[0][:300])
    title = f"Документ повернуто із зауваженнями: {d['blank']['title']} № {d.get('reg_number') or '—'}"
    text = f"Підписант повернув документ із зауваженнями:\n\n{comment}\n\nВідкрийте документ у SPILKA, виправте і надішліть повторно."
    to = [d.get("created_by"), config.settings.director_email]
    try:
        strike.notify(to, f"{title}\n{text}\n{strike.doc_url(doc_id)}", ref=f"doc:{doc_id}:rejected")
    except Exception as e:  # noqa: BLE001
        log.warning("strike notify: %s", e)
    try:
        mailer.send(to, title, text)
    except Exception as e:  # noqa: BLE001
        log.warning("mail: %s", e)
    _set_paperless_status(doc_id)


def _after_sign(doc_id: int, actor: str) -> dict:
    rows = [dict(r) for r in db.q("SELECT status FROM signatures WHERE doc_id=? AND status!='canceled'", doc_id)]
    if rows and all(r["status"] == "signed" for r in rows):
        db.ex("UPDATE docs SET status='signed', updated_at=? WHERE id=?", db.now_iso(), doc_id)
        db.audit(actor, "doc_signed", f"doc:{doc_id}")
        from . import archive
        try:
            archive.archive(doc_id, actor)
        except Exception as e:  # noqa: BLE001
            log.warning("archive %s: %s", doc_id, e)
            db.audit("system", "archive_failed", f"doc:{doc_id}", {"error": str(e)})
        try:                # протокол засідання → рішення щодо заяв на вступ («Відмітка про реєстрацію», реєстр)
            from . import applications
            applications.on_protocol_signed(doc_id, actor)
        except Exception as e:  # noqa: BLE001
            log.warning("applications %s: %s", doc_id, e)
    elif any(r["status"] == "signed" for r in rows):
        db.ex("UPDATE docs SET status='partially_signed', updated_at=? WHERE id=?", db.now_iso(), doc_id)
    return docs.get(doc_id)


def cancel(doc_id: int, actor: str) -> None:
    db.ex("UPDATE signatures SET status='canceled', updated_at=? WHERE doc_id=? AND status IN ('pending','sent')", db.now_iso(), doc_id)
    db.ex("UPDATE docs SET status='ready', updated_at=? WHERE id=? AND status IN ('signing','partially_signed')", db.now_iso(), doc_id)
    db.audit(actor, "sign_cancel", f"doc:{doc_id}")
    strike.sign_close(doc_id, "canceled")


def resend(doc_id: int, sig_id: int, actor: str) -> bool:
    d = docs.get(doc_id)
    s = db.q1("SELECT * FROM signatures WHERE id=? AND doc_id=?", sig_id, doc_id)
    got = docs.signing_pdf(doc_id)
    if not s or not got or not s["email"]:
        return False
    sig = dict(s)
    if not sig.get("token"):
        sig["token"] = secrets.token_urlsafe(24)
        sig["token_expires"] = (datetime.now().astimezone() + timedelta(days=config.settings.sign_link_days)).isoformat(timespec="seconds")
        db.ex("UPDATE signatures SET token=?, token_expires=? WHERE id=?", sig["token"], sig["token_expires"], sig_id)
    try:
        ok = _mail(sig, d, got[0], got[1], reminder=True)
    except Exception as e:  # noqa: BLE001
        log.warning("mail %s: %s", sig.get("email"), e)
        ok = False
    ok = _strike(sig, d, got[0], got[1], reminder=True) or ok
    if ok:
        db.ex("UPDATE signatures SET status=CASE WHEN status='pending' THEN 'sent' ELSE status END, reminded_at=? WHERE id=?",
              db.now_iso(), sig_id)
    return ok


def remind_due() -> int:
    n = 0
    days = config.settings.sign_reminder_days
    cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    for s in db.q("SELECT * FROM signatures WHERE status='sent' AND COALESCE(reminded_at, sent_at) < ?", cutoff):
        try:
            if resend(s["doc_id"], s["id"], "system"):
                n += 1
        except Exception as e:  # noqa: BLE001
            log.warning("reminder: %s", e)
    return n


def _set_paperless_status(doc_id: int) -> None:
    pass  # статуси в Paperless оновлюються під час архівування


# ------------------------------------------------------------------ публічна сторінка підписанта
def by_token(token: str) -> dict:
    s = db.q1("SELECT * FROM signatures WHERE token=?", token)
    if not s:
        raise docs.DocError("Посилання недійсне")
    s = dict(s)
    if s["token_expires"] and datetime.fromisoformat(s["token_expires"]) < datetime.now().astimezone():
        raise docs.DocError("Строк дії посилання минув — попросіть надіслати документ повторно")
    return s


def public_page(token: str, message: str = "", error: bool = False) -> str:
    try:
        s = by_token(token)
    except docs.DocError as e:
        return _page("Посилання недійсне", f"<p>{html.escape(str(e))}</p>")
    d = docs.get(s["doc_id"])
    b = docs.blank(d["blank_no"])
    title = f"{b.title} № {d.get('reg_number') or '—'} від {words.date_numeric(d['values'].get('doc_date')) or '—'}"
    st = {"signed": "<div class='ok'>Підпис отримано. Дякуємо!</div>", "rejected": "<div class='err'>Документ повернуто із зауваженнями.</div>",
          "canceled": "<div class='err'>Підписання скасовано.</div>"}.get(s["status"], "")
    others = "".join(f"<li>{html.escape(x['position'] or x['role'])}: {html.escape(x['name'] or '')} — "
                     f"{'підписано' if x['status'] == 'signed' else 'очікує'}</li>"
                     for x in db.q("SELECT * FROM signatures WHERE doc_id=? AND status!='canceled' ORDER BY ord", s["doc_id"]))
    form = "" if s["status"] in ("signed", "rejected", "canceled") else f"""
      <form method="post" enctype="multipart/form-data">
        <label>Підписаний PDF (PAdES-B-LTA — е-підпис для тривалого (архівного) зберігання)</label>
        <input type="file" name="file" accept=".pdf,application/pdf">
        <label>Ім’я та ПРІЗВИЩЕ підписанта</label>
        <input type="text" name="signer_name" value="{html.escape(s['name'] or '')}">
        <div class="row">
          <button name="action" value="sign">Завантажити підпис</button>
          <button name="action" value="paper" class="sec">Підписано власноруч</button>
        </div>
        <label>Зауваження (якщо повертаєте документ)</label>
        <textarea name="comment" rows="3"></textarea>
        <button name="action" value="reject" class="danger">Повернути із зауваженнями</button>
      </form>"""
    body = f"""
      <p class="muted">Первинна профспілкова організація студентів ОНЕУ</p>
      <h2>{html.escape(title)}</h2>
      <p>{html.escape(docs.subject(d, d['values']))}</p>
      <p>Ваша роль: <b>{html.escape(s['position'] or s['role'])}</b>{(' · ' + html.escape(s['name'])) if s['name'] else ''}</p>
      {(f'<div class="{"err" if error else "ok"}">' + html.escape(message) + '</div>') if message else ''}{st}
      <p><a class="btn" href="{html.escape(token)}/file">Завантажити PDF (документ разом із додатками)</a></p>
      <p class="muted">Підпишіть файл кваліфікованим електронним підписом у форматі <b>PAdES-B-LTA</b>:
      <a href="https://czo.gov.ua/sign" target="_blank">czo.gov.ua/sign</a> або <a href="https://id.gov.ua/sign" target="_blank">id.gov.ua/sign</a>
      → ключ (файловий, хмарний чи Дія.Підпис) → завантажте цей PDF → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого
      (архівного) зберігання» — і завантажте отриманий PDF нижче. Перевірити підпис можна на
      <a href="https://czo.gov.ua/verify" target="_blank">czo.gov.ua/verify</a>: має бути «З повними даними для архівного зберігання (PAdES-B-LTA)».</p>
      {form}
      <h3>Підписанти</h3><ul>{others}</ul>"""
    return _page(title, body)


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · SPILKA</title><base href="{html.escape(config.settings.public_url)}/corp/sign/">
<style>
body{{font-family:Cuprum,"Segoe UI",Arial,sans-serif;background:#f3f4f6;color:#1d1d22;margin:0}}
.wrap{{max-width:720px;margin:0 auto;padding:24px}} header{{background:#4b2a78;color:#fff;padding:12px 24px;font-size:22px;font-weight:700}}
header span{{color:#d9b8ff}} h2{{margin:.4em 0}} .card{{background:#fff;border:1px solid #c6cbd3;padding:20px}}
label{{display:block;margin-top:12px;font-size:14px;color:#555}} input,textarea{{width:100%;box-sizing:border-box;padding:8px;border:1px solid #c6cbd3;font:inherit}}
button,.btn{{display:inline-block;margin-top:12px;background:#7b4bb3;color:#fff;border:0;padding:9px 16px;font:inherit;cursor:pointer;text-decoration:none}}
button.sec{{background:#4f6d7a}} button.danger{{background:#c0392b}} .row{{display:flex;gap:8px;flex-wrap:wrap}}
.ok{{background:#e3f6ea;border-left:4px solid #1f9d55;padding:8px 12px;margin:8px 0}} .err{{background:#fdecea;border-left:4px solid #c0392b;padding:8px 12px;margin:8px 0}}
.muted{{color:#6c757d;font-size:14px}}
</style></head><body><header>SPILKA · ППОС ОНЕУ</header><div class="wrap"><div class="card">{body}</div></div></body></html>"""


def public_submit(token: str, action: str, filename: str, content: bytes, signer_name: str, comment: str) -> str:
    try:
        s = by_token(token)
    except docs.DocError as e:
        return _page("Помилка", f"<div class='err'>{html.escape(str(e))}</div>")
    if s["status"] in ("signed", "rejected", "canceled"):
        return public_page(token)
    actor = f"{s.get('email') or s['role']} (за посиланням)"
    try:
        if action == "reject":
            if not comment.strip():
                return public_page(token, "Опишіть зауваження, щоб повернути документ.")
            reject(s["doc_id"], s["id"], comment.strip(), actor)
            return public_page(token, "Документ повернуто із зауваженнями. Автора сповіщено.")
        if action == "paper":
            mark_paper(s["doc_id"], s["id"], actor, f"Підписант позначив підписання власноруч. {comment}".strip())
            return public_page(token, "Позначено: підписано власноруч. Передайте паперовий примірник у профком.")
        if not content:
            return public_page(token, "Оберіть підписаний PDF.", error=True)
        try:
            upload_signature(s["doc_id"], s["id"], filename, content, actor, signer_name)
        except docs.DocError as e:
            return public_page(token, str(e), error=True)   # форма лишається — можна завантажити правильний файл
        return public_page(token, "Підпис отримано.")
    except docs.DocError as e:
        return _page("Помилка", f"<div class='err'>{html.escape(str(e))}</div>")
