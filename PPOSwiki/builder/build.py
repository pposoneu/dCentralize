#!/usr/bin/env python3
"""Вікі ППОС ОНЕУ: Obsidian-сховище → одна HTML-сторінка (працює офлайн, з телефона і ПК).

    python builder/build.py                     # vault/ → site/index.html
    python builder/build.py --vault vault --out "site/ППОС ОНЕУ — Вікі.html"

Що робить:
  * читає нотатки з vault/Вікі (властивості YAML, вікі-посилання, якорі блоків ^p2-15-7, виноски-callout);
  * блоки живих даних (%% ppos:… %%) замінює віджетами — дані беруться з vault/.ppos/live.json
    (його оновлює сервіс wiki-sync з SPILKA, VNESOK, сайту ОНЕУ і Telegram-каналу);
  * вбудовує шрифти, логотипи (WebP), фото, вкладення (великі PDF стискає Ghostscript, якщо є);
  * будує граф зв'язків (гілки ієрархії з властивості «батько» + посилання в тексті).
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import io
import json
import mimetypes
import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown
import yaml
from PIL import Image, ImageStat

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import live as LIVE  # noqa: E402

WEB = HERE / "web"
ASSETS = HERE / "assets"

FOLDER_ORDER = ["ППОС ОНЕУ", "Органи", "Склад", "Комісії", "Фінанси", "Документи"]
NOTE_ORDER = {
    "ППОС ОНЕУ": ["Головна", "Що таке профспілка", "Структура ППОС ОНЕУ", "Терміни легітимності", "Новини"],
    "Органи": ["Профспілкова конференція", "Профспілковий комітет", "Голова ППОС ОНЕУ", "Профспілкові бюро факультетів"],
    "Склад": ["Склад профспілкового комітету", "Профбюро ФЕУП", "Профбюро ФМЕ", "Профбюро ФМОІТ", "Профбюро ФФБС"],
    "Комісії": ["Комісія масових заходів", "Комісія масових комунікацій", "Комісія захисту прав студентів",
                "Фінансово-економічна комісія", "Ревізійна комісія"],
    "Фінанси": ["Фінанси Профспілки", "Архів фінансів"],
    "Документи": ["Основні документи", "Положення про ППОС ОНЕУ", "Положення про КМЗ", "Положення про КЗПС", "Положення про виплати",
                  "Інструкція з діловодства", "Бланки ППОС ОНЕУ", "Статут ППОНУ (витяг)"],
}
SKIP_FOLDERS = {"Шаблони"}
HOME = "Головна"
# «Куди далі»: плитки розділів (макет — 2×2; Склад і Фінанси — нові розділи)
SECTIONS = [["ППОС ОНЕУ", "ППОС ОНЕУ"], ["Документи", "Документи"], ["Органи", "Органи"], ["Комісії", "Комісії"],
            ["Склад", "Склад"], ["Фінанси", "Фінанси"]]
SECTION_INFO = {
    "ППОС ОНЕУ": "Хто ми, як влаштовані, новини і фірмовий стиль",
    "Органи": "Конференція, профспілковий комітет, Голова, профбюро",
    "Склад": "Хто зараз у профкомі та профбюро – з фото і строками",
    "Комісії": "Постійні комісії: що роблять і кого шукають",
    "Фінанси": "Куди йдуть внески: факт проти кошторису за семестрами",
    "Документи": "Чинні редакції Статуту, Положень та Інструкції",
}
LOGO_KEY = {
    "LogoPPOSlightФОН.png": "ppos", "ПрапорППОС.png": "flag", "Профспілковий комітет.png": "pk",
    "Комісія масових заходів.png": "kmz", "Комісія масових комунікацій.png": "kmk",
    "Комісія захисту прав студентів.png": "kzps", "Фінансово-економічна комісія.png": "fek",
    "Ревізійна комісія.png": "rk", "Статут ППОНУ.png": "statut",
}
KEY_COLOR = {"ppos": "#AD78E0", "flag": "#EE8207", "pk": "#EE8207", "kmz": "#009797", "kmk": "#A71766",
             "kzps": "#9F0707", "fek": "#86369C", "rk": "#14257C", "statut": "#8C93B8"}
# іконки сторінок: vault/Матеріали/Іконки/іконка-<назва>.png; сторінка обирає свою властивістю «іконка»,
# без неї – як раніше, логотип із властивості «лого». «емблема-<назва>.png» там само – логотип зі своїм колом
# (профбюро факультетів, годинник): обрізається по краю кола й показується без підкладки й ободка – у графах і бічній
# панелі. Варіанти для тем – «емблема-<назва> — світла тема.png» / «… — темна тема.png» (колір, контрастний до тла теми)
ICON_THEMES = {" — світла тема": "", " — темна тема": "d"}
ICON_DIR = Path("Матеріали") / "Іконки"
# основні документи SPILKA (реєстр на сторінці «Основні документи»): вид → іконка
KIND_ICON = {"statut": "іконка-статут ппону (витяг)", "polozhennia-ppos": "іконка-положення про ппос онеу",
             "polozhennia-kmz": "іконка-положення про кмз", "polozhennia-kmk": "іконка-положення про кмк",
             "polozhennia-kzps": "іконка-положення про кзпс", "polozhennia-fek": "іконка-положення про фек",
             "polozhennia-rk": "іконка-положення про рк", "polozhennia-vyplaty": "іконка-положення про виплати",
             "instruktsiia": "іконка-інструкція з діловодства"}
TYPE_LABEL = {"огляд": "Огляд", "орган": "Орган", "комісія": "Комісія", "документ": "Документ", "склад": "Склад",
              "фінанси": "Фінанси"}
ATT_LIMIT = 3_000_000          # вкладення, більші за це (після стиснення), не вбудовуються
WARN: list[str] = []

ORG = {"tiers": [
    {"label": "Вища організація", "boxes": [{"k": "ppon", "note": "Статут ППОНУ (витяг)", "title": "Профспілка працівників освіти і науки України",
                                             "sub": "через Одеську обласну організацію", "cls": "wide"}]},
    {"label": "Вищий орган", "boxes": [{"k": "conf", "note": "Профспілкова конференція", "title": "Профспілкові збори (конференція)",
                                        "sub": "не рідше 2 разів на рік", "cls": "wide top"}]},
    {"label": "Обирає конференція", "boxes": [
        {"k": "head", "note": "Голова ППОС ОНЕУ", "title": "Голова", "sub": "та заступники"},
        {"k": "pk", "note": "Профспілковий комітет", "title": "Профком", "sub": "до 5 років"},
        {"k": "rk", "note": "Ревізійна комісія", "title": "Ревізійна комісія", "sub": "до 5 років"}]},
    {"label": "Створює профспілковий комітет", "boxes": [
        {"k": "kmz", "note": "Комісія масових заходів", "title": "КМЗ", "sub": "масові заходи"},
        {"k": "kmk", "note": "Комісія масових комунікацій", "title": "КМК", "sub": "комунікації"},
        {"k": "kzps", "note": "Комісія захисту прав студентів", "title": "КЗПС", "sub": "захист прав"},
        {"k": "fek", "note": "Фінансово-економічна комісія", "title": "ФЕК", "sub": "фінанси і майно"},
        {"k": "tmp", "title": "Тимчасові", "sub": "комісії, робочі групи", "ico": "емблема-годинник"},
        {"k": "pb", "note": "Профспілкові бюро факультетів", "title": "Профбюро", "sub": "факультетів"}]},
    {"label": "Первинні ланки", "boxes": [
        {"k": "clubs", "title": "Клуби", "sub": "у складі КМЗ", "ico": "іконка-клуби"},
        {"k": "pg", "note": "Профспілкові бюро факультетів", "title": "Профгрупи", "sub": "профгрупорги",
         "ico": "іконка-профспілкова конференція"}]}],
    "edges": [["ppon", "conf"], ["conf", "head"], ["conf", "pk"], ["conf", "rk"], ["pk", "kmz"], ["pk", "kmk"],
              ["pk", "kzps"], ["pk", "fek"], ["pk", "tmp"], ["pk", "pb"], ["kmz", "clubs"], ["pb", "pg"], ["rk", "pk", "ctrl"]]}


def slug(value: str, sep: str = "-") -> str:
    v = value.strip().lower()
    v = re.sub(r"[^\w\s-]", "", v, flags=re.U)
    return re.sub(r"[\s_-]+", sep, v, flags=re.U).strip(sep)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class Builder:
    def __init__(self, vault: Path, cache: Path):
        self.vault = vault
        self.wiki = vault / "Вікі"
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.files = {}           # ім'я файлу → шлях (вкладення, зображення в усьому сховищі)
        for p in vault.rglob("*"):
            if p.is_file() and ".obsidian" not in p.parts and ".ppos" not in p.parts and p.suffix.lower() != ".md":
                self.files.setdefault(p.name, p)
        self.notes: dict[str, dict] = {}
        self.alias: dict[str, str] = {}
        self.img: dict[str, str] = {}
        self.icons: dict[str, str] = {}   # назва файлу без .png → ключ у self.img
        self.icon_inv: set[str] = set()   # темні (фіолетові) іконки – у темній темі показуються світлими
        self.icon_emb: set[str] = set()   # емблеми зі своїм колом – без підкладки й ободка
        self.icon_fit: dict[str, float] = {}   # кольорові іконки, що сягають кутами за коло вузла графа: відстань / півширини
        self.att_meta: dict[str, dict] = {}
        self.att_data: dict[str, str] = {}
        self.live = LIVE.load(vault)

    # -------------------------------------------------------------- зображення
    def webp(self, path: Path, box: int, square: bool = False, quality: int = 84, lossless: bool = False,
             trim: bool = False) -> str:
        raw = path.read_bytes()
        key = hashlib.sha256(raw + f"{box}{square}{quality}{'L' if lossless else ''}{'T' if trim else ''}".encode()).hexdigest()[:24]
        c = self.cache / f"{key}.webp"
        if not c.exists():
            im = Image.open(io.BytesIO(raw))
            im = im.convert("RGBA") if im.mode in ("P", "LA", "RGBA") else im.convert("RGB")
            if trim and im.mode == "RGBA" and (bb := im.getchannel("A").getbbox()):
                # обрізати прозорі поля й доповнити до квадрата: коло емблеми збігається з рамкою зображення
                im = im.crop(bb)
                s = max(im.size)
                sq = Image.new("RGBA", (s, s), (0, 0, 0, 0))
                sq.paste(im, ((s - im.width) // 2, (s - im.height) // 2))
                im = sq
            if square:
                s = min(im.size)
                im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2))
            im.thumbnail((box, box), Image.LANCZOS)
            if lossless:
                im.save(c, "WEBP", lossless=True, method=6)
            else:
                im.save(c, "WEBP", quality=quality, method=6)
        return "data:image/webp;base64," + b64(c.read_bytes())

    def load_images(self):
        logos = self.vault / "Матеріали" / "Лого"
        for fname, key in LOGO_KEY.items():
            p = logos / fname
            if not p.exists():
                WARN.append(f"немає логотипа {fname}")
                continue
            self.img[key + "_s"] = self.webp(p, 96, square=True)
            self.img[key + "_m"] = self.webp(p, 220, square=True)
        for key, fname, box in (("long_light", "LogoPPOSlightLONG.png", 520), ("long_dark", "LogoPPOSdarkLONG.png", 520),
                                ("ns_dark", "LogoPPOSdark.png", 360), ("ns_light", "LogoPPOSlight.png", 360)):
            p = logos / fname
            if p.exists():
                self.img[key] = self.webp(p, box)
        idir = self.vault / ICON_DIR
        for p in (sorted(idir.glob("*.png")) if idir.is_dir() else []):
            if p.stem.endswith(tuple(ICON_THEMES)):
                continue                    # варіант емблеми для теми – разом з основним файлом
            key = "ico_" + slug(p.stem.removeprefix("іконка-"), "_")
            self.icons[p.stem] = key
            if p.stem.startswith("емблема-"):
                self.icon_emb.add(key)
                for suffix, mark in ICON_THEMES.items():   # _s/_m – світла тема (і без тем), _sd/_md – темна
                    v = p.with_name(p.stem + suffix + p.suffix)
                    src = v if v.is_file() else (None if mark else p)
                    if src:
                        self.img[key + "_s" + mark] = self.webp(src, 96, lossless=True, trim=True)
                        self.img[key + "_m" + mark] = self.webp(src, 200, lossless=True, trim=True)
                continue
            im = Image.open(p).convert("RGBA").resize((64, 64))
            mask = im.getchannel("A").point(lambda v: 255 if v > 128 else 0)
            if mask.getbbox():
                cr, cg, cb = ImageStat.Stat(im.convert("RGB"), mask=mask).mean
                if (.2126 * cr + .7152 * cg + .0722 * cb) / 255 < .35:
                    self.icon_inv.add(key)
            if key not in self.icon_inv:   # кольорову іконку граф вписує в коло – кути не мають виходити за ободок
                a = mask.load()
                w0, h0 = Image.open(p).size        # маска 64×64 розтягнута – повертаємо пропорції; 32 = півширини
                sx, sy = w0 / max(w0, h0), h0 / max(w0, h0)
                far = max((((x - 31.5) * sx) ** 2 + ((y - 31.5) * sy) ** 2) ** .5
                          for y in range(64) for x in range(64) if a[x, y]) / 32 if mask.getbbox() else 0
                if far > 1.15:
                    self.icon_fit[key] = round(far, 3)
            self.img[key + "_s"] = self.webp(p, 96, lossless=True)
            self.img[key + "_m"] = self.webp(p, 200, lossless=True)

    def icon_key(self, v) -> str | None:
        """«[[іконка-лупа.png]]» / «іконка-лупа» → ключ іконки (або None)."""
        if not v:
            return None
        name = re.sub(r"^\[\[|\]\]$", "", str(v).strip()).split("|")[0].strip()
        return self.icons.get(Path(name).stem)

    def image_src(self, name: str, width: int | None = None) -> str | None:
        p = self.files.get(name)
        if not p:
            return None
        box = max(240, min(1600, (width or 900) * 2))
        if p.suffix.lower() in (".svg",):
            return "data:image/svg+xml;base64," + b64(p.read_bytes())
        return self.webp(p, box)

    # -------------------------------------------------------------- вкладення
    def pdf_small(self, p: Path) -> bytes:
        raw = p.read_bytes()
        h = hashlib.sha256(raw).hexdigest()
        pre = ASSETS / "cache" / f"{h}.pdf"
        if pre.exists():
            return pre.read_bytes()
        c = self.cache / f"{h}.pdf"
        if c.exists():
            return c.read_bytes()
        if len(raw) <= ATT_LIMIT or not shutil.which("gs"):
            return raw
        try:
            subprocess.run(["gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5", "-dPDFSETTINGS=/ebook", "-dColorImageResolution=110",
                            "-dGrayImageResolution=110", "-dMonoImageResolution=200", "-dNOPAUSE", "-dQUIET", "-dBATCH",
                            f"-sOutputFile={c}", str(p)], check=True, timeout=300)
            return c.read_bytes() if c.stat().st_size < len(raw) else raw
        except Exception as e:  # noqa: BLE001
            WARN.append(f"стиснення {p.name}: {e}")
            return raw

    def attach(self, name: str) -> bool:
        if name in self.att_meta:
            return True
        p = self.files.get(name)
        if not p:
            return False
        data = self.pdf_small(p) if p.suffix.lower() == ".pdf" else p.read_bytes()
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if p.suffix.lower() == ".docx":
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        rel = str(p.relative_to(self.vault)).replace("\\", "/")
        if len(data) > ATT_LIMIT:
            self.att_meta[name] = {"mime": mime, "size": len(data), "download": name, "path": rel, "embedded": False}
            return True
        self.att_meta[name] = {"mime": mime, "size": len(data), "download": name, "path": rel, "embedded": True}
        self.att_data[name] = b64(data)
        return True

    # -------------------------------------------------------------- нотатки
    def load_notes(self):
        folders = [d.name for d in sorted(self.wiki.iterdir()) if d.is_dir() and d.name not in SKIP_FOLDERS]
        order = [f for f in FOLDER_ORDER if f in folders] + [f for f in folders if f not in FOLDER_ORDER]
        self.folders = []
        for folder in order:
            mds = {p.stem: p for p in (self.wiki / folder).glob("*.md")}
            ids = [i for i in NOTE_ORDER.get(folder, []) if i in mds] + sorted(i for i in mds if i not in NOTE_ORDER.get(folder, []))
            for nid in ids:
                raw = mds[nid].read_text(encoding="utf-8")
                m = re.match(r"^---\n(.*?)\n---\n", raw, re.S)
                fm = (yaml.safe_load(m.group(1)) if m else {}) or {}
                body = raw[m.end():] if m else raw
                self.notes[nid] = {"id": nid, "title": nid, "folder": folder, "fm": fm, "body": body}
            self.folders.append([folder, ids])
        for nid, n in self.notes.items():
            for a in n["fm"].get("aliases") or []:
                self.alias.setdefault(str(a).lower(), nid)
        for nid in self.notes:
            self.alias[nid.lower()] = nid

    def resolve(self, target: str) -> str | None:
        t = target.strip()
        if t in self.notes:
            return t
        return self.alias.get(t.lower())

    def link_target(self, v) -> str | None:
        if not v:
            return None
        m = re.match(r"^\[\[([^\]|#]+)", str(v))
        return self.resolve(m.group(1)) if m else self.resolve(str(v))

    # -------------------------------------------------------------- рендер
    @staticmethod
    def md():
        return markdown.Markdown(extensions=["tables", "sane_lists", "nl2br", "toc"], extension_configs={"toc": {"slugify": slug}})

    def wikilinks(self, text: str, src: str, links: dict) -> str:
        def repl(m):
            embed, inner = m.group(1), m.group(2).replace("\\|", "|")
            target, _, label = inner.partition("|")
            page, _, anchor = target.partition("#")
            page = page.strip()
            if re.search(r"\.(png|jpe?g|webp|svg|gif)$", page, re.I):
                if label == "logo":
                    return ""          # логотип сторінки показує шапка
                if page == "LogoPPOSdark.png":
                    w = label if label.isdigit() else "120"
                    return (f'<img class="t-light brand-logo" src="{{{{IMG:ns_dark}}}}" alt="Логотип ППОС ОНЕУ" style="width:{w}px">'
                            f'<img class="t-dark brand-logo" src="{{{{IMG:ns_light}}}}" alt="Логотип ППОС ОНЕУ" style="width:{w}px">')
                ik = self.icons.get(Path(page).stem)
                if ik:                  # іконка сторінки в тексті нотатки
                    w = label if label.isdigit() else "56"
                    emb = " emb" if ik in self.icon_emb else ""
                    return f'<img class="embed ico{emb}" src="{{{{IMG:{ik}_m}}}}" alt="{html.escape(Path(page).stem)}" style="width:{w}px">'
                key = LOGO_KEY.get(page)
                w = int(label) if label.isdigit() else None
                if key and (w or 0) <= 220:
                    return f'<img class="embed logo-embed" src="{{{{IMG:{key}_m}}}}" alt="{html.escape(page)}"' + (f' style="width:{w}px"' if w else "") + ">"
                src_ = self.image_src(page, w)
                if not src_:
                    WARN.append(f"{src}: зображення {page}")
                    return html.escape(label or page)
                return f'<img class="embed" src="{src_}" alt="{html.escape(page)}"' + (f' style="width:{w}px"' if w else "") + ' loading="lazy">'
            if re.search(r"\.(docx?|pdf|xlsx?|zip|pptx?|odt)$", page, re.I):
                if not self.attach(page):
                    WARN.append(f"{src}: вкладення {page}")
                meta = self.att_meta.get(page, {})
                return (f'<a class="attachment" href="#" data-att="{html.escape(page)}" data-path="{html.escape(meta.get("path", ""))}">'
                        f'{html.escape(label or page)}</a>')
            nid = self.resolve(page) if page else src
            if not nid:
                WARN.append(f"{src}: нерозпізнане [[{inner}]]")
                return f'<span class="unresolved">{html.escape(label or page)}</span>'
            a = (anchor if anchor.startswith("^") else slug(anchor)) if anchor else ""
            links[nid] = links.get(nid, 0) + 1
            href = "#/" + nid + ("/" + a if a else "")
            lab = label or (page + (" › " + anchor.lstrip("^") if anchor else ""))
            return (f'<a class="internal" href="{html.escape(href)}" data-note="{html.escape(nid)}"'
                    + (f' data-anchor="{html.escape(a)}"' if a else "") + f">{html.escape(lab)}</a>")
        text = re.sub(r"(!?)\[\[([^\[\]]+?)\]\]", repl, text)

        # зовнішні зображення ![alt|w](url)
        def ext_img(m):
            alt, w, url = m.group(1), m.group(2), m.group(3)
            return f'<img class="embed" src="{html.escape(url)}" alt="{html.escape(alt)}"' + (f' style="width:{w}px"' if w else "") + ' loading="lazy">'
        return re.sub(r"!\[([^\]|]*)(?:\\?\|(\d+))?\]\((https?://[^)\s]+)\)", ext_img, text)

    @staticmethod
    def block_ids(text: str) -> str:
        out = []
        for line in text.split("\n"):
            m = re.match(r"^(.*\S)\s+\^([A-Za-z0-9-]+)\s*$", line)
            if m and not line.lstrip().startswith("|"):
                body, bid = m.group(1), m.group(2)
                span = f'<span class="bid" id="b-{bid}"></span>'
                lm = re.match(r"^(\s*(?:[-*]|\d+\.)\s+)(.*)$", body)
                line = lm.group(1) + span + lm.group(2) if lm else span + body
            out.append(line)
        return "\n".join(out)

    CALLOUT_ICON = {
        "info": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/></svg>',
        "warning": '<svg viewBox="0 0 24 24"><path d="M12 3 2 20h20L12 3Z"/><path d="M12 10v4M12 17v.5"/></svg>',
        "note": '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16v4Z"/></svg>',
    }

    def render(self, text: str, src: str, links: dict) -> str:
        tokens: list[str] = []

        def tok(htm: str) -> str:
            tokens.append(htm)
            return f"\n\nTOKEN{len(tokens) - 1}X\n\n"
        # живі блоки → віджети
        text = LIVE.BLOCK_RE.sub(lambda m: tok(f'<div class="slot" data-slot="{m.group(1)}" data-args="{html.escape(json.dumps(dict(LIVE.ARG_RE.findall(m.group(2) or "")), ensure_ascii=False))}"></div>'), text)
        text = re.sub(r"%%.*?%%", "", text, flags=re.S)                       # коментарі Obsidian
        text = re.sub(r"```mermaid\n%% org-chart.*?```", lambda m: tok('<div class="orgchart-slot"></div>'), text, flags=re.S)
        text = re.sub(r"```mermaid\n.*?```", "", text, flags=re.S)
        text = text.replace("<!-- ppos:calculator -->", tok('<div class="calc-slot"></div>'))
        text = self.wikilinks(text, src, links)
        text = self.block_ids(text)
        lines, out, i = text.split("\n"), [], 0
        while i < len(lines):
            m = re.match(r"^>\s*\[!(\w+)\]([+-]?)\s*(.*)$", lines[i])
            if m:
                typ, title = m.group(1).lower(), m.group(3).strip()
                body = []
                i += 1
                while i < len(lines) and lines[i].startswith(">"):
                    body.append(re.sub(r"^>\s?", "", lines[i]))
                    i += 1
                inner = self.md().convert("\n".join(body))
                ttl = html.escape(title or typ.capitalize())
                out += ["", tok(f'<div class="callout" data-callout="{typ}"><div class="ct">{self.CALLOUT_ICON.get(typ, self.CALLOUT_ICON["note"])}<span>{ttl}</span></div><div class="cc">{inner}</div></div>').strip(), ""]
                continue
            out.append(lines[i])
            i += 1
        h = self.md().convert("\n".join(out))
        for k, t in enumerate(tokens):
            h = h.replace(f"<p>TOKEN{k}X</p>", t).replace(f"TOKEN{k}X", t)
        h = re.sub(r'<a href="(https?://[^"]+)"', r'<a class="external" href="\1" target="_blank" rel="noopener"', h)
        h = re.sub(r'<a href="(mailto:[^"]+)"', r'<a class="external" href="\1"', h)
        return h

    @staticmethod
    def fmt_date(v) -> str:
        if isinstance(v, (dt.date, dt.datetime)):
            return v.strftime("%d.%m.%Y")
        s = str(v or "").strip()
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
        return f"{m.group(3)}.{m.group(2)}.{m.group(1)}" if m else s

    def props_for(self, n: dict) -> list:
        fm, rows = n["fm"], []
        EMPTY = '<span class="empty">не заповнено</span>'
        if fm.get("тип"):
            rows.append(["Тип", TYPE_LABEL.get(fm["тип"], fm["тип"])])
        p = self.link_target(fm.get("батько"))
        if p:
            rows.append(["Розділ вище", f'<a class="internal" href="#/{html.escape(p)}" data-note="{html.escape(p)}">{html.escape(p)}</a>'])
        if fm.get("індекс"):
            rows.append(["Індекс документів", html.escape(str(fm["індекс"]))])
        if fm.get("власник"):
            o = self.link_target(fm["власник"])
            lab = re.sub(r"^\[\[[^|\]]+\|?|\]\]$", "", str(fm["власник"])) or o
            rows.append(["Належить до", f'<a class="internal" href="#/{html.escape(o)}" data-note="{html.escape(o)}">{html.escape(lab or o)}</a>'
                         if o else html.escape(str(fm["власник"]))])
        if "затверджено" in fm:
            rows.append(["Затверджено", html.escape(self.fmt_date(fm["затверджено"])) or EMPTY])
        if "протокол" in fm:
            rows.append(["Протокол", html.escape(str(fm["протокол"] or "")) or EMPTY])
        f = fm.get("положення", fm.get("файл"))
        if f is not None:
            label = "Положення (файл)" if "положення" in fm else "Файл"
            name = re.sub(r"^\[\[|\]\]$", "", str(f or "")).split("|")[0]
            if name:
                self.attach(name)
                meta = self.att_meta.get(name, {})
                rows.append([label, f'<a class="attachment" href="#" data-att="{html.escape(name)}" data-path="{html.escape(meta.get("path", ""))}">{html.escape(name)}</a>'])
            else:
                rows.append([label, '<span class="empty">відсутній – ще не затверджено</span>'])
        al = [str(a) for a in (fm.get("aliases") or [])]
        if al:
            rows.append(["Псевдоніми", "".join(f'<span class="pill">{html.escape(a)}</span>' for a in al)])
        tg = fm.get("tags") or []
        if tg:
            rows.append(["Теги", "".join(f'<span class="pill">#{html.escape(str(t))}</span>' for t in tg)])
        return rows

    # -------------------------------------------------------------- живі дані
    def live_payload(self) -> dict:
        L = json.loads(json.dumps(self.live or {}))
        for p in L.get("people") or []:
            if p.get("photo"):
                fp = self.vault / p["photo"]
                if fp.exists():
                    p["img"] = self.webp(fp, 520, quality=80)
            if not p.get("img") and p.get("photo_url"):
                p["img"] = p["photo_url"]
        for n in L.get("news") or []:
            if n.get("photo"):
                fp = self.vault / n["photo"]
                if fp.exists():
                    n["img"] = self.webp(fp, 900, quality=78)
            if not n.get("img") and n.get("photo_url"):
                n["img"] = n["photo_url"]
        # іконки основних документів, що не мають своєї нотатки
        for d in L.get("documents") or []:
            k = self.icons.get(KIND_ICON.get(d.get("key") or "", ""))
            if k:
                d["ico"] = k
        # файли чинних редакцій, завантажені в сховище
        for d in L.get("documents") or []:
            cur = d.get("current") or {}
            if cur.get("local_file"):
                name = Path(cur["local_file"]).name
                if self.attach(name):
                    cur["att"] = name
        return L

    # -------------------------------------------------------------- збирання
    def build(self, out: Path, built: str):
        self.load_images()
        self.load_notes()
        out_notes = []
        for folder, ids in self.folders:
            for nid in ids:
                n = self.notes[nid]
                links: dict = {}
                h = self.render(n["body"], nid, links)
                fm = n["fm"]
                logo = re.sub(r"^\[\[|\]\]$", "", str(fm.get("лого") or "")).split("|")[0]
                key = LOGO_KEY.get(logo, "ppos")
                color = fm.get("колір") or KEY_COLOR.get(key, "#AD78E0")
                ico = self.icon_key(fm.get("іконка"))
                short = next((str(a) for a in (fm.get("aliases") or []) if re.fullmatch(r"[А-ЯІЇЄҐ]{2,6}", str(a))), "")
                text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r'src="data:[^"]+"', "", h)))).strip()
                outline = [[int(lv), hid, html.unescape(re.sub(r"<[^>]+>", "", t))]
                           for lv, hid, t in re.findall(r'<h([23]) id="([^"]+)">(.*?)</h[23]>', h)]
                out_notes.append({"id": nid, "title": nid, "short": short, "folder": folder, "type": fm.get("тип", "огляд"),
                                  "img": ico or key, "color": color, "props": self.props_for(n), "html": h, "text": text,
                                  "outline": outline, "aliases": [str(a) for a in (fm.get("aliases") or [])],
                                  "parent": self.link_target(fm.get("батько")), "links": [[k, v] for k, v in links.items()]})
        # ребра: ієрархія (батько) + посилання
        ew: dict = {}
        for n in out_notes:
            for t, c in n["links"]:
                if t == n["id"]:
                    continue
                a, b = sorted([n["id"], t])
                ew[(a, b)] = ew.get((a, b), 0) + c
        tree = {tuple(sorted([n["id"], n["parent"]])) for n in out_notes if n["parent"]}
        edges = [[a, b, w, "tree" if (a, b) in tree else "ref"] for (a, b), w in ew.items()]
        for a, b in tree:
            if (a, b) not in ew:
                edges.append([a, b, 1, "tree"])
        live = self.live_payload()
        org = json.loads(json.dumps(ORG, ensure_ascii=False))
        for tier in org["tiers"]:
            for bx in tier["boxes"]:
                k = self.icons.get(bx.pop("ico", None) or "")
                if k:
                    bx["img"] = k
        data = {"notes": out_notes, "edges": edges, "folders": self.folders, "home": HOME if HOME in self.notes else out_notes[0]["id"],
                "img": self.img, "ico_inv": sorted(self.icon_inv), "ico_emb": sorted(self.icon_emb), "ico_fit": self.icon_fit, "att": self.att_meta, "org": org, "built": built, "live": live,
                "sections": SECTIONS, "section_info": SECTION_INFO,
                "site": {"telegram": (live.get("links") or {}).get("telegram", "https://t.me/pposoneu"),
                         "instagram": (live.get("links") or {}).get("instagram", "https://www.instagram.com/ppos.oneu"),
                         "copyright": f"Copyright {built[-4:]} - Профспілка студентів ОНЕУ. All rights reserved"}}
        djson = json.dumps(data, ensure_ascii=False)
        for k in set(re.findall(r"\{\{IMG:(\w+)\}\}", djson)):
            djson = djson.replace("{{IMG:" + k + "}}", self.img.get(k, ""))
        djson = djson.replace("</", "<\\/")
        tpl = (WEB / "template.html").read_text(encoding="utf-8")
        page = (tpl.replace("{{CSS}}", (WEB / "app.css").read_text(encoding="utf-8"))
                   .replace("{{FONT_DISPLAY}}", b64((ASSETS / "fonts" / "LeMurmure.woff2").read_bytes()))
                   .replace("{{FONT_CUPRUM}}", b64((ASSETS / "fonts" / "Cuprum.woff2").read_bytes()))
                   .replace("{{FAVICON_PNG}}", "data:image/png;base64," + b64((ASSETS / "favicon.png").read_bytes()))
                   .replace("{{FAVICON}}", "data:image/svg+xml;base64," + b64((ASSETS / "favicon.svg").read_bytes()))
                   .replace("{{ATT}}", json.dumps(self.att_data))
                   .replace("{{JS}}", (WEB / "app.js").read_text(encoding="utf-8")))
        page = page.replace("{{DATA}}", djson)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(page, encoding="utf-8")
        tmp.replace(out)
        return {"out": str(out), "mb": round(out.stat().st_size / 1e6, 2), "notes": len(out_notes), "edges": len(edges),
                "att": sum(1 for m in self.att_meta.values() if m["embedded"]), "warnings": list(WARN)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--vault", default=str(HERE.parent / "vault"))
    ap.add_argument("--out", default=str(HERE.parent / "site" / "index.html"))
    ap.add_argument("--copy", action="append", default=[], help="додаткова копія готового файлу (можна кілька)")
    ap.add_argument("--no-live", action="store_true", help="не переписувати блоки живих даних у нотатках")
    ap.add_argument("--built", default=dt.date.today().strftime("%d.%m.%Y"))
    a = ap.parse_args(argv)
    vault = Path(a.vault)
    if not a.no_live:
        for c in LIVE.apply(vault):
            print("оновлено:", c)
    b = Builder(vault, vault / ".ppos" / "cache")
    res = b.build(Path(a.out), a.built)
    for c in a.copy:
        Path(c).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(a.out, c)
    print(f"готово: {res['out']} · {res['mb']} МБ · нотаток {res['notes']} · зв'язків {res['edges']} · вкладень {res['att']}")
    for w in res["warnings"]:
        print("УВАГА", w)
    return res


if __name__ == "__main__":
    main()
