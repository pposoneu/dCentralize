"""Звітні періоди (півріччя) і дати за правилами з приміток до шаблонів.

Звіт (примітки до F2, B20, A45, «Баланс»!B1):
  * листопад, грудень → ІІ півріччя поточного року; січень → ІІ півріччя минулого року;
  * квітень–липень → І півріччя поточного року.
Кошторис (примітки C0, C1, C4):
  * листопад, грудень → І півріччя наступного року; січень → І півріччя поточного року;
  * квітень–липень → ІІ півріччя поточного року.
Для місяців поза вікнами (лютий, березень, серпень–жовтень) береться найближчий
логічний період (останнє завершене півріччя для Звіту і наступне — для Кошторису)
з позначкою «поза строком».

Дати «Залишок бюджетних коштів на …» за замовчуванням виводяться з самого
періоду (01.01/01.07 початку й наступного півріччя). Режим "literal" відтворює
примітки дослівно (див. README: у примітках Кошторису дати скопійовано зі Звіту).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

ROMAN = {1: "І", 2: "ІІ"}  # кирилична «І», як у шаблонах

MONTHS_GEN = ["", "січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня",
              "вересня", "жовтня", "листопада", "грудня"]


@dataclass(frozen=True)
class Period:
    half: int
    year: int

    @property
    def start(self) -> date:
        return date(self.year, 1 if self.half == 1 else 7, 1)

    @property
    def end(self) -> date:  # останній день періоду
        return date(self.year, 6, 30) if self.half == 1 else date(self.year, 12, 31)

    @property
    def next_start(self) -> date:
        return date(self.year, 7, 1) if self.half == 1 else date(self.year + 1, 1, 1)

    def prev(self) -> "Period":
        return Period(2, self.year - 1) if self.half == 1 else Period(1, self.year)

    def next(self) -> "Period":
        return Period(2, self.year) if self.half == 1 else Period(1, self.year + 1)

    @property
    def roman(self) -> str:
        return ROMAN[self.half]

    @property
    def key(self) -> str:
        return f"H{self.half}-{self.year}"

    @property
    def label(self) -> str:
        return f"{self.roman} півріччя {self.year} року"

    @staticmethod
    def parse(key: str) -> "Period":
        h, y = key.upper().lstrip("H").split("-")
        return Period(int(h), int(y))


def zvit_period(on: date) -> tuple[Period, bool]:
    """(період, чи у вікні подання з приміток)."""
    m, y = on.month, on.year
    if m in (11, 12):
        return Period(2, y), True
    if m == 1:
        return Period(2, y - 1), True
    if m in (4, 5, 6, 7):
        return Period(1, y), True
    if m in (2, 3):
        return Period(2, y - 1), False
    return Period(1, y), False  # 8, 9, 10


def kosht_period(on: date) -> tuple[Period, bool]:
    m, y = on.month, on.year
    if m in (11, 12):
        return Period(1, y + 1), True
    if m == 1:
        return Period(1, y), True
    if m in (4, 5, 6, 7):
        return Period(2, y), True
    if m in (2, 3):
        return Period(1, y), False
    return Period(2, y), False


def fmt(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def balance_dates(kind: str, period: Period, on: date, mode: str = "period") -> tuple[str, str]:
    """Дати рядків «Залишок бюджетних коштів на …» (початковий, кінцевий)."""
    if mode == "literal":
        m, y = on.month, on.year
        if m in (11, 12, 1):
            opening = f"01.07.{y}"
            closing = f"01.01.{y + 1 if m in (11, 12) else y}"
        else:
            opening = f"01.01.{y}"
            closing = f"01.07.{y}"
        return opening, closing
    return fmt(period.start), fmt(period.next_start)


def conference_date_text(d: date | None) -> str:
    """«15» листопада 2026 р. — формат плашки затвердження Кошторису."""
    if d is None:
        return "«____» _______________     202___ р."
    return f"«{d.day:02d}» {MONTHS_GEN[d.month]} {d.year} р."
