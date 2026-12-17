"""Вікі ППОС ОНЕУ (PPOSwiki) — джерело «ШІ-діловода», лише читання.

Тека PPOSwiki (D:\\dcentralized\\PPOSwiki) монтується в docs-engine лише для читання: docker-compose.yml
(`${PPOSWIKI_PATH:-../PPOSwiki}` → /pposwiki) і `PPOSWIKI_DIR=/pposwiki`. Звідси ШІ-діловод бере:

  * нотатки Obsidian-сховища `vault/Вікі` — органи, склад, комісії, строки повноважень, кворум, Положення, Статут —
    фрагментами з посиланням на сторінку й пункт HTML-вікі (`#/<нотатка>/<якір>`, як у самій вікі);
  * `data/строки-повноважень.yaml` — строки повноважень складу за протоколами (дати обрання й закінчення);
  * `vault/.ppos/live.json` — живі дані, які збирає wiki-sync: посади складу, кількість членів, новини з Telegram.

Інструкцію з діловодства й перелік бланків ШІ-діловод бере з SPILKA (там пункти й бланки з номерами), тому ці дві
нотатки вікі не індексуються. Індекс перебудовується, щойно змінюється будь-який файл нотаток.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import config

log = logging.getLogger("corp.wiki")

SKIP_FOLDERS = {"Шаблони"}
SKIP_NOTES = {"Інструкція з діловодства", "Бланки ППОС ОНЕУ"}
CHUNK = 900
TERMS_FILE = Path("data") / "строки-повноважень.yaml"
LIVE_FILE = Path("vault") / ".ppos" / "live.json"
# живі блоки wiki-sync (%% ppos:… %% … %% /ppos:… %%): навігація, новини й лічильник членів — не текст для пошуку
# (новини й кількість членів ШІ-діловод бере з live.json); решта (склад, фінанси) індексується, але без власних якорів —
# у HTML-вікі на їх місці віджет
LIVE_BLOCK = re.compile(r"%% ppos:([\w-]+)((?:\s+[\w-]+=\"[^\"]*\")*)\s*%%\n(.*?)%% /ppos:\1 %%", re.S)
SKIP_LIVE = {"nav", "news-feed", "news-latest", "members"}
_LIVE_ON, _LIVE_OFF = "\x00live\x00", "\x00/live\x00"
PATRONYMIC = re.compile(r"(ович|евич|євич|йович|ич|івна|ївна|овна|евна|євна|інічна)$")


@dataclass
class Chunk:
    nid: str
    folder: str
    aliases: list[str]
    heading: str
    anchor: str
    text: str
    meta: str = ""
    terms: list[str] = field(default_factory=list)
    head_terms: set[str] = field(default_factory=set)


_lock = threading.Lock()
_index: dict[str, Any] = {"sig": None, "chunks": [], "notes": 0}


# ------------------------------------------------------------------ шляхи
def root() -> Path | None:
    d = (config.settings.pposwiki_dir or "").strip()
    if not d:
        return None
    p = Path(d)
    return p if (p / "vault").is_dir() or (p / "data").is_dir() else None


def wiki_dir() -> Path | None:
    r = root()
    return (r / "vault" / "Вікі") if r and (r / "vault" / "Вікі").is_dir() else None


def link(nid: str, anchor: str = "") -> str:
    """Посилання для фронтенду: «wiki:#/<нотатка>/<якір>» (базову адресу вікі підставляє сторінка ШІ-діловода)."""
    return "wiki:#/" + quote(nid, safe="") + (("/" + quote(anchor, safe="")) if anchor else "")


# ------------------------------------------------------------------ Markdown Obsidian → текст
def _terms(text: str) -> list[str]:
    from .instruction import _terms as t
    return t(text)


def slug(value: str, sep: str = "-") -> str:
    """Як build.py вікі (якорі заголовків HTML-версії)."""
    v = value.strip().lower()
    v = re.sub(r"[^\w\s-]", "", v, flags=re.U)
    return re.sub(r"[\s_-]+", sep, v, flags=re.U).strip(sep)


def _frontmatter(raw: str) -> tuple[dict, str]:
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw, re.S)
    if not m:
        return {}, raw
    try:
        import yaml
        fm = yaml.safe_load(m.group(1)) or {}
    except Exception:  # noqa: BLE001 — без властивостей нотатка однаково індексується
        fm = {}
    return (fm if isinstance(fm, dict) else {}), raw[m.end():]


