"""ШІ-аналітика: висновки щодо фінансового стану, підказки категорій, розбір ЄДР.

Провайдери: OpenAI-сумісний сервер (типово — Ollama dcentralized)
або Anthropic API. Без провайдера працює детермінований генератор висновків.
Розрахунки показників завжди детерміновані (analytics.indicators); модель
лише пояснює їх і формулює рекомендації.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

import httpx

from . import config, db

log = logging.getLogger("corp.ai")

SYSTEM = (
    "Ти — фінансовий аналітик первинної профспілкової організації студентів (громадське неприбуткове об'єднання, Україна). "
    "Пиши українською, діловим стилем, без вигадок: спирайся лише на надані числа. Враховуй Податковий кодекс України "
    "(п. 133.4 — неприбуткові організації), Закон «Про професійні спілки, їх права та гарантії діяльності», "
    "Закон «Про бухгалтерський облік та фінансову звітність в Україні». Не давай юридичних гарантій; "
    "якщо потрібна консультація бухгалтера чи юриста — так і скажи."
)


def provider() -> str:
    p = (config.settings.ai_provider or "none").lower()
    if p == "anthropic" and not config.settings.anthropic_api_key:
        return "none"
    if p == "openai" and not config.settings.ai_base_url:
        return "none"
    return p


def complete(prompt: str, max_tokens: int = 1800, temperature: float = 0.2) -> str:
    p = provider()
    if p == "anthropic":
        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
            "x-api-key": config.settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": config.settings.anthropic_model, "max_tokens": max_tokens, "system": SYSTEM,
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    if p == "openai":
        headers = {"Content-Type": "application/json"}
        if config.settings.ai_api_key:
            headers["Authorization"] = f"Bearer {config.settings.ai_api_key}"
        r = httpx.post(config.settings.ai_base_url + "/chat/completions", timeout=config.settings.ai_timeout, headers=headers,
                       json={"model": config.settings.ai_model, "temperature": temperature, "max_tokens": max_tokens,
                             "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                             **({"reasoning_effort": config.settings.ai_reasoning_effort}
                                if config.settings.ai_reasoning_effort else {})})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    raise RuntimeError("ШІ-провайдер не налаштований")


def is_local() -> bool:
    """Чи працює модель локально (Ollama dcentralized у мережі Docker або на цьому ж комп'ютері).
    Персональні дані членів дозволено передавати лише такій моделі."""
    if provider() != "openai":
        return False
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(config.settings.ai_base_url).hostname or "").lower()
    if not host:
        return False
    if host in ("localhost", "host.docker.internal") or "." not in host or host.endswith((".local", ".internal", ".lan", ".home.arpa")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def status() -> dict:
    p = provider()
    model = config.settings.anthropic_model if p == "anthropic" else config.settings.ai_model if p == "openai" else None
    return {"provider": p, "model": model, "base_url": config.settings.ai_base_url if p == "openai" else None}


def _fmt_uah(v) -> str:
    return "—" if v is None else f"{v:,.2f}".replace(",", " ").replace(".", ",") + " грн"


def _fallback(ind: dict) -> str:
    f = ind["facts"]
    lines = [f"**{ind['label']}.** Доходи {_fmt_uah(f['income'])}, витрати {_fmt_uah(f['expense'])}, "
             f"сальдо {_fmt_uah(f['income'] - f['expense'])}; залишок на кінець періоду {_fmt_uah(f['closing'])}."]
    by = {k["key"]: k for k in ind["indicators"]}
    good, bad = [], []
    for k in ind["indicators"]:
        if k["status"] == "ok":
            good.append(k["name"].lower())
        elif k["status"] in ("warn", "bad"):
            bad.append(k)
    if good:
        lines.append("У межах орієнтирів: " + ", ".join(good[:6]) + ".")
    for k in bad:
        v = k["value"]
        if k["format"] == "pct" and v is not None:
            v = f"{v * 100:.1f}%"
        elif k["format"] == "uah" and v is not None:
            v = _fmt_uah(v)
        elif v is not None:
            v = f"{v:.2f}"
        lines.append(f"- Увага: {k['name'].lower()} = {v} (орієнтир {k['norm'] or '—'}).")
    if "coverage" in by and by["coverage"]["value"] is not None and by["coverage"]["value"] < 1:
        lines.append("Рекомендація: скоротити необов'язкові витрати або залучити цільові внески/спонсорство, щоб вийти на беззбитковий бюджет.")
    if "dues_dependency" in by and (by["dues_dependency"]["value"] or 0) < 0.4:
        lines.append("Рекомендація: підвищити рівень сплати членських внесків (нагадування, сплата через monobank за QR), "
                     "оскільки бюджет значною мірою залежить від разових надходжень.")
    if "reserve_months" in by and (by["reserve_months"]["value"] or 0) < 3:
        lines.append("Рекомендація: сформувати резерв щонайменше на 3 місяці поточних витрат.")
    for r in ind.get("risks", []):
        lines.append(f"- Ризик: {r['title']} — {r['detail']}")
    flagged = [d for d in ind.get("deviations", []) if d["flag"]]
    if flagged:
        lines.append("Суттєві відхилення від кошторису: " + "; ".join(
            f"{d['title']} ({_fmt_uah(d['fact'])} проти {_fmt_uah(d['plan'])})" for d in flagged[:6]) + ".")
    return "\n".join(lines)


def analyze(ind: dict, force: bool = False) -> dict:
    payload = {k: ind[k] for k in ("label", "indicators", "deviations", "risks", "structure")}
    payload["facts"] = {k: ind["facts"][k] for k in ("income", "expense", "opening", "closing", "unallocated_income", "unallocated_expense")}
    payload["previous"] = ind["previous"]
    key = hashlib.sha256((provider() + json.dumps(payload, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
    if not force:
        row = db.q1("SELECT * FROM ai_cache WHERE key=?", key)
        if row:
            return {"text": row["content"], "provider": row["provider"], "cached": True, "created_at": row["created_at"]}
    if provider() == "none":
        text, prov = _fallback(ind), "rules"
    else:
        prompt = ("Проаналізуй фінансовий стан організації за даними JSON нижче. Структура відповіді (Markdown):\n"
                  "1) Короткий висновок (3–4 речення).\n2) Ліквідність і збалансованість бюджету.\n"
                  "3) Структура доходів і залежність від джерел.\n4) Структура витрат: статутні vs адміністративні.\n"
                  "5) Виконання кошторису та суттєві відхилення.\n6) Ризики (у т.ч. неприбутковий статус, п. 133.4 ПКУ).\n"
                  "7) 3–5 конкретних рекомендацій на наступне півріччя з цифрами.\n\nДані:\n"
                  + json.dumps(payload, ensure_ascii=False, indent=1))
        try:
            text, prov = complete(prompt), provider()
        except Exception as e:  # noqa: BLE001
            log.warning("AI failed: %s", e)
            text, prov = _fallback(ind) + f"\n\n_Мовна модель недоступна: {e}_", "rules"
    db.ex("INSERT OR REPLACE INTO ai_cache(key,created_at,provider,content) VALUES(?,?,?,?)", key, db.now_iso(), prov, text)
    return {"text": text, "provider": prov, "cached": False, "created_at": db.now_iso()}


def suggest_categories(items: list[dict], categories: list[str]) -> list[dict]:
    """Підказки категорій для нерозподілених операцій."""
    if provider() == "none" or not items:
        return []
    prompt = ("Для кожної банківської операції профспілкової організації студентів обери ОДНУ категорію зі списку. "
              "Відповідай лише JSON-масивом об'єктів {\"ext_id\":..., \"category\":..., \"reason\":...}.\n"
              f"Категорії: {json.dumps(categories, ensure_ascii=False)}\nОперації: {json.dumps(items, ensure_ascii=False)}")
    try:
        raw = complete(prompt, max_tokens=1500, temperature=0)
        m = re.search(r"\[.*\]", raw, re.S)
        data = json.loads(m.group(0)) if m else []
        return [d for d in data if d.get("category") in categories]
    except Exception as e:  # noqa: BLE001
        log.warning("AI categories: %s", e)
        return []


def extract_registry(text: str) -> dict | None:
    """ШІ-розбір сторінки реєстру, якщо евристика не впоралася."""
    if provider() == "none":
        return None
    prompt = ("З тексту сторінки реєстру юросіб витягни керівника, адресу і телефон організації з кодом ЄДРПОУ "
              f"{config.settings.edrpou}. Відповідай лише JSON {{\"head_raw\":\"ПРІЗВИЩЕ ІМ'Я ПО БАТЬКОВІ\",\"head_role\":...,"
              "\"address\":...,\"phone\":...}}; якщо даних немає — null.\n\n" + text)
    try:
        raw = complete(prompt, max_tokens=400, temperature=0)
        m = re.search(r"\{.*\}", raw, re.S)
        d = json.loads(m.group(0)) if m else {}
        return {k: v for k, v in d.items() if v and "*" not in str(v)}
    except Exception as e:  # noqa: BLE001
        log.warning("AI registry: %s", e)
        return None
