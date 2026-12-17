"""Квартальні документи ризик-менеджменту: «Комплаєнс» і «План безперервності».

Орієнтовані на профбюро факультетів як першу лінію ризик-менеджменту (носіїв ризиків) та їхній актив.
Зберігаються в загальній таблиці documents (kind = compliance | bcp, half = номер кварталу), тож проходять той самий
шлях, що Звіт і Кошторис: ручні правки (overrides), підписання Головою і Головним бухгалтером, архів.

  * «Комплаєнс» за квартал Q — виконання зобов'язань у кварталі Q, ризики невідповідності, профбюро, план на Q+1.
  * «План безперервності» на квартал Q — критичні процеси, сценарії, кадрова безперервність профбюро, контакти.
Оформлення — ДСТУ 4163:2020 (гриф затвердження, підписи «Власне ім'я ПРІЗВИЩЕ»).
"""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import date
from pathlib import Path

from . import db, org, risks
from .periods import ROMAN_Q, Quarter

KINDS = {"compliance": "Комплаєнс", "bcp": "План безперервності"}

STATUS_TEXT = {"filed": "Подано", "pending": "Очікується", "na": "Не застосовується", "untracked": "До початку обліку"}

DEFAULT_PROCESSES = {
    "p1": {"name": "Облік членства та членських внесків", "owner": "Голови профбюро; Головний бухгалтер",
           "mtpd": "1 місяць", "rto": "10 робочих днів",
           "deps": "реєстр членів, заяви на вступ/вихід, VNESOK, банк",
           "recovery": "Відновити реєстр з резервної копії й паперових заяв; профбюро повторно подають звіт про рух членства."},
    "p2": {"name": "Матеріальна допомога та профспілкові виплати членам", "owner": "Голови профбюро; Голова",
           "mtpd": "2 тижні", "rto": "5 робочих днів",
           "deps": "заяви членів, рішення профкому, банк, КЕП Голови",
           "recovery": "Приймання заяв через профбюро на папері; виплати після відновлення доступу до банку за рішенням профкому."},
    "p3": {"name": "Звітність до ДПС та органів статистики", "owner": "Головний бухгалтер",
           "mtpd": "до граничного строку подання", "rto": "3 робочі дні",
           "deps": "дані бухобліку (VNESOK), КЕП, Електронний кабінет платника",
           "recovery": "Підготовка звітності за резервними даними банківської виписки; подання з резервного КЕП у межах строку."},
    "p4": {"name": "Кошторис, Звіт і внутрішні документи ППОС", "owner": "Голова; Головний бухгалтер",
           "mtpd": "1 місяць", "rto": "10 робочих днів",
           "deps": "VNESOK, шаблони, підписанти",
           "recovery": "Формування документів з архіву VNESOK; підписання вручну (КЕП або на папері)."},
    "p5": {"name": "Управління коштами (банківський рахунок, платежі)", "owner": "Голова; Головний бухгалтер",
           "mtpd": "1 тиждень", "rto": "2 робочі дні",
           "deps": "банк, КЕП, мобільний зв'язок",
           "recovery": "Звернення до банку щодо відновлення доступу; призупинення неневідкладних платежів."},
    "p6": {"name": "Комунікація з членами та представництво їхніх інтересів", "owner": "Голови профбюро",
           "mtpd": "3 дні", "rto": "1 день",
           "deps": "месенджери, сторінки профбюро, контакти старост",
           "recovery": "Резервні канали: другий месенджер, e-mail, контакти через старост груп."},
}

