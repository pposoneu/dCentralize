"""Запасний ШІ для порядку денного: працює, коли SPILKA недоступний.
Ті самі змінні, що й у SPILKA: AI_PROVIDER (anthropic | openai | ollama), AI_MODEL, AI_API_KEY, AI_BASE_URL."""
from __future__ import annotations

import json
import logging
import re

import httpx

from .spilka import normalize_items

log = logging.getLogger("strike.ai")

SYSTEM = (
    "Ти — помічник з діловодства Первинної профспілкової організації студентів ОНЕУ (ППОС ОНЕУ). "
    "Складаєш проєкт порядку денного засідання виборного органу українською мовою, офіційно-діловим стилем. "
    "Кожне питання формулюй як «Про …» (наприклад «Про затвердження плану роботи комісії на семестр»), "
    "без нумерації. Не вигадуй фактів, яких немає у вхідних даних; якщо даних мало — запропонуй типові питання "
    "для цього органу. Останнім пунктом додавай «Різне», якщо доречно. "
    "Відповідай ЛИШЕ JSON: {\"items\": [{\"title\": \"Про …\", \"speaker\": \"ПІБ або посада доповідача або порожньо\"}]}"
)


def build_prompt(p: dict) -> str:
    lines = [
        f"Орган: {p.get('unit_name')} ({p.get('unit_kind_label')})",
        f"Дата засідання: {p.get('date')} {p.get('time') or ''}".strip(),
        f"Голова органу: {', '.join(p.get('chairs') or []) or 'невідомо'}; секретар: {', '.join(p.get('secretaries') or []) or 'невідомо'}",
    ]
    if p.get("hint"):
        lines.append(f"Що хоче розглянути той, хто скликає: {p['hint']}")
    if p.get("current"):
        lines.append("Уже внесені питання (зберегти, можна уточнити формулювання): "
                     + "; ".join(i["title"] for i in p["current"]))
    if p.get("previous"):
        lines.append("Порядки денні попередніх засідань цього органу (для контексту, не повторювати без потреби):")
        for m in p["previous"][:5]:
            lines.append(f"- {m.get('date')}: " + "; ".join(i.get("title", "") for i in m.get("agenda", [])))
    return "\n".join(lines)


async def draft_agenda(settings, payload: dict) -> list[dict]:
    provider = settings.ai_provider
    if not provider or not settings.ai_model:
        raise RuntimeError("ШІ не налаштовано (AI_PROVIDER, AI_MODEL)")
    prompt = build_prompt(payload)
    async with httpx.AsyncClient(timeout=settings.ai_timeout if provider != "anthropic" else 90) as http:
        if provider == "anthropic":
            r = await http.post((settings.ai_base_url or "https://api.anthropic.com") + "/v1/messages", headers={
                "x-api-key": settings.ai_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json",
            }, json={"model": settings.ai_model, "max_tokens": 1500, "system": SYSTEM,
                     "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            text = "".join(b.get("text", "") for b in r.json().get("content", []))
        else:
            base = settings.ai_base_url or ("http://ollama:11434/v1" if provider == "ollama" else "https://api.openai.com/v1")
            headers = {"Authorization": f"Bearer {settings.ai_api_key}"} if settings.ai_api_key else {}
            r = await http.post(base + "/chat/completions", headers=headers, json={
                "model": settings.ai_model, "temperature": 0.2,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                **({"reasoning_effort": settings.ai_reasoning_effort} if settings.ai_reasoning_effort else {})})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("ШІ повернув відповідь не у форматі JSON")
    return normalize_items(json.loads(m.group(0)).get("items"))
