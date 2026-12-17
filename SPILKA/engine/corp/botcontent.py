"""Картки для Телеграм-бота profBOT: комісії (текст і картинка до підрозділу з «Посадових осіб») і клуби.

Редагує Голова у SPILKA («Налаштування ППОС» → комісія → «Картка в Телеграм-боті»; вкладка «Телеграм-бот» → клуби).
Бот отримує їх каналом link v1 (corp/bot_link.py, op content_list / content_media) і кешує картинки за sha256,
тож зміна тексту чи картинки з'являється в боті протягом хвилини.

Посилання (розділ «🔗 Корисні посилання» і кнопки інструкції з КЕП) — «Телеграм-бот» → «Посилання»; поки їх не
збережено, бот бачить типові (DEFAULT_LINKS).

Зберігання: kv «bot_content» = {"units": {код: {text, image}}, "clubs": [{key, name, text, image, order, active}],
"links": [{group, title, url, order, active}]},
картинки — файли <дані>/bot_media/<sha256>.<jpg|png> (без EXIF/метаданих — перекодовуються).
"""
from __future__ import annotations

import hashlib
import io
import re
import secrets
from pathlib import Path

from . import db, org

MAX_IMAGE = 8 * 1024 * 1024
MAX_TEXT = 3500
COMMISSION_KINDS = ("commission", "temp_commission")


class ContentError(ValueError):
    pass


def _media_dir() -> Path:
    from . import config
    d = config.settings.data_dir / "bot_media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load() -> dict:
    c = db.kv_get("bot_content") or {}
    c.setdefault("units", {})
    c.setdefault("clubs", [])
    return c


def _save(c: dict, actor: str, what: str, details=None) -> None:
    db.kv_set("bot_content", c)
    db.audit(actor, "bot_content", what, details)


def save_image(data: bytes, filename: str = "") -> dict:
    """Перевіряє й перекодовує картинку (JPEG/PNG; знімає EXIF із геоміткою тощо), ≤ 2560 px по більшій стороні."""
    if not data:
        raise ContentError("Порожній файл")
    if len(data) > MAX_IMAGE:
        raise ContentError("Картинка завелика (більше 8 МБ)")
    try:
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((2560, 2560))
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P") and (filename.lower().endswith(".png") or im.mode != "P"):
            im.save(out, "PNG", optimize=True)
            mime, ext = "image/png", "png"
        else:
            im.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
            mime, ext = "image/jpeg", "jpg"
    except ContentError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ContentError(f"Це не картинка JPEG/PNG ({e.__class__.__name__})") from e
    raw = out.getvalue()
    sha = hashlib.sha256(raw).hexdigest()
    (_media_dir() / f"{sha}.{ext}").write_bytes(raw)
    return {"id": sha, "sha256": sha, "mime": mime}


def media(image_id: str) -> tuple[bytes, str]:
    if not re.fullmatch(r"[0-9a-f]{64}", image_id or ""):
        raise ContentError("Невідома картинка")
    for ext, mime in (("jpg", "image/jpeg"), ("png", "image/png")):
        p = _media_dir() / f"{image_id}.{ext}"
        if p.is_file():
            return p.read_bytes(), mime
    raise ContentError("Картинку не знайдено")


def _clean_text(t) -> str:
    t = str(t or "").replace("\r\n", "\n").strip()
    if len(t) > MAX_TEXT:
        raise ContentError(f"Текст задовгий ({len(t)} символів, максимум {MAX_TEXT})")
    return t


# ------------------------------------------------------------------ комісії
def is_commission(code: str, u: dict) -> bool:
    from . import strike
    return strike.unit_kind(code, u) in COMMISSION_KINDS


def unit_card(code: str) -> dict:
    return dict(_load()["units"].get(code) or {})


def set_unit(code: str, text, actor: str) -> dict:
    u = org.units().get(code)
    if not u or not is_commission(code, u):
        raise ContentError("Картку для бота можна задати лише постійній чи тимчасовій комісії")
    c = _load()
    card = c["units"].setdefault(code, {})
    card["text"] = _clean_text(text)
    card["updated_at"], card["updated_by"] = db.now_iso(), actor
    _save(c, actor, f"unit:{code}", {"text_len": len(card["text"])})
    return card


def set_unit_image(code: str, data: bytes | None, filename: str, actor: str) -> dict:
    u = org.units().get(code)
    if not u or not is_commission(code, u):
        raise ContentError("Картку для бота можна задати лише постійній чи тимчасовій комісії")
    c = _load()
    card = c["units"].setdefault(code, {})
    card["image"] = save_image(data, filename) if data else None
    card["updated_at"], card["updated_by"] = db.now_iso(), actor
    _save(c, actor, f"unit:{code}:image", {"image": (card["image"] or {}).get("id")})
    return card