DEFAULT_SCENARIOS = {
    "s1": {"title": "Масовий вихід членів у зв'язку із закінченням навчання (4 і 6 курси)",
           "trigger": "наближення дати випуску; частка випускників у профбюро понад 20 %",
           "actions": "Заздалегідь сформувати кадровий резерв з 1–3 курсів; провести кампанію залучення першокурсників у вересні; "
                      "запропонувати членство вступникам до магістратури.",
           "responsible": "Голови профбюро"},
    "s2": {"title": "Зростання виходів за власним бажанням",
           "trigger": "квартальна частка виходів вища за попередній квартал або понад 3 %",
           "actions": "Опитати членів, що виходять, про причини; переглянути програми профбюро (культурно-масова, спортивна, оздоровлення); "
                      "інформувати про переваги членства.",
           "responsible": "Голови профбюро; Голова"},
    "s3": {"title": "Вакансія голови профбюро або іншої ключової посади",
           "trigger": "звільнення, випуск, тривала відсутність виконавця",
           "actions": "Тимчасове виконання обов'язків заступником (резервом); обрання нового виконавця на засіданні профбюро; "
                      "передача справ і контактів за описом.",
           "responsible": "Профбюро; Голова"},
    "s4": {"title": "Відключення електроенергії, повітряні тривоги, недоступність приміщень",
           "trigger": "надзвичайні обставини, воєнний стан",
           "actions": "Перехід на дистанційну роботу; засідання онлайн; документи — у хмарі й на папері; "
                      "строки подання звітності контролюються з мобільних пристроїв.",
           "responsible": "Голова; голови профбюро"},
    "s5": {"title": "Недоступність банку, КЕП або VNESOK",
           "trigger": "збої сервісів, втрата ключа, блокування доступу",
           "actions": "Резервний КЕП у кожного підписанта; банківські виписки як резервне джерело даних; "
                      "резервні копії тому даних VNESOK не рідше разу на тиждень.",
           "responsible": "Головний бухгалтер"},
    "s6": {"title": "Загроза несвоєчасного подання звітності",
           "trigger": "до граничного строку менше 5 робочих днів, звіт не готовий",
           "actions": "Призначити відповідального із заміною; підготувати звіт за наявними даними й подати в строк; "
                      "уточнюючий звіт — після виправлення.",
           "responsible": "Головний бухгалтер"},
}


def _signers() -> dict:
    o = org.current()
    fd = org.finance_director()
    return {
        "director": {"title": "Голова", "name": o.get("director_display") or "", "email": org.director_email()},
        "finance_director": {"title": "Головний бухгалтер", "name": org.format_name(fd.get("full_name") or "") if fd else "",
                             "email": (fd or {}).get("email", "")},
    }


def _header() -> dict:
    o = org.current()
    return {"org_name": o.get("name_short_doc") or "Первинна профспілкова організація студентів Одеського національного економічного університету",
            "org_short": "ППОС ОНЕУ", "code": o.get("edrpou") or "35991611", "address": o.get("address", "")}


def _ev_row(e: dict) -> dict:
    if e["status"] == "filed":
        st = "Подано " + risks._fmt_date(e["filed_on"]) + (" (із запізненням)" if e["late"] else "")
    elif e["overdue"]:
        st = "ПРОСТРОЧЕНО"
    else:
        st = STATUS_TEXT.get(e["status"], e["status"])
    if e.get("auto_note") and e["status"] == "na":
        st += f" ({e['auto_note']})"
    return {"title": e["title"], "basis": e["basis"] or "", "period": e["period_label"], "bureau": e["bureau_name"] or "",
            "due": risks._fmt_date(e["due"]), "responsible": e["responsible"] or "", "status": st,
            "flag": "overdue" if e["overdue"] else "late" if e["late"] else e["status"]}


def _risk_row(r: dict) -> dict:
    return {"code": r["code"], "title": r["title"], "p": r["probability"], "i": r["impact"], "score": r["score"],
            "level": (r["level"] or {}).get("label", "немає даних"), "owner": r["owner"] or "",
            "measures": r["measures"] or "", "due": risks._fmt_date(r["due"]), "status": r["status_label"],
            "financial": r["financial"], "bureau_id": r["bureau_id"], "category": r["category_label"]}


