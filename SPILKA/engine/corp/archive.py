"""Архівування підписаних документів у Paperless-ngx: теги (категорія, підрозділ, напрям, статус),
тип документа, реєстраційний індекс, індекс справи, строк зберігання, підписанти, шлях
зберігання «ППОС ОНЕУ/рік/вид документа»."""
from __future__ import annotations

import logging

from . import catalog, config, db, docs, org, paperless, words

log = logging.getLogger("corp.archive")


def tags_for(d: dict) -> list[str]:
    b = docs.blank(d["blank_no"])
    tags = ["SPILKA", catalog.CATEGORY_TAG[b.cat]]
    u = org.units().get(d.get("unit") or b.unit_default or "")
    if u:
        tags.append(u.get("short") or u["nom"])
    tags.append({"out": "Вихідні", "appeal": "Звернення", "in": "Вхідні"}.get(b.direction, "Внутрішні"))
    return tags


def archive(doc_id: int, actor: str) -> dict:
    d = docs.get(doc_id)
    if d["status"] not in ("signed", "archived"):
        raise docs.DocError("Архівуються лише підписані документи")
    if not paperless.configured():
        raise docs.DocError("Paperless-ngx ще не видав токен рушію — документ буде заархівовано автоматично пізніше.")
    b = docs.blank(d["blank_no"])
    got = docs.signing_pdf(doc_id)
    if not got:
        docs.render_doc(doc_id, actor)
        got = docs.signing_pdf(doc_id)
    pdf, _ = got
    # підписані примірники PAdES-B-LTA, зроблені саме на цей PDF: один підписант — в архів іде підписаний файл;
    # кілька — основний документ і кожен підписаний примірник окремим документом архіву
    from pathlib import Path
    from . import kep
    signed_copies = []
    for r in db.q("SELECT name, signature_name, signature_path FROM signatures WHERE doc_id=? AND status='signed' "
                  "AND signature_path LIKE '%.pdf'", doc_id):
        sp = Path(r["signature_path"])
        if sp.exists():
            data = sp.read_bytes()
            if kep.based_on(data, pdf):
                signed_copies.append((r["signature_name"] or r["name"] or "", data))
    n_signed = sum(1 for s in d["signatures"] if s["status"] == "signed")
    if len(signed_copies) == 1 and n_signed == 1:
        pdf, signed_copies = signed_copies[0][1], []
    vals = d["values"]
    dd = words.parse_date(vals.get("doc_date") or d.get("doc_date"))
    subj = docs.subject(d, vals)
    title = f"{b.kind_file} № {d.get('reg_number')}" if d.get("reg_number") else b.title
    if dd:
        title += f" від {words.date_numeric(dd)}"
    if subj:
        title += f" — {subj}"
    case = catalog.case_index(b, d.get("unit"))
    signers = "; ".join(f"{s.get('position') or s['role']}: {s.get('signature_name') or s.get('name') or ''} "
                        f"({'власноруч' if s['method'] == 'paper' else 'КЕП'}, {(s.get('signed_at') or '')[:10]})"
                        for s in d["signatures"] if s["status"] == "signed")
    correspondent = None
    if b.no == "22":
        correspondent = (vals.get("f4") or "").strip() or None
    elif b.direction == "appeal":
        correspondent = vals.get("role:applicant") or vals.get("role:representative")
    custom = {"Реєстраційний індекс": d.get("reg_number"), "Дата документа": dd.isoformat() if dd else None,
              "Індекс справи": case, "Строк зберігання": docs.retention(case), "Підписанти": signers,
              "Бланк (додаток до Інструкції)": f"Додаток {b.no} до Інструкції", "Документ SPILKA":
              f"{config.settings.public_url}/corp/blanky?doc={doc_id}",
              "Строк розгляду": vals.get("review_deadline")}
    tags = tags_for(d) + ["Підписано", "Архів"]
    if d.get("paperless_id"):
        pid = d["paperless_id"]
        paperless.update_document(pid, add_tags=tags, remove_tags=["На підписі"], custom=custom)
    else:
        pid = paperless.upload(pdf, f"{d['file_stem']}.pdf", title=title, created=dd.isoformat() if dd else None, tags=tags,
                               doc_type=b.title, correspondent=correspondent, custom=custom)
    if pid:
        for who, data in signed_copies:
            try:
                paperless.upload(data, f"{d['file_stem']} — підпис {who}.pdf"[:150], title=f"{title} — підписаний примірник ({who})"[:120],
                                 created=dd.isoformat() if dd else None, tags=tags, doc_type=b.title, correspondent=correspondent,
                                 custom=custom, wait=60)
            except Exception as e:  # noqa: BLE001
                log.warning("archive %s: примірник %s: %s", doc_id, who, e)
        atts = docs.ready_attachments(doc_id)
        note = [f"Документ сформовано в SPILKA (бланк — додаток {b.no} до Інструкції з діловодства).",
                f"Підписанти: {signers or '—'}."]
        if atts:
            note.append("Додатки: " + "; ".join(f"{i}. {a['name']}" for i, a in enumerate(atts, 1)) + ".")
        sig_files = [f for f in d["files"] if f["role"] == "signature"]
        if sig_files:
            note.append("Файли КЕП зберігаються в SPILKA: " + ", ".join(f["filename"] for f in sig_files) + ".")
        paperless.add_note(pid, "\n".join(note))
        # автор документа (зокрема гість) бачить свій підписаний документ в архіві Paperless-ngx
        from . import access
        uid = access.uid_for(d.get("created_by"))
        if uid:
            try:
                paperless.grant_view(pid, [uid])
            except paperless.PaperlessError as e:
                log.info("archive grant %s: %s", pid, e)
        db.ex("UPDATE docs SET paperless_id=?, status='archived', updated_at=? WHERE id=?", pid, db.now_iso(), doc_id)
        db.ex("UPDATE registry SET paperless_id=? WHERE doc_id=?", pid, doc_id)
        db.audit(actor, "doc_archived", f"doc:{doc_id}", {"paperless_id": pid})
    return {"paperless_id": pid}


def retry_pending() -> int:
    n = 0
    for r in db.q("SELECT id FROM docs WHERE status='signed' AND paperless_id IS NULL"):
        try:
            if archive(r["id"], "system").get("paperless_id"):
                n += 1
        except Exception as e:  # noqa: BLE001
            log.info("archive retry %s: %s", r["id"], e)
    return n