def commissions() -> list[dict]:
    """Для бота: комісії, у яких заповнено текст (без тексту комісія в боті не показується)."""
    c = _load()["units"]
    out = []
    for code, u in org.units().items():
        card = c.get(code) or {}
        if not card.get("text") or not is_commission(code, u):
            continue
        name = (u.get("nom") or "").strip()
        out.append({"key": code, "short": u.get("short") or "", "name": name[:1].upper() + name[1:],
                    "text": card["text"], "image": card.get("image"), "order": int(code.split("-")[0]) if code[:2].isdigit() else 99})
    return out


# ------------------------------------------------------------------ картки комісій з файлу (переїзд, перше заповнення)
CARDS_DIR = "bot-cards"        # import/bot-cards/cards.json + картинки поруч


def import_cards(root: Path | None = None, actor: str = "import") -> dict:
    """Заповнює ПОРОЖНІ картки комісій з import/bot-cards/cards.json:
    {"units": {"<код підрозділу>": {"text": "...", "image": "<файл поруч>"}}}.
    Текст і картинку, уже задані в SPILKA, не перезаписує. Той самий набір файлів застосовується один раз (kv
    «bot_cards_import» — геш), тож картку, яку Голова потім очистить, імпорт не поверне; змінені файли — ще раз,
    знову лише в порожні поля. Повертає {"text": [коди], "image": [коди], "skipped": [...]}."""
    import json

    from . import config
    d = (root or config.settings.import_dir) / CARDS_DIR
    f = d / "cards.json"
    res = {"text": [], "image": [], "skipped": []}
    if not f.is_file():
        return res
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ContentError(f"{CARDS_DIR}/cards.json: {e}") from e
    items = data.get("units") or {}
    h = hashlib.sha256(f.read_bytes())
    for code in sorted(items):
        img = (items[code] or {}).get("image")
        p = d / img if img else None
        if p and p.is_file():
            h.update(p.read_bytes())
    digest = h.hexdigest()
    if (db.kv_get("bot_cards_import") or {}).get("sha256") == digest:
        return res
    units = org.units()
    base = d.resolve()
    for code, item in items.items():
        item = item or {}
        u = units.get(code)
        if not u or not is_commission(code, u):
            res["skipped"].append(code)
            continue
        card = unit_card(code)
        text = str(item.get("text") or "").replace("​", "").strip()
        if text and not card.get("text"):
            set_unit(code, text, actor)
            res["text"].append(code)
        img = item.get("image")
        if img and not card.get("image"):
            p = (d / img).resolve()
            if base in p.parents and p.is_file():
                set_unit_image(code, p.read_bytes(), p.name, actor)
                res["image"].append(code)
            else:
                res["skipped"].append(f"{code}:{img}")
    db.kv_set("bot_cards_import", {"sha256": digest, "at": db.now_iso(), "result": res})
    db.audit(actor, "bot_content", "import_cards", res)
    return res


# ------------------------------------------------------------------ клуби
def clubs(all_: bool = False) -> list[dict]:
    items = sorted(_load()["clubs"], key=lambda x: (x.get("order") or 0, x.get("name") or ""))
    return items if all_ else [x for x in items if x.get("active", True) and x.get("name")]


def save_club(data: dict, actor: str, key: str | None = None) -> dict:
    name = " ".join(str(data.get("name") or "").split())
    if not name:
        raise ContentError("Вкажіть назву клубу")
    if len(name) > 60:
        raise ContentError("Назва клубу — до 60 символів (кнопка в Telegram)")
    c = _load()
    if key:
        club = next((x for x in c["clubs"] if x["key"] == key), None)
        if not club:
            raise ContentError("Клуб не знайдено")
    else:
        club = {"key": "c" + secrets.token_hex(4), "image": None, "created_at": db.now_iso()}
        c["clubs"].append(club)
    club.update(name=name, text=_clean_text(data.get("text")),
                order=int(data.get("order") or 0), active=bool(data.get("active", True)),
                updated_at=db.now_iso(), updated_by=actor)
    _save(c, actor, f"club:{club['key']}", {"name": name})
    return club


def set_club_image(key: str, data: bytes | None, filename: str, actor: str) -> dict:
    c = _load()
    club = next((x for x in c["clubs"] if x["key"] == key), None)
    if not club:
        raise ContentError("Клуб не знайдено")
    club["image"] = save_image(data, filename) if data else None
    club["updated_at"], club["updated_by"] = db.now_iso(), actor
    _save(c, actor, f"club:{key}:image", {"image": (club["image"] or {}).get("id")})
    return club


