"""Перейменування посад ППОС ОНЕУ (рішення від 20.11.2026):
«Директор» → «Голова», «Фінансовий директор» → «Головний бухгалтер».

Враховує відмінок і число («директора» → «голови» / «голову», «директором» → «головою»,
«фінансовому директору» → «головному бухгалтеру»), зберігає регістр («ДИРЕКТОР» → «ГОЛОВА»).
Використовується для одноразової міграції збережених даних (налаштування, посади, реєстр ризиків)
і для шаблонів, завантажених користувачем. Підписані та архівні документи не змінюються."""
from __future__ import annotations

import io
import json
import re
import zipfile
from xml.sax.saxutils import escape, unescape
from typing import Any

_LET = "A-Za-zА-Яа-яІіЇїЄєҐґ"
_APO = "’'ʼ"
_NB = rf"(?:(?<=\\[nrt])|(?<![{_LET}])(?<![{_LET}][{_APO}]))"   # не всередині слова (апостроф — лише між літерами)
_NA = rf"(?![{_LET}])(?![{_APO}][{_LET}])"
_END = "ами|ові|ів|ам|ах|ом|а|у|і|е|и"

# «фінансовий директор» у всіх формах (прикметник + іменник; «бухгалтер» відмінюється так само, як «директор»)
_FD = re.compile(rf"{_NB}(фінансов)(ий|ого|ому|им|ім|і|их|ими)(\s+)(директор)({_END})?{_NA}", re.I)
_FD_SHORT = re.compile(rf"{_NB}(фін\.)(\s*)(директор)({_END})?{_NA}", re.I)
_DIR = re.compile(rf"{_NB}(директор)({_END})?{_NA}", re.I)
_DIR_SHORT = re.compile(rf"{_NB}(Дир\.)(?=\s)")

_HOLOVA = {"": "голова", "у": "голові", "ові": "голові", "ом": "головою", "і": "голові", "е": "голово",
           "и": "голови", "ів": "голів", "ам": "головам", "ами": "головами", "ах": "головах"}
# «директора» — родовий («голови») або знахідний («голову»): знахідний після цих слів
_ACC_BEFORE = re.compile(
    r"(?:\b(?:заміщу|заміщат|інформу|зареєстру|обира|обрат|признача|призначит|звільня|звільнит|повідомля|повідомит|"
    r"представля|запрошу|запросит|уповноважу)[\w’']*(?:\s+про\s+це)?|\bна|\bчерез|\bпро|[\"']acc[\"']\s*:\s*[\"'])[\s*_]*$",
    re.I)
# …або коли далі йде ім’я в знахідному відмінку: «директора КМЗ Ольгу ДАНИЛКО»
# …або «Директора КМЗ може достроково звільнити профком» (додаток на початку речення)
_ACC_VERB_AFTER = re.compile(r"^[^,.;:\n]{0,50}?(?<![\w’'])(звільн(?:ити|яє|яють)|видал(?:ити|яє|яють)|обира(?:ти|є|ють)|обрати|обере|"
                             r"призначи(?:ти|ть)|признача(?:є|ють)|відклика(?:ти|є|ють)|переобира(?:ти|є|ють)|переобрати|"
                             r"усунути|усува(?:є|ють))(?![\w’'])", re.I)
_ACC_AFTER = re.compile(r"^\s+[^,.;:\n«»\"]{0,60}?(?<![\w’'])[А-ЯІЇЄҐ][а-яіїєґ’']+[ую]\s+[А-ЯІЇЄҐ’'-]{2,}(?![\w’'])")


def _case(src: str, dst: str) -> str:
    letters = [c for c in src if c.isalpha()]
    if len(letters) > 1 and all(c.isupper() for c in letters):
        return dst.upper()
    if src[:1].isupper():
        return dst[:1].upper() + dst[1:]
    return dst


def _holova(text: str, m: re.Match) -> str:
    word, end = m.group(1), (m.group(2) or "").lower()
    if end == "а":
        before = text[max(0, m.start() - 80):m.start()]
        after = text[m.end():m.end() + 80]
        clause = re.split(r"[.;:!?\n(«\"]", before)[-1]
        at_start = not re.sub(r"[\s*_>#\-–—\d|]+", "", clause)       # «директора» відкриває речення
        acc = (_ACC_BEFORE.search(before) or _ACC_AFTER.match(after)
               or (at_start and _ACC_VERB_AFTER.match(after)))
        new = "голову" if acc else "голови"
    else:
        new = _HOLOVA[end]
    return _case(word + (m.group(2) or ""), new)


