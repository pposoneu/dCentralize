"""Бланк DOCX → модель полів для автозаповнення і назад: заповнений документ.

Обидва напрями проходять той самий детермінований обхід документа (`_Walker`), тож
ключі полів збігаються між аналізом і формуванням файлу.

Що робиться з бланком (вимога: «прибрати примітки і бланки «Додатків»»):
  * абзаци «Примітка. …» / «Примітка: …» і стовпці «Примітка» таблиць видаляються;
  * лінії для підпису («____________ /Ім’я ПРІЗВИЩЕ/») не друкуються — лишається посада й ім’я;
  * пояснювальні абзаци «/Заява подається через …/» видаляються;
  * блоки «Додаток: … на ___ арк.» / «Додатки: 1. … 2. …» замінюються одним місцем, де
    відмітка про наявність додатків формується автоматично з дозавантажених додатків
    (п. 10.3–10.4 Інструкції); назви з бланка стають «очікуваними додатками».

Розпізнані місця заповнення: дати «___» ___ 20__ р., реєстраційні індекси № __/20__, № __-З…,
підказки /…/, суми й кількості «______ (________) грн/осіб», навчальний рік, рік, час, телефон,
IBAN, e-mail, перемикачі «наявний / відсутній», підкреслення ____ ; таблиці-журнали (рядки),
таблиці з фіксованими рядками (клітинки), блоки розгляду питань у протоколах, переліки
пунктів (ПОСТАНОВЛЯЄ, ВИРІШИЛА, ЗОБОВ’ЯЗУЮ), підписи з ролями посадових осіб.
"""
from __future__ import annotations

import copy
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lxml import etree

from .. import words
from . import names
from .docx_ops import (PPOS, W, cell_paragraphs, cells, is_empty_p, p_align, p_bold, page_number_header_xml,
                       empty_header_xml, remove, replace_spans, rows, set_text, split_on_newlines, strip_ppos,
                       table_has_borders, text_of)

ORDINALS = ["", "першому", "другому", "третьому", "четвертому", "п’ятому", "шостому", "сьомому", "восьмому",
            "дев’ятому", "десятому", "одинадцятому", "дванадцятому", "тринадцятому", "чотирнадцятому",
            "п’ятнадцятому", "шістнадцятому", "сімнадцятому", "вісімнадцятому", "дев’ятнадцятому", "двадцятому"]

ORG_GEN = "Первинної профспілкової організації студентів Одеського національного економічного університету"

# ------------------------------------------------------------------ розпізнавання місць заповнення
_CYR = "А-ЯҐЄІЇа-яґєії’'"
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("sigline", re.compile(r"_{6,}(?=\s*/Ім’я ПРІЗВИЩЕ/)")),
    ("date", re.compile(r"«_{2,}»\s*_{3,}\s*20_{2,}\s*р\.?")),
    ("regnum", re.compile(r"№\s*_{2,}\s*/\s*20_{2,}")),
    ("regnum_sfx", re.compile(r"№\s*_{2,}-(?:Зв|МД|З)(?![" + _CYR + r"])")),
    ("regnum_any", re.compile(r"№\s*_{3,}")),
    ("amount", re.compile(r"_{3,}\s*\(_{3,}\)(?=\s*грн)")),
    ("count", re.compile(r"_{3,}\s*\(_{3,}\)(?=\s*(?:осіб|справ))")),
    ("ayear", re.compile(r"20_{2,}\s*/\s*20_{2,}")),
    ("year", re.compile(r"20_{2,}")),
    ("time", re.compile(r"_{2,}:_{2,}\s*[—–-]\s*_{2,}:_{2,}")),
    ("phone", re.compile(r"(?<=\+380)\s*_{3,}")),
    ("iban", re.compile(r"(?<=IBAN )UA_{2}\s*_{3,}\s*_{3,}")),
    ("email", re.compile(r"(?<=e-mail: )_{3,}|(?<=email: )_{3,}")),
    ("hint", re.compile(r"/(?=[^\s/_\d.,\x00])([^/\n\x00]*?[^\s/\x00])/")),
    ("agenda", re.compile(r"(?<=Про )…")),
    ("choice", re.compile(r"(?<![\w’'/])([" + _CYR + r"]{3,}) / ([" + _CYR + r"]{3,})(?![\w’'/])")),
    ("under", re.compile(r"_{3,}")),
]


@dataclass
class Slot:
    start: int
    end: int
    kind: str
    raw: str
    hint: str = ""
    options: list[str] = field(default_factory=list)


def find_slots(text: str) -> list[Slot]:
    taken = [False] * len(text)
    out: list[Slot] = []
    masked = text
    for kind, rx in PATTERNS:
        for m in rx.finditer(masked):
            a, b = m.span()
            if a == b or any(taken[a:b]):
                continue
            for i in range(a, b):
                taken[i] = True
            masked = masked[:a] + "\x00" * (b - a) + masked[b:]
            s = Slot(a, b, kind, text[a:b])
            if kind == "hint":
                s.hint = m.group(1).strip()
            elif kind == "choice":
                s.options = [m.group(1), m.group(2)]
            if kind != "sigline":
                out.append(s)
    out.sort(key=lambda s: s.start)
    return out


NUM_RE = re.compile(r"^(\d+)\.\s")
UNIT_HINT_RE = re.compile(r"^назва (постійної \(тимчасової\) комісії|комісії|органу|структурного підрозділу|підрозділу)", re.I)


def _norm(s: str) -> str:
    return " ".join((s or "").split())


# ------------------------------------------------------------------ ролі підписантів
def sig_role(left: str) -> str:
    t = _norm(left).lower()
    if t.startswith("передав"):
        return "transfer_from"
    if t.startswith("прийняв"):
        return "transfer_to"
    if t.startswith("присутній"):
        return "legal_director"
    if t.startswith("опис склав") or "юридичної комісії" in t:
        return "legal_director"
    if t.startswith("виконавець"):
        return "author"
    if t.startswith("головуючий"):
        return "chair"
    if t.startswith("секретар профспілкових зборів"):
        return "meeting_secretary"
    if "головний секретар" in t:
        return "chief_secretary"
    if "головний бухгалтер" in t or "фінансовий директор" in t:
        return "finance_director"
    if "кадровий облік" in t:
        return "hr_officer"
    if "з діловодства" in t:
        return "records_officer"
    if "мандатної" in t:
        return "mandate_director" if t.startswith(("голова", "директор")) else "mandate_secretary"
    if "лічильної" in t:
        return "count_director" if t.startswith(("голова", "директор")) else "count_secretary"
    if t.startswith("члени ревізійної"):
        return "audit_members"
    if "ревізійної комісії" in t:
        return "unit_dir:10"
    if t.startswith("члени комісії"):
        return "commission_members"
    if t in ("голова комісії", "директор комісії"):
        return "act_commission_director"
    if "комісії захисту прав студентів" in t:
        return "unit_dir:05"
    if "комісії масових заходів" in t:
        return "unit_dir:06"
    if "комісії масових комунікацій" in t:
        return "unit_dir:07"
    if "економічної комісії" in t:
        return "unit_dir:09"
    if t.startswith("секретар /назва") or t.startswith("секретар /"):
        return "unit_secretary"
    if t.startswith(("голова /назва", "директор /назва")):
        return "unit_dir"
    if t.startswith(("голова первинної", "директор первинної")):
        return "director"
    if t.startswith("/посада/"):
        return "author"
    return "signer"