def build_compliance(q: Quarter, gen_date: date) -> dict:
    reg = risks.registry(gen_date)
    evts = risks.events(gen_date, back_days=500, ahead_days=200)
    in_q = [e for e in evts if q.start.isoformat() <= e["due"] <= q.end.isoformat()]
    nq = q.next()
    in_next = [e for e in evts if nq.start.isoformat() <= e["due"] <= nq.end.isoformat()]
    ppos_q = [e for e in in_q if e["group_key"] != "bureau"]
    summary = {
        "total": len([e for e in in_q if e["status"] not in ("na",)]),
        "filed_on_time": len([e for e in in_q if e["status"] == "filed" and not e["late"]]),
        "late": len([e for e in in_q if e["late"]]),
        "overdue": len([e for e in in_q if e["overdue"]]),
        "pending": len([e for e in in_q if e["status"] == "pending" and not e["overdue"]]),
        "untracked": len([e for e in in_q if e["status"] == "untracked"]),
        "na": len([e for e in in_q if e["status"] == "na"]),
    }
    legal = [_risk_row(r) for r in reg["risks"] if r["category"] == "legal" and r["status"] != "closed"]
    bureaus = []
    for b in reg["bureaus"]:
        prof = risks.bureau_profile(b["id"], gen_date)
        head = next((s for s in prof["staff"] if s["critical"] and s["holder"]), None)
        b_ev = [e for e in in_q + in_next if e["group_key"] == "bureau" and e["bureau_id"] == b["id"]]
        b_risks = [_risk_row(r) for r in reg["risks"] if r["bureau_id"] == b["id"] and r["status"] != "closed"]
        duties = []
        for e in [x for x in in_next if x["group_key"] == "bureau" and x["bureau_id"] == b["id"]]:
            duties.append(f"{e['title']} — до {risks._fmt_date(e['due'])}")
        duties += ["Своєчасно оформлювати заяви на вступ і вихід та передавати їх Головному бухгалтеру",
                   "Повідомляти про зміни у складі активу профбюро протягом 5 робочих днів",
                   "Подавати документи на матеріальну допомогу й профспілкові виплати з повним пакетом підтвердних документів"]
        for r in b_risks:
            if r["measures"]:
                duties.append(f"Виконати заходи щодо ризику {r['code']}: {r['measures']}" + (f" (до {r['due']})" if r["due"] else ""))
        bureaus.append({"id": b["id"], "name": b["name"], "code": b["code"] or "",
                        "head": head["holder"] if head else "", "members": prof["now"]["active"],
                        "obligations": [_ev_row(e) for e in b_ev], "risks": b_risks, "duties": duties})
    measures = [_risk_row(r) for r in reg["risks"] if r["status"] != "closed" and r["measures"]]
    lvl = reg["kpi"]["by_level"]
    conclusion = (f"У {ROMAN_Q[q.q]} кварталі {q.year} року з {summary['total']} строків подано вчасно {summary['filed_on_time']}, "
                  f"із запізненням — {summary['late']}, прострочено — {summary['overdue']}"
                  + (f", не відмічено до початку обліку — {summary['untracked']}" if summary["untracked"] else "")
                  + f". У реєстрі ризиків: критичних — {lvl['critical']}, високих — {lvl['high']}, помірних — {lvl['medium']}, "
                  f"низьких — {lvl['low']}. Профбюро факультетів як перша лінія ризик-менеджменту забезпечують виконання заходів, "
                  f"визначених у розділі 4; Головний бухгалтер здійснює моніторинг і звітує Голові щокварталу.")
    data = {
        "kind": "compliance", "quarter": q.key, "q": q.q, "year": q.year,
        "label": q.label, "title": f"КОМПЛАЄНС ППОС ОНЕУ за {q.label}",
        "subtitle": f"звіт про дотримання вимог законодавства, статуту й внутрішніх строків та план заходів на {nq.label}",
        "generated_on": gen_date.isoformat(), "header": _header(), "signers": _signers(),
        "text": {
            "intro": ("Комплаєнс складено відповідно до ДСТУ ISO 31000:2018 «Менеджмент ризиків. Принципи та настанови», "
                      "Податкового кодексу України (ст. 46, 49, 120, 133.4), Закону України «Про професійні спілки, їх права та "
                      "гарантії діяльності», Закону України «Про захист персональних даних» і Статуту ППОС ОНЕУ. "
                      "Застосовано модель трьох ліній: перша лінія — профбюро факультетів та їхній актив (носії ризиків), "
                      "друга — Головний бухгалтер (методика, моніторинг, комплаєнс), третя — ревізійна комісія (незалежна перевірка)."),
            "conclusion": conclusion,
        },
        "summary": summary, "obligations": [_ev_row(e) for e in ppos_q], "legal_risks": legal, "bureaus": bureaus,
        "next_obligations": [_ev_row(e) for e in in_next if e["group_key"] != "bureau"],
        "measures": measures, "kpi": reg["kpi"],
    }
    return data


