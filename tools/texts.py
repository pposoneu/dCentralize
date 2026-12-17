#!/usr/bin/env python3
"""dcentralized — тексти інтерфейсів для ручного редагування.

Вивантажує тексти, які бачать люди (інтерфейси SPILKA, VNESOK, Strike, вікі, повідомлення бота, бланки,
переклад Paperless-ngx), в одну таблицю й повертає відредаговані тексти в код.

    python tools/texts.py export [--out _texts]     → _texts/texts.json і _texts/texts.csv
    python tools/texts.py export --update           → те саме, але ID наявних текстів зберігаються (код змінився
                                                      після вивантаження); нові тексти — у _texts/new.json
    python tools/texts.py check  ПРАВКИ.json        → перевіряє правки, нічого не змінюючи
    python tools/texts.py apply  ПРАВКИ.json        → записує правки в код і перевіряє код

ПРАВКИ.json — {"<ID>": "<нова редакція>", ...}; порожні значення пропускаються.
Перевіряється автоматично: плейсхолдери ({name}, ${x}, %s, %(name)s, ⟦0⟧, {$x}) лишаються ті самі;
HTML-теги (<b>…</b>, <br>, <a href="…">) — ті самі й у тому ж порядку; лапки екрануються самі;
після запису Python має компілюватися, а JavaScript — проходити `node --check`.
Коментарі й описи функцій (docstring) не вивантажуються. Потрібен Python 3.12+.
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import re
import subprocess
import sys
import tokenize
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CYR = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")
LANG = {".py": "py", ".js": "js", ".mjs": "js", ".ts": "js", ".html": "html", ".php": "php", ".tsv": "tsv"}
PREFIX = {"SPILKA": "SP", "VNESOK": "VN", "Strike": "ST", "profBOT": "PB", "PPOSwiki": "WK", "server": "SV",
          "Ollama": "OL"}
SKIP = re.compile(r"(^|/)(tests?|test_data|__pycache__|node_modules|_backup)/|(^|/)test_[^/]*\.py$"
                  r"|_test\.py$|(^|/)conftest\.py$|^tools/texts\.py$")
INLINE = {"b", "i", "u", "s", "em", "strong", "code", "a", "br", "small", "sup", "sub", "mark", "kbd", "span",
          "q", "abbr", "wbr"}
TAG = re.compile(r"<!--.*?-->|<(/?)([A-Za-z][A-Za-z0-9-]*)\b[^<>]*>", re.S)
ATTR = re.compile(r"""([A-Za-z_:@][-A-Za-z0-9_:.]*)\s*=\s*(["'])(.*?)\2""", re.S)
TRIM_L = re.compile(r"^(?:\s|\\[nrt])+")
TRIM_R = re.compile(r"(?:\s|\\[nrt])+$")
TECH = re.compile(r"[\w\-./]+\.(?:png|jpe?g|svg|ico|pdf|docx?|xlsx?|md|json|ya?ml|html?|txt|csv|tsv|zip|py|js|css)",
                  re.I)
LOG_HEADS = {"log", "logger", "logging", "_log", "LOG", "self.log", "self.logger", "app.logger", "current_app.logger"}
LOG_FUNCS = {"debug", "info", "warning", "warn", "error", "exception", "critical"}
KEY_FUNCS = {"get", "pop", "setdefault", "startswith", "endswith", "split", "rsplit", "replace", "find", "rfind",
             "index", "count", "strip", "lstrip", "rstrip", "removeprefix", "removesuffix", "partition", "join"}
REGEX_FUNCS = {"compile", "search", "match", "fullmatch", "sub", "subn", "split", "findall", "finditer"}


@dataclass
class Unit:
    file: str
    lang: str
    start: int
    end: int
    raw: str
    line: int = 0
    q: str = ""          # лапки літерала: ' " ` ''' """ або "" (HTML, TSV)
    attrq: str = ""      # лапки атрибута, якщо текст — значення HTML-атрибута
    fstring: bool = False
    kind: str = ""
    ctx: str = ""
    flags: list = field(default_factory=list)
    module: str = ""
    occ: int = 0
    id: str = ""


# ── ділення вмісту літерала на тексти ─────────────────────────────────────────────────────────────
def segment(text: str, cs: int, ce: int, holes: list[tuple[int, int, bool]]) -> list[tuple[int, int, str]]:
    """Ділить вміст [cs, ce) на тексти. holes — вставки (${…}, {…}); simple=True — лишаються всередині тексту."""
    chars = list(text[cs:ce])
    for ps, pe, simple in holes:
        for k in range(max(ps, cs) - cs, min(pe, ce) - cs):
            chars[k] = "\x01" if simple else "\x02"
    m = "".join(chars)
    out: list[tuple[int, int, str]] = []
    cuts: list[tuple[int, int]] = []
    for t in TAG.finditer(m):
        name = (t.group(2) or "").lower()
        has_attr_text = False
        if not t.group(0).startswith("<!--"):
            for a in ATTR.finditer(t.group(0)):
                v0, v1 = t.start() + a.start(3), t.start() + a.end(3)
                if CYR.search(m[v0:v1]) and "\x02" not in m[v0:v1] and "\x01" not in m[v0:v1]:
                    out.append((cs + v0, cs + v1, a.group(2)))
                    has_attr_text = True
        if t.group(0).startswith("<!--") or name not in INLINE or has_attr_text:
            cuts.append((t.start(), t.end()))
    for b in re.finditer(r"\x02+", m):
        cuts.append((b.start(), b.end()))
    cuts.sort()
    pos = 0
    pieces = []
    for a, b in cuts:
        if a > pos:
            pieces.append((pos, a))
        pos = max(pos, b)
    if pos < len(m):
        pieces.append((pos, len(m)))
    for a, b in pieces:
        s = m[a:b]
        l = TRIM_L.match(s)
        r = TRIM_R.search(s)
        a2 = a + (l.end() if l else 0)
        b2 = b - (len(r.group(0)) if r else 0)
        if b2 > a2 and CYR.search(m[a2:b2]):
            out.append((cs + a2, cs + b2, ""))
    return out


# ── JavaScript / TypeScript ──────────────────────────────────────────────────────────────────────
REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^")
KW_REGEX = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof",
            "yield", "await"}