ROLE_TITLES = {
    "director": "Голова Профспілки", "chief_secretary": "Головний секретар", "finance_director": "Головний бухгалтер",
    "legal_director": "Голова юридичної комісії", "hr_officer": "Відповідальний за кадровий облік",
    "records_officer": "Відповідальна особа з діловодства", "unit_dir": "Голова підрозділу (комісії)",
    "unit_secretary": "Секретар підрозділу (комісії)", "chair": "Головуючий", "meeting_secretary": "Секретар зборів",
    "author": "Автор документа", "applicant": "Заявник", "representative": "Представник підписантів",
    "transfer_from": "Особа, яка передає", "transfer_to": "Особа, яка приймає",
    "mandate_director": "Голова мандатної комісії", "mandate_secretary": "Секретар мандатної комісії",
    "count_director": "Голова лічильної комісії", "count_secretary": "Секретар лічильної комісії",
    "audit_members": "Члени ревізійної комісії", "commission_members": "Члени комісії",
    "act_commission_director": "Голова комісії (акт)", "signer": "Підписант", "rector": "Ректор ОНЕУ",
    "executor": "Виконавець",
}


def role_title(role: str, units: dict | None = None) -> str:
    if role.startswith("unit_dir:"):
        code = role.split(":", 1)[1]
        u = (units or {}).get(code) or {}
        return "Голова " + (u.get("gen") or f"підрозділу {code}")
    return ROLE_TITLES.get(role, role)


# ------------------------------------------------------------------ модель бланка
@dataclass
class Occ:
    """Входження поля в абзаці (для формування файлу)."""
    p: Any
    start: int
    end: int
    key: str
    kind: str
    fmt: str = ""          # date: blank|numeric; name: dat|nom; case: upper|lower
    raw: str = ""


class Model:
    def __init__(self) -> None:
        self.fields: dict[str, dict] = {}
        self.layout: list[dict] = []
        self.occ: list[Occ] = []
        self.groups: dict[str, dict] = {}
        self.expected_attachments: list[dict] = []
        self.signers: list[dict] = []
        self.has_unit = False
        self.counter = 0

    def new_key(self) -> str:
        self.counter += 1
        return f"f{self.counter}"

    def add_field(self, key: str, **kw) -> str:
        if key not in self.fields:
            self.fields[key] = kw
        else:
            f = self.fields[key]
            for k, v in kw.items():
                f.setdefault(k, v)
            f["count"] = f.get("count", 1) + 1
        return key

    def as_dict(self) -> dict:
        return {"fields": self.fields, "layout": self.layout, "groups": self.groups,
                "expected_attachments": self.expected_attachments, "signers": self.signers, "has_unit": self.has_unit}


SHARED_LABELS = {
    "doc_date": "Дата документа", "doc_number": "Реєстраційний індекс", "in_ref_number": "На № (індекс вхідного документа)",
    "in_ref_date": "Дата вхідного документа", "reg_date": "Дата реєстрації", "reg_number": "Реєстраційний індекс",
    "review_protocol_date": "Дата протоколу розгляду", "review_protocol_number": "№ протоколу розгляду",
    "review_deadline": "Строк розгляду до", "review_to": "Передано на розгляд",
    "approve_date": "Дата затвердження (гриф)", "approve_protocol_date": "Дата протоколу затвердження",
    "approve_protocol_number": "№ протоколу затвердження", "base_kind": "Вид документа, до якого складено",
    "base_date": "Дата документа-підстави", "base_number": "№ документа-підстави",
    "basis_date": "Дата протоколу (підстава)", "basis_number": "№ протоколу (підстава)",
    "present": "Присутні", "invited": "Запрошені", "chair": "Головував на засіданні",
    "author_position": "Посада автора", "addressee_position": "Посада адресата (у давальному відмінку)",
    "addressee_name": "Ім’я ПРІЗВИЩЕ адресата (у давальному відмінку)", "unit": "Структурний підрозділ (комісія, орган)",
    "sign_date": "Дата підпису", "applicant_group": "Група", "applicant_faculty": "Факультет",
    "applicant_phone": "Телефон заявника", "applicant_email": "E-mail заявника", "applicant_course": "Курс",
    "executor_phone": "Телефон виконавця",
}