def build_bcp(q: Quarter, gen_date: date) -> dict:
    reg = risks.registry(gen_date)
    st = risks.settings()
    grad = risks._next_graduation(q.start, st["graduation_md"])
    grad_in_q = q.start <= grad <= q.end
    grad_soon = q.end < grad <= q.next().next().end      # випуск протягом двох наступних кварталів — готувати резерв заздалегідь
    p4 = 1.0 - float(st["continue_to_master"])
    bureaus = []
    for b in reg["bureaus"]:
        prof = risks.bureau_profile(b["id"], gen_date)
        now = prof["now"]
        c = {int(k): int(v or 0) for k, v in (now["courses"] or {}).items()}
        vol = next((r for r in reg["risks"] if r["auto_key"] == f"exit_voluntary:{b['id']}"), None)
        rate = (vol or {}).get("calc", {}).get("прогнозна частка за квартал") if vol else None
        exp_vol = round((rate or 0) * now["active"], 1)
        exp_grad = round(p4 * c.get(4, 0) + c.get(6, 0), 1) if grad_in_q else 0.0
        posts = []
        for p in risks.positions():
            h = next((s for s in prof["staff"] if s["position_id"] == p["id"] and s["holder"]), None)
            if not h:
                risk, action = "вакантна", "Обрати виконавця на найближчому засіданні профбюро"
            else:
                graduating = h["course"] == 6 or (h["course"] == 4 and p4 > 0)
                gtxt = risks._fmt_date(grad.isoformat())
                if graduating and grad_in_q:
                    risk = f"випуск {gtxt} (у цьому кварталі)"
                elif graduating and grad_soon:
                    risk = f"випуск {gtxt}"
                else:
                    risk = "низький"
                if graduating and (grad_in_q or grad_soon):
                    action = (f"Передати справи резерву до {gtxt}" if h["reserve"]
                              else f"Визначити резерв (наступника) і підготувати передачу справ до {gtxt}")
                else:
                    action = "Резерв визначено" if h["reserve"] else "Рекомендовано визначити резерв"
            posts.append({"position": p["title"], "critical": bool(p["critical"]), "holder": (h or {}).get("holder") or "—",
                          "course": (h or {}).get("course") or "", "reserve": (h or {}).get("reserve") or "—",
                          "risk": risk, "action": action})
        bureaus.append({"id": b["id"], "name": b["name"], "code": b["code"] or "", "members": now["active"],
                        "exp_voluntary": exp_vol, "exp_graduation": exp_grad, "positions": posts})
    contacts = []
    s = _signers()
    contacts.append({"role": "Голова", "name": s["director"]["name"], "contact": s["director"]["email"]})
    contacts.append({"role": "Головний бухгалтер", "name": s["finance_director"]["name"], "contact": s["finance_director"]["email"]})
    for b in bureaus:
        head = next((p for p in b["positions"] if p["critical"]), None)
        contacts.append({"role": f"Голова профбюро {b['code'] or b['name']}", "name": head["holder"] if head else "—",
                         "contact": "через профбюро"})
    top = [_risk_row(r) for r in reg["risks"] if r["status"] != "closed" and r["level"] and r["level"]["key"] in ("high", "critical")]
    data = {
        "kind": "bcp", "quarter": q.key, "q": q.q, "year": q.year, "label": q.label,
        "title": f"ПЛАН БЕЗПЕРЕРВНОСТІ ДІЯЛЬНОСТІ ППОС ОНЕУ на {q.label}",
        "subtitle": "критичні процеси, сценарії порушень, кадрова безперервність профбюро факультетів",
        "generated_on": gen_date.isoformat(), "header": _header(), "signers": _signers(),
        "graduation": {"date": grad.isoformat(), "in_quarter": grad_in_q},
        "text": {
            "purpose": ("План визначає, як ППОС ОНЕУ та профбюро факультетів забезпечують безперервність критичних процесів "
                        "(облік членства, виплати членам, звітність, управління коштами, комунікація) у разі порушень — "
                        "відповідно до підходу ISO 22301:2019 і ДСТУ ISO 31000:2018. Профбюро як перша лінія відповідають за "
                        "безперервність роботи з членами свого факультету та кадровий резерв активу."),
            "review": ("План переглядається щокварталу разом із реєстром ризиків. Перевірка готовності — щонайменше раз на квартал "
                       "(перевірка контактів, резервних копій, наявності резерву на ключових посадах). Результати перевірки та зміни "
                       "фіксує Головний бухгалтер; план затверджує Голова."),
        },
        "processes": deepcopy(DEFAULT_PROCESSES), "scenarios": deepcopy(DEFAULT_SCENARIOS),
        "bureaus": bureaus, "contacts": contacts, "top_risks": top,
    }
    return data


