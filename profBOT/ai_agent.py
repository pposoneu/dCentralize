# ai_agent.py
# ==========================================
# ШІ-АГЕНТ ППОС (Ollama dcentralized, OpenAI-сумісний /v1/chat/completions)
#
# Правила (як в «обґрунтуваннях» VNESOK):
# - моделі передаються лише факти без ПІБ і контактів;
# - у відповіді дозволені лише числа, що є у фактах або в шаблонному тексті;
#   інакше — шаблонний текст (модель не може «вигадати» суму);
# - ШІ на процесорі повільний, тому тексти генеруються у фоні й кешуються,
#   а користувач одразу бачить або готовий текст ШІ, або шаблон.
# ==========================================

from __future__ import annotations

import asyncio
import html
import json
import logging
import re

import aiohttp

import config
import database as db

log = logging.getLogger("profbot.ai")

_NUM = re.compile(r"\d+(?:[   ]\d{3})*(?:[.,]\d+)?")
_sem = asyncio.Semaphore(1)        # одна генерація за раз — щоб не забивати процесор сервера
_inflight: set[str] = set()


def _numbers(text: str) -> set[str]:
    out = set()
    for m in _NUM.findall(text or ""):
        n = re.sub(r"[   ]", "", m).replace(",", ".")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.add(n.lstrip("0") or "0")
    return out


def numbers_ok(answer: str, facts, fallback: str) -> bool:
    allowed = _numbers(json.dumps(facts, ensure_ascii=False)) | _numbers(fallback)
    return _numbers(answer) <= allowed


def _clean(text: str) -> str:
    text = re.sub(r"[*_#`]+", "", text or "").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


async def _chat(system: str, facts) -> str:
    payload = {
        "model": config.AI_MODEL,
        "temperature": 0.2,
        "stream": False,
        **({"reasoning_effort": config.AI_REASONING_EFFORT} if config.AI_REASONING_EFFORT else {}),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": "Факти (JSON):\n" + json.dumps(facts, ensure_ascii=False, indent=1)},
        ],
    }
    timeout = aiohttp.ClientTimeout(total=config.AI_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as s:
        async with s.post(config.AI_BASE_URL.rstrip("/") + "/chat/completions", json=payload) as r:
            if r.status != 200:
                raise RuntimeError(f"ШІ: HTTP {r.status}")
            data = await r.json()
    return data["choices"][0]["message"]["content"]


async def compose(system: str, facts, fallback: str, max_len: int = 1500) -> str:
    """Повертає текст (НЕ екранований HTML). При будь-якій проблемі — fallback."""
    if not config.AI_ENABLED:
        return fallback
    try:
        async with _sem:
            answer = _clean(await _chat(system, facts))
    except Exception as e:
        log.warning("ШІ недоступний, шаблон: %s", e)
        return fallback
    if not answer or len(answer) > max_len:
        return fallback
    if not numbers_ok(answer, facts, fallback):
        log.warning("ШІ додав числа, яких немає у фактах — використано шаблон")
        return fallback
    return answer


def cached_or_fallback(key: str, facts, fallback: str, system: str) -> str:
    """Миттєво: готовий текст ШІ з кешу для цих самих фактів, інакше шаблон
    і фонова генерація (наступного разу буде текст ШІ)."""
    fhash = db.facts_hash(facts)
    hit = db.ai_cache_get(key, fhash)
    if hit:
        return hit
    if config.AI_ENABLED:
        schedule(key, facts, fallback, system)
    return fallback


def schedule(key: str, facts, fallback: str, system: str) -> None:
    fhash = db.facts_hash(facts)
    tag = f"{key}:{fhash}"
    if tag in _inflight:
        return
    _inflight.add(tag)

    async def _run():
        try:
            text = await compose(system, facts, fallback)
            if text != fallback:
                db.ai_cache_put(key, fhash, text)
        finally:
            _inflight.discard(tag)

    asyncio.get_running_loop().create_task(_run())


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


# ------------------------------------------
# Інструкції для моделі
# ------------------------------------------

SYSTEM_DUES = (
    "Ти — помічник ППОС ОНЕУ в Telegram-боті. Напиши студентові 1–3 короткі речення українською, "
    "звертаючись на «ти», про його членські внески: скільки вже сплачено, за скільки місяців, "
    "коли наступне списання або що списання не пройшло. Використовуй ЛИШЕ числа, суми й дати з фактів, "
    "нічого не вигадуй і не округлюй. Без привітань, без порад, без емодзі, без Markdown."
)

SYSTEM_EXPENSES = (
    "Ти — помічник ППОС ОНЕУ. Напиши стислий звіт українською про витрати профспілки за місяць: "
    "спершу загальна сума, далі кожна категорія (стаття кошторису) з її сумою, від найбільшої до найменшої, "
    "у форматі «Категорія — сума ₴», по одній на рядок. Використовуй ЛИШЕ числа й назви з фактів, "
    "нічого не вигадуй і не округлюй. Без вступу, без висновків, без Markdown."
)