class _Walker:
    """Обхід підготовленого документа: збирає модель і входження полів."""

    def __init__(self, body, blank_no: int | None) -> None:
        self.body = body
        self.no = blank_no
        self.m = Model()
        self.zone_stack: list[str] = []

    # ---------------------------------------------------------- допоміжне
    def _seg(self, text: str, slots: list[Slot], keys: list[str]) -> list[dict]:
        segs, pos = [], 0
        for s, k in zip(slots, keys):
            if s.start > pos:
                segs.append({"s": text[pos:s.start]})
            if k:
                segs.append({"k": k})
            else:
                segs.append({"s": s.raw})
            pos = s.end
        if pos < len(text):
            segs.append({"s": text[pos:]})
        return segs

    def _field_for(self, s: Slot, text: str, ctx: dict) -> tuple[str, str]:
        """Повертає (ключ, формат) для місця заповнення з урахуванням контексту."""
        zone = ctx.get("zone", "body")
        self._seg_cur = ctx.get("_seg")
        before = text[:s.start]
        bl = before.lower()
        kind = s.kind
        m = self.m
        fmt = ""
        if kind == "date":
            if zone == "header" and "doc_date" not in ctx.get("used", set()):
                key = "doc_date"
            elif zone == "inref":
                key = "in_ref_date"
            elif zone == "mark":
                if "строк розгляду до" in bl[-40:]:
                    key = "review_deadline"
                elif "протокол від" in bl[-30:]:
                    key = "review_protocol_date"
                else:
                    key = "reg_date"
            elif zone == "grif_approve":
                key = "approve_date"
            elif zone == "grif_protocol":
                key = "approve_protocol_date"
            elif zone == "applicant_sign":
                key = "doc_date" if not ctx.get("has_header_date") else "sign_date"
            elif zone == "base":
                key = "base_date"
            elif bl.rstrip().endswith("до протоколу від") or (bl.rstrip().endswith("від") and ctx.get("p_index_base")):
                key = "base_date"
            elif "підстава: протокол" in bl.lower() and bl.rstrip().endswith("від"):
                key = "basis_date"
            else:
                key = m.new_key()
            fmt = "blank"
            m.add_field(key, kind="date", label=SHARED_LABELS.get(key) or self._label(text, s), context=_norm(text)[:160])
            return key, fmt
        if kind in ("regnum", "regnum_sfx", "regnum_any"):
            if zone == "header" and "doc_number" not in ctx.get("used", set()) and kind == "regnum":
                key = "doc_number"
            elif zone == "inref":
                key = "in_ref_number"
            elif zone == "mark":
                key = "review_protocol_number" if "протокол від" in bl[-60:] else "reg_number"
            elif zone == "grif_protocol":
                key = "approve_protocol_number"
            elif zone == "base" or ctx.get("p_index_base"):
                key = "base_number"
            elif "підстава: протокол" in bl:
                key = "basis_number"
            elif "облікова картка" in bl:
                key = "doc_number"
            else:
                key = m.new_key()
            fmt = {"regnum": "year", "regnum_sfx": "sfx", "regnum_any": "any"}[kind]
            m.add_field(key, kind="regnum", label=SHARED_LABELS.get(key) or self._label(text, s), template=s.raw,
                        context=_norm(text)[:160])
            return key, fmt
        if kind == "hint":
            h = _norm(s.hint)
            hl = h.lower()
            if UNIT_HINT_RE.match(hl) or hl.startswith("назва постійної (тимчасової) комісії, профбюро") or hl.startswith("назва комісії, профбюро"):
                m.has_unit = True
                m.add_field("unit", kind="unit", label=SHARED_LABELS["unit"])
                fmt = "acc" if bl.rstrip().endswith("про") else "gen"
                return "unit", fmt
            if h == "Ім’я ПРІЗВИЩЕ":
                role = ctx.get("name_role")
                if callable(role):
                    role = role(s)
                if role and role.startswith("@"):
                    key = role[1:]
                    m.add_field(key, kind="name", label=SHARED_LABELS.get(key, key))
                    return key, ""
                if role:
                    key = f"role:{role}"
                    fmt = "dat" if ctx.get("dative") else ""
                    m.add_field(key, kind="name", label=role_title(role), role=role)
                    if role not in [x["role"] for x in m.signers] and ctx.get("signature"):
                        m.signers.append({"role": role, "label": role_title(role), "position": ctx.get("position", "")})
                    return key, fmt
                key = m.new_key()
                m.add_field(key, kind="name", label=self._label(text, s))
                return key, ""
            if hl.startswith("ім’я прізвище, ім’я прізвище"):
                key = "present" if "присутні" in bl else "invited" if "запрошені" in bl else m.new_key()
                m.add_field(key, kind="people", label=SHARED_LABELS.get(key) or self._label(text, s), hint=h, multiline=True)
                return key, ""
            if hl.startswith("ім’я прізвище, посада") and "головував" in bl:
                m.add_field("chair", kind="text", label=SHARED_LABELS["chair"], hint=h)
                return "chair", ""
            if hl == "посада" and (zone == "sig" or bl.strip().lower().startswith("я,")):
                m.add_field("author_position", kind="text", label=SHARED_LABELS["author_position"], hint="посада")
                return "author_position", ("upper" if zone == "sig" else "lower")
            if hl.startswith("посада особи, якій адресується"):
                m.add_field("addressee_position", kind="text", label=SHARED_LABELS["addressee_position"], hint=h)
                return "addressee_position", ""
            if hl == "назва виду документа" and ctx.get("p_index_base"):
                m.add_field("base_kind", kind="text", label=SHARED_LABELS["base_kind"], hint="у родовому відмінку, напр. «розпорядження голови»")
                return "base_kind", ""
            if hl in ("число", "кількість"):
                key = m.new_key()
                m.add_field(key, kind="int", label=self._label(text, s), hint=h)
                return key, ""
            key = m.new_key()
            optional = bool(re.match(r"^(або|за потреби|для осіб)", hl))
            options = []
            if " або «" in h or "або «" in h:
                options = [x.strip(" «»") for x in re.findall(r"«([^»]+)»", h)]
            multiline = len(h) > 55 or len(_norm(text)) - len(s.raw) < 8
            m.add_field(key, kind="text", label=self._label(text, s, hint=h), hint=h, multiline=multiline,
                        options=options or None, optional=optional or None, context=_norm(text)[:200])
            return key, ("optional" if optional else "")
        if kind == "agenda":
            key = m.new_key()
            m.add_field(key, kind="text", label="Питання порядку денного «Про …»", hint="…")
            return key, ""
        if kind in ("amount", "count"):
            key = m.new_key()
            m.add_field(key, kind=kind, label=self._label(text, s), context=_norm(text)[:160])
            return key, ""
        if kind == "ayear":
            key = m.new_key()
            m.add_field(key, kind="ayear", label="Навчальний рік", context=_norm(text)[:160])
            return key, ""
        if kind == "year":
            key = m.new_key()
            m.add_field(key, kind="year", label=self._label(text, s) or "Рік", context=_norm(text)[:160])
            return key, ""
        if kind == "time":
            key = m.new_key()
            m.add_field(key, kind="time", label="Час проведення")
            return key, ""
        if kind == "phone":
            key = "applicant_phone" if zone == "addressee" else ctx.get("phone_key") or m.new_key()
            m.add_field(key, kind="phone", label=SHARED_LABELS.get(key) or "Телефон")
            return key, ""
        if kind == "email":
            key = "applicant_email" if zone == "addressee" else m.new_key()
            m.add_field(key, kind="email", label=SHARED_LABELS.get(key) or "E-mail")
            return key, ""
        if kind == "iban":
            key = m.new_key()
            m.add_field(key, kind="iban", label="IBAN")
            return key, ""
        if kind == "choice":
            key = m.new_key()
            m.add_field(key, kind="choice", label=self._label(text, s), options=s.options)
            return key, ""
        # under
        after = text[s.end:s.end + 30].lower().lstrip()
        brs = bl.rstrip()
        if after.startswith("курсу"):
            m.add_field("applicant_course", kind="text", label=SHARED_LABELS["applicant_course"], short=True)
            return "applicant_course", ""
        if brs.endswith("групи") or (after.startswith("групи") and (zone == "addressee" or brs.endswith("студенти"))):
            m.add_field("applicant_group", kind="text", label=SHARED_LABELS["applicant_group"], short=True)
            return "applicant_group", ""
        if after.startswith("факультету") and (zone == "addressee" or "студент" in bl or "групи" in bl):
            m.add_field("applicant_faculty", kind="text", label=SHARED_LABELS["applicant_faculty"], short=True)
            return "applicant_faculty", ""
        if zone == "addressee":
            key = m.new_key()
            m.add_field(key, kind="text", label=SHARED_LABELS.get(key) or self._label(text, s), short=True)
            return key, ""
        if zone == "mark" and "передано на розгляд" in bl[-25:]:
            m.add_field("review_to", kind="text", label=SHARED_LABELS["review_to"])
            return "review_to", ""
        key = m.new_key()
        short = len(s.raw) <= 8
        m.add_field(key, kind="text", label=self._label(text, s), short=short, context=_norm(text)[:200])
        return key, ""

    _seg_cur: tuple[int, int] | None = None

    def _label(self, text: str, s: Slot, hint: str = "") -> str:
        a0, b0 = self._seg_cur or (0, len(text))
        if hint:
            h = hint[:1].upper() + hint[1:]
            if len(hint) < 25:
                pre = _norm(re.sub(r"/[^/]*/|[_«»]+", " ", text[:s.start])).strip(" :,.—-(")
                pre = re.sub(r"^\d+\.\s*", "", pre)
                if len(pre) > 3:
                    if len(pre) > 60:
                        pre = "…" + pre[-58:]
                    return f"{pre} — {hint}"
            return h
        before = re.sub(r"[_«»]+", " ", text[a0:s.start])
        if len(_norm(before).strip(" :,.—-")) < 6:
            before = re.sub(r"/[^/]*/|[_«»]+", " ", text[:s.start])
        after = re.sub(r"[_«»]+", " ", text[s.end:b0])
        b = _norm(before)[-48:]
        if " " in b and len(b) >= 40:
            b = b[b.index(" ") + 1:]
        a = _norm(after)[:26]
        if " " in a and len(a) >= 24:
            a = a[:a.rindex(" ")]
        b = b.strip(" :,.(—-")
        a = a.strip(" :,.()—-")
        if b and a:
            return f"{b} … {a}"
        return b or a or "Значення"

    # ---------------------------------------------------------- абзаци
    def paragraph(self, p, ctx: dict, register: bool = True) -> dict:
        text = text_of(p)
        if not text.strip():
            return {"t": "br"}
        slots = find_slots(text)
        keys = []
        used = ctx.setdefault("used", set())
        for si, s in enumerate(slots):
            if not register:
                keys.append("")
                continue
            ctx["_seg"] = (slots[si - 1].end if si else 0, slots[si + 1].start if si + 1 < len(slots) else len(text))
            k, fmt = self._field_for(s, text, ctx)
            used.add(k)
            keys.append(k)
            self.m.occ.append(Occ(p, s.start, s.end, k, s.kind, fmt, s.raw))
        return {"t": "p", "segs": self._seg(text, slots, keys), "align": p_align(p), "bold": p_bold(p)}

    # ---------------------------------------------------------- таблиці
    def table(self, tbl, ctx: dict) -> dict:
        rs = rows(tbl)
        txt = [[_norm(text_of(tc)) for tc in cells(tr)] for tr in rs]
        flat = " ".join(" ".join(r) for r in txt)
        bordered = table_has_borders(tbl)
        if not bordered and len(rs) == 1 and len(txt[0]) == 2 and re.match(r"^«_+»", txt[0][0]) and "/Ім’я ПРІЗВИЩЕ/" in txt[0][1]:
            return self._layout_table(tbl, {**ctx, "zone": "applicant_sign", "signature": True,
                                            "name_role": ctx.get("signer_role", "applicant"), "position": "Заявник"})
        # підписи: 2 стовпці, правий — /Ім’я ПРІЗВИЩЕ/
        if not bordered and all(len(r) == 2 for r in txt) and any(r[1].endswith("/Ім’я ПРІЗВИЩЕ/") and r[0] for r in txt):
            return self._sig_table(tbl, ctx)
        # шапка: дата · номер · м. Одеса
        if not bordered and "м. Одеса" in flat:
            return self._layout_table(tbl, {**ctx, "zone": "header"})
        if not bordered and len(rs) == 1 and len(txt[0]) == 2 and txt[0][1].startswith("На №"):
            return self._layout_table(tbl, {**ctx, "zone": "header"}, zones=["header", "inref"])
        if not bordered and len(rs) == 1 and len(txt[0]) == 2 and ("від:" in txt[0][0] or txt[0][0] == "") and \
                re.match(r"^(Голові|Директору|Ректорові|/Посада особи|/Найменування)", txt[0][1]):
            return self._addressee_table(tbl, ctx)
        if not bordered:
            return self._layout_table(tbl, ctx)
        return self._data_table(tbl, ctx, txt)

    def _layout_table(self, tbl, ctx: dict, zones: list[str] | None = None) -> dict:
        out = []
        for tr in rows(tbl):
            row = []
            for ci, tc in enumerate(cells(tr)):
                c = dict(ctx)
                if zones and ci < len(zones):
                    c["zone"] = zones[ci]
                row.append({"paras": [self.paragraph(p, c) for p in cell_paragraphs(tc)]})
            out.append(row)
        return {"t": "tbl", "kind": "layout", "rows": out}

    def _addressee_table(self, tbl, ctx: dict) -> dict:
        tr = rows(tbl)[0]
        left, right = cells(tr)
        ps = cell_paragraphs(right)
        texts = [_norm(text_of(p)) for p in ps]
        out_right = []
        head = texts[0] if texts else ""
        if head.startswith("/Посада особи"):
            addr_role = "@addressee_name"
        elif head.startswith("Ректорові"):
            addr_role = "rector"
        elif head.startswith(("Голові /назва", "Директору /назва")):
            addr_role = "unit_dir"
        elif "комісії захисту прав студентів" in " ".join(texts[:2]):
            addr_role = "unit_dir:05"
        elif head.startswith(("Голові", "Директору")):
            addr_role = "director"
        else:
            addr_role = None
        seen_names = [0]
        after_from = [False]        # після рядка «студента(-ки) …» / «від …» ім'я — заявника, не адресата

        def name_role(_s):
            seen_names[0] += 1
            if seen_names[0] == 1 and addr_role and not after_from[0]:
                return addr_role
            return "applicant"

        for i, p in enumerate(ps):
            t = texts[i]
            c = {**ctx, "zone": "addressee"}
            if t.startswith("представник:"):
                c["name_role"] = "representative"
            else:
                if t.lower().startswith(("студент", "від ")):
                    after_from[0] = True
                c["name_role"] = name_role
                # давальний відмінок для адресата
                c["dative"] = seen_names[0] == 0 and bool(addr_role) and not after_from[0]
            if t.startswith("/Посада, Ім’я ПРІЗВИЩЕ") or t.startswith("/Найменування"):
                c = {**ctx, "zone": "body"}
            out_right.append(self.paragraph(p, c))
        lp = [self.paragraph(p, {**ctx, "zone": "body"}) for p in cell_paragraphs(left)]
        if addr_role and not addr_role.startswith("@"):
            self.m.fields.get(f"role:{addr_role}", {}).setdefault("note", "в адресаті — у давальному відмінку")
        return {"t": "tbl", "kind": "addressee", "rows": [[{"paras": lp}, {"paras": out_right}]]}

    def _sig_table(self, tbl, ctx: dict) -> dict:
        out = []
        for tr in rows(tbl):
            cs = cells(tr)
            left = _norm(text_of(cs[0]))
            role = sig_role(left) if left else None
            row = []
            for ci, tc in enumerate(cs):
                c = {**ctx, "zone": "sig", "signature": True, "name_role": role, "position": left}
                if role in ("signer",) and ci == 1:
                    c["name_role"] = None
                row.append({"paras": [self.paragraph(p, c) for p in cell_paragraphs(tc)]})
            out.append(row)
        return {"t": "tbl", "kind": "sig", "rows": out}

    @staticmethod
    def _grid(tr) -> list[str]:
        out = []
        for tc in cells(tr):
            tcpr = tc.find(W + "tcPr")
            span = 1
            if tcpr is not None and tcpr.find(W + "gridSpan") is not None:
                span = int(tcpr.find(W + "gridSpan").get(W + "val") or 1)
            out.append(_norm(text_of(tc)))
            out.extend([""] * (span - 1))
        return out

    def _data_table(self, tbl, ctx: dict, txt: list[list[str]]) -> dict:
        rs = rows(tbl)
        grid = [self._grid(tr) for tr in rs]
        num_idx = None
        for i, r in enumerate(txt[:4]):
            vals = [v for v in r if v]
            if len(vals) >= 2 and all(v.isdigit() for v in vals) and [int(v) for v in vals] == list(range(1, len(vals) + 1)):
                num_idx = i
                break
        header_end = num_idx + 1 if num_idx is not None else 1
        header = grid[:num_idx] if num_idx is not None else grid[:1]
        ncols = max(len(r) for r in grid)
        cols = [""] * ncols
        for hr in header:
            for i, v in enumerate(hr[:ncols]):
                if v:
                    cols[i] = v  # нижній рядок шапки уточнює верхній
        data = txt[header_end:]
        data_rows = rs[header_end:]

        def empty_row(r):
            return all((not v) or v.isdigit() or v == "…" for v in r[:1]) and all(not v for v in r[1:])

        # таблиця з двома стовпцями «Реквізит | Відомості»
        key = f"t{len(self.m.groups) + 1}"
        if data and all(empty_row(r) for r in data):
            self.m.groups[key] = {"type": "rows", "cols": cols, "numcol": cols and cols[0].startswith("№"),
                                  "tpl_rows": len(data)}
            for tr in data_rows:
                tr.set(PPOS + "row", "data")
            data_rows[0].set(PPOS + "row", "tpl")
            tbl.set(PPOS + "group", key)
            return {"t": "tbl", "kind": "rows", "key": key, "cols": cols, "numcol": bool(cols and cols[0].startswith("№")),
                    "tpl_rows": len(data)}
        # фіксовані рядки з порожніми клітинками
        out_rows = []
        extend = bool(data) and empty_row(data[-1])
        for ri, (tr, r) in enumerate(zip(data_rows, data)):
            label = next((v for v in r if v and not v.isdigit() and v != "…"), "")
            lrole = sig_role(label) if label else "signer"
            row = []
            gi = 0
            for ci, tc in enumerate(cells(tr)):
                v = r[ci] if ci < len(r) else ""
                tcpr = tc.find(W + "tcPr")
                span = int(tcpr.find(W + "gridSpan").get(W + "val") or 1) if tcpr is not None and tcpr.find(W + "gridSpan") is not None else 1
                col = cols[gi] if gi < len(cols) else ""
                gi += span
                if v and find_slots(text_of(tc)):
                    c = {**ctx, "zone": "body"}
                    if lrole not in ("signer",):
                        c["name_role"] = lrole
                    row.append({"paras": [self.paragraph(p, c) for p in cell_paragraphs(tc)]})
                elif v and v != "+380":
                    row.append({"s": v, "span": span})
                else:
                    k = self.m.new_key()
                    if col in ("Відомості",) or not col:
                        lbl = label or col or "Клітинка"
                    else:
                        lbl = f"{label} — {col}" if label else col
                    numeric = bool(re.search(r"грн|кількість|%|сума|усього|відхилення|підписників|публікацій|охоплення", (col + " " + label).lower()))
                    self.m.add_field(k, kind="cell", label=lbl, numeric=numeric or None, row=label, col=col,
                                     prefix=v or None)
                    p = cell_paragraphs(tc)[0] if cell_paragraphs(tc) else None
                    if p is not None:
                        self.m.occ.append(Occ(p, 0, len(text_of(p)), k, "cell", v))
                    row.append({"k": k, "span": span})
            out_rows.append(row)
        head_rows = [[{"s": v} for v in r] for r in txt[:header_end]]
        if extend:
            self.m.groups[key] = {"type": "extra_rows", "cols": cols, "numcol": bool(cols and cols[0].startswith("№"))}
            data_rows[-1].set(PPOS + "row", "extra_tpl")
            tbl.set(PPOS + "group", key)
        return {"t": "tbl", "kind": "cells", "key": key if extend else None, "cols": cols, "head": head_rows,
                "rows": out_rows, "extend": extend}

    # ---------------------------------------------------------- обхід тіла
    def run(self) -> Model:
        els = [el for el in self.body if el.tag in (W + "p", W + "tbl")]
        ctx: dict = {"used": set(), "has_header_date": False}
        if self.no == 28:
            ctx["signer_role"] = "representative"
        has_applicant = any(el.tag == W + "tbl" and re.match(r"^«_+»", _norm(text_of(el))) and "/Ім’я ПРІЗВИЩЕ/" in text_of(el)
                            for el in els)
        # чи є шапка з датою (для визначення дати заяви)
        for el in els:
            if el.tag == W + "tbl" and "м. Одеса" in text_of(el) and "«" in text_of(el):
                ctx["has_header_date"] = True
            if el.tag == W + "p" and "м. Одеса" in text_of(el) and "«" in text_of(el):
                ctx["has_header_date"] = True
        i = 0
        zone = "body"
        while i < len(els):
            el = els[i]
            role = el.get(PPOS + "role")
            if role == "attachments":
                self.m.layout.append({"t": "att"})
                i += 1
                continue
            if role == "questions":
                self.m.layout.append({"t": "questions", "key": "questions"})
                i += 1
                continue
            if role == "agenda":
                self.m.layout.append({"t": "agenda", "key": "questions"})
                i += 1
                continue
            g = el.get(PPOS + "group")
            if el.tag == W + "p" and g and g.startswith("g"):
                tpl = self.m.groups[g]
                self.m.layout.append({"t": "list", "key": g, "placeholders": tpl["placeholders"]})
                i += 1
                continue
            if el.tag == W + "tbl":
                self.m.layout.append(self.table(el, {**ctx, "zone": "body"}))
                i += 1
                continue
            t = _norm(text_of(el))
            if t in ("ЗАТВЕРДЖУЮ",):
                zone = "grif_approve"
            elif t == "ЗАТВЕРДЖЕНО":
                zone = "grif_protocol"
            elif not t:
                zone = "body"
            pctx = {**ctx, "zone": zone}
            if zone == "grif_approve":
                pctx["name_role"] = "director"
                pctx["signature"] = True
                pctx["position"] = "ЗАТВЕРДЖУЮ"
            if t.startswith("Відмітка") and el.get(PPOS + "mark"):
                pctx["zone"] = "mark"
            if (t.startswith("до ") or t.startswith("від «")) and p_align(el) == "center":
                pctx["p_index_base"] = True
                pctx["zone"] = "base"
            if "м. Одеса" in t and "«" in t:
                pctx["zone"] = "header"
            if re.match(r"^/Ім’я ПРІЗВИЩЕ/,\s*тел", t):
                pctx["name_role"] = "executor"
                pctx["phone_key"] = "executor_phone"
            if t.startswith("Я, "):
                pctx["name_role"] = "applicant" if has_applicant else "author"
            elif t.startswith("Уповноважуємо"):
                pctx["name_role"] = "representative"
            self.m.layout.append(self.paragraph(el, pctx))
            ctx["used"] = pctx.get("used", ctx["used"])
            i += 1
        return self.m