def scan_js(text: str, i0: int = 0, i1: int | None = None) -> list[tuple[str, int, int, list]]:
    """Рядкові літерали JS: (лапки, початок вмісту, кінець вмісту, вставки ${…} [(ps, pe)])."""
    n = len(text) if i1 is None else i1
    lits: list[tuple[str, int, int, list]] = []

    def code(i: int, until_brace: bool) -> int:
        depth, prev = 0, ""
        while i < n:
            c = text[i]
            if c in " \t\r\n":
                i += 1
                continue
            if text.startswith("//", i):
                j = text.find("\n", i)
                i = n if j < 0 else j
                continue
            if text.startswith("/*", i):
                j = text.find("*/", i + 2)
                i = n if j < 0 else j + 2
                continue
            if c in "'\"":
                j = i + 1
                while j < n and text[j] != c and text[j] != "\n":
                    j += 2 if text[j] == "\\" else 1
                lits.append((c, i + 1, j, []))
                i, prev = j + 1, "lit"
                continue
            if c == "`":
                i, prev = tpl(i), "lit"
                continue
            if c == "/" and (prev == "" or prev in REGEX_PREV or prev in KW_REGEX):
                j, cls = i + 1, False
                while j < n and text[j] != "\n":
                    ch = text[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        cls = True
                    elif ch == "]":
                        cls = False
                    elif ch == "/" and not cls:
                        break
                    j += 1
                j += 1
                while j < n and text[j].isalnum():
                    j += 1
                i, prev = j, "lit"
                continue
            if c == "{":
                depth, prev, i = depth + 1, c, i + 1
                continue
            if c == "}":
                if until_brace and depth == 0:
                    return i + 1
                depth, prev, i = depth - 1, c, i + 1
                continue
            if c.isalpha() or c in "_$" or ord(c) > 127:
                j = i
                while j < n and (text[j].isalnum() or text[j] in "_$" or ord(text[j]) > 127):
                    j += 1
                w = text[i:j]
                prev, i = (w if w in KW_REGEX else "id"), j
                continue
            if c.isdigit():
                j = i
                while j < n and (text[j].isalnum() or text[j] in "._"):
                    j += 1
                prev, i = "num", j
                continue
            if c in ")]":
                prev, i = "id", i + 1
                continue
            prev, i = c, i + 1
        return i

    def tpl(i: int) -> int:
        j, holes = i + 1, []
        while j < n:
            ch = text[j]
            if ch == "\\":
                j += 2
                continue
            if ch == "`":
                break
            if text.startswith("${", j):
                k = code(j + 2, True)
                holes.append((j, k))
                j = k
                continue
            j += 1
        lits.append(("`", i + 1, j, holes))
        return j + 1

    code(i0, False)
    return lits


def js_units(path: str, text: str, i0: int = 0, i1: int | None = None, lang: str = "js") -> list[Unit]:
    units = []
    for q, cs, ce, holes in scan_js(text, i0, i1):
        if not CYR.search(text[cs:ce]):
            continue
        hs = [(ps, pe, not CYR.search(text[ps:pe]) and "`" not in text[ps + 2:pe - 1]) for ps, pe in holes]
        line_start = text.rfind("\n", 0, cs) + 1
        before = text[line_start:cs - 1]
        after = text[ce + 1:text.find("\n", ce) if text.find("\n", ce) > 0 else len(text)]
        flags, kind = [], ""
        if re.search(r"console\.\w+\(\s*$", before) or re.search(r"\bconsole\.\w+\(", before):
            kind = "Службове (журнал)"
        if re.search(r"(===|!==|==|!=|\bcase)\s*$", before) or re.match(r"\s*(===|!==|==|!=)", after) \
                or (re.search(r"\[\s*$", before) and re.match(r"\s*\]", after)):
            flags.append("ключ")
        for s, e, aq in segment(text, cs, ce, hs):
            units.append(Unit(path, lang, s, e, text[s:e], q=q, attrq=aq, fstring=(q == "`"), kind=kind,
                              flags=list(flags)))
    return units


# ── PHP ──────────────────────────────────────────────────────────────────────────────────────────
def php_units(path: str, text: str) -> list[Unit]:
    units, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("//", i) or text[i] == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        c = text[i]
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            if CYR.search(text[i + 1:j]):
                for s, e, aq in segment(text, i + 1, j, []):
                    units.append(Unit(path, "php", s, e, text[s:e], q=c, attrq=aq))
            i = j + 1
            continue
        i += 1
    return units


# ── HTML-шаблони ─────────────────────────────────────────────────────────────────────────────────
def html_units(path: str, text: str) -> list[Unit]:
    holes = []
    units = []
    for m in re.finditer(r"<(script|style)\b[^>]*>(.*?)</\1>", text, re.S | re.I):
        holes.append((m.start(2), m.end(2), False))
        if m.group(1).lower() == "script":
            units += js_units(path, text, m.start(2), m.end(2))
    for s, e, aq in segment(text, 0, len(text), holes):
        units.append(Unit(path, "html", s, e, text[s:e], attrq=aq))
    return units


# ── TSV перекладів ───────────────────────────────────────────────────────────────────────────────
def tsv_units(path: str, text: str) -> list[Unit]:
    units, off = [], 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        parts = body.split("\t")
        if len(parts) >= 2 and CYR.search(parts[-1]):
            s = off + len(body) - len(parts[-1])
            val = parts[-1]
            a = s + (len(val) - len(val.lstrip()))
            b = s + len(val.rstrip())
            u = Unit(path, "tsv", a, b, text[a:b], kind="Переклад Paperless-ngx")
            u.ctx = parts[0][:120]
            units.append(u)
        off += len(line)
    return units


# ── Python ───────────────────────────────────────────────────────────────────────────────────────
def dotted(f) -> str:
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return dotted(f.value) + "." + f.attr
    if isinstance(f, ast.Call):
        return dotted(f.func) + "()"
    if isinstance(f, ast.Subscript):
        return dotted(f.value) + "[]"
    return "…"


def py_units(path: str, text: str) -> list[Unit]:
    lines = text.splitlines(keepends=True)
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln))

    def at(rc):
        return offs[rc[0] - 1] + rc[1]

    def at_bytes(lineno, colb):
        ln = lines[lineno - 1] if lineno - 1 < len(lines) else ""
        return offs[lineno - 1] + len(ln.encode("utf-8")[:colb].decode("utf-8", "ignore"))

    try:
        tree = ast.parse(text)
        toks = list(tokenize.generate_tokens(iter(lines).__next__))
    except (SyntaxError, tokenize.TokenError) as e:
        print(f"  ! {path}: не вдалося розібрати ({e})", file=sys.stderr)
        return []
    lits, fstack = [], []
    for tk in toks:
        if tk.type == tokenize.STRING:
            m = re.match(r"([A-Za-z]*)('''|\"\"\"|'|\")", tk.string)
            if "b" in m.group(1).lower():
                continue
            a = at(tk.start)
            lits.append(dict(q=m.group(2), at=a, cs=a + len(m.group(0)), ce=at(tk.end) - len(m.group(2)),
                             holes=[], f=False))
        elif tk.type == tokenize.FSTRING_START:
            m = re.match(r"([A-Za-z]*)('''|\"\"\"|'|\")", tk.string)
            fstack.append(dict(q=m.group(2), at=at(tk.start), cs=at(tk.end), holes=[], f=True, depth=0, hs=0))
        elif tk.type == tokenize.FSTRING_END and fstack:
            f = fstack.pop()
            f["ce"] = at(tk.start)
            lits.append(f)
        elif tk.type == tokenize.OP and fstack:
            f = fstack[-1]
            if tk.string == "{":
                if f["depth"] == 0:
                    f["hs"] = at(tk.start)
                f["depth"] += 1
            elif tk.string == "}":
                f["depth"] -= 1
                if f["depth"] == 0:
                    f["holes"].append((f["hs"], at(tk.end)))
    # docstring-и й контекст з AST
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            ch._p = node  # type: ignore[attr-defined]
    docs, nodes = set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, (ast.Constant, ast.JoinedStr)) \
                and (isinstance(node.value, ast.JoinedStr) or isinstance(node.value.value, str)):
            docs.add(at_bytes(node.value.lineno, node.value.col_offset))
        if isinstance(node, (ast.Constant, ast.JoinedStr)) and hasattr(node, "end_lineno"):
            if isinstance(node, ast.JoinedStr) or isinstance(node.value, str):
                nodes.append((at_bytes(node.lineno, node.col_offset),
                              at_bytes(node.end_lineno, node.end_col_offset), node))

    def node_for(pos):
        best = None
        for s, e, nd in nodes:
            if s <= pos < e and (best is None or e - s < best[1] - best[0]):
                best = (s, e, nd)
        return best[2] if best else None

    units = []
    for L in lits:
        if L["at"] in docs or not CYR.search(text[L["cs"]:L["ce"]]):
            continue
        nd = node_for(L["at"])
        kind, flags, ctx, skip = "", [], [], False
        if nd is not None:
            child, p, depth = nd, getattr(nd, "_p", None), 0
            while isinstance(p, (ast.JoinedStr, ast.FormattedValue, ast.BinOp, ast.IfExp, ast.BoolOp, ast.Tuple,
                                 ast.List, ast.Set, ast.Starred)) and depth < 8:
                child, p, depth = p, getattr(p, "_p", None), depth + 1
            if isinstance(p, ast.Compare):
                flags.append("ключ")
            elif isinstance(p, ast.Subscript) and child is p.slice:
                flags.append("ключ")
            elif isinstance(p, ast.Dict) and child in p.keys:
                flags.append("ключ")
            call = p if isinstance(p, ast.Call) else (getattr(p, "_p", None) if isinstance(p, ast.keyword) else None)
            if isinstance(p, ast.keyword):
                ctx.append(f"{p.arg}=")
            if isinstance(call, ast.Call):
                name = dotted(call.func)
                head, _, last = name.rpartition(".")
                if head in ("re", "regex") and last in REGEX_FUNCS:
                    skip = True
                elif last in LOG_FUNCS and (head in LOG_HEADS or head.endswith("log") or head.endswith("logger")):
                    kind = "Службове (журнал)"
                elif name == "print":
                    kind = "Службове (консоль)"
                elif last in KEY_FUNCS and call.args and child is call.args[0] and head:
                    flags.append("ключ")
                ctx.insert(0, name + "(")
            a, in_coll = getattr(nd, "_p", None), False
            for _ in range(14):
                if a is None:
                    break
                if isinstance(a, (ast.List, ast.Tuple, ast.Set)):
                    in_coll = True
                if isinstance(a, (ast.Assign, ast.AnnAssign)):
                    tg = a.targets if isinstance(a, ast.Assign) else [a.target]
                    names = [dotted(t) for t in tg]
                    ctx.append(" = ".join(names) + " =")
                    if any(re.search(r"prompt|system", x, re.I) for x in names):
                        kind = kind or "Інструкція для ШІ"
                    elif in_coll and isinstance(getattr(a, "_p", None), ast.Module) \
                            and all(re.fullmatch(r"_?[A-Z][A-Z0-9_]*", x) for x in names):
                        kind = kind or "Довідник (дані)"
                        flags.append("дані")
                    break
                if isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    break
                a = getattr(a, "_p", None)
            a = p
            while a is not None and not isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef)):
                a = getattr(a, "_p", None)
            if a is not None:
                ctx.append(f"· {a.name}()")
                if re.search(r"prompt", a.name, re.I):
                    kind = kind or "Інструкція для ШІ"
        if skip:
            continue
        hs = [(ps, pe, not CYR.search(text[ps:pe])) for ps, pe in L["holes"]]
        for s, e, aq in segment(text, L["cs"], L["ce"], hs):
            units.append(Unit(path, "py", s, e, text[s:e], q=L["q"], attrq=aq, fstring=L["f"], kind=kind,
                              flags=list(flags), ctx=" ".join(ctx)))
    return units


