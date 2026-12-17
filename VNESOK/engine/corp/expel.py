"""Справи про виключення за несплату членських профспілкових внесків.

Коли борг чинного члена досягає ``expel_months`` (за замовчуванням 3 місяці), система:

1. відкриває справу (ПІБ на момент відкриття — лише зашифровано);
2. складає пакет документів (DOCX + PDF): довідку про заборгованість, повідомлення-попередження члену, подання
   Головного бухгалтера до профспілкового комітету й проєкт постанови профкому. Абзац обґрунтування пише
   **лише локальний ШІ** (Ollama dcentralized, див. ai.is_local) — без ПІБ і з перевіркою, що в тексті немає чисел,
   яких не було у фактах; без локальної моделі — за шаблоном;
3. надсилає пакет листом на ``CORP_EXPEL_EMAILS`` і ставить у чергу Strike (особисті повідомлення).

Запобіжники: справа відкривається лише для членів із надійними даними про сплату (див. dues.reliable); якщо за
один прохід нових справ більше за ``mass_limit`` (або вимкнено ``auto_expel``), документи формуються, але не
надсилаються — Головний бухгалтер підтверджує їх у VNESOK. Якщо борг погашено — справа закривається
автоматично з повідомленням тим самим адресатам. Рішення про виключення ухвалює профспілковий комітет;
реєстр членів змінюється в SPILKA.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path

from . import ai, config, db, dues, mailer, notify, org, vault

log = logging.getLogger("corp.expel")

OPEN = ("held", "ready", "sent")
STATUS = {"held": "Утримано — потребує підтвердження", "ready": "Сформовано, не надіслано (пошту не налаштовано)",
          "sent": "Надіслано", "paid": "Закрито: борг погашено", "excluded": "Виключено рішенням профкому",
          "cancelled": "Скасовано"}
ORG_FULL = "Первинна профспілкова організація студентів Одеського національного економічного університету"
METHOD_TXT = {"individual": "особисто через банк", "stipend": "відрахуванням зі стипендії (через ОНЕУ)",
              "unknown": "спосіб сплати не визначено", "exempt": "звільнений від сплати"}


def _aad(case_id: int) -> str:
    return f"expel:{case_id}:name"


def _fmt_d(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso else ""


def _uah(v: float) -> str:
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def _gen(key: str) -> str:
    from .periods import MONTHS_GEN
    return f"{MONTHS_GEN[int(key[5:7])]} {key[:4]} р."


def _months_text(keys: list[str]) -> str:
    vs = [dues.ym_of(k + "-01") for k in keys]
    return ", ".join(dues.ym_label(v) for v in vs)


def _member(mid: int) -> dict | None:
    r = db.q1("SELECT m.*, b.name AS bureau, b.code AS bureau_code FROM members m LEFT JOIN bureaus b ON b.id=m.bureau_id WHERE m.id=?", mid)
    if not r:
        return None
    d = dict(r)
    d["full_name"] = vault.member_name(r)
    return d


def _bureau_head(bid: int | None) -> str:
    if not bid:
        return ""
    r = db.q1("SELECT s.holder FROM staff s JOIN positions p ON p.id=s.position_id WHERE s.bureau_id=? AND p.critical=1 "
              "AND s.holder IS NOT NULL AND s.holder<>'' ORDER BY s.id LIMIT 1", bid)
    return r["holder"] if r else ""


def case_dict(r) -> dict:
    d = dict(r)
    d["full_name"] = vault.dec(d.pop("name_enc", None), _aad(d["id"])) or ""
    d["debt_list"] = json.loads(d.get("debt_list") or "[]")
    d["files"] = [{k: v for k, v in f.items() if k != "path"} | {"idx": i} for i, f in enumerate(json.loads(d.get("files") or "[]"))]
    d["status_label"] = STATUS.get(d["status"], d["status"])
    d["open"] = d["status"] in OPEN
    b = db.q1("SELECT code, name FROM bureaus WHERE id=?", d.get("bureau_id")) if d.get("bureau_id") else None
    d["bureau"] = (b["code"] or b["name"]) if b else ""
    return d


def cases(status: str | None = None) -> list[dict]:
    rows = db.q("SELECT * FROM expel_cases" + (" WHERE status=?" if status else "") + " ORDER BY id DESC", *([status] if status else []))
    return [case_dict(r) for r in rows]


def file_path(case_id: int, idx: int) -> Path:
    r = db.q1("SELECT files FROM expel_cases WHERE id=?", case_id)
    if not r:
        raise KeyError("Справу не знайдено")
    fs = json.loads(r["files"] or "[]")
    if not 0 <= idx < len(fs):
        raise KeyError("Файл не знайдено")
    return Path(fs[idx]["path"])


# ------------------------------------------------------------------ обґрунтування (локальний ШІ або шаблон)
def _template_text(f: dict) -> str:
    last = (f"Останній внесок надійшов {f['last_date']}." if f["last_date"] else "Внески від зазначеного члена Профспілки не надходили.")
    return (f"Станом на {f['as_of']} за зазначеним членом Профспілки обліковується заборгованість зі сплати членських "
            f"профспілкових внесків за {f['n_text']} ({f['months']}) на загальну суму {f['amount']} грн. {last} "
            f"Тривалість заборгованості досягла встановлених {f['limit_text']}, що є підставою для розгляду питання про виключення "
            f"з членів ППОС ОНЕУ, якщо заборгованість не буде погашено в строк, зазначений у повідомленні.")


def _numbers(s: str) -> set[str]:
    found = re.findall(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*", s)
    out = set()
    for x in found:
        x = re.sub(r"[ \u00a0\u202f]", "", x).replace(",", ".")
        out.add(x)
        out.update(x.split("."))              # «23.11.2026» дозволяє і «23», «11», «2026»
    return out


def compose_reason(f: dict) -> tuple[str, str]:
    """(текст, хто склав). ПІБ і контакти моделі не передаються; модель — лише локальна."""
    tpl = _template_text(f)
    if not ai.is_local():
        return tpl, "шаблон"
    prompt = (
        "Склади абзац обґрунтування (2–4 речення) для подання Головного бухгалтера до профспілкового комітету про розгляд "
        "питання щодо виключення члена Профспілки за несплату членських профспілкових внесків.\n"
        "Факти (інших не додавай):\n"
        f"- станом на: {f['as_of']}\n- тривалість заборгованості: {f['n_text']} ({f['months']})\n"
        f"- сума боргу: {f['amount']} грн\n- останній внесок: {f['last_date'] or 'не надходив'}\n"
        f"- спосіб сплати: {f['method']}\n- встановлена межа: {f['limit_text']}\n"
        f"- члену надсилається повідомлення зі строком погашення {f['notice_text']}\n"
        "Вимоги: офіційно-діловий стиль, українська мова; не називай ім'я — пиши «зазначений член Профспілки»; "
        "не посилайся на пункти Статуту чи закони; не вживай чисел і дат, яких немає у фактах; до 600 символів; "
        "без заголовків, списків і markdown. Відповідь — лише сам абзац."
    )
    try:
        txt = ai.complete(prompt, max_tokens=500, temperature=0.1)
    except Exception as e:  # noqa: BLE001
        log.warning("локальний ШІ недоступний: %s", e)
        return tpl, "шаблон"
    txt = re.sub(r"[*#_`>]+", "", txt or "").strip()
    txt = re.sub(r"\s+", " ", txt)
    allowed = set().union(*(_numbers(str(v)) for v in f.values()))
    if not 80 <= len(txt) <= 900 or not _numbers(txt) <= allowed or re.search(r"[A-Za-z]{4,}", txt):
        log.info("відповідь ШІ не пройшла перевірку — використано шаблон")
        return tpl, "шаблон"
    return txt, f"локальний ШІ ({ai.status().get('model') or 'модель'})"


# ------------------------------------------------------------------ документи
def _docx(case: dict, m: dict, d: dict, reason: str, out: Path) -> Path:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt

    st = dues.settings()
    o = org.current()
    fd = org.finance_director()
    head = o.get("director_display") or ""
    fd_name = org.format_name(fd.get("full_name") or "") if fd else ""
    basis = st.get("statute_basis") or dues.DEFAULTS["statute_basis"]
    name = m["full_name"] or "—"
    who = ", ".join(x for x in (m.get("bureau_code") or m.get("bureau") or "",
                               f"група {m['grp']}" if m.get("grp") else "", f"{m['course']} курс" if m.get("course") else "") if x)
    today = date.today()
    notice_due = today + timedelta(days=int(st["notice_days"]))
    iban = config.settings.mono_iban

    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(30), Mm(10), Mm(20), Mm(20)
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(14)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    style.paragraph_format.space_after = Pt(0)
    style.paragraph_format.line_spacing = 1.0

    def p(text="", bold=False, align=None, indent=True, size=None, after=0, italic=False):
        par = doc.add_paragraph()
        if align:
            par.alignment = align
        elif indent:
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            par.paragraph_format.first_line_indent = Mm(12.5)
        par.paragraph_format.space_after = Pt(after)
        run = par.add_run(text)
        run.bold, run.italic = bold, italic
        if size:
            run.font.size = Pt(size)
        return par

    def heading(org_line=True):
        if org_line:
            p(ORG_FULL.upper(), bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, size=12)
            p(f"(ППОС ОНЕУ, код ЄДРПОУ {o.get('edrpou') or config.settings.edrpou})", align=WD_ALIGN_PARAGRAPH.CENTER, size=12, after=12)

    def sign(role, person):
        p("", indent=False)
        t = doc.add_table(rows=1, cols=3)
        t.autofit = False
        for i, w in enumerate((Mm(80), Mm(40), Mm(50))):
            t.columns[i].width = w
            t.rows[0].cells[i].width = w
        t.rows[0].cells[0].text = role
        t.rows[0].cells[2].text = person or "______________"
        t.rows[0].cells[2].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    def page_break():
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # 1. Довідка
    heading()
    p("ДОВІДКА", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    p("про заборгованість зі сплати членських профспілкових внесків", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=12)
    p(f"Член ППОС ОНЕУ: {name}{(' (' + who + ')') if who else ''}.")
    p(f"Спосіб сплати внесків: {METHOD_TXT.get(d['method'], d['method'])}. Розмір внеску — {_uah(st['fee'])} грн на місяць. "
      f"Облік сплати ведеться з {_gen(d['start'])} за даними банківських рахунків ППОС ОНЕУ "
      f"(станом на {_fmt_d(case['as_of'])}).")
    p(f"Не сплачено внески за {dues.plural_months(case['debt_months'])}: {_months_text(case['debt_list'])}. "
      f"Сума заборгованості — {_uah(case['debt_amount'])} грн.", after=6)
    pays = [x for x in d.get("payments", [])][-12:]
    if pays:
        p("Внески, що надійшли (останні):", indent=False)
        t = doc.add_table(rows=1, cols=3)
        t.style = "Table Grid"
        for i, h in enumerate(("Дата", "Сума, грн", "Призначення платежу")):
            t.rows[0].cells[i].text = h
        for x in pays:
            row = t.add_row().cells
            row[0].text, row[1].text, row[2].text = _fmt_d(x["date"]), _uah(x["amount"]), (x["purpose"] or "")[:90]
        for row in t.rows:
            for i, w in enumerate((Mm(28), Mm(30), Mm(112))):
                row.cells[i].width = w
                for par in row.cells[i].paragraphs:
                    for r in par.runs:
                        r.font.size = Pt(11)
    else:
        p("Внески від члена за період обліку не надходили.")
    sign("Головний бухгалтер", fd_name)
    p(_fmt_d(today.isoformat()), indent=False)
    page_break()

    # 2. Повідомлення члену
    heading()
    p(f"Адресат: {name},\nчлен ППОС ОНЕУ{(' (' + who + ')') if who else ''}", align=WD_ALIGN_PARAGRAPH.RIGHT, after=12)
    p("ПОВІДОМЛЕННЯ", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    p("про заборгованість зі сплати членських профспілкових внесків", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=12)
    p(f"Повідомляємо, що станом на {_fmt_d(case['as_of'])} за Вами обліковується заборгованість зі сплати членських "
      f"профспілкових внесків за {dues.plural_months(case['debt_months'])} ({_months_text(case['debt_list'])}) "
      f"на суму {_uah(case['debt_amount'])} грн.")
    p(f"Просимо погасити заборгованість до {_fmt_d(notice_due.isoformat())} на поточний рахунок ППОС ОНЕУ {iban} "
      f"(АТ «Універсал Банк», код ЄДРПОУ {o.get('edrpou') or config.settings.edrpou}) з призначенням платежу «Членський внесок, "
      f"ПІБ, група, місяці».")
    p(f"Відповідно до {basis} у разі непогашення заборгованості питання про Ваше виключення з членів ППОС ОНЕУ буде "
      f"розглянуто на засіданні профспілкового комітету у Вашій присутності; про дату й місце засідання Вас буде повідомлено. "
      f"Якщо Ви без поважних причин відмовитеся бути присутніми, питання може бути розглянуто за Вашої відсутності.")
    p(f"Якщо внески сплачено або є поважні причини несплати — повідомте, будь ласка, Головного бухгалтера"
      f"{(' (' + fd.get('email') + ')') if fd and fd.get('email') else ''} або голову профбюро.")
    sign("Голова ППОС ОНЕУ", head)
    p(_fmt_d(today.isoformat()), indent=False)
    page_break()

    # 3. Подання
    heading()
    p("Профспілковому комітету ППОС ОНЕУ", align=WD_ALIGN_PARAGRAPH.RIGHT, after=12)
    p("ПОДАННЯ", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    p("про розгляд питання щодо виключення з членів ППОС ОНЕУ за несплату членських профспілкових внесків",
      bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=12)
    p(f"Прошу розглянути на засіданні профспілкового комітету питання про виключення з членів ППОС ОНЕУ члена профспілки: "
      f"{name}{(' (' + who + ')') if who else ''}.")
    p(reason)
    bh = _bureau_head(m.get("bureau_id"))
    p(f"Члену надіслано повідомлення з пропозицією погасити заборгованість до {_fmt_d(notice_due.isoformat())}."
      + (f" Голова профбюро: {bh}." if bh else ""))
    p("Додатки: 1) довідка про заборгованість; 2) копія повідомлення члену.", after=6)
    sign("Головний бухгалтер", fd_name)
    p(_fmt_d(today.isoformat()), indent=False)
    page_break()

    # 4. Проєкт постанови
    heading()
    p("ПРОФСПІЛКОВИЙ КОМІТЕТ", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    p("ПОСТАНОВА (ПРОЄКТ)", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=6)
    p("«___» ______________ 20___ р.          м. Одеса          № ______", align=WD_ALIGN_PARAGRAPH.CENTER, after=12)
    p("Про виключення з членів ППОС ОНЕУ", bold=True, indent=False, after=12)
    p(f"Розглянувши подання Головного бухгалтера щодо заборгованості члена профспілки ({name}) зі сплати членських профспілкових внесків "
      f"за {dues.plural_months(case['debt_months'])} ({_months_text(case['debt_list'])}) на суму {_uah(case['debt_amount'])} грн, "
      f"враховуючи, що заборгованість не погашено в строк, визначений у повідомленні, відповідно до {basis} "
      "профспілковий комітет (за — ____, проти — ____, утрималися — ____; рішення ухвалюється не менше ніж 2/3 голосів присутніх)")
    p("ПОСТАНОВЛЯЄ:", bold=True, indent=False)
    p(f"1. Виключити з членів ППОС ОНЕУ за несплату членських профспілкових внесків: {name}{(' (' + who + ')') if who else ''}.")
    p("2. Внести відповідні зміни до реєстру членів ППОС ОНЕУ (SPILKA).")
    p("3. Повідомити особу про прийняте рішення й роз'яснити право оскаржити його протягом місяця до вищого за рівнем "
      "профспілкового органу.")
    p("4. Контроль за виконанням постанови покласти на Головного бухгалтера.", after=6)
    sign("Голова ППОС ОНЕУ", head)

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def _build(case_id: int, d: dict, actor: str) -> dict:
    r = db.q1("SELECT * FROM expel_cases WHERE id=?", case_id)
    case = case_dict(r)
    m = _member(case["member_id"]) or {"full_name": case["full_name"], "bureau_id": case["bureau_id"]}
    st = dues.settings()
    facts = {"as_of": _fmt_d(case["as_of"]), "n_text": dues.plural_months(case["debt_months"]),
             "months": _months_text(case["debt_list"]), "amount": _uah(case["debt_amount"]),
             "last_date": _fmt_d((d.get("last_payment") or {}).get("date")) or "", "method": METHOD_TXT.get(d["method"], d["method"]),
             "limit_text": dues.plural_months(int(st["expel_months"])), "notice_text": f"{st['notice_days']} днів"}
    reason, who = compose_reason(facts)
    folder = config.settings.files_dir / "expel" / str(case_id)
    base = f"Vykliuchennia_sprava-{case_id}"
    files = []
    docx = _docx(case, m, d, reason, folder / f"{base}.docx")
    files.append({"fmt": "docx", "name": docx.name, "path": str(docx),
                  "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"})
    try:
        from .render import lo_convert
        pdf = lo_convert(docx, "pdf", folder)
        files.append({"fmt": "pdf", "name": pdf.name, "path": str(pdf), "mime": "application/pdf"})
    except Exception as e:  # noqa: BLE001
        log.warning("PDF не створено: %s", e)
    db.ex("UPDATE expel_cases SET files=?, ai=?, updated_at=?, updated_by=? WHERE id=?",
          json.dumps(files, ensure_ascii=False), who, db.now_iso(), actor, case_id)
    return {"files": files, "ai": who}


# ------------------------------------------------------------------ надсилання
def _recipients() -> list[str]:
    return [e for e in config.settings.expel_emails if e]


def send(case_id: int, actor: str = "system") -> dict:
    r = db.q1("SELECT * FROM expel_cases WHERE id=?", case_id)
    if not r:
        raise KeyError("Справу не знайдено")
    c = case_dict(r)
    if c["status"] not in OPEN:
        raise ValueError("Справу закрито")
    files = json.loads(r["files"] or "[]")
    subj = f"ППОС ОНЕУ: документи щодо виключення за несплату внесків — {c['full_name']} ({c['bureau']}), борг {dues.plural_months(c['debt_months'])}"
    body = (f"Автоматичне повідомлення VNESOK (справа № {case_id}).\n\n"
            f"Член ППОС ОНЕУ: {c['full_name']}, профбюро {c['bureau'] or '—'}.\n"
            f"Заборгованість: {dues.plural_months(c['debt_months'])} ({_months_text(c['debt_list'])}), {_uah(c['debt_amount'])} грн "
            f"станом на {_fmt_d(c['as_of'])}.\n\n"
            "У вкладенні — довідка про заборгованість, повідомлення члену, подання Головного бухгалтера й проєкт постанови "
            f"профспілкового комітету. Обґрунтування склав: {c.get('ai') or 'шаблон'}.\n"
            "Рішення ухвалює профспілковий комітет; після рішення змініть статус члена в SPILKA і позначте справу в VNESOK "
            "(Ризик-аналітика → Реєстр → Члени та внески).")
    atts = []
    for f in files:
        p = Path(f["path"])
        if p.exists():
            atts.append((f["name"], p.read_bytes(), f["mime"]))
    ok = False
    try:
        ok = mailer.send(_recipients(), subj, body, atts)
    except Exception as e:  # noqa: BLE001
        log.warning("лист не надіслано: %s", e)
    if not db.q1("SELECT 1 FROM notify_outbox WHERE ref=?", f"expel:{case_id}"):
        notify.enqueue("strike", f"⚠️ {subj}\n{body.split(chr(10) + chr(10), 1)[1]}", None,
                       [{"path": f["path"], "name": f["name"], "mime": f["mime"]} for f in files], ref=f"expel:{case_id}")
    status = "sent" if ok else "ready"
    db.ex("UPDATE expel_cases SET status=?, sent_at=?, sent_to=?, updated_at=?, updated_by=? WHERE id=?",
          status, db.now_iso() if ok else None, ", ".join(_recipients()) if ok else None, db.now_iso(), actor, case_id)
    db.audit(actor, "expel_send" if ok else "expel_ready", f"expel:{case_id}", {"mail": ok})
    try:
        notify.flush()
    except Exception as e:  # noqa: BLE001
        log.warning("Strike: %s", e)
    return {"mail": ok, "status": status}


def _short_notice(subject: str, body: str, ref: str) -> None:
    try:
        mailer.send(_recipients(), subject, body)
    except Exception as e:  # noqa: BLE001
        log.warning("лист не надіслано: %s", e)
    notify.enqueue("strike", f"{subject}\n{body}", ref=ref)


# ------------------------------------------------------------------ прохід (планувальник / після оновлення даних)
def run(actor: str = "system", today: date | None = None) -> dict:
    st = dues.settings()
    res = dues.compute(today)
    limit = int(st["expel_months"])
    open_by_member = {r["member_id"]: dict(r) for r in db.q("SELECT * FROM expel_cases WHERE status IN ('held','ready','sent')")}
    closed, created, held, sent = 0, [], 0, 0
    # 1) борг погашено (або член вибув) — справа закривається
    for mid, c in open_by_member.items():
        d = res["members"].get(mid)
        if d is None:
            db.ex("UPDATE expel_cases SET status='cancelled', note=?, updated_at=?, updated_by=? WHERE id=?",
                  "Член вибув із реєстру", db.now_iso(), actor, c["id"])
            closed += 1
        elif d["debt_months"] < limit or d["exempt"]:
            name = vault.dec(c["name_enc"], _aad(c["id"])) or ""
            db.ex("UPDATE expel_cases SET status='paid', note=?, updated_at=?, updated_by=? WHERE id=?",
                  f"Заборгованість погашено (станом на {_fmt_d(res['as_of'])} борг: {d['category']['label']})", db.now_iso(), actor, c["id"])
            closed += 1
            if c["status"] == "sent":
                _short_notice(f"ППОС ОНЕУ: справу № {c['id']} закрито — борг погашено ({name})",
                              f"За даними банку станом на {_fmt_d(res['as_of'])} заборгованість {name} зі сплати членських внесків "
                              f"погашено (борг: {d['category']['label']}). Документи щодо виключення не потрібні.", f"expel-paid:{c['id']}")
    # 2) нові справи
    for mid, d in res["members"].items():
        if mid in open_by_member and open_by_member[mid]["status"] in OPEN and not (d["debt_months"] < limit):
            continue
        if not d["reliable"] or d["exempt"] or d["debt_months"] < limit:
            continue
        prev = db.q1("SELECT debt_months, status FROM expel_cases WHERE member_id=? ORDER BY id DESC LIMIT 1", mid)
        if prev and prev["status"] in ("cancelled", "excluded") and d["debt_months"] <= (prev["debt_months"] or 0):
            continue                      # скасовану справу не відкриваємо знову, доки борг не зросте
        if prev and prev["status"] in OPEN:
            continue
        m = _member(mid)
        if not m:
            continue
        cid = db.ex("INSERT INTO expel_cases(member_id, ext_id, bureau_id, status, debt_months, debt_amount, debt_list, as_of, created_at, "
                    "updated_at, updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)", mid, m["ext_id"], m["bureau_id"], "held", d["debt_months"],
                    d["debt_amount"], json.dumps(d["debt_list"]), res["as_of"] or date.today().isoformat(), db.now_iso(), db.now_iso(), actor)
        db.ex("UPDATE expel_cases SET name_enc=? WHERE id=?", vault.enc(m["full_name"] or "—", _aad(cid)), cid)
        db.audit(actor, "expel_open", f"expel:{cid}", {"member_id": mid, "debt_months": d["debt_months"]})
        _build(cid, d, actor)
        created.append(cid)
    mass = int(st["mass_limit"] or 0)
    hold = (not st["auto_expel"]) or (mass > 0 and len(created) > mass)
    if created and hold:
        held = len(created)
        why = "автоматичне надсилання вимкнено" if not st["auto_expel"] else f"нових справ ({held}) більше за межу {mass}"
        _short_notice(f"ППОС ОНЕУ: {held} справ про виключення утримано — потрібне підтвердження",
                      f"Борг {dues.plural_months(limit)} і більше виявлено в {held} членів ({why}). Документи сформовано, але не надіслано: "
                      "перевірте спосіб сплати (зокрема відрахування зі стипендії) у VNESOK → Ризик-аналітика → Реєстр → «Члени та внески» "
                      "і натисніть «Надіслати утримані».", "expel-held")
    elif created:
        for cid in created:
            sent += send(cid, actor)["mail"]
    # 3) раніше сформовані, але не надіслані через відсутність пошти — повторна спроба
    if not created or not hold:
        for r in db.q("SELECT id FROM expel_cases WHERE status='ready'"):
            if mailer.configured():
                sent += send(r["id"], actor)["mail"]
    db.kv_set("expel_last_run", {"at": db.now_iso(), "created": len(created), "held": held, "closed": closed, "sent": sent,
                                 "as_of": res["as_of"]})
    return {"created": len(created), "held": held, "closed": closed, "sent": sent, "as_of": res["as_of"]}


def release_held(actor: str) -> dict:
    n = 0
    for r in db.q("SELECT id FROM expel_cases WHERE status='held'"):
        send(r["id"], actor)
        n += 1
    return {"released": n}


def set_status(case_id: int, status: str, note: str | None, actor: str) -> dict:
    if status not in ("excluded", "cancelled"):
        raise ValueError("Можна позначити лише «виключено» або «скасовано»")
    r = db.q1("SELECT * FROM expel_cases WHERE id=?", case_id)
    if not r:
        raise KeyError("Справу не знайдено")
    db.ex("UPDATE expel_cases SET status=?, note=?, updated_at=?, updated_by=? WHERE id=?",
          status, (note or "").strip()[:500] or None, db.now_iso(), actor, case_id)
    db.audit(actor, f"expel_{status}", f"expel:{case_id}", {"note": note})
    return case_dict(db.q1("SELECT * FROM expel_cases WHERE id=?", case_id))


def regenerate(case_id: int, actor: str) -> dict:
    r = db.q1("SELECT * FROM expel_cases WHERE id=?", case_id)
    if not r:
        raise KeyError("Справу не знайдено")
    d = dues.compute()["members"].get(r["member_id"])
    if not d:
        raise ValueError("Члена немає серед чинних — документи не потрібні")
    db.ex("UPDATE expel_cases SET debt_months=?, debt_amount=?, debt_list=?, as_of=? WHERE id=?",
          d["debt_months"], d["debt_amount"], json.dumps(d["debt_list"]), dues.compute()["as_of"], case_id)
    return _build(case_id, d, actor)


def due() -> bool:
    last = (db.kv_get("expel_last_run") or {}).get("at")
    return not last or last[:13] < db.now_iso()[:13]      # не частіше разу на годину