# ------------------------------------------------------------------ підготовка бланка
def _is_numbered_item(p) -> bool:
    t = _norm(text_of(p))
    m = NUM_RE.match(t)
    if not m:
        return False
    body = t[m.end():]
    slots = find_slots(body)
    if not slots:
        return False
    covered = sum(s.end - s.start for s in slots)
    prefix = body[:slots[0].start].strip()
    total = len(body.rstrip(" .;"))
    return (len(prefix) <= 12 and covered >= 0.6 * total) or covered >= 0.8 * total


# Версія підготовки бланка: змінюється разом із prepare(), щоб оновився кеш чистих бланків.
PREPARE_REV = "2026-11-26"

SIGLINE_RE = re.compile(r"_{6,}[ \u00a0]*(?=/Ім’я ПРІЗВИЩЕ/)")


def _drop_siglines(body) -> None:
    """Лінії для підпису перед «/Ім’я ПРІЗВИЩЕ/» прибираються (підпис — КЕП або власноручний без лінії)."""
    for p in body.iter(W + "p"):
        t = text_of(p)
        spans = [(m.start(), m.end(), "") for m in SIGLINE_RE.finditer(t)]
        if spans:
            replace_spans(p, spans)


def _drop_note_columns(body) -> None:
    """Останній стовпець «Примітка» таблиць-журналів і звітів не друкується; ширина таблиці зберігається."""
    for tbl in list(body.iter(W + "tbl")):
        rs = rows(tbl)
        head = [_norm(text_of(tc)) for tc in cells(rs[0])] if rs else []
        if not head or not head[-1].startswith("Примітк"):
            continue
        grid = tbl.find(W + "tblGrid")
        gcols = grid.findall(W + "gridCol") if grid is not None else []
        if len(gcols) < 2 or any(tr.find(f"{W}trPr/{W}gridAfter") is not None for tr in rs):
            continue
        widths = [int(g.get(W + "w") or 0) for g in gcols]
        for tr in rs:
            cs = cells(tr)
            if not cs:
                continue
            tcpr = cs[-1].find(W + "tcPr")
            gs = tcpr.find(W + "gridSpan") if tcpr is not None else None
            span = int(gs.get(W + "val") or 1) if gs is not None else 1
            if span > 2:
                gs.set(W + "val", str(span - 1))
            elif span == 2:
                tcpr.remove(gs)
            else:
                remove(cs[-1])
        remove(gcols[-1])
        rest = sum(widths[:-1])
        if rest <= 0:
            continue
        new = [round(w * (rest + widths[-1]) / rest) for w in widths[:-1]]
        for g, w in zip(gcols[:-1], new):
            g.set(W + "w", str(w))
        for tr in rs:
            pos = 0
            for tc in cells(tr):
                tcpr = tc.find(W + "tcPr")
                gs = tcpr.find(W + "gridSpan") if tcpr is not None else None
                span = int(gs.get(W + "val") or 1) if gs is not None else 1
                tcw = tcpr.find(W + "tcW") if tcpr is not None else None
                if tcw is not None and tcw.get(W + "type") in (None, "dxa"):
                    tcw.set(W + "w", str(sum(new[pos:pos + span])))
                pos += span


