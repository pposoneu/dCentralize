"""Числа прописом і дати за Інструкцією з діловодства ППОС ОНЕУ.

* п. 6.9.3 — грошові суми у фінансових документах цифрами і словами в дужках;
* розділ 8 — дата «дд.мм.рррр» (п. 8.3) або словесно-цифрова «08 лютого 2026 року» /
  «"08" лютого 2026 р.» у бланках заяв, форм, грифах і фінансових документах (п. 8.6).
"""
from __future__ import annotations

from datetime import date

MONTHS_GEN = ["", "січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня",
              "вересня", "жовтня", "листопада", "грудня"]

_ONES_M = ["", "один", "два", "три", "чотири", "п’ять", "шість", "сім", "вісім", "дев’ять"]
_ONES_F = ["", "одна", "дві", "три", "чотири", "п’ять", "шість", "сім", "вісім", "дев’ять"]
_TEENS = ["десять", "одинадцять", "дванадцять", "тринадцять", "чотирнадцять", "п’ятнадцять",
          "шістнадцять", "сімнадцять", "вісімнадцять", "дев’ятнадцять"]
_TENS = ["", "", "двадцять", "тридцять", "сорок", "п’ятдесят", "шістдесят", "сімдесят", "вісімдесят", "дев’яносто"]
_HUNDREDS = ["", "сто", "двісті", "триста", "чотириста", "п’ятсот", "шістсот", "сімсот", "вісімсот", "дев’ятсот"]
# (однина, 2–4, 5+, рід)
_SCALES = [("", "", "", "f"), ("тисяча", "тисячі", "тисяч", "f"), ("мільйон", "мільйони", "мільйонів", "m"),
           ("мільярд", "мільярди", "мільярдів", "m")]


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _triad(n: int, gender: str) -> list[str]:
    out = []
    h, rest = divmod(n, 100)
    if h:
        out.append(_HUNDREDS[h])
    if 10 <= rest <= 19:
        out.append(_TEENS[rest - 10])
    else:
        t, o = divmod(rest, 10)
        if t:
            out.append(_TENS[t])
        if o:
            out.append((_ONES_F if gender == "f" else _ONES_M)[o])
    return out


def number_words(n: int, gender: str = "f") -> str:
    """Кількісний числівник у називному відмінку. gender: f — гривня, особа, справа; m — рік, аркуш."""
    n = int(n)
    if n == 0:
        return "нуль"
    if n < 0:
        return "мінус " + number_words(-n, gender)
    parts: list[str] = []
    scale = 0
    chunks = []
    while n:
        n, r = divmod(n, 1000)
        chunks.append(r)
    for scale in range(len(chunks) - 1, -1, -1):
        r = chunks[scale]
        if not r:
            continue
        one, few, many, g = _SCALES[scale] if scale < len(_SCALES) else ("", "", "", "m")
        parts.extend(_triad(r, gender if scale == 0 else g))
        if scale:
            parts.append(plural(r, one, few, many))
    return " ".join(p for p in parts if p)


def amount_digits(v: float) -> str:
    """1500 → «1 500», 1500.5 → «1 500,50» (нерозривний пробіл між розрядами)."""
    v = round(float(v), 2)
    whole = int(abs(v))
    kop = int(round((abs(v) - whole) * 100))
    s = f"{whole:,}".replace(",", " ")
    if kop:
        s += f",{kop:02d}"
    return ("−" if v < 0 else "") + s


def amount_words(v: float) -> str:
    """Сума словами для дужок після цифр: «одна тисяча п’ятсот» або «… гривень 50 копійок»."""
    v = round(float(v), 2)
    whole = int(abs(v))
    kop = int(round((abs(v) - whole) * 100))
    w = number_words(whole, "f")
    if kop:
        return f"{w} {plural(whole, 'гривня', 'гривні', 'гривень')} {kop:02d} {plural(kop, 'копійка', 'копійки', 'копійок')}"
    return w


def count_words(n: int) -> str:
    return number_words(int(n), "f")


def parse_date(v) -> date | None:
    if isinstance(v, date):
        return v
    if not v:
        return None
    s = str(v).strip()
    try:
        if len(s) >= 10 and s[4] == "-":
            return date.fromisoformat(s[:10])
        if len(s) >= 10 and s[2] == ".":
            d, m, y = s[:10].split(".")
            return date(int(y), int(m), int(d))
    except ValueError:
        return None
    return None


def date_numeric(v) -> str:
    """п. 8.3–8.4: 01.01.2026."""
    d = parse_date(v)
    return d.strftime("%d.%m.%Y") if d else ""


def date_blank(v) -> str:
    """п. 8.6, форма для бланків: «08» лютого 2026 р."""
    d = parse_date(v)
    return f"«{d.day:02d}» {MONTHS_GEN[d.month]} {d.year} р." if d else ""


def date_words(v) -> str:
    """п. 8.6: 08 лютого 2026 року."""
    d = parse_date(v)
    return f"{d.day:02d} {MONTHS_GEN[d.month]} {d.year} року" if d else ""


ROMAN = {1: "І", 2: "ІІ"}  # кирилична «І», як у бланках


def academic_year(on: date | None = None) -> str:
    on = on or date.today()
    start = on.year if on.month >= 9 else on.year - 1
    return f"{start}/{start + 1}"


def semester(on: date | None = None) -> str:
    on = on or date.today()
    return "І" if on.month >= 9 or on.month == 1 else "ІІ"
