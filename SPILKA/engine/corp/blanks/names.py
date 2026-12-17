"""Імена у формі «Ім’я ПРІЗВИЩЕ» (п. 6.10 Інструкції) і давальний відмінок для реквізиту «Адресат»."""
from __future__ import annotations

import re

APOS = "’"
NAME_RE = re.compile(r"^[А-ЯҐЄІЇ][а-яґєії’'\-]+(?:-[А-ЯҐЄІЇ][а-яґєії’']+)? [А-ЯҐЄІЇ’'\-]{2,}(?: [А-ЯҐЄІЇ’'\-]{2,})?$")

_MALE_EXCEPT_A = {"Микола", "Ілля", "Кузьма", "Лука", "Сава", "Фома", "Нікіта", "Ілья"}


def normalize_apostrophe(s: str) -> str:
    return (s or "").replace("'", APOS).replace("`", APOS).replace("ʼ", APOS)


_SURNAME_END = re.compile(r"(енко|єнко|ко|чук|щук|юк|ук|ський|цький|зький|ська|цька|зька|ов|ев|єв|ова|ева|єва|ін|іна|ич|ян|як|ак|ець|ко|ий)$", re.I)
_FIRST_NAMES = {"іван", "петро", "олег", "олена", "ольга", "марія", "анна", "ганна", "данііл", "даніїл", "андрій", "павло", "олексій",
                "дмитро", "микола", "сергій", "юлія", "ірина", "наталія", "оксана", "тетяна", "софія", "максим", "богдан", "тарас",
                "владислав", "вікторія", "катерина", "анастасія", "дарина", "єлизавета", "василь", "михайло", "артем", "назар"}


def _looks_surname(w: str) -> bool:
    lw = w.lower()
    if lw in _FIRST_NAMES:
        return False
    return bool(_SURNAME_END.search(lw))


def format_name(full: str) -> str:
    """«СУШКОВ Іван Олександрович» / «Сушков Іван» / «Іван Сушков» → «Іван СУШКОВ»."""
    s = normalize_apostrophe(" ".join((full or "").split()))
    if not s:
        return ""
    parts = s.split(" ")
    if NAME_RE.match(s):
        return s
    upper = [p for p in parts if p.isupper() and len(p) > 1]
    if upper:
        surname = upper[0]
        rest = [p for p in parts if p != surname]
        first = rest[0] if rest else ""
    elif len(parts) >= 3:  # Прізвище Ім'я По батькові
        surname, first = parts[0], parts[1]
    elif len(parts) == 2:
        # «Іван Сушков» — ім'я першим; «Сушков Іван» розпізнається за закінченням прізвища
        a, b = parts
        if _looks_surname(a) and not _looks_surname(b):
            surname, first = a, b
        else:
            first, surname = a, b
    else:
        return s
    first = first[:1].upper() + first[1:].lower()
    return f"{first} {surname.upper()}".strip()


def is_valid(name: str) -> bool:
    return bool(NAME_RE.match(normalize_apostrophe((name or "").strip())))


def is_female(first: str) -> bool:
    f = first.strip()
    return f[-1:].lower() in ("а", "я") and f not in _MALE_EXCEPT_A


def _first_dat(first: str) -> str:
    f = first
    if is_female(f):
        if f.endswith("ія"):
            return f[:-1] + "ї"
        if f.endswith("я"):
            return f[:-1] + "і"
        if f.endswith("га"):
            return f[:-2] + "зі"
        if f.endswith("ка"):
            return f[:-2] + "ці"
        if f.endswith("ха"):
            return f[:-2] + "сі"
        return f[:-1] + "і"
    if f.endswith("й"):
        return f[:-1] + "ю"
    if f.endswith("о"):
        return f[:-1] + "у"
    if f.endswith("а") or f.endswith("я"):  # Микола → Миколі
        return f[:-1] + "і"
    if f.endswith("ь"):
        return f[:-1] + "ю"
    return f + "у"


def _surname_dat(sur: str, female: bool) -> str:
    s = sur
    low = s.lower()
    if female:
        if low.endswith("ська") or low.endswith("цька") or low.endswith("зька"):
            return s[:-1] + "ІЙ"
        if low.endswith("ова") or low.endswith("ева") or low.endswith("єва") or low.endswith("іна") or low.endswith("їна"):
            return s[:-1] + "ІЙ"
        if low.endswith("а"):
            return s[:-1] + "І"
        return s  # Данилко, Гордієнко, Мельник — жіночі незмінні
    if low.endswith("ський") or low.endswith("цький") or low.endswith("зький"):
        return s[:-2] + "ОМУ"
    if low.endswith("ий"):
        return s[:-2] + "ОМУ"
    if low.endswith("ко") or low.endswith("о"):
        return s[:-1] + "У"
    if low.endswith("а"):
        return s[:-1] + "І"
    if low.endswith("ь"):
        return s[:-1] + "Ю"
    if low.endswith("й"):
        return s[:-1] + "Ю"
    if low[-1:] in "бвгґджзклмнпрстфхцчшщ":
        return s + "У"
    return s


def to_dative(name: str) -> str:
    """«Іван СУШКОВ» → «Івану СУШКОВУ»; «Ольга ДАНИЛКО» → «Ользі ДАНИЛКО»."""
    n = format_name(name)
    if not n or " " not in n:
        return n
    first, sur = n.split(" ", 1)
    female = is_female(first)
    parts = sur.split(" ")
    return _first_dat(first) + " " + " ".join(_surname_dat(p, female) for p in parts)