def prepare(body, blank_no: int | None = None) -> dict:
    """Готує тіло документа (видалення приміток і блоків «Додатки», позначення груп).
    Детермінована: однаковий результат для аналізу і для формування файлу."""
    info: dict[str, Any] = {"expected": [], "groups": {}}
    # 0) підказки, розірвані між абзацами клітинки («/Найменування установи» + «у називному відмінку/»)
    for tc in body.iter(W + "tc"):
        ps = cell_paragraphs(tc)
        i = 0
        while i < len(ps) - 1:
            t, n = text_of(ps[i]).strip(), text_of(ps[i + 1]).strip()
            if t.startswith("/") and t.count("/") == 1 and n.endswith("/") and n.count("/") == 1:
                set_text(ps[i], t + " " + n)
                remove(ps[i + 1])
                ps = cell_paragraphs(tc)
                continue
            i += 1
    els = [el for el in body if el.tag in (W + "p", W + "tbl")]
    # 1) примітки й пояснювальні абзаци
    for el in els:
        if el.tag != W + "p":
            continue
        t = _norm(text_of(el))
        if t.startswith(("Примітка.", "Примітка:", "/Заява подається через")):
            prev = el.getprevious()
            remove(el)
            if prev is not None and is_empty_p(prev):
                nxt = prev.getnext()
                if nxt is None or nxt.tag == W + "sectPr" or (nxt.tag == W + "p" and is_empty_p(nxt)):
                    remove(prev)
        elif t.startswith("/Відмітка") and t.endswith("/"):
            # «/Відмітка про реєстрацію: …/» — службова відмітка, слеші не друкуються
            replace_spans(el, [(len(text_of(el)) - 1, len(text_of(el)), ""), (0, 1, "")])
            el.set(PPOS + "mark", "1")
    _drop_siglines(body)
    _drop_note_columns(body)
    els = [el for el in body if el.tag in (W + "p", W + "tbl")]
    # 2) блоки «Додаток:» / «Додатки:»
    i = 0
    while i < len(els):
        el = els[i]
        if el.tag == W + "p":
            t = _norm(text_of(el))
            if t.startswith("Додаток:") or t == "Додатки:":
                items = []
                if t.startswith("Додаток:"):
                    items.append(t[len("Додаток:"):].strip())
                    j = i + 1
                else:
                    j = i + 1
                    while j < len(els) and els[j].tag == W + "p" and re.match(r"^\d+\.\s", _norm(text_of(els[j]))) \
                            and "арк." in text_of(els[j]):
                        items.append(re.sub(r"^\d+\.\s*", "", _norm(text_of(els[j]))))
                        remove(els[j])
                        j += 1
                for it in items:
                    name = re.sub(r"\s*,?\s*на ___ арк\..*$", "", it).strip()
                    name = re.sub(r"\s*в ___ прим\.$", "", name).strip()
                    generic = (not name) or name.startswith("/") or name.startswith("___")
                    if name.startswith("/") and name.endswith("/"):
                        hint = name.strip("/")
                        name = ""
                    else:
                        hint = ""
                    info["expected"].append({"name": "" if generic else name[:1].upper() + name[1:], "hint": hint or name,
                                             "generic": generic})
                el.set(PPOS + "role", "attachments")
                # абзац лишається якорем; його текст буде замінено
                els = [e for e in body if e.tag in (W + "p", W + "tbl")]
                i = els.index(el) + 1
                continue
        i += 1
    els = [el for el in body if el.tag in (W + "p", W + "tbl")]
    # 3) блоки розгляду питань у протоколах
    starts = [k for k, el in enumerate(els) if el.tag == W + "p" and re.match(r"^По (першому|другому) питанню порядку денного", _norm(text_of(el)))]
    if len(starts) >= 2:
        a, b = starts[0], starts[1]
        block = els[a:b]
        # кінець другого блоку — перший порожній абзац після «ВИРІШИЛИ»
        k = b
        while k < len(els) and not (els[k].tag == W + "p" and is_empty_p(els[k]) and k > b + 2):
            k += 1
        for el in els[b:k + 1]:
            remove(el)
        tpl_id = "questions"
        for n, el in enumerate(block):
            el.set(PPOS + "q", str(n))
        # обгортка: перший елемент блоку — якір
        block[0].set(PPOS + "role", "questions")
        for el in block[1:]:
            el.set(PPOS + "hidden", "1")
        info["groups"][tpl_id] = {"type": "questions"}
        # порядок денний
        els = [el for el in body if el.tag in (W + "p", W + "tbl")]
        for k2, el in enumerate(els):
            if el.tag == W + "p" and _norm(text_of(el)) == "Порядок денний:":
                j = k2 + 1
                agenda = []
                while j < len(els) and els[j].tag == W + "p" and re.match(r"^\d+\.\s+Про", _norm(text_of(els[j]))):
                    agenda.append(els[j])
                    j += 1
                if agenda:
                    agenda[0].set(PPOS + "role", "agenda")
                    for el2 in agenda[1:]:
                        remove(el2)
                break
    els = [el for el in body if el.tag in (W + "p", W + "tbl")]
    # 4) переліки пунктів
    gi = 0
    i = 0
    while i < len(els):
        el = els[i]
        if el.tag == W + "p" and not el.get(PPOS + "role") and not el.get(PPOS + "hidden") and _is_numbered_item(el):
            run = [el]
            j = i + 1
            while j < len(els) and els[j].tag == W + "p" and not els[j].get(PPOS + "hidden") and _is_numbered_item(els[j]):
                run.append(els[j])
                j += 1
            gi += 1
            key = f"g{gi}"
            placeholders = [re.sub(r"^\d+\.\s*", "", _norm(text_of(p))) for p in run]
            info["groups"][key] = {"type": "list", "placeholders": placeholders}
            run[0].set(PPOS + "group", key)
            for p in run[1:]:
                p.set(PPOS + "hidden", "1")
            i = j
            continue
        i += 1
    return info