def _wikilink(m: re.Match) -> str:
    if m.group(1):                                  # ![[вбудоване зображення чи файл]]
        return ""
    inner = m.group(2).replace("\\|", "|")
    target, _, label = inner.partition("|")
    page, _, anchor = target.partition("#")
    if label:
        return label
    page = page.strip()
    if re.search(r"\.(png|jpe?g|webp|svg|gif|docx?|pdf|xlsx?|zip|pptx?|odt)$", page, re.I):
        return re.sub(r"\.\w+$", "", page)
    return page or anchor.lstrip("^")


def _inline(s: str) -> str:
    s = re.sub(r"(!?)\[\[([^\[\]]+?)\]\]", _wikilink, s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)                        # зовнішні зображення
    s = re.sub(r"\[([^\]]+)\]\((?:https?|mailto):[^)]*\)", r"\1", s)    # посилання → текст
    s = re.sub(r"<br\s*/?>", "; ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\*\*|__", "", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"\1", s)
    s = s.replace("\\|", "|").replace("&nbsp;", " ")
    return re.sub(r"[ \t]+", " ", s).strip()


def _fmt_date(v: Any) -> str:
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    s = str(v or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)}" if m else s


def _parse_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    for rx, order in ((r"^(\d{4})-(\d{1,2})-(\d{1,2})", "ymd"), (r"^(\d{1,2})\.(\d{1,2})\.(\d{4})", "dmy")):
        m = re.match(rx, s)
        if m:
            a, b, c = (int(x) for x in m.groups())
            try:
                return date(a, b, c) if order == "ymd" else date(c, b, a)
            except ValueError:
                return None
    return None


def _note_meta(fm: dict) -> str:
    parts = []
    if fm.get("затверджено"):
        parts.append(f"затверджено {_fmt_date(fm['затверджено'])}")
    if fm.get("протокол"):
        parts.append(str(fm["протокол"]).strip())
    return ", ".join(parts)


def parse_note(nid: str, folder: str, raw: str) -> list[Chunk]:
    """Нотатка → фрагменти до ~CHUNK символів у межах розділу; якір — перший ^блок фрагмента або заголовок розділу."""
    fm, body = _frontmatter(raw)
    aliases = [str(a) for a in (fm.get("aliases") or []) if a] if isinstance(fm.get("aliases"), list) else []
    meta = _note_meta(fm)
    body = re.sub(r"```mermaid.*?```", "", body, flags=re.S)
    body = LIVE_BLOCK.sub(lambda m: "" if m.group(1) in SKIP_LIVE else f"\n{_LIVE_ON}\n{m.group(3)}\n{_LIVE_OFF}\n", body)
    body = re.sub(r"%%.*?%%", "", body, flags=re.S)                   # коментарі Obsidian
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    chunks: list[Chunk] = []
    used_ids: set[str] = set()
    heading, anchor_h = "", ""
    buf: list[tuple[str, str]] = []                                   # (рядок, ^якір)
    table_head = ""
    in_live = False

    def flush():
        nonlocal buf
        if not buf:
            return
        lines = [x for x, _ in buf]
        bid = next((b for _, b in buf if b), "")
        text = "\n".join(lines).strip()
        if text:
            chunks.append(Chunk(nid=nid, folder=folder, aliases=aliases, heading=heading,
                                anchor=("^" + bid) if bid else anchor_h, text=text, meta=meta))
        buf = []

    for raw_line in body.split("\n"):
        line = raw_line.rstrip()
        if line in (_LIVE_ON, _LIVE_OFF):
            in_live = line == _LIVE_ON
            table_head = ""
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", line)
        if h and in_live:                                              # заголовок усередині живого блока — просто рядок
            line = h.group(2)
            h = None
        if h:
            flush()
            table_head = ""
            heading = _inline(re.sub(r"\s+\^[A-Za-z0-9-]+\s*$", "", h.group(2)))
            a = slug(heading)
            base, k = a, 0
            while a in used_ids:                                       # як toc у Python-Markdown: «_1», «_2»
                k += 1
                a = f"{base}_{k}"
            used_ids.add(a)
            anchor_h = a
            continue
        if not line.strip():
            table_head = ""
            continue
        bid = ""
        m = re.search(r"\s+\^([A-Za-z0-9-]+)\s*$", line)
        if m:                     # у рядках таблиць і живих блоках HTML-вікі якорів не ставить — лише прибираємо позначку
            bid = "" if (in_live or line.lstrip().startswith("|")) else m.group(1)
            line = line[:m.start()]
        line = re.sub(r"^\s*>\s?\[!\w+\][+-]?\s*", "", line)          # позначка виноски > [!note] (назва лишається)
        line = re.sub(r"^\s*>\s?", "", line)
        if re.match(r"^\s*\|?\s*:?-{2,}", line):                       # роздільник таблиці
            continue
        is_row = line.lstrip().startswith("|")
        if is_row:
            row = re.sub(r"(!?)\[\[([^\[\]]+?)\]\]", _wikilink, line.strip())      # «[[X\|підпис]]» у клітинках
            cells = [_inline(c) for c in re.split(r"(?<!\\)\|", row.strip("|"))]
            line = " | ".join(c for c in cells)
            if not table_head:
                table_head = line
        else:
            table_head = ""
            line = _inline(line)
        if not line.strip(" |;"):
            continue
        size = sum(len(x) + 1 for x, _ in buf)
        if size + len(line) > CHUNK and buf:
            flush()
            if is_row and table_head and line != table_head:
                buf.append((table_head, ""))
        buf.append((line, bid))
    flush()
    return chunks


