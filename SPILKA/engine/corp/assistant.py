"""«ШІ-діловод» SPILKA — діалоговий ШІ-довідник ППОС ОНЕУ.

Відповідає на питання про діловодство й документообіг, підбирає бланк або набір бланків під подію,
знаходить рішення, документи й відомості про Профспілку. Перед кожною відповіддю рушій сам збирає
джерела (без «вільних фантазій» моделі) і передає їх мовній моделі з номерами [n]:

  * пункти чинної Інструкції з діловодства;
  * каталог бланків і типові набори бланків для подій (збори, засідання, захід, матеріальна допомога…);
  * документи SPILKA (постанови, протоколи, рішення, розпорядження — з питаннями й ухваленими рішеннями)
    і журнали реєстрації (зокрема вхідні та звернення);
  * архів Paperless-ngx — повнотекстовий пошук лише в документах, які користувач має право бачити;
  * чинні редакції Статуту й Положень («Основні документи») — фрагменти, що стосуються питання;
  * вікі ППОС ОНЕУ (PPOSwiki): органи, склад, комісії, строки повноважень, кворум, Положення й Статут — фрагменти
    з посиланням на сторінку й пункт вікі; строки повноважень складу за протоколами; новини з Telegram;
  * відомості про організацію (ЄДР, Голова, посадові особи, підрозділи) і «Довідник ШІ-діловода»,
    який веде Голова (домовленості, дати й відомості, яких немає в документах і вікі).

Без ШІ (AI_PROVIDER=none) або коли модель недоступна ШІ-діловод показує знайдені джерела й набори бланків.
Діалоги зберігаються окремо для кожного користувача.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import date
from typing import Any

from . import ai, catalog, config, db, instruction, org, paperless, wiki

log = logging.getLogger("corp.assistant")

SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    title TEXT,
    messages TEXT NOT NULL DEFAULT '[]',
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS assistant_chats_owner ON assistant_chats(owner, updated_at);
"""

KB_KEY = "assistant_kb"
MAX_MESSAGE = 2000
HISTORY_TURNS = 6

SYSTEM = (
    "Ти — «ШІ-діловод» SPILKA, довідковий ШІ Первинної профспілкової організації студентів Одеського національного "
    "економічного університету (ППОС ОНЕУ). Допомагаєш із діловодством за Інструкцією з діловодства, підбираєш бланки "
    "під події, шукаєш рішення, документи й відомості про Профспілку.\n"
    "Правила:\n"
    "1. Відповідай українською, по суті; кроки, бланки й переліки — списком.\n"
    "2. Спирайся лише на джерела [n] з повідомлення користувача. Після твердження з джерела став його номер: [3]. "
    "Не вигадуй дат, номерів, імен, сум і пунктів, яких немає в джерелах.\n"
    "3. Якщо в джерелах відповіді немає — так і скажи («у SPILKA цього не знайдено») і порадь, де шукати: "
    "«Основні документи», архів, «Довідник ШІ-діловода» (веде Голова), відповідальна посадова особа.\n"
    "4. Бланки називай номером і назвою: «бланк 16 — Протокол засідання профспілкового комітету»; для події давай "
    "повний набір у порядку оформлення і що в кожному зазначити.\n"
    "5. Строки й дати рахуй від дат у джерелах і показуй розрахунок; сьогоднішня дата є в джерелах. Про строк "
    "повноважень чинного складу бери дати з джерела «Строки повноважень складу»; якщо їх не внесено — так і скажи, "
    "наведи правило (строк і від чого він рахується) з вікі чи Положення і порадь звірити з протоколом обрання.\n"
    "6. Посади: «Голова» (не «Директор»), «Головний бухгалтер» (не «Фінансовий директор»).\n"
    "7. Не повторюй джерела дослівно великими фрагментами — коротко переказуй.\n"
    "8. Джерела «Вікі ППОС ОНЕУ» — довідкові сторінки Профспілки (органи, склад, комісії, Положення, Статут); "
    "посилайся на них номерами так само, як на інші джерела."
)

