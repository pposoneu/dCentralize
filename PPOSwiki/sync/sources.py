"""Зовнішні джерела вікі ППОС ОНЕУ: сайт ОНЕУ (лише фото) і публічний Telegram-канал (новини).

Склад і посади беруться з SPILKA (сайт ОНЕУ застарілий): role_units() перетворює посаду SPILKA на розділи вікі,
name_key() зіставляє людей між SPILKA, сайтом ОНЕУ, Реєстром і протоколами незалежно від порядку слів і регістру.

Лише розбір HTML — мережеві запити робить sync.py. Обидва розбори стійкі до дрібних змін верстки:
шукаємо зображення з /wp-content/uploads/ і найближчий після нього <strong>ПІБ</strong><br>посада.
"""
from __future__ import annotations

import html as H
import re
import unicodedata

ONEU_URL = "https://oneu.edu.ua/pages/viddili-i-sluzhbi/student-profsoyuz/"
TG_CHANNEL = "pposoneu"
TG_URL = f"https://t.me/s/{TG_CHANNEL}"
IG_URL = "https://www.instagram.com/ppos.oneu"

FACULTIES = ("ФЕУП", "ФМЕ", "ФМОІТ", "ФФБС")


def _txt(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = H.unescape(s).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", s).strip()


def slug(name: str) -> str:
    tr = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя’'", ["a", "b", "v", "h", "g", "d", "e", "ie", "zh", "z", "y", "i", "i", "i",
                                                          "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "kh", "ts", "ch",
                                                          "sh", "shch", "", "iu", "ia", "", ""]))
    s = "".join(tr.get(c, c) for c in name.lower())
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40]


PATRONYMIC = re.compile(r"(ович|евич|євич|йович|ич|івна|ївна|овна|евна|євна|інічна)$")
FAC_KEY = {"feup": "feup", "fme": "fme", "fmoit": "fmoit", "ffbs": "ffbs"}
UNIT_KEY = {"05": "kzps", "06": "kmz", "07": "kmk", "08": "zhpk", "09": "fek", "10": "rk",
            "11-feup": "feup", "11-fme": "fme", "11-fmoit": "fmoit", "11-ffbs": "ffbs"}