def build(kind: str, q: Quarter, gen_date: date) -> dict:
    return build_compliance(q, gen_date) if kind == "compliance" else build_bcp(q, gen_date)


def checks(data: dict) -> list[dict]:
    from .reports import NAME_RE
    out = []

    def add(name, ok, detail="", level="error"):
        out.append({"name": name, "ok": bool(ok), "detail": detail, "level": level})
    s = data["signers"]
    for role, label in (("director", "Голова"), ("finance_director", "Головний бухгалтер")):
        nm = s[role]["name"]
        add(f"Підпис «{label}»: «Власне ім'я ПРІЗВИЩЕ» (ДСТУ 4163:2020, п. 5.22)", bool(NAME_RE.match(nm)), nm or "Не заповнено",
            "warn" if role == "finance_director" else "error")
    add("Внесено e-mail Головного бухгалтера для надсилання на підпис", bool(s["finance_director"]["email"]), "", "warn")
    add("Є профбюро факультетів (перша лінія)", bool(data.get("bureaus")),
        "Імпортуйте реєстр членів або додайте профбюро в «Ризик-аналітика → Реєстр → Дані профбюро».", "warn")
    if data["kind"] == "compliance":
        add("Немає прострочених зобов'язань у кварталі", data["summary"]["overdue"] == 0,
            f"Прострочено: {data['summary']['overdue']}", "warn")
        hc = [m for m in data.get("legal_risks", []) if m["level"] in ("Високий", "Критичний") and not m["measures"]]
        add("Для високих і критичних ризиків невідповідності визначено заходи", not hc, ", ".join(m["code"] for m in hc), "warn")
        add("Висновок заповнено", bool((data["text"].get("conclusion") or "").strip()))
    else:
        add("Для кожного критичного процесу визначено час відновлення", all((p.get("rto") or "").strip() for p in data["processes"].values()))
        no_head = [b["code"] or b["name"] for b in data["bureaus"] if not any(p["critical"] and p["holder"] != "—" for p in b["positions"])]
        add("У кожному профбюро є голова (ключова посада заповнена)", not no_head, ", ".join(no_head), "warn")
        no_res = [b["code"] or b["name"] for b in data["bureaus"]
                  if any(p["critical"] and p["holder"] != "—" and p["reserve"] == "—" for p in b["positions"])]
        add("Для голів профбюро визначено резерв (наступника)", not no_res, ", ".join(no_res), "warn")
    return out