def _load(src: Path | bytes) -> tuple[zipfile.ZipFile, etree._Element]:
    data = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
    z = zipfile.ZipFile(io.BytesIO(data))
    doc = etree.fromstring(z.read("word/document.xml"))
    return z, doc


def analyze(src: Path | bytes, blank_no: int | None = None) -> dict:
    z, doc = _load(src)
    body = doc.find(W + "body")
    info = prepare(body, blank_no)
    walker = _Walker(body, blank_no)
    # приховані елементи (решта блоку питань, решта переліку) не обходяться
    for el in list(body):
        if el.get(PPOS + "hidden"):
            el.set(PPOS + "skip", "1")
    walker.body = [el for el in body if not el.get(PPOS + "skip")]
    walker.m.groups.update({k: v for k, v in info["groups"].items()})
    m = walker.run()
    m.expected_attachments = info["expected"]
    d = m.as_dict()
    d["groups"] = {k: v for k, v in m.groups.items()}
    return d


# ------------------------------------------------------------------ формування документа
def _fmt_regnum(value: str, fmt: str, raw: str) -> str:
    v = (value or "").strip()
    if not v:
        return raw
    v = v.lstrip("№").strip()
    return f"№ {v}"


def _value_text(key: str, kind: str, fmt: str, raw: str, values: dict, ctx: dict) -> str | None:
    v = values.get(key)
    units = ctx.get("units") or {}
    if kind == "date":
        if not v:
            return None
        return words.date_blank(v) if fmt != "numeric" else words.date_numeric(v)
    if kind in ("regnum", "regnum_sfx", "regnum_any"):
        return _fmt_regnum(v, fmt, raw) if v else None
    if key == "unit":
        u = units.get(str(v)) if v else None
        if not u:
            return v or None
        return u.get(fmt or "gen") or u.get("gen")
    if v in (None, "", []):
        return None
    if kind == "hint" and key.startswith("role:"):
        name = str(v)
        return names.to_dative(name) if fmt == "dat" else name
    if kind in ("amount",):
        try:
            num = float(str(v).replace(" ", "").replace(" ", "").replace(",", "."))
        except ValueError:
            return str(v)
        return f"{words.amount_digits(num)} ({words.amount_words(num)})"
    if kind == "count":
        try:
            num = int(float(str(v).replace(",", ".")))
        except ValueError:
            return str(v)
        return f"{num} ({words.count_words(num)})"
    if kind == "ayear":
        return str(v)
    if kind == "year":
        return str(v)
    if kind == "phone":
        digits = re.sub(r"\D", "", str(v))
        if digits.startswith("380"):
            digits = digits[3:]
        elif digits.startswith("0") and len(digits) == 10:
            digits = digits[1:]
        if len(digits) == 9:
            return f" {digits[:2]} {digits[2:5]} {digits[5:7]} {digits[7:]}"
        return " " + digits if digits else None
    if kind == "hint" and fmt in ("upper", "lower") and isinstance(v, str) and v:
        return (v[:1].upper() if fmt == "upper" else v[:1].lower()) + v[1:]
    if kind == "agenda":
        return str(v)
    return str(v)