def name_key(name: str) -> frozenset:
    """Ім'я + прізвище без по батькові, без регістру: «Сушков Іван Олегович» = «Іван СУШКОВ»."""
    s = (name or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    words = [w for w in re.split(r"[\s,]+", s) if len(w) > 1]
    return frozenset(w for w in words if not PATRONYMIC.search(w))


def role_units(role: str) -> list[str] | None:
    """Посада SPILKA → розділи вікі (None — посада не входить до складу, напр. відповідальний за діловодство)."""
    if role == "director":
        return ["director", "pk"]
    if role == "chief_secretary" or role.startswith("custom:"):
        return ["pk"]
    if role == "finance_director":
        return ["pk", "fek"]
    if role == "legal_director":
        return ["pk", "yurk"]
    kind, _, code = role.partition(":")
    u = UNIT_KEY.get(code)
    if kind == "unit_dir" and u:
        return [u] if u == "rk" else ["pk", u]     # ревізійна комісія — незалежна від профкому
    if kind == "unit_secretary" and u:
        return [u]
    return None


ROLE_ORDER = ["director", "chief_secretary", "finance_director", "legal_director"]


def official_position(o: dict) -> str:
    role, title = o.get("role") or "", (o.get("title") or "").strip()
    if role == "director":
        return "Голова ППОС ОНЕУ та профспілкового комітету"
    return title[:1].upper() + title[1:]


def units_for(position: str) -> list[str]:
    p = position.lower()
    u: list[str] = []
    if re.search(r"голова профспілки|голова ппос|директор (ппос|профспілки)", p):
        u += ["director", "pk"]
    for fac in FACULTIES:
        if "профбюро" in p and fac.lower() in p:
            u += ["pk", {"ФЕУП": "feup", "ФМЕ": "fme", "ФМОІТ": "fmoit", "ФФБС": "ffbs"}[fac]]
    for pat, key in (("масових заходів", "kmz"), ("масових комунікацій", "kmk"), ("захисту прав", "kzps"),
                     ("житлово-побутов", "zhpk"), ("юридичн", "yurk"), ("фінансово|економічн", "fek")):
        if re.search(pat, p):
            u += ["pk", key]
    if "ревізійн" in p:
        u.append("rk")
    if re.search(r"секретар|член профспілкового комітету|профспілкового комітету", p) and "pk" not in u:
        u.append("pk")
    return list(dict.fromkeys(u)) or ["pk"]


def position_display(position: str) -> str:
    p = position.strip().rstrip(".")
    if re.search(r"голова профспілки студентів|голова ппос", p, re.I):
        return "Голова ППОС ОНЕУ та профспілкового комітету"
    if re.fullmatch(r"секретар засідань", p, re.I):
        return "Секретар засідань профспілкового комітету"
    return p[:1].upper() + p[1:]


def parse_oneu(page: str) -> list[dict]:
    """[{name, position, photo_url}] у порядку сторінки (лише блоки «фото + ПІБ + посада»)."""
    out = []
    imgs = list(re.finditer(r'<img[^>]+src="(https?://[^"]+/wp-content/uploads/[^"]+\.(?:jpe?g|png|webp))"', page, re.I))
    for i, m in enumerate(imgs):
        end = imgs[i + 1].start() if i + 1 < len(imgs) else len(page)
        chunk = page[m.end():end]
        t = re.search(r"<strong>(.*?)</strong>\s*(?:<br\s*/?>)?\s*(.*?)</p>", chunk, re.S | re.I)
        if not t:
            continue
        name, pos = _txt(t.group(1)), _txt(t.group(2))
        if not re.match(r"^[А-ЯІЇЄҐ][а-яіїєґ’'\-]+\s+[А-ЯІЇЄҐа-яіїєґ][а-яіїєґ’'\-]+", name):
            continue
        out.append({"name": name, "position": pos, "photo_url": m.group(1)})
    return out


def person(item: dict) -> dict:
    from live import display_name  # noqa: PLC0415 — спільна функція з builder/live.py (шлях додає sync.py)
    name = re.sub(r"\s+", " ", item["name"]).strip()
    name = " ".join(w[:1].upper() + w[1:] for w in name.split(" "))   # «Гуменна валерія» → «Гуменна Валерія»
    return {"id": slug(name), "name": name, "display": display_name(name), "position_raw": item["position"],
            "position": position_display(item["position"]), "units": units_for(item["position"]),
            "photo_url": item.get("photo_url"), "photo": None, "faculty": "", "group": "",
            "term": {"from": None, "to": None, "source": ""}}


def parse_telegram(page: str, limit: int = 20) -> list[dict]:
    """Публічна стрічка t.me/s/<канал>: [{id, date, title, text, photo_url, link}] — новіші першими."""
    posts = []
    for m in re.finditer(r'<div class="tgme_widget_message [^"]*"[^>]*data-post="([^"/]+)/(\d+)"', page):
        start = m.start()
        nxt = page.find('<div class="tgme_widget_message ', m.end())
        chunk = page[start: nxt if nxt > 0 else len(page)]
        pid = int(m.group(2))
        tm = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
        tx = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        ph = re.search(r"tgme_widget_message_photo_wrap[^>]+background-image:\s*url\(['\"]?([^'\")]+)", chunk)
        text = _txt(tx.group(1)) if tx else ""
        lines = [x.strip() for x in text.split("\n") if x.strip()]
        if not lines and not ph:
            continue
        title = lines[0] if lines else "Фото"
        if len(re.sub(r"\W", "", title)) < 3 and len(lines) > 1:   # перший рядок — лише емодзі
            title = lines[1]
        posts.append({"id": pid, "date": tm.group(1) if tm else None, "title": title[:140],
                      "text": "\n".join(lines[1:])[:1200], "photo_url": ph.group(1) if ph else None, "photo": None,
                      "link": f"https://t.me/{m.group(1)}/{pid}"})
    posts.sort(key=lambda p: p["id"], reverse=True)
    return posts[:limit]