# ------------------------------------------------------------------ індекс
def _signature(base: Path) -> tuple:
    out = []
    for p in sorted(base.rglob("*.md")):
        try:
            st = p.stat()
            out.append((str(p.relative_to(base)), st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(out)


def index() -> dict[str, Any]:
    base = wiki_dir()
    if not base:
        return {"sig": None, "chunks": [], "notes": 0}
    sig = (str(base),) + _signature(base)
    with _lock:
        if _index["sig"] == sig:
            return _index
        chunks: list[Chunk] = []
        notes = 0
        for p in sorted(base.rglob("*.md")):
            rel = p.relative_to(base)
            folder = rel.parts[0] if len(rel.parts) > 1 else ""
            if folder in SKIP_FOLDERS or p.stem in SKIP_NOTES:
                continue
            try:
                raw = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                log.info("wiki note %s: %s", p, e)
                continue
            notes += 1
            for c in parse_note(p.stem, folder, raw):
                c.terms = _terms(c.text)
                c.head_terms = set(_terms(" ".join([c.nid, c.heading, *c.aliases])))
                chunks.append(c)
        _index.update({"sig": sig, "chunks": chunks, "notes": notes})
        log.info("wiki index: %s notes, %s chunks", notes, len(chunks))
        return _index


# псевдоніми, які є майже в кожному питанні, — не ознака конкретної сторінки
GENERIC_ALIASES = {"ппос онеу", "голова", "профспілка", "home", "збори", "структура", "легітимність"}


def _abbrs(text: str) -> set[str]:
    return set(re.findall(r"(?<![А-ЯҐЄІЇа-яґєії])[А-ЯҐЄІЇ]{2,6}(?![А-ЯҐЄІЇа-яґєії])", text or "")) - {"ППОС", "ОНЕУ", "ПП"}


def search(query: str, qterms: set[str], limit: int = 6, per_note: int = 2, min_score: float = 4.0) -> list[dict]:
    """Найрелевантніші фрагменти вікі: збіг основ слів у тексті, назві/псевдонімах/заголовку і абревіатур (КМЗ, ФЕУП)."""
    idx = index()
    if not idx["chunks"] or not (qterms or _abbrs(query)):
        return []
    abbr = _abbrs(query)
    qall = set(_terms(query))
    named: dict[str, float] = {}                     # нотатку названо в питанні: «Положення про ППОС ОНЕУ», «КМЗ», «Інструкції з діловодства»
    for c in idx["chunks"]:
        if c.nid in named:
            continue
        best = 0.0
        for name in [c.nid, *c.aliases]:
            if name.strip().lower() in GENERIC_ALIASES:
                continue
            if name.isupper() and len(name) <= 6:
                if re.search(rf"(?<![А-ЯҐЄІЇа-яґєіїA-Za-z]){re.escape(name)}(?![А-ЯҐЄІЇа-яґєіїA-Za-z])", query, re.I):
                    best = max(best, 6.0)
                continue
            nt = set(_terms(name))
            if nt and nt <= qall:
                best = max(best, 6.0 if len(nt) >= 2 else 3.0)
        named[c.nid] = best
    scored = []
    first = set()
    for c in idx["chunks"]:
        hit = {t for t in c.terms if t in qterms}
        s = len(hit) * 2 + sum(1 for t in c.terms if t in qterms) * 0.25
        s += len(qterms & c.head_terms) * 1.5
        if named.get(c.nid):
            s += named[c.nid] + (2 if c.nid not in first else 0)   # вступ нотатки — найзагальніша відповідь
        first.add(c.nid)
        if abbr:
            hay = c.text + " " + c.nid + " " + " ".join(c.aliases)
            s += 3 * sum(1 for a in abbr if re.search(rf"(?<![А-ЯҐЄІЇа-яґєії]){a}(?![А-ЯҐЄІЇа-яґєії])", hay))
        if s >= min_score:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    out, per = [], {}
    for s, c in scored:
        if per.get(c.nid, 0) >= per_note:
            continue
        per[c.nid] = per.get(c.nid, 0) + 1
        out.append({"nid": c.nid, "folder": c.folder, "heading": c.heading, "anchor": c.anchor, "text": c.text,
                    "meta": c.meta, "score": s, "url": link(c.nid, c.anchor)})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ строки повноважень і живі дані
def name_key(name: str) -> frozenset:
    """Ім'я + прізвище без по батькові й регістру: «Сушков Іван Олегович» = «Іван СУШКОВ» (як у wiki-sync)."""
    s = (name or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    return frozenset(w for w in re.split(r"[\s,]+", s) if len(w) > 1 and not PATRONYMIC.search(w))


def live() -> dict:
    r = root()
    if not r or not (r / LIVE_FILE).is_file():
        return {}
    try:
        d = json.loads((r / LIVE_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception as e:  # noqa: BLE001
        log.info("wiki live.json: %s", e)
        return {}


def terms() -> list[dict]:
    """Строки повноважень: data/строки-повноважень.yaml + посади з live.json. Порожні дати — «не внесено»."""
    r = root()
    raw: dict = {}
    if r and (r / TERMS_FILE).is_file():
        try:
            import yaml
            d = yaml.safe_load((r / TERMS_FILE).read_text(encoding="utf-8")) or {}
            raw = (d.get("особи") or {}) if isinstance(d, dict) else {}
        except Exception as e:  # noqa: BLE001
            log.info("wiki terms yaml: %s", e)
    people = {name_key(p.get("name") or p.get("display") or ""): p for p in (live().get("people") or []) if isinstance(p, dict)}
    out = []
    for name, t in (raw.items() if isinstance(raw, dict) else []):
        t = t if isinstance(t, dict) else {}
        p = people.get(name_key(str(name)), {})
        out.append({"name": p.get("display") or str(name), "position": p.get("position") or "",
                    "from": _parse_date(t.get("з")), "to": _parse_date(t.get("до")),
                    "from_raw": _fmt_date(t.get("з")) if t.get("з") else "", "to_raw": _fmt_date(t.get("до")) if t.get("до") else "",
                    "basis": str(t.get("підстава") or "").strip()})
    known = {name_key(x["name"]) for x in out}
    for k, p in people.items():                     # склад з SPILKA, якого ще немає у файлі строків
        if k and k not in known:
            out.append({"name": p.get("display") or p.get("name"), "position": p.get("position") or "", "from": None,
                        "to": None, "from_raw": "", "to_raw": "", "basis": ""})
    return out


def term_line(t: dict, today: date | None = None) -> str:
    today = today or date.today()
    who = t["name"] + (f" — {t['position']}" if t.get("position") else "")
    if not (t.get("from_raw") or t.get("to_raw")):
        return f"{who}: строк не внесено (уточнюється за протоколом)"
    s = (f"з {t['from_raw']} " if t.get("from_raw") else "") + (f"до {t['to_raw']}" if t.get("to_raw") else "")
    s = s.strip() + (f" ({t['basis']})" if t.get("basis") else "")
    if t.get("to"):
        days = (t["to"] - today).days
        s += f"; на {today.strftime('%d.%m.%Y')} " + (f"діють ще {days} дн." if days >= 0 else f"строк сплив {-days} дн. тому")
    return f"{who}: {s}"


def status() -> dict:
    r = root()
    if not r:
        return {"enabled": False, "url": config.settings.pposwiki_url or None}
    idx = index()
    ts = terms()
    lv = live()
    return {"enabled": True, "url": config.settings.pposwiki_url or None, "notes": idx["notes"],
            "terms_total": len(ts), "terms_filled": sum(1 for t in ts if t.get("from_raw") or t.get("to_raw")),
            "generated_at": lv.get("generated_at")}
