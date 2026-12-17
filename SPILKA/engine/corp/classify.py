"""ШІ-діловод: документи, що надходять в архів Paperless-ngx (вручну, зі сканера, з поштових скриньок), —
класифікація (напрям, вид, підрозділ, зміст), теги й реєстрація у журналі: вхідні — «125/04-11», звернення — «7-Зв»;
вихідні й внутрішні документи ППОС, складені поза SPILKA, — у журналі вихідних чи внутрішніх (під своїм номером
або з наступним), а скан документа, уже зареєстрованого в SPILKA, прив'язується до наявного запису.
Строк розгляду звернень і сповіщення відповідального підрозділу — як раніше."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

from . import ai, catalog, config, db, mailer, numbering, org, paperless, words

log = logging.getLogger("corp.classify")

SKIP_TAGS = {"SPILKA", "Інструкція з діловодства", "Імпорт"}  # «Імпорт» — архів, перенесений із маніфесту (importer.py)
CASE_IN = "04-11"
CASE_APPEAL = "05-02"


def on_consumed(paperless_id: int, force: bool = False) -> dict:
    row = db.q1("SELECT * FROM incoming WHERE paperless_id=?", paperless_id)
    if row and row["status"] == "done" and not force:
        return json.loads(row["result"] or "{}")
    db.ex("INSERT OR REPLACE INTO incoming(paperless_id,status,result,created_at,updated_at) VALUES(?,?,?,COALESCE((SELECT created_at "
          "FROM incoming WHERE paperless_id=?),?),?)", paperless_id, "processing", None, paperless_id, db.now_iso(), db.now_iso())
    try:
        res = _process(paperless_id)
        db.ex("UPDATE incoming SET status='done', result=?, updated_at=? WHERE paperless_id=?", json.dumps(res, ensure_ascii=False),
              db.now_iso(), paperless_id)
        return res
    except Exception as e:  # noqa: BLE001
        log.warning("incoming %s: %s", paperless_id, e)
        db.ex("UPDATE incoming SET status='error', result=?, updated_at=? WHERE paperless_id=?", json.dumps({"error": str(e)}),
              db.now_iso(), paperless_id)
        return {"error": str(e)}


def _register_own(jk: str, on: date, *, direction: str, unit: str | None, case: str, pid: int, number: str | None,
                  **fields) -> dict:
    """Вихідний чи внутрішній документ ППОС, знайдений в архіві. Якщо номер на документі вже є в журналі (документ
    зареєстровано в SPILKA, а в архів потрапив його скан) — до запису лише додається посилання на файл; якщо номера
    в журналі немає — документ реєструється під своїм номером; без номера — отримує наступний."""
    if number:
        number = " ".join(number.split())
        seq = numbering.parse_seq(jk, number)
        # «ПРОТОКОЛ № 7» без року — це «7/2026» у журналі (формат індексу — розділ 9 Інструкції)
        canon = numbering.fmt(jk, seq, numbering.scope(jk, on, unit), case) if seq else number
        for cand in dict.fromkeys((number, canon)):
            ex = numbering.find(jk, cand, on, unit)
            if ex:
                if not ex.get("paperless_id"):
                    db.ex("UPDATE registry SET paperless_id=? WHERE id=?", pid, ex["id"])
                    numbering.history(ex["id"], "classifier", "link", {"paperless_id": {"from": None, "to": pid}})
                return {**ex, "linked": True}
        if seq:
            try:
                return numbering.register(jk, on, direction=direction, unit=unit, case=case, paperless_id=pid,
                                          actor="classifier", seq=seq, manual_number=canon if number.isdigit() else number,
                                          **fields)
            except ValueError as e:
                log.info("номер %s у журналі %s: %s — присвоюється наступний", number, jk, e)
                fields["extra"] = {**(fields.get("extra") or {}), "number_on_document": number}
    return numbering.register(jk, on, direction=direction, unit=unit, case=case, paperless_id=pid, actor="classifier",
                              **fields)


def _process(pid: int) -> dict:
    from . import docs
    d = paperless.document(pid)
    tax = paperless.taxonomy()
    id2tag = {v: k for k, v in tax["tags"].items()}
    tag_names = [id2tag.get(t, "") for t in d.get("tags") or []]
    if SKIP_TAGS & set(tag_names):
        return {"skipped": "документ SPILKA"}
    # уже внесено в журнал (повторна класифікація після збою) — нового номера не присвоюємо
    done = db.q1("SELECT * FROM registry WHERE paperless_id=? AND canceled=0 ORDER BY id LIMIT 1", pid)
    if done:
        return {"reg_number": done["reg_number"], "journal": done["journal"], "direction": done["direction"], "existing": True}
    content = d.get("content") or ""
    corr = ""
    if d.get("correspondent"):
        try:
            corr = paperless.get(f"/api/correspondents/{d['correspondent']}/").get("name", "")
        except Exception:  # noqa: BLE001
            pass
    cls = ai.classify(content, d.get("title") or "", tag_names, corr)
    direction = cls.get("direction") or "in"
    unit = cls.get("unit")
    u = org.units().get(unit or "") or {}
    on = words.parse_date((d.get("added") or d.get("created") or "")[:10]) or date.today()
    doc_on = words.parse_date(cls.get("doc_date") or "") or words.parse_date((d.get("created") or "")[:10]) or on
    summary = cls.get("summary") or d.get("title") or ""
    extra = {"source": "classifier", "provider": cls.get("provider"), "received_at": (d.get("added") or "")[:16] or None}
    deadline = None
    if direction == "in":
        extra.update(corr_date=cls.get("doc_date"), corr_index=cls.get("doc_number"))
        if cls.get("is_appeal"):
            journal = "md" if "матеріальн" in content.lower() and cls.get("doc_type") == "Заява" else "zv"
            deadline = (on + timedelta(days=30)).isoformat()
            reg = numbering.register(journal, on, direction="appeal", case=CASE_APPEAL, paperless_id=pid,
                                     kind=cls["doc_type"], summary=summary, correspondent=cls.get("applicant") or corr,
                                     deadline=deadline, actor="classifier", extra=extra)
            case = CASE_APPEAL
        else:
            reg = numbering.register("in", on, direction="in", case=CASE_IN, paperless_id=pid, kind=cls["doc_type"],
                                     summary=summary, correspondent=corr, executor=cap(u.get("nom", "")), actor="classifier",
                                     extra=extra)
            case = CASE_IN
        tag_dir = "Вхідні"
    elif direction == "out":
        case = catalog.CASE_OUT
        reg = _register_own("out", doc_on, direction="out", unit=None, case=case, pid=pid, number=cls.get("doc_number"),
                            kind=cls["doc_type"], summary=summary, correspondent=cls.get("addressee") or "",
                            extra={**extra, "signed_by": cls.get("signed_by")})
        tag_dir = "Вихідні"
    else:
        jk, case = catalog.internal_journal(cls.get("int_kind") or "int", unit)
        scope_unit = jk.split(":", 1)[1] if ":" in jk else None
        reg = _register_own(jk, doc_on, direction="int", unit=scope_unit, case=case, pid=pid, number=cls.get("doc_number"),
                            kind=cls["doc_type"], summary=summary, executor=cap(u.get("nom", "")),
                            extra={**extra, "signed_by": cls.get("signed_by")})
        tag_dir = "Внутрішні"
    label = numbering.journal_label(reg.get("journal") or "")
    tags = [tag_dir]
    if u:
        tags.append(u.get("short") or u["nom"])
    if cls.get("is_appeal") and direction == "in":
        tags += ["Звернення", "Потребує уваги"]
    for t in (cls.get("tags") or [])[:3]:
        if isinstance(t, str) and 1 < len(t) <= 40:
            tags.append(t[:1].upper() + t[1:])
    custom = {"Реєстраційний індекс": reg["reg_number"], "Дата документа": cls.get("doc_date") or (d.get("created") or "")[:10] or None,
              "Індекс справи": case, "Строк зберігання": docs.retention(case) or ("5 років" if cls.get("is_appeal") else "3 роки")}
    if deadline:
        custom["Строк розгляду"] = deadline
    paperless.update_document(pid, add_tags=tags, custom=custom, doc_type=cls["doc_type"])
    if reg.get("linked"):
        note = (f"SPILKA: ШІ-діловод знайшов документ у журналі «{label}» — № {reg['reg_number']} від "
                f"{words.date_numeric(reg['reg_date'])}; файл прив'язано до запису. [класифікація: {cls.get('provider')}]")
    else:
        what = ("звернення, строк розгляду до " + words.date_numeric(deadline)) if deadline else label
        note = (f"SPILKA: ШІ-діловод зареєстрував {words.date_numeric(reg['reg_date'])} за № {reg['reg_number']} ({what}). "
                f"Вид: {cls['doc_type']}. {('Підрозділ: ' + u.get('nom', '') + '. ') if u else ''}Зміст: {summary} "
                f"[класифікація: {cls.get('provider')}]")
    paperless.add_note(pid, note)
    if u.get("email") and cls.get("is_appeal") and direction == "in":
        subj = f"Нове звернення № {reg['reg_number']}: {summary[:80]}"
        text = (f"До Профспілки надійшло звернення (зареєстровано {words.date_numeric(on)} за № {reg['reg_number']}).\n"
                f"Зміст: {summary}\nСтрок розгляду: до {words.date_numeric(on + timedelta(days=30))} "
                f"(п. 16.3.4 Інструкції).\nДокумент в архіві: {paperless.doc_url(pid)}")
        try:
            from . import strike
            strike.notify(u["email"], f"{subj}\n{text}", ref=f"incoming:{pid}")
        except Exception as e:  # noqa: BLE001
            log.warning("strike notify: %s", e)
        try:
            mailer.send(u["email"], subj, text)
        except Exception as e:  # noqa: BLE001
            log.warning("notify: %s", e)
    db.audit("classifier", "incoming", f"paperless:{pid}", {"reg": reg["reg_number"], "type": cls["doc_type"],
                                                            "direction": direction, "linked": bool(reg.get("linked"))})
    return {**cls, "reg_number": reg["reg_number"], "journal": reg.get("journal"), "journal_label": label,
            "linked": bool(reg.get("linked"))}


def cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def recent(limit: int = 50) -> list[dict]:
    return [{**dict(r), "result": json.loads(r["result"] or "{}")} for r in
            db.q("SELECT * FROM incoming ORDER BY updated_at DESC LIMIT ?", limit)]