# ── збирання ─────────────────────────────────────────────────────────────────────────────────────
def read(f: Path) -> str:
    with open(f, encoding="utf-8", newline="") as fh:
        return fh.read()


def tracked() -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def units_of(path: str, text: str) -> list[Unit]:
    lang = LANG.get(Path(path).suffix.lower())
    if path.endswith(".blade.php"):
        lang = "html"
    fn = {"py": py_units, "js": js_units, "php": php_units, "html": html_units, "tsv": tsv_units}.get(lang or "")
    if not fn:
        return []
    us = fn(path, text)
    us = [u for u in us if not TECH.fullmatch(u.raw.strip()) and not ("/" in u.raw and " " not in u.raw)]
    us.sort(key=lambda u: u.start)
    seen: Counter = Counter()
    module = path.split("/", 1)[0] if "/" in path else "root"
    for u in us:
        u.line = text.count("\n", 0, u.start) + 1
        u.module = module
        u.occ = seen[u.raw]
        seen[u.raw] += 1
        if not u.kind:
            if "blank" in path.lower():
                u.kind = "Бланк документа"
            elif module == "profBOT":
                u.kind = "Повідомлення бота"
            elif module == "server" or path.endswith(("install-overlay.php",)):
                u.kind = "Службове (збірка)"
            else:
                u.kind = "Інтерфейс"
        if not u.ctx:
            ls = text.rfind("\n", 0, u.start) + 1
            u.ctx = re.sub(r"\s+", " ", text[max(ls, u.start - 70):u.start]).strip()[-70:]
    return us


