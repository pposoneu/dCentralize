"""Автоматична категоризація операцій (Ощадбанк, monobank) за правилами.

Правила впорядковані: спрацьовує перше, що підходить. Голова може змінити
їх на сторінці «Налаштування ППОС» (JSON), після чого можна перекатегоризувати
вже завантажені операції.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import articles as A
from . import db

OWN_EDRPOU = "35991611"

# Скорочення для читабельності правил
UNALLOC = A.CATEGORY_UNALLOCATED

DEFAULT_RULES: list[dict[str, Any]] = [
    # --- банк ---
    {"id": "bank-fees", "direction": "out",
     "text": r"комi?с|комісі|плат[аи] за обслуговування|тп моя громада|абонплата|згiдно тарифу|згідно тарифу|за закриття рахунку",
     "category": A.CATEGORY_BANK},
    {"id": "bank-interest", "direction": "in", "text": r"відсотк|процент|interest|нарахован.*залишок|капіталізац",
     "category": "Пасивні доходи (відсотки банку)"},
    # --- перекази між власними рахунками (не дохід і не витрата) ---
    {"id": "own-transfer", "direction": "any", "cp_code": r"^35991611$", "kind": "transfer",
     "note": "Переказ між рахунками ППОС ОНЕУ"},
    # --- помилкові надходження та їх повернення ---
    {"id": "erroneous-in", "direction": "in", "text": r"оплата за навчання", "category": A.CATEGORY_ERRONEOUS,
     "flag": "Помилкове надходження — має бути повернене"},
    {"id": "erroneous-out", "direction": "out", "text": r"повернення коштів за пер[еа]рахунок|помилково зарахован|повернення помилково",
     "category": A.CATEGORY_ERRONEOUS},
    # --- доходи ---
    {"id": "dues-university", "direction": "in", "text": r"профвн|проф\.?внес|член\.?\s*проф",
     "cp_code": r"^02071079$", "category": "Членські профвнески студентів (100%)"},
    {"id": "oblast-org", "direction": "in", "cp_code": r"^02659602$", "category": "Безповоротна фінансова допомога"},
    {"id": "employer-03", "direction": "in", "text": r"0[,.]3\s*%|культурно-масов.*роботу|ст\.?\s*44", "cp_is_person": False,
     "category": "Надходження від господарських органів (0,3%)"},
    {"id": "refund-advance", "direction": "in", "text": r"повернення залишку коштів, виданих під звіт|повернення підзвітн",
     "category": "Культурно-масова робота", "flag": "Повернення підзвітних коштів — зменшує витрати статті"},
    {"id": "event-contrib", "direction": "in",
     "text": r"оренд\w* плат\w* зал|внесок за оренд|на захід|за квиток|квитк|згідно рішення питання \d+ засідання \d+ профспілков",
     "category": "Цільові кошти: внески учасників, пожертви, спонсорство"},
    {"id": "services-in", "direction": "in", "text": r"^за послуги$|за послуги\b",
     "category": "Інші доходи",
     "flag": "Надходження «за послуги» — перевірте відповідність п. 133.4 ПКУ (неприбутковість)"},
    {"id": "aid-return", "direction": "in", "text": r"матеріальн\w* допомог", "category": "Матеріальна допомога",
     "flag": "Повернення матеріальної допомоги"},
    {"id": "large-personal-in", "direction": "in", "cp_is_person": True, "amount_min": 2000,
     "category": "Цільові кошти: внески учасників, пожертви, спонсорство",
     "flag": "Велике надходження від фізособи — перевірте призначення"},
    {"id": "dues-person", "direction": "in",
     "text": r"внес|внеск|внескi|взнос|профспіл|профспiл|профбюро|прафбюро|ппо|ппос|квартал|q\d|сплата за|січень|лютий|березень|квітень|травень|червень|липень|серпень|вересень|жовтень|листопад|грудень|поповнення",
     "amount_max": 2000, "category": "Членські профвнески студентів (100%)"},
    {"id": "dues-small-person", "direction": "in", "cp_is_person": True, "amount_max": 1000,
     "category": "Членські профвнески студентів (100%)", "flag": "Вважається членським внеском за розміром — перевірте"},
    # --- витрати ---
    {"id": "dues-refund", "direction": "out", "text": r"надмірно сплачених профспілкових внесків|повернення.*внеск",
     "category": "Членські профвнески студентів (100%)", "flag": "Повернення надмірно сплачених внесків — зменшує доходи"},
    {"id": "union-payment", "direction": "out", "text": r"профспілкова виплата|165\.1\.47|винагорода",
     "category": "Профспілкові виплати та відшкодування"},
    {"id": "material-aid", "direction": "out", "text": r"матеріальн\w* допомог|фінансової допомоги члену|нецільов\w* матеріальн",
     "category": "Матеріальна допомога"},
    {"id": "meeting", "direction": "out", "text": r"засідання профспілкового комітету\"|відкрите засідання|конференці|пленум|нарад",
     "category": "Пленуми, наради, засідання, збори, конференції"},
    {"id": "culture", "direction": "out",
     "text": r"культмас|культурн|масового заходу|масовий захід|захід|заходу|геловін|карнавал|студвесн|кіновечір|квіз|що\? де\? коли|фотозон|декорац|бейдж|студентська осінь|мортал|концерт|свят",
     "category": "Культурно-масова робота"},
    {"id": "sport", "direction": "out", "text": r"спорт|волейбол|футбол|баскетбол|змаган|збірн|турнір",
     "category": "Спортивна робота"},
    {"id": "health", "direction": "out", "text": r"оздоровл|страхуванн|санатор|медичн", "category": "Оздоровлення"},
    {"id": "training", "direction": "out", "text": r"навчання профактиву|семінар|тренінг|школа профактиву", "category": "Навчання профактиву"},
    {"id": "salary-tax", "direction": "out", "text": r"\bєсв\b|пдфо|ндфл|військов\w* збір", "category": "Нарахування на зарплату"},
    {"id": "salary", "direction": "out", "text": r"зарплат|заробітн|заробiтн", "category": "Зарплата"},
    {"id": "travel", "direction": "out", "text": r"відрядж", "category": "Відрядження"},
    {"id": "household", "direction": "out",
     "text": r"господарськ|домен|хостинг|папір|папiр|канцел|технічні послуги|придбання та встановлення|картридж|офісн|програмн",
     "category": "Господарські витрати"},
    {"id": "mcc-household", "direction": "out", "mcc": [5111, 5943, 5045, 5732, 5734, 4814, 4816, 5200, 5251, 5310, 5311, 5331, 5399, 5411, 5499],
     "category": "Господарські витрати"},
    {"id": "mcc-culture", "direction": "out", "mcc": [5812, 5813, 5814, 7832, 7922, 7929, 7991, 7996, 7998, 7999, 5945, 5947],
     "category": "Культурно-масова робота"},
    {"id": "mcc-sport", "direction": "out", "mcc": [5655, 5941, 7941, 7997], "category": "Спортивна робота"},
    {"id": "mcc-travel", "direction": "out", "mcc": [3000, 4111, 4112, 4121, 4131, 4511, 7011, 4411, 4722], "category": "Відрядження"},
]


@dataclass
class Txn:
    """Нормалізована операція з банку (до запису у Firefly III)."""
    ext_id: str
    source: str
    account_key: str
    ts: str
    amount: float               # + надходження, - списання
    description: str
    counterparty: str = ""
    counterparty_code: str = ""
    counterparty_iban: str = ""
    mcc: int | None = None
    category: str | None = None
    kind: str = ""              # deposit|withdrawal|transfer
    transfer_to: str | None = None
    flags: list[str] = field(default_factory=list)
    raw: dict | None = None
    rule_id: str | None = None


def is_person_code(code: str | None) -> bool:
    """РНОКПП фізособи — 10 цифр; ЄДРПОУ юрособи — 8 цифр."""
    return bool(code) and bool(re.fullmatch(r"\d{10}", code or ""))


def load_rules() -> list[dict[str, Any]]:
    custom = db.kv_get("categorization_rules")
    if isinstance(custom, list) and custom:
        return custom
    return DEFAULT_RULES


def _match(rule: dict[str, Any], t: Txn, text: str) -> bool:
    direction = rule.get("direction", "any")
    if direction == "in" and t.amount <= 0:
        return False
    if direction == "out" and t.amount >= 0:
        return False
    amt = abs(t.amount)
    if "amount_min" in rule and amt < float(rule["amount_min"]):
        return False
    if "amount_max" in rule and amt > float(rule["amount_max"]):
        return False
    if "cp_code" in rule and not re.search(rule["cp_code"], t.counterparty_code or ""):
        return False
    if "cp_is_person" in rule and bool(rule["cp_is_person"]) != is_person_code(t.counterparty_code):
        return False
    if "mcc" in rule and (t.mcc is None or int(t.mcc) not in {int(x) for x in rule["mcc"]}):
        return False
    if "text" in rule and not re.search(rule["text"], text, re.I):
        return False
    return True


def categorize(t: Txn, rules: list[dict[str, Any]] | None = None) -> Txn:
    rules = rules if rules is not None else load_rules()
    text = f"{t.description or ''} | {t.counterparty or ''}".lower()
    t.kind = "deposit" if t.amount > 0 else "withdrawal"
    for rule in rules:
        if not _match(rule, t, text):
            continue
        t.rule_id = rule.get("id")
        if rule.get("kind") == "transfer":
            t.kind = "transfer"
            t.category = None
        else:
            t.category = rule.get("category")
        if rule.get("flag"):
            t.flags.append(rule["flag"])
        return t
    t.category = UNALLOC
    t.rule_id = None
    t.flags.append("Не знайдено правила — потрібна ручна категоризація")
    return t