# ------------------------------------------------------------------ документи (таблиця documents)
def generate(kind: str, quarter_key: str, actor: str, on: date | None = None, force_new_version: bool = False) -> dict:
    from . import reports
    on = on or date.today()
    q = Quarter.parse(quarter_key)
    existing = db.q1("SELECT * FROM documents WHERE kind=? AND half=? AND year=? AND status<>'void' ORDER BY version DESC LIMIT 1",
                     kind, q.q, q.year)
    overrides: dict = {}
    if existing and existing["status"] not in reports.LOCKED and not force_new_version:
        overrides = json.loads(existing["overrides"] or "{}")
    data = reports.apply_overrides(build(kind, q, on), overrides)
    data["checks"] = checks(data)
    now = db.now_iso()
    if existing and existing["status"] not in reports.LOCKED and not force_new_version:
        db.ex("UPDATE documents SET data=?, updated_at=?, updated_by=?, status='draft' WHERE id=?",
              json.dumps(data, ensure_ascii=False), now, actor, existing["id"])
        doc_id = existing["id"]
        db.audit(actor, "regenerate", f"doc:{doc_id}", {"kind": kind, "period": q.key})
    else:
        version = (existing["version"] + 1) if existing else 1
        doc_id = db.ex("INSERT INTO documents(kind,half,year,version,status,data,overrides,created_at,updated_at,created_by,updated_by) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?)", kind, q.q, q.year, version, "draft", json.dumps(data, ensure_ascii=False),
                       json.dumps(overrides, ensure_ascii=False), now, now, actor, actor)
        db.audit(actor, "create", f"doc:{doc_id}", {"kind": kind, "period": q.key, "version": version})
    return reports.get_doc(doc_id)


def edit(doc: dict, changes: dict, actor: str) -> dict:
    import re

    from . import reports
    ov = doc["overrides"]
    for path, value in changes.items():
        if not re.fullmatch(r"(text|processes|scenarios)\|[\w\-|.]+", path):
            raise ValueError(f"Поле не редагується: {path}")
        if value is None:
            ov.pop(path, None)
        else:
            ov[path] = str(value)
    q = Quarter(doc["half"], doc["year"])
    data = reports.apply_overrides(build(doc["kind"], q, date.fromisoformat(doc["data"]["generated_on"])), ov)
    data["checks"] = checks(data)
    db.ex("UPDATE documents SET data=?, overrides=?, updated_at=?, updated_by=?, status='draft' WHERE id=?",
          json.dumps(data, ensure_ascii=False), json.dumps(ov, ensure_ascii=False), db.now_iso(), actor, doc["id"])
    db.audit(actor, "edit", f"doc:{doc['id']}", changes)
    return reports.get_doc(doc["id"])


def suggested(on: date | None = None) -> dict:
    on = on or date.today()
    cur = Quarter.of(on)
    return {"compliance": {"period": cur.prev().key, "label": cur.prev().label},
            "bcp": {"period": cur.next().key, "label": cur.next().label},
            "quarters": [{"key": x.key, "label": x.label} for x in (cur.prev().prev(), cur.prev(), cur, cur.next())]}