def collect(paths: list[str] | None = None) -> list[Unit]:
    units = []
    for p in (paths or tracked()):
        if SKIP.search(p) or Path(p).suffix.lower() not in LANG:
            continue
        f = ROOT / p
        if not f.is_file():
            continue
        units += units_of(p, read(f))
    return units


def match(old: list[dict], new: list[Unit]) -> dict[str, Unit]:
    """Зіставляє тексти попереднього вивантаження з текстами в коді зараз (один файл): той самий текст — за порядком,
    якщо кількість однакових текстів не змінилась, інакше — найближчий за рядком (і контекстом). Так ID у таблиці
    лишаються за своїми текстами, навіть коли код вище змінився."""
    out: dict[str, Unit] = {}
    olds: dict[str, list[dict]] = defaultdict(list)
    news: dict[str, list[Unit]] = defaultdict(list)
    for m in old:
        olds[m["raw"]].append(m)
    for u in new:
        news[u.raw].append(u)
    for raw, os_ in olds.items():
        ns = sorted(news.get(raw, []), key=lambda u: u.start)
        os_ = sorted(os_, key=lambda m: (m.get("line", 0), m.get("occ", 0)))
        if not ns:
            continue
        if len(ns) == len(os_):
            out.update({m["id"]: u for m, u in zip(os_, ns)})
            continue
        free = list(ns)
        for m in os_:
            if not free:
                break
            best = min(free, key=lambda u: (abs(u.line - m.get("line", 0)) + (0 if u.ctx == m.get("ctx") else 40)))
            out[m["id"]] = best
            free.remove(best)
    return out