def edits(text: str) -> list[tuple[int, int, str]]:
    """Список замін (початок, кінець, новий текст) без перетинів, за зростанням позиції."""
    out: list[tuple[int, int, str]] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    for m in _FD.finditer(text):
        new = (_case(m.group(1), "головн") + m.group(2) + m.group(3)
               + _case(m.group(4) + (m.group(5) or ""), "бухгалтер" + (m.group(5) or "").lower()))
        out.append((m.start(), m.end(), new)); taken.append(m.span())
    for m in _FD_SHORT.finditer(text):
        if free(*m.span()):
            new = (_case(m.group(1), "гол.") + m.group(2)
                   + _case(m.group(3) + (m.group(4) or ""), "бухгалтер" + (m.group(4) or "").lower()))
            out.append((m.start(), m.end(), new)); taken.append(m.span())
    for m in _DIR.finditer(text):
        if free(*m.span()):
            out.append((m.start(), m.end(), _holova(text, m))); taken.append(m.span())
    for m in _DIR_SHORT.finditer(text):
        if free(*m.span()):
            out.append((m.start(), m.end(), "Голова")); taken.append(m.span())
    out.sort()
    return out


def rename(text: str) -> str:
    if not text or not re.search(r"директор|Дир\.", text, re.I):
        return text
    for a, b, new in reversed(edits(text)):
        text = text[:a] + new + text[b:]
    return text


def rename_obj(obj: Any, keys: bool = False) -> Any:
    """Рекурсивно для JSON-подібних структур (рядкові значення; ключі — лише з keys=True)."""
    if isinstance(obj, str):
        return rename(obj)
    if isinstance(obj, list):
        return [rename_obj(v, keys) for v in obj]
    if isinstance(obj, dict):
        return {(rename(k) if keys and isinstance(k, str) else k): rename_obj(v, keys) for k, v in obj.items()}
    return obj


def rename_stored(value: str | None, keys: bool = False) -> str | None:
    """Значення з SQLite: JSON (через kv_set) або звичайний текст."""
    if not value or not isinstance(value, str):
        return value
    try:
        data = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return rename(value)
    new = rename_obj(data, keys)
    return value if new == data else json.dumps(new, ensure_ascii=False)


# ------------------------------------------------------------------ DOCX і XLSX
_WT = re.compile(r"(<w:t(?:\s[^>]*)?>)([^<]*)(</w:t>)")
_PTAG = re.compile(r"<w:p(?:\s[^>]*)?/>|<w:p(?:\s[^>]*)?>|</w:p>")


def rename_wordxml(x: str) -> str:
    """Заміна в межах абзацу Word, навіть якщо слово розбите на кілька фрагментів <w:t>."""
    events = [(m.start(), "p", m.group(0)) for m in _PTAG.finditer(x)]
    events += [(m.start(), "t", m) for m in _WT.finditer(x)]
    events.sort(key=lambda e: e[0])
    stack: list[int] = []
    pid, groups = 0, {}
    for _pos, kind, val in events:
        if kind == "p":
            if val.startswith("</"):
                if stack:
                    stack.pop()
            elif not val.endswith("/>"):
                pid += 1
                stack.append(pid)
        else:
            groups.setdefault(stack[-1] if stack else 0, []).append(val)
    repl = {}
    for runs in groups.values():
        texts = [unescape(m.group(2), {"&quot;": '"', "&apos;": "'"}) for m in runs]
        full = "".join(texts)
        if not re.search(r"директор|Дир\.", full, re.I):
            continue
        offs, o = [], 0
        for t in texts:
            offs.append(o)
            o += len(t)
        new = list(texts)
        for a, b, rtxt in reversed(edits(full)):
            for i, t in enumerate(texts):
                s0, s1 = offs[i], offs[i] + len(t)
                if s1 <= a or s0 >= b:
                    continue
                la, lb = max(a, s0) - s0, min(b, s1) - s0
                new[i] = new[i][:la] + (rtxt if s0 <= a < s1 else "") + new[i][lb:]
        for m, t_old, t_new in zip(runs, texts, new):
            if t_new != t_old:
                repl[m.start()] = (m, t_new)
    if not repl:
        return x
    parts, last = [], 0
    for pos in sorted(repl):
        m, t = repl[pos]
        open_tag = m.group(1)
        if (t[:1].isspace() or t[-1:].isspace()) and "xml:space" not in open_tag:
            open_tag = open_tag[:-1] + ' xml:space="preserve">'
        parts.append(x[last:m.start()])
        parts.append(open_tag + escape(t) + m.group(3))
        last = m.end()
    parts.append(x[last:])
    return "".join(parts)


def rename_docx_bytes(data: bytes) -> bytes:
    """DOCX → DOCX з новими назвами посад (решта файлу без змін). Повертає ті самі байти, якщо замін немає."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    changed = False
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            b = zin.read(info.filename)
            n = info.filename
            if n.endswith(".xml") and (n.startswith("word/") or n.startswith("docProps/")):
                x = b.decode("utf-8")
                y = rename_wordxml(x) if n.startswith("word/") else rename(x)
                if y != x:
                    b, changed = y.encode("utf-8"), True
            zout.writestr(info, b, compress_type=info.compress_type)
    return buf.getvalue() if changed else data


def rename_workbook(wb: Any) -> int:
    """openpyxl Workbook: нові назви посад у текстових клітинках (шаблони, завантажені користувачем)."""
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                v = getattr(c, "value", None)
                if isinstance(v, str) and type(c).__name__ != "MergedCell":
                    nv = rename(v)
                    if nv != v:
                        c.value = nv
                        n += 1
    return n
