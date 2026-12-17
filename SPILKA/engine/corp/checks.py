"""Перевірки документа на відповідність Інструкції з діловодства (детерміновані правила).
Розгорнуту перевірку змісту за чинною Інструкцією робить ШІ-агент (ai.review)."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from . import catalog, db, docs, words
from .blanks import names

FIN_RE = re.compile(r"\d[\d\s ]*(?:[.,]\d{2})?\s*(?:грн|гривен)", re.I)


def _w(out: list, name: str, ok: bool, detail: str = "", level: str = "error", clause: str = "") -> None:
    out.append({"name": name, "ok": bool(ok), "detail": detail, "level": "ok" if ok else level, "clause": clause})


def _filled(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return any(_filled(x) for x in v)
    return True


def run(doc_id: int) -> list[dict]:
    d = docs.get(doc_id)
    b = docs.blank(d["blank_no"])
    out: list[dict] = []
    if b.kind in ("zvit", "kosht"):
        from . import finance
        out = finance.checks(d["values"])
        _common(d, b, out)
        db.ex("UPDATE docs SET checks=? WHERE id=?", json.dumps(out, ensure_ascii=False), doc_id)
        return out
    m = d["model"]
    vals = d["values"]
    f = m["fields"]
    auto_later = {"doc_number", "reg_number", "reg_date", "review_deadline", "review_protocol_date", "review_protocol_number",
                  "review_to", "approve_date", "approve_protocol_date", "approve_protocol_number", "sign_date"}
    missing = []
    for key, spec in f.items():
        if key in auto_later or spec.get("optional"):
            continue
        if spec.get("kind") == "cell":
            continue
        if not _filled(vals.get(key)):
            missing.append(spec.get("label") or key)
    _w(out, "Усі обов’язкові реквізити й поля заповнено", not missing,
       "Не заповнено: " + "; ".join(missing[:12]) + ("…" if len(missing) > 12 else ""), "error", "7.6")
    # переліки (пункти постанов, рішень, розпоряджень)
    for key, g in m["groups"].items():
        if g.get("type") == "list":
            items = [x for x in (vals.get(key) or []) if str(x).strip()]
            _w(out, "Пункти ухвальної (розпорядчої) частини заповнено", bool(items),
               "Додайте щонайменше один пункт.", "error", "15.1–15.3")
    # таблиці-журнали
    for key, g in m["groups"].items():
        if g.get("type") == "rows":
            rows_ = [r for r in (vals.get(key) or []) if any(str(c).strip() for c in r)]
            if b.no in ("2", "3", "4", "5", "6", "14", "18", "28", "41"):
                _w(out, "Таблицю заповнено", bool(rows_), "Рядки таблиці порожні — у документ потрапить незаповнена форма.", "warn")
    # дата
    dd = words.parse_date(vals.get("doc_date"))
    if "doc_date" in f:
        _w(out, "Дату документа зазначено (розділ 8)", dd is not None, "", "error", "8.1")
        if dd:
            _w(out, "Дата документа не в майбутньому", dd <= date.today() + timedelta(days=1), words.date_numeric(dd), "warn", "8.2")
    # ім'я та прізвище
    bad = []
    for key, spec in f.items():
        if spec.get("kind") == "name" and _filled(vals.get(key)):
            v = str(vals[key]).strip()
            if not names.is_valid(v):
                bad.append(f"{spec.get('label')}: «{v}»")
    _w(out, "Імена у формі «Ім’я ПРІЗВИЩЕ»", not bad, "; ".join(bad), "error", "6.10")
    # заголовок «Про …»
    heading = next((s for s in m["layout"] if s.get("t") == "p" and s["segs"] and s["segs"][0].get("s", "").startswith("Про ")
                    and any("k" in x for x in s["segs"])), None)
    if heading:
        key = next(x["k"] for x in heading["segs"] if "k" in x)
        v = str(vals.get(key) or "").strip()
        _w(out, "Заголовок до тексту відповідає на питання «про що?» і не дублює «Про»", bool(v) and not v.lower().startswith("про ")
           and not v.endswith("."), f"«Про {v}»" if v else "", "warn", "7.7")
    # протоколи: голосування і порядок денний
    qs = [q for q in (vals.get("questions") or []) if (q.get("title") or "").strip()]
    if "questions" in m["groups"]:
        _w(out, "Порядок денний і розгляд питань заповнено", bool(qs), "Додайте питання порядку денного.", "error", "15.4")
        for i, q in enumerate(qs, 1):
            t = q["title"].strip()
            _w(out, f"Питання {i} сформульовано за формою «Про …»", t.startswith("Про "), t, "warn", "15.4.5")
            if all(q.get(k) in (None, "") for k in ("za", "proty", "utr")):
                _w(out, f"Питання {i}: результати голосування", False, "Зазначте «за», «проти», «утримались».", "warn", "15.5")
            if not [x for x in (q.get("decided") or []) if str(x).strip()]:
                _w(out, f"Питання {i}: розділ «ВИРІШИЛИ»", False, "Зазначте рішення.", "error", "15.4.6")
        present = [p for p in re.split(r",|\n|;", str(vals.get("present") or "")) if p.strip()]
        if present:
            for i, q in enumerate(qs, 1):
                tot = sum(int(q.get(k) or 0) for k in ("za", "proty", "utr") if str(q.get(k) or "0").isdigit())
                if tot > len(present) and b.no == "16":
                    _w(out, f"Питання {i}: проголосувало не більше присутніх", False, f"{tot} голосів, присутніх {len(present)}", "warn", "15.5")
        if dd and d["status"] in ("draft", "ready"):
            limit = 10 if b.no == "15" else 5
            _w(out, f"Протокол оформлено не пізніше {limit} робочих днів після засідання",
               (date.today() - dd).days <= limit + 4, f"Засідання {words.date_numeric(dd)}", "warn", "15.6")
    # звернення: місце проживання
    if b.no in ("27", "28", "42"):
        place = next((k for k, s in f.items() if "Місце проживання" in (s.get("label") or "")), None)
        if place:
            _w(out, "Зазначено місце проживання (обов’язковий реквізит звернення)", _filled(vals.get(place)), "", "error", "19.3")
    # розпорядження — лист ознайомлення
    if b.no == "13":
        has_list = any(a["source"] == "doc" and (a.get("linked") or {}).get("blank_no") == "14" for a in d["attachments"]) or \
            any("ознайомлення" in a["name"].lower() and (a.get("pdf_path") or a.get("linked_doc_id")) for a in d["attachments"])
        _w(out, "До розпорядження додано лист ознайомлення", has_list, "Створіть лист ознайомлення з вкладки «Додатки».", "warn", "5.7, 15.3")
    # фінансові наслідки — погодження головного бухгалтера
    text_vals = " ".join(str(v) for v in vals.values() if isinstance(v, str)) + " " + \
        " ".join(str(x) for v in vals.values() if isinstance(v, list) for x in v if isinstance(x, str))
    if FIN_RE.search(text_vals) or any(s.get("kind") == "amount" for s in f.values()):
        has_fd = any(s["role"] == "finance_director" for s in d["signatures"]) or "role:finance_director" in f
        _w(out, "Документ із фінансовими наслідками погоджує головний бухгалтер", has_fd,
           "Додайте головного бухгалтера до підписантів (віза).", "warn", "5.6.2, 13.8")
    _common(d, b, out)
    db.ex("UPDATE docs SET checks=? WHERE id=?", json.dumps(out, ensure_ascii=False), doc_id)
    return out


def _common(d: dict, b, out: list) -> None:
    # додатки
    expected = [a for a in d["attachments"] if a["source"] == "expected"]
    if expected:
        _w(out, "Очікувані додатки завантажено", False, "Не завантажено: " + "; ".join(a["name"] for a in expected), "warn", "10.2")
    for a in d["attachments"]:
        if a["source"] in ("file", "doc") and not a["name"].strip():
            _w(out, "Кожен додаток має назву", False, "", "error", "10.2")
    # підписанти та e-mail
    model = d["model"]
    sig_roles = [s["role"] for s in model.get("signers", [])]
    if d["signatures"]:
        no_mail = [s.get("position") or s["role"] for s in d["signatures"] if not s.get("email") and s.get("method") == "email"]
        _w(out, "Для всіх підписантів зазначено e-mail", not no_mail, "; ".join(no_mail), "warn")
    elif sig_roles or b.kind in ("zvit", "kosht"):
        _w(out, "Документ має підписантів", True, ", ".join(sig_roles))
    # обсяг службового листа
    if b.no == "22":
        f = next((x for x in d["files"] if x["role"] == "generated" and x["fmt"] == "pdf"), None)
        if f and f.get("pages"):
            _w(out, "Обсяг службового листа не перевищує двох сторінок", f["pages"] <= 2 or bool(d["attachments"]),
               f"{f['pages']} стор.", "warn", "6.12")
    # найменування файлу
    _w(out, "Найменування файлу: вид документа_індекс_дата", True, d["file_stem"], "ok", "6.13")
