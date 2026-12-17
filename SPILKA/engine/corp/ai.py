"""ШІ-агент SPILKA: автозаповнення бланків, перевірка документа на відповідність чинній
Інструкції з діловодства, класифікація вхідних документів, відповіді за текстом Інструкції.

Провайдери — як у VNESOK: OpenAI-сумісний сервер (типово — Ollama dcentralized) або
Anthropic API; без провайдера працюють детерміновані правила (checks.py) і словникова
класифікація. Модель завжди отримує актуальний текст пунктів Інструкції, тож після заміни
версії на вкладці «Інструкція» перевірки автоматично йдуть за новою редакцією."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

import httpx

from . import catalog, config, db, instruction, org

log = logging.getLogger("corp.ai")

SYSTEM = (
    "Ти — асистент з діловодства Первинної профспілкової організації студентів Одеського національного економічного "
    "університету (ППОС ОНЕУ). Пиши українською, офіційно-діловим стилем, відповідно до Інструкції з діловодства ППОС ОНЕУ "
    "(текст пунктів наводиться в запиті) і ДСТУ 4163:2020. Імена — у формі «Ім’я ПРІЗВИЩЕ» (п. 6.10), дати — «дд.мм.рррр» "
    "(п. 8.3). Не вигадуй фактів, номерів, сум і прізвищ, яких немає в запиті: якщо даних бракує — залиш поле порожнім. "
    "Відповідай строго у форматі, який просять (JSON без пояснень, якщо просять JSON)."
)

# Пункти Інструкції за видами документів (номери розділів/пунктів)
CLAUSES_BY_BLANK = {
    "III": ["2.4", "2.5", "5.4", "5.6", "5.7", "7.7", "8.2", "9.6", "10.9", "14.2", "14.3", "15.1", "15.2", "15.3"],
    "IV": ["5.5", "7.7", "8.2", "9.6", "14.3", "14.11", "15.4", "15.5", "15.6"],
    "V": ["6.7", "6.12", "7.8", "10.3", "10.4", "11.2", "11.3", "11.4", "15.7", "15.8", "15.9", "15.10", "15.11", "4.2"],
    "VI": ["11.8", "15.14", "19.3", "19.4", "19.9", "19.10", "19.11", "16.3"],
    "VII": ["12.3", "13.2", "13.8", "13.9", "14.4", "15.10", "15.12", "19.13"],
    "VIII": ["9.8", "11.8", "15.13", "15.14", "19.3"],
    "IX": ["12.4", "12.6", "21.2"],
    "X": ["6.9", "8.6", "8.8", "12.3", "13.8", "14.8", "15.17", "15.18", "21.4"],
    "XI": ["12.3", "12.6", "15.16", "21.5"],
    "XII": ["12.4", "15.18", "21.5", "21.8"],
    "XIII": ["11.5", "4.7", "17.5", "18.11", "18.17"],
    "I": ["3.14", "4.4", "5.3", "9.2"], "II": ["17.4", "17.5", "17.6", "18.14", "18.15", "18.16"],
}
GENERAL = ["6.3", "6.7", "6.8", "6.9", "6.10", "7.6", "8.3", "8.6", "10.2", "10.3", "10.4", "10.6", "14.2", "14.6"]


def provider() -> str:
    p = (config.settings.ai_provider or "none").lower()
    if p == "anthropic" and not config.settings.anthropic_api_key:
        return "none"
    if p == "openai" and not config.settings.ai_base_url:
        return "none"
    return p


def status() -> dict:
    p = provider()
    model = config.settings.anthropic_model if p == "anthropic" else config.settings.ai_model if p == "openai" else None
    return {"provider": p, "model": model, "base_url": config.settings.ai_base_url if p == "openai" else None}


def _openai_body(body: dict) -> dict:
    """OpenAI-сумісний запит; reasoning_effort=none вимикає «роздуми» (Ollama: Gemma 4, Qwen) — відповідь одразу."""
    if config.settings.ai_reasoning_effort:
        body["reasoning_effort"] = config.settings.ai_reasoning_effort
    return body


def complete(prompt: str, max_tokens: int = 2400, temperature: float = 0.2, system: str = SYSTEM) -> str:
    p = provider()
    if p == "anthropic":
        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=180, headers={
            "x-api-key": config.settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": config.settings.anthropic_model, "max_tokens": max_tokens, "system": system,
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    if p == "openai":
        headers = {"Content-Type": "application/json"}
        if config.settings.ai_api_key:
            headers["Authorization"] = f"Bearer {config.settings.ai_api_key}"
        r = httpx.post(config.settings.ai_base_url + "/chat/completions", timeout=config.settings.ai_timeout, headers=headers,
                       json=_openai_body({"model": config.settings.ai_model, "temperature": temperature, "max_tokens": max_tokens,
                                          "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}))
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    raise RuntimeError("ШІ не підключено")


def chat(messages: list[dict], system: str = SYSTEM, max_tokens: int = 1600, temperature: float = 0.2) -> str:
    """Багатокроковий діалог (для «ШІ-діловода»): messages — [{role: user|assistant, content}]."""
    p = provider()
    msgs = [{"role": m["role"], "content": str(m["content"])} for m in messages
            if m.get("role") in ("user", "assistant") and m.get("content")]
    if p == "anthropic":
        fixed: list[dict] = []
        for m in msgs:                      # Anthropic: ролі чергуються і починаються з user
            if fixed and fixed[-1]["role"] == m["role"]:
                fixed[-1]["content"] += "\n\n" + m["content"]
            else:
                fixed.append(dict(m))
        while fixed and fixed[0]["role"] != "user":
            fixed.pop(0)
        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=180, headers={
            "x-api-key": config.settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": config.settings.anthropic_model, "max_tokens": max_tokens, "system": system,
                  "temperature": temperature, "messages": fixed})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    if p == "openai":
        headers = {"Content-Type": "application/json"}
        if config.settings.ai_api_key:
            headers["Authorization"] = f"Bearer {config.settings.ai_api_key}"
        r = httpx.post(config.settings.ai_base_url + "/chat/completions", timeout=config.settings.ai_timeout, headers=headers,
                       json=_openai_body({"model": config.settings.ai_model, "temperature": temperature, "max_tokens": max_tokens,
                                          "messages": [{"role": "system", "content": system}] + msgs}))
        r.raise_for_status()
        out = r.json()["choices"][0]["message"].get("content") or ""
        return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()   # «міркування» локальних моделей
    raise RuntimeError("ШІ не підключено")


def _json(raw: str, kind: str = "{"):
    raw = re.sub(r"```(?:json)?", "", raw)
    m = re.search(r"\{.*\}" if kind == "{" else r"\[.*\]", raw, re.S)
    if not m:
        raise ValueError("ШІ повернув відповідь без JSON")
    return json.loads(m.group(0))


def _cache_get(key: str):
    row = db.q1("SELECT * FROM ai_cache WHERE key=?", key)
    return json.loads(row["content"]) if row else None


def _cache_set(key: str, value) -> None:
    db.ex("INSERT OR REPLACE INTO ai_cache(key,created_at,provider,content) VALUES(?,?,?,?)", key, db.now_iso(), provider(),
          json.dumps(value, ensure_ascii=False))


def instruction_context(b, extra_query: str = "") -> list[dict]:
    nums = CLAUSES_BY_BLANK.get(b.cat, []) + GENERAL
    picked = instruction.excerpt(nums)
    seen = {c["num"] for c in picked}
    for c in instruction.search(f"{b.title} {extra_query}", limit=8):
        if c["num"] not in seen:
            picked.append(c)
            seen.add(c["num"])
    return picked


def _fmt_clauses(cs: list[dict]) -> str:
    return "\n".join(f"{c['num']}. {c['text']}" for c in cs)


# ------------------------------------------------------------------ автозаповнення
def _field_list(m: dict, vals: dict) -> list[dict]:
    out = []
    for k, f in m["fields"].items():
        if f.get("kind") == "cell":
            continue
        out.append({"key": k, "kind": f.get("kind"), "label": f.get("label"), "hint": f.get("hint"),
                    "context": f.get("context"), "value": vals.get(k)})
    return out


def fill(doc: dict, description: str, overwrite: bool = False) -> dict:
    """Пропонує значення полів за описом користувача. Повертає {"values": {...}, "notes": "..."}."""
    from . import docs
    b = docs.blank(doc["blank_no"])
    m = doc["model"]
    vals = doc["values"]
    if provider() == "none":
        return {"values": {}, "notes": "ШІ не підключено — заповніть поля вручну."}
    groups = {}
    for k, g in m["groups"].items():
        if g["type"] == "list":
            groups[k] = {"type": "list (масив рядків — пункти без номерів)", "placeholders": g.get("placeholders")}
        elif g["type"] in ("rows", "extra_rows"):
            groups[k] = {"type": "table (масив рядків таблиці; кожен рядок — масив значень стовпців без «№ з/п»)",
                         "columns": [c for c in g.get("cols", []) if not c.startswith("№")]}
        elif g["type"] == "questions":
            groups[k] = {"type": "questions: масив об'єктів {title: «Про …», heard: [..], za, proty, utr, decided: [..]}"}
    units = {c: u["nom"] for c, u in org.units().items()}
    people = {r: p.get("name") for r, p in org.people().items() if p.get("name")}
    prompt = (
        f"Заповни бланк «{b.title}» (додаток {b.no} до Інструкції) за описом користувача.\n"
        "Поверни лише JSON-об'єкт {\"values\": {ключ: значення}, \"notes\": \"що варто перевірити\"}. Ключі — з переліку полів "
        "і груп нижче. Дати — у форматі YYYY-MM-DD. Імена — «Ім’я ПРІЗВИЩЕ». Не заповнюй поля, для яких немає даних. "
        "Для поля unit — код підрозділу з довідника.\n\n"
        f"Опис користувача:\n{description}\n\n"
        f"Поля (key, тип, підпис, підказка з бланка, поточне значення):\n{json.dumps(_field_list(m, vals), ensure_ascii=False)}\n\n"
        f"Групи:\n{json.dumps(groups, ensure_ascii=False)}\n\n"
        f"Довідник підрозділів: {json.dumps(units, ensure_ascii=False)}\nПосадові особи: {json.dumps(people, ensure_ascii=False)}\n\n"
        f"Пункти чинної Інструкції з діловодства:\n{_fmt_clauses(instruction_context(b, description))}"
    )
    try:
        res = _json(complete(prompt, max_tokens=3000))
    except Exception as e:  # noqa: BLE001
        log.warning("AI fill: %s", e)
        return {"values": {}, "notes": f"Мовна модель недоступна або відповіла некоректно: {e}"}
    proposed = res.get("values") or {}
    allowed = set(m["fields"]) | set(m["groups"])
    clean = {}
    for k, v in proposed.items():
        if k not in allowed or v in (None, "", []):
            continue
        if not overwrite and k in vals and vals.get(k) not in (None, "", []):
            continue
        g = m["groups"].get(k)
        if g and g["type"] == "list":
            v = [re.sub(r"^\d+[.)]\s*", "", str(x)).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]
        elif g and g["type"] in ("rows", "extra_rows"):
            v = [[str(c) for c in (r if isinstance(r, list) else [r])] for r in (v if isinstance(v, list) else [])]
        elif g and g["type"] == "questions":
            v = [q for q in (v if isinstance(v, list) else []) if isinstance(q, dict) and q.get("title")]
        elif isinstance(v, (dict, list)):
            continue
        else:
            v = str(v)
        clean[k] = v
    return {"values": clean, "notes": str(res.get("notes") or "")}


# ------------------------------------------------------------------ перевірка за Інструкцією
def review(doc: dict, text: str, force: bool = False) -> dict:
    from . import docs
    b = docs.blank(doc["blank_no"])
    act = instruction.active()
    key = hashlib.sha256((provider() + act["sha256"] + b.no + text).encode()).hexdigest()
    if not force:
        cached = _cache_get(key)
        if cached:
            return cached | {"cached": True}
    if provider() == "none":
        res = {"findings": [], "summary": "Перевірку виконано без ШІ.",
               "provider": "rules", "instruction": act["label"]}
        return res
    clauses = instruction_context(b, text[:400])
    prompt = (
        f"Перевір документ «{b.title}» на відповідність Інструкції з діловодства ППОС ОНЕУ (чинна редакція: {act['label']}).\n"
        "Оціни: реквізити та їх розташування, датування (розділ 8), реєстраційний індекс (розділ 9), заголовок «Про …», стиль "
        "викладу (п. 6.7), скорочення (6.8), числа й суми (6.9), імена (6.10), відмітку про додатки (розділ 10), підписи (14.2–14.6), "
        "вимоги до конкретного виду документа (розділ 15). Незаповнені місця бланка (/…/, ___) — окрема помилка.\n"
        "Поверни лише JSON {\"findings\": [{\"level\": \"error|warn|info\", \"clause\": \"номер пункту\", \"text\": \"що не так\", "
        "\"fix\": \"як виправити (конкретна формуліровка)\"}], \"summary\": \"висновок одним реченням\"}. Якщо порушень немає — "
        "порожній список.\n\n"
        f"Текст документа:\n{text[:9000]}\n\nПункти Інструкції:\n{_fmt_clauses(clauses)}"
    )
    try:
        res = _json(complete(prompt, max_tokens=2500, temperature=0))
        res["findings"] = [f for f in res.get("findings", []) if isinstance(f, dict) and f.get("text")][:30]
    except Exception as e:  # noqa: BLE001
        log.warning("AI review: %s", e)
        return {"findings": [], "summary": f"Мовна модель недоступна: {e}", "provider": "rules", "instruction": act["label"]}
    res["provider"] = provider()
    res["instruction"] = act["label"]
    res["at"] = db.now_iso()
    _cache_set(key, res)
    return res


# ------------------------------------------------------------------ вхідні документи
KEYWORDS = [
    ("Скарга", ["скарг", "оскарж", "порушен", "неправомірн"]),
    ("Заява", ["прошу прийняти", "заява", "прошу надати", "матеріальн", "прошу виключити"]),
    ("Звернення", ["звертаюся", "звернення", "пропоную", "пропозиці"]),
    ("Пропозиція партнерства", ["партнер", "співпрац", "спонсор", "комерційна пропозиція"]),
    ("Пропозиція заходу", ["захід", "івент", "event", "вечірк", "турнір", "концерт", "конференці"]),
    ("Фінансовий документ", ["рахунок", "інвойс", "invoice", "акт виконаних", "накладна", "оплат"]),
    ("Договір", ["договір", "угода", "контракт"]),
    ("Вхідний лист", ["лист", "повідомляємо", "інформуємо", "просимо"]),
]


# Документи ППОС, складені поза SPILKA (скан підписаного протоколу, лист, надісланий з пошти): ШІ-діловод визначає
# напрям і вносить їх у журнал вихідних чи внутрішніх документів (journals.py), а не вхідних
OUR_ORG = re.compile(r"первинн\w*\s+профспілков\w*\s+організац\w*\s+студентів|\bппос\s+онеу\b|35991611", re.I)
INT_HEADINGS = (("proto", r"^\s*протокол\b"), ("post", r"^\s*постанова\b"), ("rozp", r"^\s*розпорядження\b"),
                ("rish", r"^\s*рішення\b"))
NUMBER_RE = re.compile(r"№\s*([0-9][0-9A-Za-zА-Яа-яІіЇїЄєҐґ/\-]*)")
DATE_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")


def _direction_rules(text: str, title: str) -> dict:
    head = f"{title}\n{text[:1500]}"
    low = head.lower()
    res: dict[str, Any] = {"direction": "in"}
    if OUR_ORG.search(low[:600]):
        for kind, rx in INT_HEADINGS:
            if re.search(rx, low, re.M):
                res = {"direction": "int", "int_kind": kind}
                break
        else:
            if re.search(r"\bвих(ідн\w*)?\.?\s*№", low):
                res = {"direction": "out"}
    m = NUMBER_RE.search(head)
    if m:
        res["doc_number"] = m.group(1).rstrip("/-")
    d = DATE_RE.search(head)
    if d:
        res["doc_date"] = f"{d.group(3)}-{d.group(2)}-{d.group(1)}"
    if res["direction"] == "int":
        for code, u in org.units().items():
            if u.get("gen") and u["gen"].lower() in low:
                res["unit"] = code
                break
    return res


def classify_rules(text: str, title: str = "", tags: list[str] | None = None) -> dict:
    t = f"{title}\n{text}".lower()
    best, score = "Інше вхідне", 0
    for name, kws in KEYWORDS:
        s = sum(t.count(k) for k in kws)
        if s > score:
            best, score = name, s
    unit = None
    tags = tags or []
    if "КЗПС" in tags or best == "Скарга":
        unit = "05"
    elif "КМЗ" in tags or best == "Пропозиція заходу":
        unit = "06"
    elif "КМК" in tags or best == "Пропозиція партнерства":
        unit = "07"
    elif "Фінанси" in tags or best == "Фінансовий документ":
        unit = "09"
    appeal = best in ("Скарга", "Заява", "Звернення")
    return {"doc_type": best, "unit": unit, "is_appeal": appeal, "summary": (title or text[:120]).strip()[:150],
            "category": "VI" if best == "Скарга" else "VIII" if best in ("Заява", "Звернення") else "V", "provider": "rules"}


def classify(text: str, title: str = "", tags: list[str] | None = None, correspondent: str = "") -> dict:
    """Класифікація документа, що надійшов в архів: напрям (вхідний / вихідний / внутрішній), вид, підрозділ, зміст,
    номер і дата на самому документі. За напрямом ШІ-діловод вносить документ у відповідний журнал (classify.py)."""
    base = {**classify_rules(text, title, tags), **_direction_rules(text, title)}
    if base["direction"] == "out":
        base.update(doc_type="Вихідний лист", is_appeal=False)
    elif base["direction"] == "int":
        base.update(doc_type=catalog.INTERNAL_TYPES[base["int_kind"]], is_appeal=False, unit=base.get("unit"))
    if provider() == "none" or not config.settings.ai_classify_incoming:
        return base
    units = {c: u["nom"] for c, u in org.units().items()}
    int_types = list(catalog.INTERNAL_TYPES.values()) + catalog.INTERNAL_EXTRA_TYPES
    prompt = (
        "Класифікуй документ, який завантажили в архів Первинної профспілкової організації студентів ОНЕУ (ППОС ОНЕУ). "
        "Визнач напрям: \"in\" — документ надійшов до ППОС від іншої особи чи організації; \"out\" — ППОС надсилає його "
        "іншим (вихідний лист, відповідь, запит); \"int\" — внутрішній документ ППОС (протокол, постанова, рішення комісії, "
        "розпорядження Голови, службова чи доповідна записка, акт). Поверни лише JSON {\"direction\": \"in\"|\"out\"|\"int\", "
        f"\"doc_type\": для in — одне з {json.dumps(catalog.INCOMING_TYPES, ensure_ascii=False)}, для out — одне з "
        f"{json.dumps(catalog.OUTGOING_TYPES, ensure_ascii=False)}, для int — одне з {json.dumps(int_types, ensure_ascii=False)}, "
        "\"int_kind\": для int — \"proto\" (протокол), \"post\" (постанова), \"rish\" (рішення комісії), \"rozp\" "
        "(розпорядження) або \"int\" (інше) і null для in/out, \"unit\": код підрозділу з довідника (для протоколів і рішень — "
        "орган, що ухвалив; для вхідних — кому розглядати) або null, \"is_appeal\": true лише для вхідного звернення, заяви "
        "чи скарги члена Профспілки або громадянина (Закон «Про звернення громадян»), \"summary\": короткий зміст до 150 "
        "символів, \"applicant\": «Ім’я ПРІЗВИЩЕ» заявника або null, \"addressee\": для out — кому адресовано, інакше null, "
        "\"doc_number\": номер, надрукований на документі (індекс відправника чи реєстраційний номер ППОС), або null, "
        "\"doc_date\": дата документа «РРРР-ММ-ДД» або null, \"signed_by\": хто підписав (для int і out) або null, "
        "\"tags\": до 3 коротких тематичних тегів}. Не вигадуй номерів і дат, яких немає в тексті.\n"
        f"Довідник підрозділів: {json.dumps(units, ensure_ascii=False)}\nТеги скриньки: {tags}\nВідправник: {correspondent}\n"
        f"Заголовок: {title}\n\nТекст:\n{text[:5000]}"
    )
    try:
        res = _json(complete(prompt, max_tokens=700, temperature=0))
        direction = res.get("direction") if res.get("direction") in ("in", "out", "int") else base["direction"]
        res["direction"] = direction
        if direction == "int":
            if res.get("int_kind") not in catalog.INTERNAL_TYPES:
                res["int_kind"] = base.get("int_kind") or "int"
            if res.get("doc_type") not in int_types:
                res["doc_type"] = catalog.INTERNAL_TYPES[res["int_kind"]]
            res["is_appeal"] = False
        elif direction == "out":
            if res.get("doc_type") not in catalog.OUTGOING_TYPES:
                res["doc_type"] = "Вихідний лист"
            res["is_appeal"] = False
            res.pop("int_kind", None)
        else:
            if res.get("doc_type") not in catalog.INCOMING_TYPES:
                res["doc_type"] = classify_rules(text, title, tags)["doc_type"]
            res.pop("int_kind", None)
        if res.get("unit") not in org.units():
            res["unit"] = base.get("unit")
        for k in ("doc_date",):
            if res.get(k) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(res[k])):
                res[k] = base.get(k)
        res["provider"] = provider()
        return {**base, **{k: v for k, v in res.items() if v is not None}}
    except Exception as e:  # noqa: BLE001
        log.warning("AI classify: %s", e)
        return base


# ------------------------------------------------------------------ питання до Інструкції
def ask(question: str) -> dict:
    found = instruction.search(question, limit=10)
    act = instruction.active()
    if provider() == "none":
        return {"answer": "", "clauses": found, "provider": "rules",
                "note": "ШІ не підключено — нижче пункти Інструкції, що найбільше відповідають запиту."}
    prompt = (f"Дай відповідь на питання з діловодства ППОС ОНЕУ, спираючись лише на пункти Інструкції (редакція: {act['label']}). "
              "Посилайся на номери пунктів у дужках. Якщо Інструкція питання не регулює — так і скажи.\n\n"
              f"Питання: {question}\n\nПункти:\n{_fmt_clauses(found)}")
    try:
        return {"answer": complete(prompt, max_tokens=1200), "clauses": found, "provider": provider()}
    except Exception as e:  # noqa: BLE001
        return {"answer": "", "clauses": found, "provider": "rules", "note": f"Мовна модель недоступна: {e}"}


def extract_registry(text: str) -> dict | None:
    if provider() == "none":
        return None
    prompt = ("З тексту сторінки реєстру юросіб витягни керівника, адресу і телефон організації з кодом ЄДРПОУ "
              f"{config.settings.edrpou}. Відповідай лише JSON {{\"head_raw\":\"ПРІЗВИЩЕ ІМ'Я ПО БАТЬКОВІ\",\"address\":...,\"phone\":...}}.\n\n" + text)
    try:
        d = _json(complete(prompt, max_tokens=400, temperature=0))
        return {k: v for k, v in d.items() if v and "*" not in str(v)}
    except Exception as e:  # noqa: BLE001
        log.warning("AI registry: %s", e)
        return None