# ------------------------------------------------------------------ DOCX / PDF
def render_docx(data: dict, out: Path) -> Path:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(297), Mm(210)
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(30), Mm(10), Mm(20), Mm(20)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Times New Roman", Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.paragraph_format.space_after = Pt(2)

    def para(text="", bold=False, size=None, align=None, italic=False, space_before=0, indent=False):
        p = doc.add_paragraph()
        if align == "center":
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif align == "right":
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        elif align == "justify":
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if indent:
            p.paragraph_format.first_line_indent = Mm(12.5)
        p.paragraph_format.space_before = Pt(space_before)
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        if size:
            r.font.size = Pt(size)
        return p

    def shade(cell, hex_fill):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_fill)
        tcPr.append(shd)

    def table(head, rows, widths, flags=None):
        t = doc.add_table(rows=1, cols=len(head))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, h in enumerate(head):
            c = t.rows[0].cells[i]
            c.text = ""
            r = c.paragraphs[0].add_run(h)
            r.bold, r.font.size = True, Pt(10)
            c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            shade(c, "E9E3F4")
        for n, row in enumerate(rows):
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = ""
                r = cells[i].paragraphs[0].add_run("" if v is None else str(v))
                r.font.size = Pt(10)
                if flags and flags[n] == "overdue":
                    r.font.color.rgb = RGBColor(0xB0, 0x1E, 0x1E)
                    r.bold = i == len(row) - 1
        t.autofit = False
        layout = OxmlElement("w:tblLayout")
        layout.set(qn("w:type"), "fixed")
        t._tbl.tblPr.append(layout)
        for i, w in enumerate(widths):
            t.columns[i].width = Mm(w)
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Mm(w)
        doc.add_paragraph()
        return t

    h, s = data["header"], data["signers"]
    # гриф затвердження (ДСТУ 4163:2020, п. 5.24)
    g = doc.add_table(rows=1, cols=2)
    g.alignment = WD_TABLE_ALIGNMENT.RIGHT
    left, right = g.rows[0].cells
    left.width, right.width = Mm(160), Mm(95)
    right.text = ""
    for i, line in enumerate(["ЗАТВЕРДЖУЮ", f"Голова {h['org_short']}", s['director']['name'] or '______________',
                              "«___» ______________ 20__ р."]):
        p = right.paragraphs[0] if i == 0 else right.add_paragraph()
        p.add_run(line).bold = i == 0
    para()
    para(h["org_name"], align="center", size=12)
    para(f"(код ЄДРПОУ {h['code']})", align="center", size=10, italic=True)
    para(data["title"], bold=True, align="center", size=14, space_before=6)
    para(data["subtitle"], align="center", italic=True)
    para()

    def section(num, title):
        para(f"{num}. {title}", bold=True, space_before=8)

    if data["kind"] == "compliance":
        section(1, "Загальні положення")
        para(data["text"]["intro"], align="justify", indent=True)
        sm = data["summary"]
        section(2, f"Виконання зобов'язань у {ROMAN_Q[data['q']]} кварталі {data['year']} року")
        para(f"Усього строків: {sm['total']}; подано вчасно — {sm['filed_on_time']}; із запізненням — {sm['late']}; "
             f"прострочено — {sm['overdue']}; очікується — {sm['pending']}; не застосовується — {sm['na']}"
             + (f"; до початку обліку — {sm['untracked']}" if sm["untracked"] else "") + ".", align="justify", indent=True)
        rows = [[i + 1, o["title"], o["basis"], o["period"], o["due"], o["responsible"], o["status"]] for i, o in enumerate(data["obligations"])]
        table(["№", "Зобов'язання", "Підстава", "Період", "Строк", "Відповідальний", "Стан"], rows or [["", "Зобов'язань у кварталі немає", "", "", "", "", ""]],
              [8, 60, 70, 25, 20, 32, 40], [o["flag"] for o in data["obligations"]] or None)
        section(3, "Ризики невідповідності (законодавство й документи)")
        rows = [[r["code"], r["title"], r["p"], r["i"], r["level"], r["measures"] or "—"] for r in data["legal_risks"]]
        table(["Код", "Ризик", "Ймовірн.", "Вплив", "Рівень", "Заходи"], rows or [["", "—", "", "", "", ""]], [18, 90, 16, 14, 24, 93])
        section(4, "Профбюро факультетів — перша лінія ризик-менеджменту")
        if not data["bureaus"]:
            para("Профбюро не внесено до VNESOK.", italic=True)
        for n, b in enumerate(data["bureaus"], start=1):
            para(f"4.{n}. Профбюро «{b['name']}»" + (f" ({b['code']})" if b["code"] else ""), bold=True, space_before=4)
            para(f"Голова профбюро: {b['head'] or 'не визначено'}. Членів профспілки: {b['members']}.", indent=True)
            if b["obligations"]:
                rows = [[o["title"], o["period"], o["due"], o["status"]] for o in b["obligations"]]
                table(["Зобов'язання профбюро", "Період", "Строк", "Стан"], rows, [120, 45, 30, 60], [o["flag"] for o in b["obligations"]])
            if b["risks"]:
                rows = [[r["code"], r["title"], r["level"], r["owner"], r["measures"] or "—", r["due"] or "—"] for r in b["risks"]]
                table(["Код", "Ризик", "Рівень", "Носій ризику", "Заходи", "Строк"], rows, [18, 78, 24, 45, 70, 20])
            para("Обов'язки профбюро та його активу на наступний квартал:", italic=True)
            for d in b["duties"]:
                p = doc.add_paragraph(style="List Bullet")
                p.add_run(d)
        section(5, "Зобов'язання на наступний квартал")
        rows = [[i + 1, o["title"], o["period"], o["due"], o["responsible"]] for i, o in enumerate(data["next_obligations"])]
        table(["№", "Зобов'язання", "Період", "Строк", "Відповідальний"], rows or [["", "—", "", "", ""]], [8, 120, 40, 25, 62])
        section(6, "Висновки")
        para(data["text"]["conclusion"], align="justify", indent=True)
    else:
        section(1, "Мета і сфера застосування")
        para(data["text"]["purpose"], align="justify", indent=True)
        section(2, "Критичні процеси та цільові строки відновлення")
        rows = [[p["name"], p["owner"], p["mtpd"], p["rto"], p["deps"], p["recovery"]] for p in data["processes"].values()]
        table(["Процес", "Власник", "Макс. допустима перерва", "Час відновлення", "Залежності", "Порядок відновлення"], rows,
              [45, 38, 26, 24, 50, 72])
        section(3, "Сценарії порушень і дії")
        rows = [[x["title"], x["trigger"], x["actions"], x["responsible"]] for x in data["scenarios"].values()]
        table(["Сценарій", "Ознаки", "Дії", "Відповідальний"], rows, [55, 50, 112, 38])
        section(4, "Кадрова безперервність профбюро факультетів")
        gr = data["graduation"]
        para(("Дата випуску " + risks._fmt_date(gr["date"]) + (" припадає на цей квартал." if gr["in_quarter"] else " — поза цим кварталом.")),
             indent=True)
        for n, b in enumerate(data["bureaus"], start=1):
            para(f"4.{n}. Профбюро «{b['name']}»" + (f" ({b['code']})" if b["code"] else "")
                 + f": членів — {b['members']}, очікувані виходи у кварталі — за власним бажанням ≈ {b['exp_voluntary']}, "
                   f"у зв'язку з випуском ≈ {b['exp_graduation']}.", bold=False, space_before=4)
            rows = [[p["position"] + (" *" if p["critical"] else ""), p["holder"], p["course"], p["reserve"], p["risk"], p["action"]]
                    for p in b["positions"]]
            table(["Посада", "Виконавець", "Курс", "Резерв (наступник)", "Ризик вакансії", "Дія"], rows, [45, 45, 12, 45, 35, 73])
        para("* — ключова посада.", italic=True, size=10)
        section(5, "Ризики, що загрожують безперервності (високі й критичні)")
        rows = [[r["code"], r["title"], r["level"], r["owner"], r["measures"] or "—"] for r in data["top_risks"]]
        table(["Код", "Ризик", "Рівень", "Носій ризику", "Заходи"], rows or [["", "Високих і критичних ризиків немає", "", "", ""]],
              [18, 95, 24, 50, 68])
        section(6, "Контакти та порядок оповіщення")
        rows = [[c["role"], c["name"] or "—", c["contact"] or "—"] for c in data["contacts"]]
        table(["Роль", "Особа", "Контакт"], rows, [80, 80, 95])
        para("Оповіщення: виконавець, що виявив порушення, — голова профбюро — Головний бухгалтер — Голова (не пізніше 1 робочого дня).",
             indent=True)
        section(7, "Тестування і перегляд плану")
        para(data["text"]["review"], align="justify", indent=True)
    para()
    para(f"Склав: Головний бухгалтер {s['finance_director']['name'] or '______________'}", space_before=8)
    para(f"Дата складання: {risks._fmt_date(data['generated_on'])}", size=10, italic=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def render(doc: dict, out_dir: Path, base: str) -> dict[str, Path]:
    from .render import lo_convert
    files: dict[str, Path] = {}
    docx = render_docx(doc["data"], out_dir / f"{base}.docx")
    files["docx"] = docx
    try:
        files["pdf"] = lo_convert(docx, "pdf", out_dir)
    except Exception as e:  # noqa: BLE001
        files["pdf_error"] = e  # type: ignore[assignment]
    return files