# ------------------------------------------------------------------ типові набори бланків під події
# match — початки слів (у нижньому регістрі), за якими впізнається подія; blanks — у порядку оформлення.
KITS: list[dict] = [
    {"key": "zbory", "title": "Профспілкові збори (конференція)",
     "match": ["збор", "конференці", "делегат", "звітно-виборн", "звітна конференц"],
     "blanks": ["18", "19", "20", "15", "10", "21"],
     "note": "реєстр присутніх → протоколи мандатної й лічильної комісій → протокол зборів → постанова → витяги"},
    {"key": "profkom", "title": "Засідання профспілкового комітету",
     "match": ["засідання профком", "профком", "профспілкового комітет"],
     "blanks": ["18", "16", "11", "21", "14"],
     "note": "реєстр присутніх → протокол засідання → постанова профкому → витяг з протоколу → лист ознайомлення"},
    {"key": "komisiia", "title": "Засідання комісії або профбюро факультету",
     "match": ["засідання комісі", "профбюро", "засідання кзпс", "засідання кмз", "засідання кмк", "засідання фек"],
     "blanks": ["18", "17", "12", "21"],
     "note": "реєстр присутніх → протокол засідання комісії → рішення комісії → витяг"},
    {"key": "zakhid", "title": "Студентський культурний захід (івент)",
     "match": ["захід", "заход", "івент", "вечір", "вечірк", "свят", "турнір", "квест", "концерт", "квартирник",
               "посвят", "випускн", "фестивал", "екскурс", "флешмоб", "майстер-клас"],
     "blanks": ["50", "44.1", "23", "22", "53"],
     "note": "план проведення → кошторис витрат → службова записка (погодження) → службовий лист (зали, партнери) → аналітичний звіт"},
    {"key": "forum", "title": "Студентська конференція (форум)",
     "match": ["форум", "науков", "студентська конференц", "панельн", "круглий стіл"],
     "blanks": ["51", "44.1", "18", "22", "53"],
     "note": "план проведення → кошторис → реєстр присутніх → листи-запрошення → аналітичний звіт"},
    {"key": "plan", "title": "Планування роботи на семестр (півріччя)",
     "match": ["план заход", "план робот", "на семестр", "на півріччя", "планування"],
     "blanks": ["49", "44", "44.1", "11"],
     "note": "план заходів → кошторис на півріччя (складають у VNESOK Голова або Головний бухгалтер) → кошториси окремих заходів → затвердження постановою профкому"},
    {"key": "matdop", "title": "Матеріальна допомога",
     "match": ["матеріальн допомог", "матеріальну допомог", "матдопомог", "виплат", "допомогу"],
     "blanks": ["39", "25", "26", "17", "11"],
     "note": "заява → доповідна записка КЗПС (є/немає підстав) → протокол КЗПС → постанова профкому"},
    {"key": "vstup", "title": "Вступ до Профспілки",
     "match": ["вступ", "новий член", "нових член", "першокурсн", "прийом до профспілк", "стати член"],
     "blanks": ["33", "37", "40", "41"],
     "note": "заява на вступ → заява про відрахування внесків зі стипендії → облікова картка → реєстр членів"},
    {"key": "vykhid", "title": "Вихід із Профспілки",
     "match": ["вихід із профспілк", "вийти з профспілк", "вихід з профспілк", "припинення членства"],
     "blanks": ["36", "38", "41"],
     "note": "заява на вихід → заява про припинення відрахування внесків → зміни в реєстрі членів"},
    {"key": "sklad", "title": "Зміна складу комісії",
     "match": ["склад комісі", "до складу", "зі складу", "членство в комісі"],
     "blanks": ["34", "35", "43", "12"],
     "note": "заява про вступ / вихід → склад структурного підрозділу → рішення комісії"},
    {"key": "skarha", "title": "Скарга або звернення",
     "match": ["скарг", "звернен", "порушен", "викладач", "оскарж", "претензі"],
     "blanks": ["42", "27", "28", "5", "24"],
     "note": "звернення / скарга → реєстрація в журналі звернень → доповідна записка; строк розгляду — 30 днів"},
    {"key": "lyst", "title": "Листування з ректоратом і організаціями",
     "match": ["лист ", "листа", "листом", "ректор", "партнер", "відповідь на лист", "запит до"],
     "blanks": ["22", "3", "2", "57", "58"],
     "note": "службовий лист → журнал вихідних / вхідних → список розсилки → реєстр рекомендованої кореспонденції"},
    {"key": "rozp", "title": "Розпорядження Голови",
     "match": ["розпорядженн", "доручен", "наказ"],
     "blanks": ["13", "14", "4"],
     "note": "розпорядження → лист ознайомлення → журнал внутрішніх документів"},
    {"key": "finzvit", "title": "Фінансова звітність за півріччя",
     "match": ["кошторис", "звіт за півріч", "фінансов звіт", "баланс", "витрат", "бюджет"],
     "blanks": ["44", "45", "46", "47"],
     "note": "кошторис і звіт на півріччя складають лише в VNESOK Голова або Головний бухгалтер; баланс і операційний аналіз витрат — тут"},
    {"key": "zaokh", "title": "Матеріальне заохочення активістів",
     "match": ["заохочен", "преміюван", "премі", "нагород", "відзначит"],
     "blanks": ["29", "32", "11"],
     "note": "подання → аркуш погодження → постанова профкому"},
    {"key": "reviziia", "title": "Ревізія фінансової діяльності",
     "match": ["ревізі", "ревізійн", "аудит", "перевірк фінанс"],
     "blanks": ["56", "31", "46", "47"],
     "note": "звіт ревізійної комісії → акт → баланс і операційний аналіз як додатки"},
    {"key": "arkhiv", "title": "Номенклатура, передавання й знищення справ",
     "match": ["номенклатур", "опис справ", "передаван", "знищенн", "архів справ", "передати справ"],
     "blanks": ["7", "8", "9", "59", "60"],
     "note": "номенклатура справ → опис справ → акт приймання-передавання → картка-замінник → акт про вилучення для знищення"},
    {"key": "zvitnist", "title": "Звітність за семестр",
     "match": ["статистик", "звіт про особов", "аналітичн звіт", "соцмереж", "звітність"],
     "blanks": ["52", "53", "54", "55"],
     "note": "звіт про особовий склад → аналітичний звіт за заходами → статистика соцмереж і звернень"},
]

BLANK_HINTS = ("бланк", "форм", "оформ", "документ", "заяв", "протокол", "постанов", "лист", "записк", "кошторис",
               "звіт", "акт", "розпорядж", "потрібн", "підготув", "скласти", "написати", "шаблон")
RULES_HINTS = ("статут", "положенн", "повноваж", "строк", "термін", "обира", "обран", "вибор", "член", "внес",
               "конференц", "профком", "голов", "комісі", "делегат", "кворум", "голосув", "права", "обов'яз", "обов’яз")
TERM_HINTS = ("строк", "термін", "повноваж", "обран", "обира", "переобр", "вибор", "легітим", "каденці", "спливає",
              "закінчу", "до якого", "з якого")
# питання про правила й склад, а не про оформлення: набори бланків тут лише заважають
RULES_ONLY = ("строк", "термін", "повноваж", "кворум", "легітим", "хто такий", "хто така", "хто є ", "хто голова",
              "хто очолює", "скільки член", "скільки триває", "як часто", "скільки разів", "періодичн")
NEWS_HINTS = ("новин", "telegram", "телеграм", "анонс", "останні заход", "останній захід", "найближч")


# ------------------------------------------------------------------ службове
def _schema() -> None:
    db.connect().executescript(SCHEMA)


# загальні слова запитів, що не допомагають шукати («які бланки потрібні…», «як оформити документ…»)
GENERIC = {"бланк", "бланки", "документ", "потрібн", "потріб", "оформ", "оформит", "підготув", "скласт", "написат",
           "зробит", "треба", "необхідн", "якому", "порядк", "правильн", "прошу", "допоможи", "допоможіт"}


def _terms(text: str) -> list[str]:
    return instruction._terms(text)  # спільна «основа слова» з пошуком по Інструкції