def _set_cell_text(tc, value: str) -> None:
    ps = cell_paragraphs(tc)
    if not ps:
        p = etree.SubElement(tc, W + "p")
        ps = [p]
    for extra in ps[1:]:
        tc.remove(extra)
    p = ps[0]
    if not list(p.iter(W + "t")):
        r = etree.SubElement(p, W + "r")
        ppr = p.find(W + "pPr")
        mark = ppr.find(W + "rPr") if ppr is not None else None
        if mark is not None:
            rpr = copy.deepcopy(mark)
            rpr.tag = W + "rPr"
            for bad in ("ins", "del", "moveFrom", "moveTo"):
                for x in rpr.findall(W + bad):
                    rpr.remove(x)
            r.append(rpr)
        else:
            rpr = etree.SubElement(r, W + "rPr")
            f = etree.SubElement(rpr, W + "rFonts")
            for a in ("ascii", "hAnsi", "eastAsia", "cs"):
                f.set(W + a, "Times New Roman")
            sz = etree.SubElement(rpr, W + "sz")
            sz.set(W + "val", "24")
        t = etree.SubElement(r, W + "t")
        t.text = ""
    set_text(p, value)
    split_on_newlines(p)


FACULTY_FULL_RE = re.compile(r"^(факультет|центр|інститут|коледж|відділенн)", re.I)


def _faculty_tail(full: str, end: int, value: str) -> int:
    """«______ факультету» + повна назва («факультету економіки…», «Центру заочної…») — службове слово бланка
    не дублюється: замінюємо поле разом із « факультету» після нього."""
    if FACULTY_FULL_RE.match(value.strip()):
        m = re.match(r"\s*факультету\b", full[end:])
        if m:
            return end + m.end()
    return end


def _renumber_from(p) -> None:
    n = 0
    cur = p
    while cur is not None and cur.tag == W + "p":
        t = text_of(cur)
        m = NUM_RE.match(t)
        if not m:
            break
        n += 1
        replace_spans(cur, [(0, m.end(1), str(n))])
        cur = cur.getnext()


def render(src: Path | bytes, values: dict, *, attachments_note: list[str] | None = None, units: dict | None = None,
           page_numbers: bool = True, blank_no: int | None = None, drop_marks: bool = False,
           mark_replace: dict[str, str] | None = None) -> bytes:
    """Формує DOCX за бланком і значеннями полів.
    drop_marks — без службових відміток («Відмітка про реєстрацію…»): примірник заявника з profBOT.
    mark_replace — заміна тексту у відмітках (напр. «профспілковим комітетом» → «профспілковим бюро ФЕУП»)."""
    z, doc = _load(src)
    body = doc.find(W + "body")
    info = prepare(body, blank_no)
    if drop_marks:
        for el in [e for e in body if e.get(PPOS + "mark")]:
            prev = el.getprevious()
            remove(el)
            if prev is not None and prev.tag == W + "p" and is_empty_p(prev):
                remove(prev)
    for el in list(body):
        if el.get(PPOS + "hidden"):
            el.set(PPOS + "skip", "1")
    walker = _Walker([el for el in body if not el.get(PPOS + "skip")], blank_no)
    walker.m.groups.update(info["groups"])
    m = walker.run()
    ctx = {"units": units or {}}
    # 1) поля в абзацах
    by_p: dict[int, list] = {}
    pmap = {}
    for o in m.occ:
        by_p.setdefault(id(o.p), []).append(o)
        pmap[id(o.p)] = o.p
    for pid, occs in by_p.items():
        p = pmap[pid]
        spans = []
        for o in occs:
            kind = "hint" if o.kind == "hint" else o.kind
            if o.kind == "cell":
                v = values.get(o.key)
                if v not in (None, ""):
                    v = str(v)
                    if o.fmt and not v.startswith(o.fmt):
                        v = f"{o.fmt} {v}"
                    _set_cell_text(p.getparent(), v)
                continue
            if o.fmt == "optional" and not values.get(o.key):
                full = text_of(p)
                a = o.start - 1 if o.start > 0 and full[o.start - 1] == " " else o.start
                spans.append((a, o.end, ""))
                continue
            txt = _value_text(o.key, kind, o.fmt, o.raw, values, ctx)
            if txt is None:
                continue
            end = o.end
            if o.key == "applicant_faculty":
                end = _faculty_tail(text_of(p), o.end, txt)
            spans.append((o.start, end, txt))
        if spans:
            replace_spans(p, spans)
    if mark_replace:
        for el in [e for e in body if e.get(PPOS + "mark")]:
            for p in ([el] if el.tag == W + "p" else list(el.iter(W + "p"))):
                full = text_of(p)
                spans = []
                for old_t, new_t in mark_replace.items():
                    i = full.find(old_t)
                    if i >= 0 and new_t:
                        spans.append((i, i + len(old_t), new_t))
                if spans:
                    replace_spans(p, sorted(spans))
    for pid in by_p:
        split_on_newlines(pmap[pid])
    # 2) переліки
    for key, g in m.groups.items():
        if g.get("type") != "list":
            continue
        anchor = next((el for el in body if el.get(PPOS + "group") == key), None)
        if anchor is None:
            continue
        hidden = []
        nxt = anchor.getnext()
        while nxt is not None and nxt.get(PPOS + "hidden"):
            hidden.append(nxt)
            nxt = nxt.getnext()
        items = [x for x in (values.get(key) or []) if str(x).strip()]
        if not items:
            continue  # бланк лишається з підказками
        for h in hidden:
            remove(h)
        tpl = copy.deepcopy(anchor)
        cur = anchor
        for n, it in enumerate(items, 1):
            np_ = copy.deepcopy(tpl) if n > 1 else anchor
            set_text(np_, f"{n}. {str(it).strip()}")
            if n > 1:
                cur.addnext(np_)
            cur = np_
            split_on_newlines(np_)
        _renumber_from(anchor)
    # 3) таблиці
    for tbl in [t for t in body.iter(W + "tbl") if t.get(PPOS + "group")]:
        key = tbl.get(PPOS + "group")
        g = m.groups.get(key) or {}
        data = values.get(key) or []
        data = [r for r in data if any(str(c).strip() for c in (r or []))]
        if not data:
            continue
        if g.get("type") == "rows":
            tpl = next(tr for tr in rows(tbl) if tr.get(PPOS + "row") == "tpl")
            for tr in [tr for tr in rows(tbl) if tr.get(PPOS + "row") in ("data", "tpl") and tr is not tpl]:
                remove(tr)
            anchor = tpl
            base = copy.deepcopy(tpl)
            for n, r in enumerate(data, 1):
                tr = copy.deepcopy(base) if n > 1 else tpl
                cs = cells(tr)
                for ci, tc in enumerate(cs):
                    if ci == 0 and g.get("numcol"):
                        _set_cell_text(tc, str(n))
                    else:
                        idx = ci - 1 if g.get("numcol") else ci
                        val = r[idx] if idx < len(r) else ""
                        _set_cell_text(tc, str(val or ""))
                if n > 1:
                    anchor.addnext(tr)
                anchor = tr
        elif g.get("type") == "extra_rows":
            tpl = next(tr for tr in rows(tbl) if tr.get(PPOS + "row") == "extra_tpl")
            base = copy.deepcopy(tpl)
            # рядки-заглушки «… | | |» прибираються, «… | Член …» отримують номер
            last_no = 0
            for tr in rows(tbl):
                cs = cells(tr)
                if not cs:
                    continue
                v = _norm(text_of(cs[0]))
                rest = "".join(_norm(text_of(c)) for c in cs[1:])
                if v.isdigit():
                    last_no = max(last_no, int(v))
                elif v == "…" and g.get("numcol"):
                    if rest:
                        last_no += 1
                        _set_cell_text(cs[0], str(last_no))
                    elif tr is not tpl:
                        remove(tr)
            anchor = rows(tbl)[-1] if tpl.getparent() is None else tpl
            if tpl.getparent() is not None and _norm(text_of(cells(tpl)[0])) == "…" and not "".join(
                    _norm(text_of(c)) for c in cells(tpl)[1:]):
                anchor = tpl.getprevious()
                remove(tpl)
            for n, r in enumerate(data, 1):
                tr = copy.deepcopy(base)
                cs = cells(tr)
                for ci, tc in enumerate(cs):
                    if ci == 0 and g.get("numcol"):
                        _set_cell_text(tc, str(last_no + n) if last_no else "")
                    else:
                        idx = ci - 1 if g.get("numcol") else ci
                        val = r[idx] if idx < len(r) else ""
                        _set_cell_text(tc, str(val or ""))
                anchor.addnext(tr)
                anchor = tr
    # 4) питання протоколу
    qs = [q for q in (values.get("questions") or []) if (q.get("title") or "").strip()]
    q_anchor = next((el for el in body if el.get(PPOS + "role") == "questions"), None)
    if q_anchor is not None and qs:
        block = [q_anchor]
        nxt = q_anchor.getnext()
        while nxt is not None and nxt.get(PPOS + "q") is not None:
            block.append(nxt)
            nxt = nxt.getnext()
        tpl = [copy.deepcopy(el) for el in block]
        insert_after = block[-1]
        for el in block:
            remove(el)
        prev = q_anchor
        out_els = []
        for qi, q in enumerate(qs, 1):
            for el in tpl:
                t = _norm(text_of(el))
                role = None
                if t.startswith("По "):
                    role = "head"
                elif re.match(r"^\d+\.\s", t) and out_els and _norm(text_of(out_els[-1])) in ("СЛУХАЛИ:",):
                    role = "heard"
                elif re.match(r"^\d+\.\s", t) and out_els and _norm(text_of(out_els[-1])) in ("ВИРІШИЛИ:",):
                    role = "decided"
                elif "«за»" in t:
                    role = "votes"
                if role == "head":
                    ne = copy.deepcopy(el)
                    ordw = ORDINALS[qi] if qi < len(ORDINALS) else f"{qi}-му"
                    set_text(ne, f"По {ordw} питанню порядку денного")
                    out_els.append(ne)
                elif role in ("heard", "decided"):
                    lst = [x for x in (q.get(role) or []) if str(x).strip()] or [_norm(text_of(el))[3:]]
                    for n, it in enumerate(lst, 1):
                        ne = copy.deepcopy(el)
                        set_text(ne, f"{n}. {str(it).strip()}")
                        out_els.append(ne)
                elif role == "votes":
                    ne = copy.deepcopy(el)
                    za, pr, ut = (q.get("za"), q.get("proty"), q.get("utr"))
                    if za not in (None, "") or pr not in (None, "") or ut not in (None, ""):
                        set_text(ne, f"{za or 0} — «за»; {pr or 0} — «проти»; {ut or 0} — «утримались».")
                    out_els.append(ne)
                else:
                    out_els.append(copy.deepcopy(el))
        parent = body
        idx = list(parent).index(insert_after) if insert_after in parent else None
        # вставити на місце першого елемента блоку
        anchor_idx = None
        for k, el in enumerate(list(body)):
            if el is prev:
                anchor_idx = k
        # prev видалено — шукаємо позицію за збереженим сусідом
        pos_ref = tpl[0]
        target = None
        # знайти елемент перед блоком: абзац «Розгляд питань:» + порожній
        for el in body:
            if el.tag == W + "p" and _norm(text_of(el)) == "Розгляд питань:":
                target = el
        if target is not None:
            after = target.getnext()
            if after is not None and is_empty_p(after):
                target = after
            cur = target
            for ne in out_els:
                cur.addnext(ne)
                cur = ne
        for ne in out_els:
            split_on_newlines(ne)
    # порядок денний
    ag = next((el for el in body if el.get(PPOS + "role") == "agenda"), None)
    if ag is not None and qs:
        cur = ag
        for n, q in enumerate(qs, 1):
            ne = copy.deepcopy(ag) if n > 1 else ag
            set_text(ne, f"{n}. {q['title'].strip()}")
            if n > 1:
                cur.addnext(ne)
            cur = ne
    # 5) відмітка про наявність додатків
    att = next((el for el in body if el.get(PPOS + "role") == "attachments"), None)
    if att is not None:
        if attachments_note:
            set_text(att, attachments_note[0])
            cur = att
            for line in attachments_note[1:]:
                ne = copy.deepcopy(att)
                set_text(ne, line)
                cur.addnext(ne)
                cur = ne
        else:
            prev = att.getprevious()
            remove(att)
            if prev is not None and is_empty_p(prev):
                nxt = prev.getnext()
                if nxt is not None and is_empty_p(nxt):
                    remove(prev)
    # прибрати залишки прихованих шаблонних елементів
    for el in list(body):
        if el.get(PPOS + "hidden") and el.get(PPOS + "q") is None:
            pass
    strip_ppos(doc)
    return _save(z, doc, page_numbers=page_numbers)