def delete_club(key: str, actor: str) -> None:
    c = _load()
    n = len(c["clubs"])
    c["clubs"] = [x for x in c["clubs"] if x["key"] != key]
    if len(c["clubs"]) == n:
        raise ContentError("Клуб не знайдено")
    _save(c, actor, f"club:{key}:delete")


# ------------------------------------------------------------------ посилання
KEP_GROUP = "Підпис документів (КЕП)"          # ці кнопки бот показує під інструкцією «Як підписати КЕП»
DEFAULT_LINKS = [
    {"group": KEP_GROUP, "title": "✍️ Підписати файл — id.gov.ua", "url": "https://id.gov.ua/sign", "order": 10},
    {"group": KEP_GROUP, "title": "✍️ Підписати файл — ЦЗО", "url": "https://czo.gov.ua/sign", "order": 20},
    {"group": KEP_GROUP, "title": "📱 Підписання документів у Дії", "url": "https://diia.gov.ua/services/pidpisannya-dokumentiv", "order": 30},
    {"group": KEP_GROUP, "title": "✅ Перевірити підпис — ЦЗО", "url": "https://czo.gov.ua/verify", "order": 40},
    {"group": "Де отримати КЕП", "title": "🐈 monoКЕП (monobank)", "url": "https://monobank.ua/knowledge-base/kep/shcho-take-kep-ta-yak-otrymaty", "order": 10},
    {"group": "Де отримати КЕП", "title": "🇺🇦 КНЕДП «Дія»", "url": "https://ca.diia.gov.ua/", "order": 20},
    {"group": "Де отримати КЕП", "title": "🏦 АЦСК ПриватБанку", "url": "https://acsk.privatbank.ua/main", "order": 30},
    {"group": "Де отримати КЕП", "title": "🏛 КЕП у податковій (безкоштовно)", "url": "https://ca.tax.gov.ua/", "order": 40},
    {"group": "Де отримати КЕП", "title": "📋 Усі надавачі КЕП (реєстр ЦЗО)", "url": "https://czo.gov.ua/ca-registry", "order": 50},
    {"group": "ППОС ОНЕУ", "title": "📚 Вікі ППОС ОНЕУ", "url": "https://wiki.pposoneu.org", "order": 10},
    {"group": "ППОС ОНЕУ", "title": "🎓 Сайт ОНЕУ", "url": "https://oneu.edu.ua/", "order": 20},
]
MAX_LINKS = 60


def links(all_: bool = False) -> list[dict]:
    saved = _load().get("links")
    items = [dict(x, active=True) for x in DEFAULT_LINKS] if saved is None else [dict(x) for x in saved]
    items.sort(key=lambda x: x.get("order") or 0)
    return items if all_ else [x for x in items if x.get("active", True)]


def links_are_default() -> bool:
    return _load().get("links") is None


def save_links(items: list[dict], actor: str) -> list[dict]:
    if len(items) > MAX_LINKS:
        raise ContentError(f"Забагато посилань (до {MAX_LINKS})")
    out = []
    for n, it in enumerate(items, 1):
        title = " ".join(str(it.get("title") or "").split())
        url = str(it.get("url") or "").strip()
        group = " ".join(str(it.get("group") or "").split()) or "Посилання"
        if not title and not url:
            continue
        if not title or len(title) > 60:
            raise ContentError(f"Рядок {n}: назва кнопки — від 1 до 60 символів")
        if not re.fullmatch(r"(https?|tg)://[^\s<>\"']{3,500}", url):
            raise ContentError(f"Рядок {n}: посилання має починатися з https:// (або tg://)")
        if len(group) > 40:
            raise ContentError(f"Рядок {n}: назва розділу — до 40 символів")
        out.append({"group": group, "title": title, "url": url, "order": int(it.get("order") or 0),
                    "active": bool(it.get("active", True))})
    c = _load()
    c["links"] = out
    _save(c, actor, "links", {"count": len(out)})
    return links(all_=True)


def reset_links(actor: str) -> list[dict]:
    c = _load()
    c.pop("links", None)
    _save(c, actor, "links:reset")
    return links(all_=True)


def for_bot(kind: str) -> list[dict]:
    if kind == "links":
        return [{"group": x["group"], "title": x["title"], "url": x["url"], "order": x.get("order") or 0} for x in links()]
    if kind == "commissions":
        return commissions()
    if kind == "clubs":
        return [{"key": x["key"], "name": x["name"], "text": x.get("text") or "", "image": x.get("image"),
                 "order": x.get("order") or 0} for x in clubs()]
    raise ContentError("Невідомий вид карток")