def _clean(text: str) -> str:
    """Запит без загальних слів — для пошуку по Інструкції, бланках і документах."""
    words = re.findall(r"\S+", text)
    keep = [w for w in words if not (set(_terms(w)) & GENERIC)]
    return " ".join(keep) if len(keep) >= 1 else text


def _dmy(iso: str | None) -> str:
    if not iso or len(str(iso)) < 10:
        return str(iso or "")
    s = str(iso)[:10]
    return f"{s[8:10]}.{s[5:7]}.{s[0:4]}"


def _score(qterms: set[str], text: str) -> float:
    ts = _terms(text)
    if not ts or not qterms:
        return 0.0
    hit = {t for t in ts if t in qterms}
    return len(hit) * 2 + sum(1 for t in ts if t in qterms) * 0.25


def _flatten(v: Any) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return " ".join(_flatten(x) for x in v.values())
    if isinstance(v, (list, tuple)):
        return " ".join(_flatten(x) for x in v)
    return ""


def _snippet(text: str, qterms: set[str], width: int = 420) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= width:
        return text
    low = text.lower()
    best, pos = -1, 0
    for t in qterms:
        i = low.find(t)
        if i >= 0 and (best < 0 or i < best):
            best = i
    if best > 0:
        pos = max(0, best - width // 3)
    out = text[pos:pos + width]
    return ("…" if pos else "") + out + ("…" if pos + width < len(text) else "")


# ------------------------------------------------------------------ Довідник ШІ-діловода (веде Голова)
DEFAULT_KB = (
    "# Довідник ШІ-діловода\n"
    "Тут Голова записує відомості, яких немає в документах SPILKA або які потрібні ШІ-діловоду часто.\n\n"
    "## Склад і строки повноважень\n"
    "- Строки повноважень складу ШІ-діловод бере з вікі (PPOSwiki → data/строки-повноважень.yaml); тут — те, чого там немає.\n"
    "- Профспілковий комітет обрано: дата, протокол № …, строк повноважень до …\n\n"
    "## Корисне\n"
    "- Чинна Інструкція з діловодства затверджена протоколом від 08.02.2026 № 3/2026.\n"
)


def kb_get() -> dict:
    v = db.kv_get(KB_KEY) or {}
    return {"text": v.get("text") or DEFAULT_KB, "updated_at": v.get("updated_at"), "updated_by": v.get("updated_by"),
            "is_default": not v.get("text")}


def kb_set(text: str, actor: str) -> dict:
    text = (text or "").strip()
    if len(text) > 30000:
        raise ValueError("Довідник завеликий: до 30 000 символів")
    db.kv_set(KB_KEY, {"text": text, "updated_at": db.now_iso(), "updated_by": actor})
    db.audit(actor, "assistant_kb", "settings", {"chars": len(text)})
    return kb_get()


# ------------------------------------------------------------------ джерела
def _src_org() -> dict:
    o = org.current()
    people = [p for p in org.people_list() if p.get("name") and p.get("role") not in ("rector", "intake")]
    lines = [f"Сьогодні: {date.today().strftime('%d.%m.%Y')}.",
             f"Організація: {o.get('name_doc') or ''} ({o.get('short') or 'ППОС ОНЕУ'}), ЄДРПОУ {o.get('edrpou') or config.settings.edrpou}"
             + (f", адреса: {o['address_short']}" if o.get("address_short") else "") + ".",
             f"Голова (за ЄДР): {o.get('director_display') or '—'}" + (f", у реєстрі з {o['head_since']}" if o.get("head_since") else "") + "."]
    if people:
        lines.append("Посадові особи (за «Налаштування ППОС»):")
        lines += [f"- {p['title']} — {p['name']}" for p in people[:40]]
    units = org.units()
    lines.append("Структурні підрозділи (індекс — назва): " + "; ".join(
        f"{c} — {u.get('nom', '')}{' (' + u['short'] + ')' if u.get('short') else ''}" for c, u in units.items()) + ".")
    return {"type": "org", "label": "Відомості про ППОС ОНЕУ (ЄДР, «Налаштування ППОС»)", "url": "corp/nalashtuvannia",
            "text": "\n".join(lines), "lines": lines, "score": 100}


def _src_kb(qterms: set[str]) -> list[dict]:
    kb = kb_get()
    if kb["is_default"]:
        return []
    text = kb["text"]
    if len(text) <= 2500:
        return [{"type": "kb", "label": "Довідник ШІ-діловода (веде Голова)", "url": "corp/pomichnyk?kb=1", "text": text,
                 "score": 60}]
    parts = [p.strip() for p in re.split(r"\n(?=#+ )|\n\s*\n", text) if p.strip()]
    ranked = sorted(((p, _score(qterms, p)) for p in parts), key=lambda x: -x[1])
    keep = [p for p, s in ranked[:4] if s > 0]
    return [{"type": "kb", "label": "Довідник ШІ-діловода (веде Голова)", "url": "corp/pomichnyk?kb=1",
             "text": "\n".join(keep), "score": 55}] if keep else []


def _match_kits(text: str) -> list[dict]:
    low = " " + text.lower() + " "
    found = []
    for k in KITS:
        hits = sum(1 for m in k["match"] if m in low)
        if hits:
            found.append((hits, k))
    found.sort(key=lambda x: -x[0])
    return [k for _, k in found[:2]]


def _blank(no: Any):
    return catalog.BY_NO.get(str(no))


def _blank_info(no: Any) -> dict | None:
    b = _blank(no)
    return {"no": b.no, "title": b.title, "kind": b.kind, "cat": b.cat} if b else None


def _src_blanks(query: str, qterms: set[str], kits: list[dict], want_catalog: bool,
                strict: bool = False) -> tuple[list[dict], list[dict]]:
    srcs: list[dict] = []
    picked: list[dict] = []
    seen = set()
    for k in kits:
        items = [x for x in (_blank_info(n) for n in k["blanks"]) if x]
        for x in items:
            if x["no"] not in seen:
                seen.add(x["no"])
                picked.append({**x, "why": k["title"]})
        srcs.append({"type": "kit", "label": f"Набір бланків: {k['title']}", "url": "corp/blanky",
                     "text": f"Типовий набір для події «{k['title']}» (порядок: {k['note']}): "
                             + "; ".join(f"бланк {x['no']} — {x['title']}" for x in items) + ".", "score": 80})
    cats = dict(catalog.CATEGORIES)
    scored = []
    for b in catalog.BLANKS:
        if b.kind == "reference":
            continue
        s = _score(qterms, b.title) * 1.5 + _score(qterms, cats.get(b.cat, "")) * 0.3
        if re.search(rf"(?<![\d.])(?:бланк\w*|додат\w*|№)\s*{re.escape(b.no)}(?![\d])", query.lower()):
            s += 10
        if s >= (4 if kits else 8 if strict else 2):
            scored.append((s, b))
    scored.sort(key=lambda x: -x[0])
    for s, b in scored[:6]:
        if b.no not in seen:
            seen.add(b.no)
            picked.append({"no": b.no, "title": b.title, "kind": b.kind, "cat": b.cat, "why": "за назвою"})
    if scored:
        srcs.append({"type": "blanks", "label": "Каталог бланків (додатки до Інструкції)", "url": "corp/blanky",
                     "text": "Бланки, що відповідають запиту: " + "; ".join(f"бланк {b.no} — {b.title}" for _, b in scored[:6]) + ".",
                     "score": 50 + scored[0][0]})
    if want_catalog:
        srcs.append({"type": "catalog", "label": "Повний перелік бланків", "url": "corp/blanky",
                     "text": "Усі бланки SPILKA (№ — назва): " + "; ".join(f"{b.no} — {b.title}" for b in catalog.BLANKS
                                                                            if b.kind != "reference") + ".", "score": 20})
    return srcs, picked[:10]


_IDF: dict = {}


def _instr_idf(act: dict) -> dict[str, float]:
    """Вага основи слова в Інструкції: рідкісні («повноважен», «позначк») важать більше, ніж «документ» чи «профспілк»."""
    key = (act.get("id"), act.get("sha256"))
    if _IDF.get("key") != key:
        cl = instruction.clauses()
        df: dict[str, int] = {}
        for c in cl:
            for t in set(_terms(c["text"] + " " + c["section"])):
                df[t] = df.get(t, 0) + 1
        n = max(len(cl), 1)
        _IDF.update(key=key, idf={t: math.log((n + 1) / (k + 0.5)) for t, k in df.items()}, n=n)
    return _IDF["idf"]


def _src_instruction(query: str) -> list[dict]:
    try:
        act = instruction.active()
        found = instruction.search(query, limit=14)
        idf = _instr_idf(act)
    except Exception as e:  # noqa: BLE001
        log.warning("instruction search: %s", e)
        return []
    qs = set(_terms(query)) - GENERIC
    ranked = []
    for c in found:
        hit = qs & set(_terms(c["text"] + " " + c["section"]))
        ranked.append((sum(idf.get(t, 0.0) for t in hit), c))
    ranked.sort(key=lambda x: -x[0])
    best = ranked[0][0] if ranked else 0.0
    # лише пункти, близькі до найкращого: збіг самих лише частих слів («профспілковий», «документ») — не джерело
    keep = [(w, c) for w, c in ranked if w >= max(2.5, best * 0.45)][:7]
    return [{"type": "instruction", "label": f"Інструкція з діловодства, п. {c['num']}", "url": f"corp/instruktsiia?p={c['num']}",
             "num": c["num"], "plain": c["text"],
             "text": f"п. {c['num']} ({c['section']}; редакція: {act.get('label', '')}): {c['text'][:900]}",
             "score": 30 + min(w, 16) - i * 0.5} for i, (w, c) in enumerate(keep)]


def _doc_label(r: dict, b) -> str:
    parts = [b.title if b else "Документ"]
    if r.get("doc_date"):
        parts.append(f"від {_dmy(r['doc_date'])}")
    if r.get("reg_number"):
        parts.append(f"№ {r['reg_number']}")
    return " ".join(parts)


def _src_docs(qterms: set[str], owner: str | None = None) -> list[dict]:
    """Документи SPILKA; owner — лише власні (гостьовий доступ)."""
    from . import docs as docs_mod
    out = []
    rows = db.q("SELECT id,blank_no,kind,title,unit,status,doc_date,reg_number,reg_date,paperless_id,vals FROM docs "
                "WHERE status<>'void'" + (" AND lower(created_by)=?" if owner else "")
                + " ORDER BY COALESCE(doc_date, created_at) DESC LIMIT 1500", *([owner.lower()] if owner else []))
    units = org.units()
    for r in rows:
        r = dict(r)
        vals = db.jload(r.pop("vals"), {}) or {}
        b = _blank(r["blank_no"])
        body = _flatten(vals)
        head = " ".join(filter(None, [b.title if b else "", r.get("title") or "", units.get(r.get("unit") or "", {}).get("nom", "")]))
        s = _score(qterms, head) * 1.5 + _score(qterms, body)
        if s < 2:
            continue
        subj = ""
        try:
            subj = docs_mod.subject(r, vals)
        except Exception:  # noqa: BLE001
            pass
        decided = []
        for q in vals.get("questions") or []:
            if isinstance(q, dict) and q.get("title"):
                dec = "; ".join(x for x in (q.get("decided") or []) if isinstance(x, str) and x.strip())
                votes = " ".join(f"{k}: {q[k]}" for k, lab in (("za", "за"), ("proty", "проти"), ("utr", "утрималися")) if q.get(k) not in (None, ""))
                decided.append(f"Питання «{q['title']}» — вирішили: {dec or '—'}" + (f" (голосування — {votes})" if votes else ""))
        text = (f"{_doc_label(r, b)}; статус: {docs_mod.STATUS_LABELS.get(r['status'], r['status'])}; "
                f"підрозділ: {units.get(r.get('unit') or '', {}).get('nom', '—')}. Зміст: {subj}. "
                + (" ".join(decided) + " " if decided else "") + _snippet(body, qterms, 500))
        out.append({"type": "doc", "label": _doc_label(r, b) + (f" — {subj[:80]}" if subj else ""),
                    "url": f"corp/blanky?doc={r['id']}", "doc_id": r["id"], "paperless_id": r.get("paperless_id"),
                    "text": text[:1400], "score": 30 + s})
    out.sort(key=lambda x: -x["score"])
    return out[:6]


def _src_registry(qterms: set[str], doc_ids: set[int]) -> list[dict]:
    rows = db.q("SELECT id,journal,reg_number,reg_date,direction,doc_id,paperless_id,kind,summary,correspondent,case_index,"
                "deadline FROM registry WHERE canceled=0 ORDER BY reg_date DESC, id DESC LIMIT 3000")
    dirl = {"int": "внутрішній", "out": "вихідний", "in": "вхідний", "appeal": "звернення"}
    out = []
    for r in rows:
        r = dict(r)
        if r.get("doc_id") in doc_ids:
            continue
        text = " ".join(filter(None, [r.get("kind"), r.get("summary"), r.get("correspondent")]))
        s = _score(qterms, text)
        if s < 2:
            continue
        label = f"{(r.get('kind') or dirl.get(r['direction'], 'документ')).capitalize()} № {r['reg_number']} від {_dmy(r['reg_date'])}"
        url = f"corp/blanky?doc={r['doc_id']}" if r.get("doc_id") else (
            f"documents/{r['paperless_id']}/details" if r.get("paperless_id") else
            f"corp/zhurnaly?tab={'in' if r['direction'] in ('in', 'appeal') else r['direction']}")
        out.append({"type": "registry", "label": label, "url": url, "paperless_id": r.get("paperless_id"),
                    "text": f"Журнал реєстрації ({dirl.get(r['direction'], r['direction'])}): {label}; зміст: {r.get('summary') or '—'}"
                            + (f"; кореспондент: {r['correspondent']}" if r.get("correspondent") else "")
                            + (f"; справа {r['case_index']}" if r.get("case_index") else "")
                            + (f"; строк виконання: {_dmy(r['deadline'])}" if r.get("deadline") else ""),
                    "score": 25 + s})
    out.sort(key=lambda x: -x["score"])
    return out[:5]


def _visible(d: dict, user: dict) -> bool:
    """Права Paperless-ngx на документ (як у самому Paperless): власник, дозволи користувачам і групам;
    документ без власника бачать усі, хто має право перегляду документів."""
    if user.get("superuser"):
        return True
    if not user.get("can_view", True):
        return False
    if "owner" not in d:                     # без відомостей про права — не показуємо
        return False
    owner = d.get("owner")
    if owner is None or (user.get("uid") and owner == user["uid"]):
        return True
    perms = d.get("permissions") or {}
    groups = set(user.get("groups") or [])
    for act in ("view", "change"):
        p = perms.get(act) or {}
        if user.get("uid") and user["uid"] in (p.get("users") or []):
            return True
        if groups & set(p.get("groups") or []):
            return True
    return False


_STOP = {"який", "яка", "яке", "які", "коли", "чому", "якщо", "щоб", "мені", "нам", "для", "про", "або", "чи", "що", "як",
         "де", "хто", "цей", "ця", "це", "ці", "той", "та", "також", "буде", "були", "було", "бути", "треба", "потрібно",
         "можна", "знайди", "знайти", "покажи", "скажи", "підкажи", "будь", "ласка", "профспілки", "профспілка", "ппос", "онеу"}


def _archive_query(text: str) -> str:
    words = re.findall(r"[А-Яа-яҐґЄєІіЇї'’A-Za-z0-9]{4,}", text.lower())
    uniq = []
    for w in words:
        w = w.replace("’", "'")
        if w in _STOP or w in uniq:
            continue
        uniq.append(w)
    return " OR ".join(uniq[:8])


def _src_archive(query: str, qterms: set[str], user: dict, skip_pids: set[int]) -> tuple[list[dict], str | None]:
    if not paperless.configured():
        return [], None
    q = _archive_query(query)
    if not q:
        return [], None
    try:
        res = paperless.get("/api/documents/", query=q, page_size=12, full_perms="true")
    except Exception as e:  # noqa: BLE001
        log.info("archive search: %s", e)
        return [], "пошук в архіві Paperless-ngx недоступний"
    out = []
    for d in (res or {}).get("results", []):
        if d.get("id") in skip_pids or not _visible(d, user):
            continue
        hit = d.get("__search_hit__") or {}
        hl = re.sub(r"<[^>]+>", "", hit.get("highlights") or "")
        body = d.get("content") or ""
        snip = _snippet(body, qterms, 700) if body else hl
        created = _dmy(d.get("created") or d.get("created_date"))
        label = f"{d.get('title') or 'Документ'}" + (f" ({created})" if created else "")
        out.append({"type": "archive", "label": f"Архів: {label}", "url": f"documents/{d['id']}/details", "paperless_id": d["id"],
                    "text": f"Документ архіву «{d.get('title') or ''}», дата: {created or '—'}. Фрагмент: {snip}",
                    "score": 20 + _score(qterms, (d.get("title") or "") + " " + snip)})
        if len(out) >= 5:
            break
    out.sort(key=lambda x: -x["score"])
    return out, None


def _maindoc_text(pid: int, stamp: str) -> str:
    cache_dir = config.settings.data_dir / "assistant"
    cache_dir.mkdir(parents=True, exist_ok=True)
    meta = cache_dir / f"maindoc-{pid}.json"
    try:
        if meta.exists():
            m = json.loads(meta.read_text(encoding="utf-8"))
            if m.get("stamp") == stamp:
                return m.get("content") or ""
    except Exception:  # noqa: BLE001
        pass
    d = paperless.document(pid)
    content = d.get("content") or ""
    meta.write_text(json.dumps({"stamp": stamp or d.get("modified"), "content": content}, ensure_ascii=False), encoding="utf-8")
    return content


def _chunks(text: str, size: int = 700) -> list[str]:
    """Ділить текст на фрагменти ~size символів по абзацах і пунктах (1., 2.3., …)."""
    parts = [p.strip() for p in re.split(r"\n\s*\n|\n(?=\s*\d+(?:\.\d+)*\.?\s)", text or "") if p.strip()]
    out, buf = [], ""
    for p in parts:
        if len(p) > size * 1.5:                 # довгий абзац — ріжемо по реченнях
            if buf:
                out.append(buf)
                buf = ""
            sent, cur = re.split(r"(?<=[.;:])\s+", p), ""
            for x in sent:
                if len(cur) + len(x) > size and cur:
                    out.append(cur)
                    cur = ""
                cur = (cur + " " + x).strip()
            if cur:
                out.append(cur)
            continue
        if len(buf) + len(p) > size and buf:
            out.append(buf)
            buf = ""
        buf = (buf + "\n" + p).strip()
    if buf:
        out.append(buf)
    return out


def _src_maindocs(query: str, qterms: set[str], user: dict) -> list[dict]:
    from . import maindocs
    low = query.lower()
    if not any(h in low for h in RULES_HINTS) or not paperless.configured():
        return []
    out = []
    try:
        kinds = maindocs.overview()
    except Exception as e:  # noqa: BLE001
        log.info("maindocs overview: %s", e)
        return []
    for k in kinds:
        cur = k.get("current")
        if not cur or not cur.get("paperless_id") or k.get("key") == "instruktsiia":
            continue
        try:
            text = _maindoc_text(cur["paperless_id"], f"{cur.get('updated_at')}|{cur.get('sha256')}")
        except Exception as e:  # noqa: BLE001
            log.info("maindoc %s: %s", cur.get("paperless_id"), e)
            continue
        merged = _chunks(text)
        bonus = 3 if any(t in _terms(k.get("title", "") + " " + k.get("short", "")) for t in qterms) else 0
        ranked = sorted(((c, _score(qterms, c) + bonus) for c in merged), key=lambda x: -x[1])
        for c, s in ranked[:2]:
            if s >= 4:
                ed = f"редакція від {_dmy(cur.get('approved_on'))}" if cur.get("approved_on") else "чинна редакція"
                out.append({"type": "maindoc", "label": f"{k.get('short') or k.get('title')} ({ed})",
                            "url": f"documents/{cur['paperless_id']}/details", "paperless_id": cur["paperless_id"],
                            "text": f"{k.get('title')} ({ed}{', ' + cur['approved_by'] if cur.get('approved_by') else ''}). Фрагмент: "
                                    + re.sub(r"\s+", " ", c)[:900], "score": 35 + s})
    out.sort(key=lambda x: -x["score"])
    return out[:4]


# ------------------------------------------------------------------ вікі ППОС ОНЕУ (PPOSwiki)
def _src_wiki(query: str, qterms: set[str], strict: bool = False) -> list[dict]:
    try:
        found = wiki.search(query, qterms, limit=5, per_note=2, min_score=6.0 if strict else 4.0)
    except Exception as e:  # noqa: BLE001
        log.info("wiki search: %s", e)
        return []
    out = []
    for f in found:
        where = f["nid"] + (f" › {f['heading']}" if f["heading"] else "")
        meta = f" ({f['meta']})" if f.get("meta") else ""
        out.append({"type": "wiki", "label": f"Вікі: {where}", "url": f["url"],
                    "text": f"Вікі ППОС ОНЕУ, сторінка «{f['nid']}»{meta}" + (f", розділ «{f['heading']}»" if f["heading"] else "")
                            + ":\n" + f["text"], "plain": f["text"], "score": 30 + f["score"]})
    return out


def _src_terms(query: str) -> list[dict]:
    """Строки повноважень складу (вікі: data/строки-повноважень.yaml) — коли питають про строки чи називають особу."""
    low = query.lower()
    try:
        ts = wiki.terms() if wiki.root() else []
    except Exception as e:  # noqa: BLE001
        log.info("wiki terms: %s", e)
        return []
    if not ts:
        return []
    # особу названо в питанні: ім'я чи прізвище в будь-якому відмінку («Гордієнка», «Мусієнко»)
    named = [t for t in ts if any(w[:max(5, len(w) - 2)] in low for w in wiki.name_key(t["name"]) if len(w) >= 5)]
    if not named and not any(h in low for h in TERM_HINTS):
        return []
    lines = [f"Сьогодні: {date.today().strftime('%d.%m.%Y')}.",
             "Строки повноважень складу ППОС ОНЕУ (вікі, файл data/строки-повноважень.yaml — вноситься за протоколами "
             "конференцій і засідань профкому):"]
    items = ["- " + wiki.term_line(t) for t in (named or ts)]
    if not any(t.get("from_raw") or t.get("to_raw") for t in (named or ts)):
        items.append("Дати обрання й закінчення повноважень у вікі ще не внесено.")
    return [{"type": "terms", "label": "Строки повноважень складу (вікі)", "url": wiki.link("Склад профспілкового комітету"),
             "text": "\n".join(lines + items), "lines": items, "score": 75}]


def _src_wiki_live(query: str, qterms: set[str]) -> list[dict]:
    """Живі дані вікі (wiki-sync): новини з Telegram, кількість членів."""
    low = query.lower()
    try:
        lv = wiki.live() if wiki.root() else {}
    except Exception:  # noqa: BLE001
        return []
    out = []
    news = [n for n in (lv.get("news") or []) if isinstance(n, dict) and n.get("title")]
    if news:
        want_all = any(h in low for h in NEWS_HINTS)
        ranked = sorted(((n, _score(qterms, (n.get("title") or "") + " " + (n.get("text") or ""))) for n in news), key=lambda x: -x[1])
        pick = [n for n, sc in ranked if sc >= 4][:5] or (news[:6] if want_all else [])
        if pick:
            pick.sort(key=lambda n: n.get("date") or "", reverse=True)
            items, shown = [], []
            for n in pick:
                title = " ".join(str(n["title"]).replace("[", "(").replace("]", ")").split())
                more = f": {_snippet(n['text'], qterms, 200)}" if n.get("text") else ""
                items.append(f"- {_dmy(n.get('date'))} — {title}{more}" + (f" ({n['link']})" if n.get("link") else ""))
                shown.append(f"- {_dmy(n.get('date'))} — " + (f"[{title}]({n['link']})" if n.get("link") else title) + more)
            out.append({"type": "news", "label": "Новини ППОС ОНЕУ (Telegram)", "url": pick[0].get("link") or "https://t.me/pposoneu",
                        "text": "Новини ППОС ОНЕУ з Telegram-каналу t.me/pposoneu (через вікі):\n" + "\n".join(items),
                        "lines": shown, "score": 30 + (30 if want_all else ranked[0][1])})
    mem = lv.get("members") or {}
    if re.search(r"(скільки|кількість|чисельн\w*)\s+(?:\S+\s+)?член", low):
        cnt = mem.get("count")
        text = (f"Кількість членів Профспілки: {cnt} (станом на {_dmy(mem.get('as_of'))}; джерело — {mem.get('source') or 'Реєстр членів VNESOK'})."
                if cnt else "Кількість членів у вікі ще не відома: Реєстр членів у VNESOK ще не імпортовано.")
        out.append({"type": "wiki", "label": "Вікі: кількість членів", "url": wiki.link("Головна"), "text": text, "plain": text,
                    "score": 70})
    return out


def _overlap(a: str, b: str) -> float:
    ta, tb = set(_terms(a)), set(_terms(b))
    return len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0


def gather(query: str, user: dict) -> dict:
    """Збирає джерела для відповіді. user: {email, uid, groups, superuser, can_view, role}.
    Гість (role=guest) бачить лише власні документи SPILKA, без журналів реєстрації й Довідника ШІ-діловода."""
    low = query.lower()
    guest = user.get("role") == "guest"
    rules_q = any(h in low for h in RULES_ONLY) and not any(h in low for h in BLANK_HINTS)
    kits = [] if rules_q else _match_kits(query)
    query_c = _clean(query)
    qterms = set(_terms(query_c)) - GENERIC
    query = query_c
    want_catalog = bool(kits) or any(h in low for h in BLANK_HINTS)
    srcs: list[dict] = [_src_org()]
    if not guest:
        srcs += _src_kb(qterms)
    bl_srcs, blanks = _src_blanks(query, qterms, kits, want_catalog, strict=rules_q)
    srcs += bl_srcs
    news_q = any(h in low for h in NEWS_HINTS) and not any(h in low for h in BLANK_HINTS)
    if not news_q:                                        # «які останні новини» — не про діловодство
        srcs += _src_instruction(query)
    srcs += _src_terms(low)
    wk = _src_wiki(query, qterms, strict=bool(kits))     # питання про бланки — лише влучні фрагменти вікі
    srcs += wk
    srcs += _src_wiki_live(low, qterms)
    # той самий фрагмент Положення чи Статуту з вікі (з якорем пункту) і з архіву — лишаємо один, вікі
    srcs += [m for m in _src_maindocs(query, qterms, user) if not any(_overlap(m["text"], w["plain"]) >= 0.6 for w in wk)]
    docs_found = _src_docs(qterms, user.get("email") if guest else None)
    srcs += docs_found
    if not guest:
        srcs += _src_registry(qterms, {d["doc_id"] for d in docs_found})
    skip = {d["paperless_id"] for d in srcs if d.get("paperless_id")}
    arch, arch_note = _src_archive(query, qterms, user, skip)
    srcs += arch
    # бюджет контексту: спершу найрелевантніше, але відомості про організацію — завжди
    budget = int(getattr(config.settings, "assistant_context_chars", 0) or 12000)
    srcs.sort(key=lambda s: -s["score"])
    kept, used = [], 0
    for s in srcs:
        if used + len(s["text"]) > budget and s["type"] not in ("org",):
            continue
        kept.append(s)
        used += len(s["text"])
    for i, s in enumerate(kept, 1):
        s["n"] = i
    return {"sources": kept, "blanks": blanks, "kits": [{"key": k["key"], "title": k["title"], "note": k["note"],
                                                         "blanks": [b for b in k["blanks"] if _blank_info(b)]} for k in kits],
            "notes": [n for n in [arch_note] if n]}


# ------------------------------------------------------------------ відповідь
def _fallback(query: str, g: dict, reason: str) -> str:
    lines = [f"_{reason}_ Нижче — що знайдено в SPILKA за вашим запитом.", ""]
    qterms = set(_terms(query))
    org_src = next((s for s in g["sources"] if s["type"] == "org"), None)
    if org_src:
        facts = [ln.lstrip("- ") for ln in org_src.get("lines", []) if _score(qterms, ln) > 0 and not ln.endswith(":")]
        if facts:
            lines.append(f"**Відомості про ППОС ОНЕУ** [{org_src['n']}]:")
            lines += [f"- {f}" for f in facts[:8]]
            lines.append("")
    for k in g["kits"]:
        lines.append(f"**Набір бланків «{k['title']}»** (порядок: {k['note']}):")
        for no in k["blanks"]:
            b = _blank_info(no)
            if b:
                lines.append(f"- бланк {b['no']} — {b['title']}")
        lines.append("")
    by = {}
    for s in g["sources"]:
        by.setdefault(s["type"], []).append(s)
    titles = {"instruction": "Пункти Інструкції", "maindoc": "Основні документи", "doc": "Документи SPILKA",
              "registry": "Журнали реєстрації", "archive": "Архів", "kb": "Довідник ШІ-діловода", "blanks": "Бланки",
              "wiki": "Вікі ППОС ОНЕУ", "terms": "Строки повноважень складу", "news": "Новини"}
    for t in ("terms", "news"):
        for s in by.get(t, []):
            lines.append(f"**{titles[t]}** [{s['n']}]:")
            lines += [ln if ln.startswith("- ") else f"- {ln}" for ln in s.get("lines", [])[:10]]
            lines.append("")
    for t in ("kb", "wiki", "instruction", "maindoc", "doc", "registry", "archive", "blanks"):
        if by.get(t):
            lines.append(f"**{titles[t]}:**")
            for s in by[t][:5]:
                lines.append(f"- {s['label']} [{s['n']}]" + ("" if t in ("blanks",) else f": {_snippet(s.get('plain') or s['text'], qterms, 240)}"))
            lines.append("")
    if len(lines) <= 2:
        lines.append("Нічого не знайдено. Спробуйте інакше сформулювати питання або перевірте «Основні документи» й архів.")
    return "\n".join(lines).strip()


_CITE = re.compile(r"\[(\d{1,2})(?:\s*[,;]\s*(\d{1,2}))*\]")
_BLANK_REF = re.compile(r"(?:бланк\w*|додат\w*)\s+(?:№\s*)?(\d{1,2}(?:\.\d)?)", re.I)


def _cited(answer: str) -> set[int]:
    nums = set()
    for m in re.finditer(r"\[([\d,\s;]+)\]", answer):
        for x in re.split(r"[,;\s]+", m.group(1)):
            if x.isdigit():
                nums.add(int(x))
    return nums


def answer(message: str, history: list[dict], user: dict) -> dict:
    q_for_search = message
    if len(_terms(message)) < 4:                     # коротке уточнення — шукаємо разом із попереднім питанням
        prev = [m["content"] for m in history if m.get("role") == "user"][-1:]
        if prev:
            q_for_search = prev[0] + " " + message
    g = gather(q_for_search, user)
    ctx = "\n\n".join(f"[{s['n']}] {s['label']}\n{s['text']}" for s in g["sources"])
    provider = ai.provider()
    notes = list(g["notes"])
    text = ""
    if provider == "none":
        text = _fallback(message, g, "ШІ не підключено.")
        provider = "rules"
    else:
        msgs = []
        for m in history[-HISTORY_TURNS * 2:]:
            if m.get("role") in ("user", "assistant") and m.get("content"):
                msgs.append({"role": m["role"], "content": m["content"][:1800]})
        msgs.append({"role": "user", "content": f"Джерела:\n{ctx}\n\nПитання: {message}"})
        try:
            text = ai.chat(msgs, system=SYSTEM, max_tokens=1600).strip()
        except Exception as e:  # noqa: BLE001
            log.warning("assistant LLM: %s", e)
            text = _fallback(message, g, f"Мовна модель недоступна ({str(e)[:120]}).")
            provider = "rules"
    if not text:
        text = _fallback(message, g, "Модель не дала відповіді.")
        provider = "rules"
    cited = _cited(text)
    srcs = [s for s in g["sources"] if s["n"] in cited] or [s for s in g["sources"] if s["type"] != "org"][:5]
    # бланки: із наборів, пошуку і ті, що модель назвала у відповіді
    blanks = list(g["blanks"])
    have = {b["no"] for b in blanks}
    for m in _BLANK_REF.finditer(text):
        info = _blank_info(m.group(1))
        if info and info["no"] not in have:
            have.add(info["no"])
            blanks.append({**info, "why": "у відповіді"})
    return {"role": "assistant", "content": text, "provider": provider, "notes": notes, "kits": g["kits"],
            "blanks": blanks[:12],
            "sources": [{k: s.get(k) for k in ("n", "type", "label", "url")} for s in srcs]}


# ------------------------------------------------------------------ діалоги
def chats(owner: str) -> list[dict]:
    _schema()
    return [dict(r) for r in db.q("SELECT id,title,created_at,updated_at FROM assistant_chats WHERE owner=? "
                                  "ORDER BY updated_at DESC LIMIT 50", owner)]


def chat_get(chat_id: int, owner: str) -> dict:
    _schema()
    r = db.q1("SELECT * FROM assistant_chats WHERE id=? AND owner=?", chat_id, owner)
    if not r:
        raise ValueError("Діалог не знайдено")
    d = dict(r)
    d["messages"] = db.jload(d["messages"], [])
    return d


def chat_delete(chat_id: int, owner: str) -> None:
    _schema()
    db.ex("DELETE FROM assistant_chats WHERE id=? AND owner=?", chat_id, owner)


def send(owner: str, message: str, chat_id: int | None, user: dict) -> dict:
    message = (message or "").strip()
    if not message:
        raise ValueError("Напишіть питання")
    if len(message) > MAX_MESSAGE:
        raise ValueError(f"Питання задовге: до {MAX_MESSAGE} символів")
    _schema()
    now = db.now_iso()
    if chat_id:
        ch = chat_get(chat_id, owner)
        history = ch["messages"]
    else:
        title = re.sub(r"\s+", " ", message)[:70]
        chat_id = db.ex("INSERT INTO assistant_chats(owner,title,messages,created_at,updated_at) VALUES(?,?,?,?,?)",
                        owner, title, "[]", now, now)
        history = []
    reply = answer(message, history, user)
    reply["ts"] = db.now_iso()
    history = history + [{"role": "user", "content": message, "ts": now}, reply]
    db.ex("UPDATE assistant_chats SET messages=?, updated_at=? WHERE id=?", json.dumps(history, ensure_ascii=False),
          reply["ts"], chat_id)
    ch = chat_get(chat_id, owner)
    return {"chat": {"id": ch["id"], "title": ch["title"], "updated_at": ch["updated_at"]}, "message": reply}


EXAMPLES = [
    "Які бланки потрібні для проведення засідання профкому?",
    "Ми проводимо новорічний вечір для першокурсників — що треба оформити?",
    "Який строк повноважень чинного профспілкового комітету?",
    "Коли ухвалили рішення про затвердження плану заходів на семестр?",
    "Як правильно оформити додаток до протоколу?",
    "Хто підписує рішення постійної комісії?",
    "Як оформити матеріальну допомогу студенту?",
    "Скільки днів на розгляд звернення члена Профспілки?",
    "Який кворум потрібен для профспілкової конференції?",
]


def _wiki_status() -> dict:
    try:
        return wiki.status()
    except Exception as e:  # noqa: BLE001
        log.info("wiki status: %s", e)
        return {"enabled": False, "url": None}


def overview(owner: str, role: str) -> dict:
    kb = kb_get()
    return {"chats": chats(owner), "examples": EXAMPLES, "ai": ai.status(),
            "archive": paperless.configured(),
            "wiki": _wiki_status(),
            "kb": {"is_default": kb["is_default"], "updated_at": kb["updated_at"], "editable": role == "director",
                   "visible": role != "guest"},
            "kits": [{"key": k["key"], "title": k["title"], "blanks": k["blanks"]} for k in KITS]}