def _save(z: zipfile.ZipFile, doc, page_numbers: bool = True) -> bytes:
    """Зберігає документ; за потреби додає нумерацію сторінок угорі по центру з другої сторінки (п. 6.4)."""
    files = {n: z.read(n) for n in z.namelist()}
    body = doc.find(W + "body")
    sect = body.find(W + "sectPr")
    if page_numbers and sect is not None:
        R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        rels = etree.fromstring(files["word/_rels/document.xml.rels"])
        ids = {r.get("Id") for r in rels}
        n = 1
        while f"rIdPg{n}" in ids:
            n += 1
        num_id, first_id = f"rIdPg{n}", f"rIdPg{n + 1}"
        files["word/header_pgnum.xml"] = page_number_header_xml(14)
        files["word/header_first.xml"] = empty_header_xml()
        RNS = "http://schemas.openxmlformats.org/package/2006/relationships"
        for rid, target in ((num_id, "header_pgnum.xml"), (first_id, "header_first.xml")):
            el = etree.SubElement(rels, "{%s}Relationship" % RNS)
            el.set("Id", rid)
            el.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header")
            el.set("Target", target)
        files["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
        ct = etree.fromstring(files["[Content_Types].xml"])
        CT = "http://schemas.openxmlformats.org/package/2006/content-types"
        for part in ("/word/header_pgnum.xml", "/word/header_first.xml"):
            o = etree.SubElement(ct, "{%s}Override" % CT)
            o.set("PartName", part)
            o.set("ContentType", "application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml")
        files["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
        for hr in sect.findall(W + "headerReference"):
            sect.remove(hr)
        h1 = etree.Element(W + "headerReference")
        h1.set(W + "type", "default")
        h1.set(R + "id", num_id)
        h2 = etree.Element(W + "headerReference")
        h2.set(W + "type", "first")
        h2.set(R + "id", first_id)
        sect.insert(0, h2)
        sect.insert(0, h1)
        if sect.find(W + "titlePg") is None:
            tp = etree.Element(W + "titlePg")
            # titlePg має йти після pgMar/cols… — LibreOffice і Word приймають у кінці перед docGrid
            dg = sect.find(W + "docGrid")
            if dg is not None:
                dg.addprevious(tp)
            else:
                sect.append(tp)
    files["word/document.xml"] = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for n, data in files.items():
            zo.writestr(n, data)
    return out.getvalue()


def plain_text(src: Path | bytes) -> str:
    z, doc = _load(src)
    body = doc.find(W + "body")
    prepare(body)
    return "\n".join(_norm(text_of(el)) for el in body if el.tag in (W + "p", W + "tbl"))