def _flags(units: list[Unit]) -> None:
    rep = Counter(u.raw.strip() for u in units)
    for u in units:
        u.flags = [f for f in u.flags if not f.startswith("повтор ×") and f not in ("<теги>", "{вставки}")]
        if rep[u.raw.strip()] > 1:
            u.flags.append(f"повтор ×{rep[u.raw.strip()]}")
        if TAG.search(u.raw):
            u.flags.append("<теги>")
        if placeholders(u.raw, u):
            u.flags.append("{вставки}")


def export(out: Path, update: bool = False) -> None:
    """Вивантаження. update=True — оновити наявне: тексти, що лишилися в коді, зберігають свої ID (правки в таблиці
    не губляться), нові отримують наступні ID (файл _texts/new.json — для додавання в таблицю), зниклі позначаються
    removed (повернути їх правки неможливо — інструмент про це скаже)."""
    units = collect()
    prev = json.loads((out / "texts.json").read_text(encoding="utf-8")) if update and (out / "texts.json").exists() else None
    nums: Counter = Counter()
    fresh: list[Unit] = []
    removed: list[dict] = []
    if prev:
        for m in prev["units"]:
            pre, _, n = m["id"].partition("-")
            nums[pre] = max(nums[pre], int(n))
        by_file_old: dict[str, list[dict]] = defaultdict(list)
        for m in prev["units"]:
            if not m.get("removed"):
                by_file_old[m["file"]].append(m)
        by_file_new: dict[str, list[Unit]] = defaultdict(list)
        for u in units:
            by_file_new[u.file].append(u)
        kept: set[str] = set()
        for f in set(by_file_old) | set(by_file_new):
            for uid, u in match(by_file_old.get(f, []), by_file_new.get(f, [])).items():
                u.id = uid
                kept.add(uid)
        removed = [{**m, "removed": True} for m in prev["units"] if m.get("removed") or m["id"] not in kept]
    for u in units:
        if not u.id:
            pre = PREFIX.get(u.module, "RT")
            nums[pre] += 1
            u.id = f"{pre}-{nums[pre]:04d}"
            fresh.append(u)
    _flags(units)
    out.mkdir(parents=True, exist_ok=True)
    rev = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                         text=True).stdout.strip()
    meta = {"generated": datetime.now().isoformat(timespec="seconds"), "commit": rev,
            "first_generated": (prev or {}).get("first_generated") or (prev or {}).get("generated") or None,
            "units": [asdict(u) for u in units] + removed}
    (out / "texts.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    if update:
        (out / "new.json").write_text(json.dumps([asdict(u) for u in fresh], ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out / "texts.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ID", "Модуль", "Тип", "Позначки", "Файл", "Рядок", "Де", "Оригінал", "Нова редакція"])
        for u in units:
            w.writerow([u.id, u.module, u.kind, " · ".join(u.flags), u.file, u.line, u.ctx, u.raw, ""])
    by = Counter((u.module, u.kind) for u in units)
    print(f"Вивантажено {len(units)} текстів → {out}/texts.json, texts.csv"
          + (f"; нових: {len(fresh)} (new.json), зниклих із коду: {len([m for m in removed if m['id'] not in {x['id'] for x in (prev or {}).get('units', []) if x.get('removed')}])}" if update else ""))
    for (m, k), c in sorted(by.items()):
        print(f"  {m:9} {k:26} {c}")


# ── перевірка й запис правок ─────────────────────────────────────────────────────────────────────
PH = re.compile(r"⟦\d+⟧|%\(\w+\)[-#0 +]*\d*(?:\.\d+)?[sdifrxXeEgG]|%[-#0 +]*\d*(?:\.\d+)?[sdifr](?![А-Яа-яA-Za-z])"
                r"|\{\$[^{}]*\}|\$[A-Za-z_]\w*")


def placeholders(s: str, u: Unit) -> list[str]:
    toks, i = [], 0
    while i < len(s):
        if u.fstring and u.q != "`" and s.startswith(("{{", "}}"), i):
            toks.append(s[i:i + 2])
            i += 2
            continue
        if s.startswith("${", i) or (s[i] == "{" and u.lang in ("py", "js", "php", "html")):
            j, depth = i + (2 if s.startswith("${", i) else 1), 1
            while j < len(s) and depth:
                depth += {"{": 1, "}": -1}.get(s[j], 0)
                j += 1
            if depth == 0:
                toks.append(s[i:j])
                i = j
                continue
        m = PH.match(s, i)
        if m and (u.lang == "php" or not m.group(0).startswith("$")):
            toks.append(m.group(0))
            i = m.end()
            continue
        i += 1
    return toks


def tags(s: str) -> list[str]:
    return [t.group(0) for t in TAG.finditer(s)]


def escape(new: str, u: Unit) -> str:
    s = new.replace("\r\n", "\n")
    if u.lang == "tsv":
        return re.sub(r"[\t\n]+", " ", s)
    if u.attrq:
        s = s.replace(u.attrq, "&quot;" if u.attrq == '"' else "&#39;")
    if u.lang in ("py", "js", "php") and u.q:
        if len(u.q) == 1:
            if u.q != "`" and not (u.lang == "php"):
                s = s.replace("\n", "\\n")
            out, bs = [], 0
            for ch in s:
                if ch == u.q and bs % 2 == 0:
                    out.append("\\")
                out.append(ch)
                bs = bs + 1 if ch == "\\" else 0
            s = "".join(out)
        else:
            out, bs = [], 0
            for ch in s:
                if ch == u.q[0] and bs % 2 == 0:
                    out.append("\\")
                out.append(ch)
                bs = bs + 1 if ch == "\\" else 0
            s = "".join(out)
    return s


def check_code(path: str, text: str) -> str | None:
    suf = Path(path).suffix.lower()
    if suf == ".py":
        try:
            compile(text, path, "exec")
        except SyntaxError as e:
            return f"Python не компілюється: {e}"
    elif suf in (".js", ".mjs"):
        esm = suf == ".mjs" or re.search(r"^\s*(import|export)\b", text, re.M)
        r = subprocess.run(["node", "--check", "--input-type=" + ("module" if esm else "commonjs")],
                           input=text, capture_output=True, text=True)
        if r.returncode:
            msg = [x for x in r.stderr.splitlines() if "Error" in x] or ["помилка синтаксису"]
            return "node --check: " + msg[0].strip()
    return None


def apply(edits_path: Path, meta_path: Path, write: bool) -> int:
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    by_id = {u["id"]: u for u in meta["units"]}
    edits = json.loads(edits_path.read_text(encoding="utf-8"))
    todo, errors = defaultdict(list), []
    for uid, new in edits.items():
        if new is None or not str(new).strip():
            continue
        new = str(new).strip()
        m = by_id.get(uid)
        if not m:
            errors.append(f"{uid}: такого ID немає у вивантаженні {meta.get('generated')}")
            continue
        if m.get("removed"):
            errors.append(f"{uid} ({m['file']}:{m['line']}): цього тексту в коді більше немає — правка не потрібна "
                          f"або її треба внести в новий рядок таблиці")
            continue
        if new == m["raw"]:
            continue
        todo[m["file"]].append((m, new))
    changed = 0
    for path, items in todo.items():
        f = ROOT / path
        text = read(f)
        mine = [m for m in by_id.values() if m["file"] == path and not m.get("removed")]
        current = match(mine, units_of(path, text))
        reps = []
        for m, new in items:
            u = current.get(m["id"])
            if not u:
                errors.append(f"{m['id']} ({path}:{m['line']}): у коді цей текст уже інший — вивантажте заново")
                continue
            if tags(new) != tags(u.raw):
                errors.append(f"{m['id']} ({path}:{u.line}): HTML-теги мають лишитися ті самі й у тому ж порядку: "
                              f"{' '.join(tags(u.raw)) or '(тегів немає)'}")
                continue
            if Counter(placeholders(new, u)) != Counter(placeholders(u.raw, u)):
                errors.append(f"{m['id']} ({path}:{u.line}): вставки мають лишитися ті самі: "
                              f"{' '.join(placeholders(u.raw, u)) or '(вставок немає)'}")
                continue
            reps.append((u, escape(new, u), m["id"]))
        if not reps:
            continue
        out = text
        for u, val, _ in sorted(reps, key=lambda r: -r[0].start):
            out = out[:u.start] + val + out[u.end:]
        err = check_code(path, out)
        if err:
            errors.append(f"{path}: після правок {err} — файл не змінено ({', '.join(r[2] for r in reps)})")
            continue
        after = {(x.start, x.raw) for x in units_of(path, out)}
        shift, moved = 0, []
        for u, val, uid in sorted(reps, key=lambda r: r[0].start):
            if (u.start + shift, val) not in after:
                moved.append(uid)
            shift += len(val) - (u.end - u.start)
        if moved:
            print(f"  ? {path}: {', '.join(moved)} — текст змінив межі (новий тег чи вставка?), перевірте вручну")
        if write:
            f.write_text(out, encoding="utf-8", newline="")
        changed += len(reps)
        print(f"  {'✓' if write else '·'} {path}: {len(reps)}")
    for e in errors:
        print("  ✗ " + e)
    print(f"{'Записано' if write else 'Готово до запису'}: {changed}; помилок: {len(errors)}")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", default=str(ROOT / "_texts"))
    e.add_argument("--update", action="store_true", help="оновити наявне вивантаження, зберігши ID (нові — у new.json)")
    for name in ("check", "apply"):
        s = sub.add_parser(name)
        s.add_argument("edits")
        s.add_argument("--meta", default=str(ROOT / "_texts" / "texts.json"))
    a = ap.parse_args()
    if a.cmd == "export":
        export(Path(a.out), update=a.update)
        return 0
    return apply(Path(a.edits), Path(a.meta), write=(a.cmd == "apply"))


if __name__ == "__main__":
    sys.exit(main())
