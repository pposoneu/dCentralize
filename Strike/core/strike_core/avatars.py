"""Аватарки Strike з вікі ППОС ОНЕУ (рішення від 03.12.2026).

* Простір і кімната «Засідання» кожного підрозділу — його знак, як у вікі: профком — «Сонце», комісії — їхні логотипи
  (КМЗ, КМК, КЗПС, ФЕК, Ревізійна), профбюро — іконки профбюро, тимчасові комісії й робочі групи — годинник,
  решта — логотип ППОС ОНЕУ. Загальний простір ППОС ОНЕУ — логотип ППОС ОНЕУ.
* Посадові особи профкому — їхнє фото з вікі (vault/.ppos/live.json → people[].photo, лише ті, хто в профкомі).
* Тло знаків — темно-фіолетове #342067 брендбуку. Пара кольорів брендбуку — бузковий і темно-фіолетовий — мусить
  контрастувати: темно-фіолетові частини знаків (іконки профбюро, комісій, годинник) на такому тлі перефарбовуються
  в бузковий #AD78E0; помаранчеві лишаються. Знак ППОС ОНЕУ — «LogoPPOSlightФОН» (зі своїм темно-фіолетовим тлом)
  на всю аватарку, як і був.
* Профбюро факультетів — їхні логотипи на власному тлі (assets/profbureau/<факультет>.png, 04.12.2026): коло логотипа
  займає ~85 % ширини, тож у круглій аватарці лишається поле; вікі-іконки профбюро — запасний варіант.
* Бот Strike (службова «особиста» розмова з кожним) — знак Strike на чорному тлі (assets/strike-bot.png).

Тека вікі монтується в strike-core лише для читання (STRIKE_WIKI_DIR, у Docker — /pposwiki). Зображення
перевантажуються в Synapse лише тоді, коли змінився файл (або особа на посаді), — не за кожної синхронізації.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
from pathlib import Path

log = logging.getLogger("strike.avatars")

ICONS = "vault/Матеріали/Іконки"
LOGOS = "vault/Матеріали/Лого"
UNIT_IMAGES = {
    "02": f"{ICONS}/Профком.png",
    "05": f"{ICONS}/КЗПС.png",
    "06": f"{ICONS}/КМЗ.png",
    "07": f"{ICONS}/КМК.png",
    "09": f"{ICONS}/ФЕК.png",
    "10": f"{ICONS}/Ревізійна.png",
    "11-feup": f"{ICONS}/іконка-профбюро феуп.png",
    "11-fme": f"{ICONS}/іконка-профбюро фме.png",
    "11-ffbs": f"{ICONS}/іконка-профбюро ффбс.png",
    "11-fmoit": f"{ICONS}/іконка-профбюро фмоіт.png",
}
KIND_IMAGES = {
    # годинник — як «Тимчасові комісії» у вікі (помаранчевий, з 04.12.2026; старий — запасний)
    "temp_commission": (f"{ICONS}/емблема-годинник.png", f"{ICONS}/іконка-терміни легітимності.png"),
    "working_group": (f"{ICONS}/емблема-годинник.png", f"{ICONS}/іконка-терміни легітимності.png"),
    "profburo": f"{ICONS}/іконка-профспілкові бюро.png",
    "commission": f"{ICONS}/іконка-комісії.png",
}
ORG_IMAGES = (f"{LOGOS}/LogoPPOSlightФОН.png", f"{LOGOS}/LogoPPOSlight.png")   # знак ППОС ОНЕУ зі своїм тлом
SIZE = 512
BG = (52, 32, 103, 255)            # #342067 — темно-фіолетовий брендбуку
LILAC = (173, 120, 224)            # #AD78E0 — бузковий брендбуку: контрастна пара до темно-фіолетового
STYLE = b"bg-342067-lilac"         # зміна оформлення — нові аватарки (геш враховує стиль)
ASSETS = Path(__file__).with_name("assets")
BOT_IMAGE = ASSETS / "strike-bot.png"      # знак Strike на чорному тлі, 512×512
# логотипи профбюро на власному тлі (архів bureau_background; ФФБС — «fbd», як у скриньці fbd.bureu@)
BUREAU_IMAGES = {"11-feup": "profbureau/feup.png", "11-fme": "profbureau/fme.png",
                 "11-fmoit": "profbureau/fmoit.png", "11-ffbs": "profbureau/ffbs.png"}


def _path(root: Path, rel: str) -> Path | None:
    p = root / rel
    return p if p.is_file() else None


def unit_image(root: Path, unit_id: str, kind: str) -> Path | None:
    if unit_id in BUREAU_IMAGES and (ASSETS / BUREAU_IMAGES[unit_id]).is_file():
        return ASSETS / BUREAU_IMAGES[unit_id]
    kind_img = KIND_IMAGES.get(kind, ())
    return (_path(root, UNIT_IMAGES.get(unit_id, "")) if unit_id in UNIT_IMAGES else None) \
        or next((p for rel in ((kind_img,) if isinstance(kind_img, str) else kind_img) if (p := _path(root, rel))), None) \
        or org_image(root)


def org_image(root: Path) -> Path | None:
    return next((p for rel in ORG_IMAGES if (p := _path(root, rel))), None)


def profkom_photos(root: Path) -> dict[str, Path]:
    """ПІБ (casefold) → фото посадових осіб профкому з вікі."""
    try:
        live = json.loads((root / "vault" / ".ppos" / "live.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, Path] = {}
    for p in live.get("people") or []:
        units = p.get("units") or []
        if not p.get("photo") or not ({"pk", "director"} & set(units)):
            continue
        f = root / "vault" / p["photo"]
        if f.is_file():
            for key in (p.get("name"), p.get("display")):
                if key:
                    out[" ".join(str(key).split()).casefold()] = f
    return out


def digest(path: Path, photo: bool = False) -> str:
    """Геш вихідного файлу: аватарка оновлюється, лише коли він змінився."""
    return hashlib.sha256(path.read_bytes() + (b"photo" if photo else b"logo" + STYLE)).hexdigest()[:20]


def _contrast(im):
    """Частини знака кольору тла (темно-фіолетові на темно-фіолетовому) зливаються з ним — перефарбувати в бузковий.
    Прозорість зберігається, тож краї лишаються гладкими."""
    from PIL import Image, ImageChops
    rgb = im.convert("RGB")
    r, g, b = ImageChops.difference(rgb, Image.new("RGB", im.size, BG[:3])).split()
    mask = ImageChops.add(ImageChops.add(r, g), b).point(lambda v: 255 if v < 90 else 0)
    mask = ImageChops.multiply(mask, im.getchannel("A").point(lambda a: 255 if a else 0))
    if not mask.getbbox():
        return im
    rgb.paste(LILAC, (0, 0, im.width, im.height), mask)
    return Image.merge("RGBA", (*rgb.split(), im.getchannel("A")))


def render(path: Path, photo: bool = False) -> bytes:
    """PNG 512×512: фото — обрізане до квадрата по центру; знак — на темно-фіолетовому тлі з полями; квадратний знак
    зі своїм тлом (без прозорості) — на всю аватарку."""
    from PIL import Image
    im = Image.open(io.BytesIO(path.read_bytes()))
    im = im.convert("RGBA")
    if photo:
        s = min(im.size)
        top = int((im.height - s) * 0.2)            # портрет: обличчя — у верхній частині кадру
        im = im.crop(((im.width - s) // 2, top, (im.width + s) // 2, top + s))
        out = im.resize((SIZE, SIZE), Image.LANCZOS).convert("RGB")
    elif im.getchannel("A").getextrema()[0] == 255 and abs(im.width - im.height) <= 0.05 * max(im.size):
        out = im.resize((SIZE, SIZE), Image.LANCZOS).convert("RGB")
    else:
        bbox = im.getchannel("A").getbbox() or (0, 0, im.width, im.height)
        im = _contrast(im.crop(bbox))
        box = int(SIZE * 0.78)
        im.thumbnail((box, box), Image.LANCZOS)
        out = Image.new("RGBA", (SIZE, SIZE), BG)
        out.alpha_composite(im, ((SIZE - im.width) // 2, (SIZE - im.height) // 2))
        out = out.convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
