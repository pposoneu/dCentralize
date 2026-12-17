"""Живі дані вікі ППОС ОНЕУ → згенеровані блоки в нотатках Obsidian.

Нотатка містить маркери (у режимі читання Obsidian їх не видно):

    %% ppos:finance %%
    …згенерований Markdown…
    %% /ppos:finance %%

`apply(vault, live)` переписує вміст між маркерами з `live.json` (його пише wiki-sync).
У HTML-версії ці блоки замінюються інтерактивними віджетами (build.py → app.js), тому тут —
простий, читабельний у Obsidian Markdown: таблиці, виноски, вбудовані фото.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime
from pathlib import Path

BLOCK_RE = re.compile(r"%% ppos:([\w-]+)((?:\s+[\w-]+=\"[^\"]*\")*)\s*%%\n(.*?)%% /ppos:\1 %%", re.S)
ARG_RE = re.compile(r'([\w-]+)="([^"]*)"')

UNITS = {
    "director": "Голова ППОС ОНЕУ", "pk": "Профспілковий комітет", "kmz": "Комісія масових заходів",
    "kmk": "Комісія масових комунікацій", "kzps": "Комісія захисту прав студентів", "fek": "Фінансово-економічна комісія",
    "rk": "Ревізійна комісія", "zhpk": "Житлово-побутова комісія", "yurk": "Юридична комісія",
    "feup": "Профбюро ФЕУП", "fme": "Профбюро ФМЕ", "fmoit": "Профбюро ФМОІТ", "ffbs": "Профбюро ФФБС",
}
FACULTY = {"feup": "ФЕУП", "fme": "ФМЕ", "fmoit": "ФМОІТ", "ffbs": "ФФБС"}
FACULTY_FULL = {
    "feup": "факультет економіки і управління підприємництвом",
    "fme": "факультет міжнародної економіки",
    "fmoit": "факультет менеджменту, обліку та інформаційних технологій",
    "ffbs": "факультет фінансів та банківської справи",
}
MONTHS_GEN = ["", "січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня",
              "листопада", "грудня"]


def dmy(s: str | None) -> str:
    if not s:
        return ""
    s = str(s)
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)}" if m else s


def uah(v) -> str:
    if v is None:
        return "—"
    s = f"{float(v):,.2f}".replace(",", " ").replace(".", ",")
    return f"{s} ₴"


def pct(v) -> str:
    return "—" if v is None else f"{v:.0f} %".replace(".", ",")


def esc_md(s: str) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def load(vault: Path) -> dict:
    p = vault / ".ppos" / "live.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def photo_md(p: dict, width: int = 120, table: bool = False) -> str:
    sep = "\\|" if table else "|"          # у таблицях Obsidian «|» треба екранувати
    if p.get("photo"):
        return f"![[{Path(p['photo']).name}{sep}{width}]]"
    if p.get("photo_url"):
        return f"![{esc_md(p.get('display') or p.get('name'))}{sep}{width}]({p['photo_url']})"
    return ""


def term_text(p: dict) -> str:
    t = p.get("term") or {}
    if t.get("from") or t.get("to"):
        s = (f"з {dmy(t.get('from'))} " if t.get("from") else "") + (f"до {dmy(t.get('to'))}" if t.get("to") else "")
        return s.strip() + (f" ({t['source']})" if t.get("source") else "")
    return "уточнюється (за протоколом)"


def people_of(live: dict, unit: str) -> list[dict]:
    return [p for p in live.get("people") or [] if unit in (p.get("units") or [])]


# ------------------------------------------------------------------ блоки
def blk_director(live: dict, args: dict) -> str:
    org = live.get("org") or {}
    d = next((p for p in live.get("people") or [] if "director" in (p.get("units") or [])), {})
    name = org.get("director") or d.get("display") or "—"
    name_h = name.title() if name.isupper() else name
    since = org.get("director_since")
    out = [f"> [!person] {display_name(name_h)}"]
    ph = photo_md(d, 140)
    if ph:
        out.append(f"> {ph}")
    out.append(f"> **Голова ППОС ОНЕУ**{f' з {since}' if since else ''}.")
    return "\n".join(out) + "\n"


def display_name(n: str) -> str:
    """«Сушков Іван Олегович» → «Іван Сушков»; «Іван СУШКОВ» → «Іван Сушков»."""
    parts = [x for x in re.split(r"\s+", (n or "").strip()) if x]
    if not parts:
        return ""
    cap = lambda w: "-".join(x[:1].upper() + x[1:].lower() for x in w.split("-"))  # noqa: E731
    if len(parts) >= 3 and re.search(r"(ович|евич|івна|ївна|овна|евна|ич)$", parts[2].lower()):
        return f"{cap(parts[1])} {cap(parts[0])}"
    if len(parts) == 2 and parts[1].isupper() and not parts[0].isupper():
        return f"{cap(parts[0])} {cap(parts[1])}"
    if len(parts) == 2 and parts[0].isupper():
        return f"{cap(parts[1])} {cap(parts[0])}"
    return " ".join(cap(x) for x in parts)


def blk_members(live: dict, args: dict) -> str:
    m = live.get("members") or {}
    if m.get("count"):
        s = f"> [!members] 👥 {m['count']} членів Профспілки\n> Станом на {dmy(m.get('as_of'))}."
        if m.get("by_bureau"):
            s += "\n> " + " · ".join(f"{esc_md(b.get('code') or b.get('bureau'))}: {b['count']}" for b in m["by_bureau"])
        return s + "\n"
    return "> [!members] 👥 Кількість членів\n> Даних поки немає.\n"


def _news_line(n: dict) -> str:
    when = dmy((n.get("date") or "")[:10])
    return f"[{esc_md(n.get('title') or 'Допис')}]({n.get('link')}) · {when}"


def blk_news_latest(live: dict, args: dict) -> str:
    news = live.get("news") or []
    if not news:
        return "> [!news] Новини\n> Останні дописи – у Telegram-каналі [t.me/pposoneu](https://t.me/pposoneu).\n"
    n = news[0]
    out = [f"> [!news] {esc_md(n.get('title') or 'Останній допис')}"]
    if n.get("photo"):
        out.append(f"> ![[{Path(n['photo']).name}|420]]")
    if n.get("text"):
        out.append("> " + esc_md(n["text"][:260]) + ("…" if len(n["text"]) > 260 else ""))
    out.append(f"> [Читати в Telegram]({n.get('link')}) · {dmy((n.get('date') or '')[:10])} · [[Новини|усі новини]]")
    return "\n".join(out) + "\n"


def blk_news_feed(live: dict, args: dict) -> str:
    news = live.get("news") or []
    if not news:
        return "Дописів поки немає – дивіться [t.me/pposoneu](https://t.me/pposoneu).\n"
    out = []
    for n in news[: int(args.get("limit") or 12)]:
        out.append(f"### {esc_md(n.get('title') or 'Допис')}")
        if n.get("photo"):
            out.append(f"![[{Path(n['photo']).name}|420]]")
        if n.get("text"):
            out.append(esc_md(n["text"][:400]) + ("…" if len(n["text"]) > 400 else ""))
        out.append(f"[Читати в Telegram]({n.get('link')}) · {dmy((n.get('date') or '')[:10])}")
        out.append("")
    return "\n".join(out) + "\n"


def _status_kosht(p: dict) -> str:
    k = p.get("kosht")
    if not k:
        return "кошторису немає"
    return f"Кошторис: **{'затверджено' if k.get('approved') else 'проєкт, не затверджено'}** ({k.get('status_label', '')})"


def _period_table(p: dict, side: str = "expense") -> list[str]:
    rows = [r for r in p.get("rows") or [] if r["side"] == side]
    if not rows:
        return ["*Операцій за статтями немає.*", ""]
    out = ["| Стаття | Кошторис | Факт | Виконання |", "|---|---:|---:|---:|"]
    for r in rows:
        flag = " ⚠" if r.get("over") else ""
        out.append(f"| {esc_md((r['code'] + ' ') if r.get('code') else '')}{esc_md(r['title'])} | {uah(r.get('plan'))} | "
                   f"{uah(r.get('fact'))} | {pct(r.get('pct'))}{flag} |")
    tot = p.get(side) or {}
    out.append(f"| **Разом** | **{uah(tot.get('plan'))}** | **{uah(tot.get('fact'))}** | "
               f"**{pct(round(tot['fact'] / tot['plan'] * 100, 1) if tot.get('plan') else None)}** |")
    out.append("")
    return out


def _period_md(p: dict, level: str = "###") -> list[str]:
    st = {"current": "поточний (дані наростаючим підсумком)", "closed": "завершений", "future": "майбутній"}.get(p.get("status"), "")
    out = [f"{level} {p['label']} – {p.get('semester', '')}".rstrip(" –"), "",
           f"{dmy(p.get('start'))} – {dmy(p.get('end'))} · {st}. {_status_kosht(p)}."
           + (f" Звіт: {p['zvit']['status_label']}." if p.get("zvit") else ""), ""]
    exp, inc = p.get("expense") or {}, p.get("income") or {}
    out.append(f"**Витрати:** {uah(exp.get('fact'))} з {uah(exp.get('plan'))} за кошторисом · **надходження:** {uah(inc.get('fact'))}"
               f" · **залишок:** {uah(p.get('opening'))} → {uah(p.get('closing'))}"
               + (f" · на статутну діяльність (для членів) – {pct(p.get('program_share'))} витрат" if p.get("program_share") is not None else ""))
    out.append("")
    out += _period_table(p, "expense")
    return out


def blk_finance(live: dict, args: dict) -> str:
    f = live.get("finance")
    if not f or not f.get("periods"):
        return "*Даних поки немає.*\n"
    cur = next((p for p in f["periods"] if p["period"] == f.get("current")), f["periods"][0])
    out = _period_md(cur, "###")
    inc = [r for r in cur.get("rows") or [] if r["side"] == "income"]
    if inc:
        out += ["#### Надходження за статтями", ""] + _period_table(cur, "income")
    out.append(f"*Станом на {dmy(cur.get('as_of'))}.*")
    return "\n".join(out) + "\n"


def blk_finance_archive(live: dict, args: dict) -> str:
    f = live.get("finance")
    if not f or not f.get("periods"):
        return "*Даних поки немає.*\n"
    past = [p for p in f["periods"] if p["period"] != f.get("current")]
    if not past:
        return "*Завершених звітних періодів ще немає.*\n"
    out = ["| Звітний період | Кошторис | Витрати: факт / план | Виконання | Надходження |", "|---|---|---:|---:|---:|"]
    for p in past:
        exp = p.get("expense") or {}
        k = p.get("kosht")
        out.append(f"| [[#{p['label']} – {p.get('semester', '')}\\|{p['label']}]] | {'затверджено' if k and k.get('approved') else ('проєкт' if k else 'немає')} | "
                   f"{uah(exp.get('fact'))} / {uah(exp.get('plan'))} | {pct(round(exp['fact'] / exp['plan'] * 100, 1) if exp.get('plan') else None)} | "
                   f"{uah((p.get('income') or {}).get('fact'))} |")
    out.append("")
    for p in past:
        out += _period_md(p, "##")
    return "\n".join(out) + "\n"


def blk_finance_monthly(live: dict, args: dict) -> str:
    """Витрати за статтями кошторису по завершених місяцях; текст пише локальний ШІ VNESOK (лише числа з даних),
    поки тексту немає — перелік статей."""
    months = live.get("finance_monthly") or []
    if not months:
        return "*Даних поки немає.*\n"
    out = []
    for m in months:
        title = (m.get("label") or m.get("month") or "")
        out.append(f"### {title[:1].upper() + title[1:]} – {uah(m.get('total'))}")
        out.append("")
        if m.get("text"):
            for line in str(m["text"]).splitlines():
                if line.strip():
                    out += [esc_md(line.strip()), ""]          # окремі абзаци — і в Obsidian, і в HTML
        elif m.get("categories"):
            out += [f"- {esc_md(c['name'])} – {uah(c.get('amount'))}" for c in m["categories"]]
        else:
            out.append("*Витрат за статтями не було.*")
        out.append("")
    return "\n".join(out) + "\n"


def blk_people(live: dict, args: dict) -> str:
    unit = args.get("unit") or "pk"
    ppl = people_of(live, unit)
    staff = [s for s in live.get("staff") or [] if FACULTY.get(unit) and FACULTY[unit] in (s.get("code") or s.get("bureau") or "")]
    out = []
    if ppl:
        out += ["| Фото | Ім’я | Посада | Факультет, група | Строк повноважень |", "|---|---|---|---|---|"]
        for p in ppl:
            fac = ", ".join(x for x in (p.get("faculty"), p.get("group")) if x) or "—"
            words = (p.get("name") or "").split()
            full = " ".join(w[:1].upper() + w[1:].lower() for w in words) if len(words) >= 3 else ""
            out.append(f"| {photo_md(p, 90, table=True)} | **{esc_md(p.get('display'))}**{'<br>' + esc_md(full) if full else ''} | {esc_md(p.get('position'))} | "
                       f"{esc_md(fac)} | {esc_md(term_text(p))} |")
        out.append("")
    if staff:
        out += ["**Посади профбюро:**", ""]
        out += [f"- {esc_md(s['position'])}: {esc_md(s.get('holder') or 'вакансія')}" for s in staff]
        out.append("")
    if not ppl and not staff:
        out.append("*Посаду не заповнено.*\n")
    return "\n".join(out) + "\n"


def doc_status_callout(d: dict | None, kind_short: str) -> str:
    if not d:
        return "> [!docstatus] Чинної редакції немає\n> Нижче – текст проєкту.\n"
    cur = d.get("current")
    if not cur:
        last = (d.get("history") or [None])[0]
        if last:
            return (f"> [!docstatus] Втратив чинність\n> {esc_md(kind_short)} втратило чинність з {dmy(last.get('obsolete_on'))}: "
                    f"{esc_md(last.get('obsolete_reason') or '')}.\n")
        return "> [!docstatus] Чинної редакції немає\n> Нижче – текст проєкту.\n"
    out = [f"> [!docstatus] Чинна редакція", f"> Затверджено: **{esc_md(cur.get('approved_by'))}**"
           + (f", діє з {dmy(cur.get('effective_from') or cur.get('approved_on'))}" if cur.get("approved_on") else "") + "."]
    if cur.get("local_file"):
        out.append(f"> Файл чинної редакції: [[{Path(cur['local_file']).name}]]")
    if d.get("text_outdated"):
        out.append("> ⚠ Текст нижче наведено за попередньою редакцією – чинний текст у файлі.")
    hist = d.get("history") or []
    if hist:
        out.append("> Попередні редакції: " + "; ".join(f"{esc_md(h.get('approved_by') or h.get('title'))} – втратила чинність "
                                                      f"{dmy(h.get('obsolete_on'))}" for h in hist[:4]) + ".")
    return "\n".join(out) + "\n"


def blk_doc_status(live: dict, args: dict) -> str:
    key = args.get("key")
    docs = {d["key"]: d for d in live.get("documents") or []}
    if live.get("documents") is None:
        return "> [!docstatus] Чинної редакції немає\n> Нижче – текст проєкту.\n"
    d = docs.get(key)
    return doc_status_callout(d, (d or {}).get("short") or args.get("short") or "Документ")


def blk_maindocs(live: dict, args: dict) -> str:
    docs = live.get("documents")
    if docs is None:
        return ("\n".join(f"- [[{n}]]" for n in ("Положення про ППОС ОНЕУ", "Положення про КМЗ", "Положення про КЗПС",
                                                   "Положення про виплати", "Інструкція з діловодства", "Статут ППОНУ (витяг)")) + "\n")
    out = ["| Документ | Статус | Затверджено | Діє з | Попередні редакції |", "|---|---|---|---|---:|"]
    for d in docs:
        cur = d.get("current")
        name = f"[[{d['note']}\\|{esc_md(d['short'])}]]" if d.get("note") else esc_md(d["short"])
        status = "✅ чинна" if cur else ("⛔ втратив чинність" if d.get("history") else "— не затверджено")
        out.append(f"| {name} | {status} | {esc_md((cur or {}).get('approved_by') or '—')} | "
                   f"{dmy((cur or {}).get('effective_from') or (cur or {}).get('approved_on')) or '—'} | {len(d.get('history') or [])} |")
    return "\n".join(out) + "\n"


def blk_nav(live: dict, args: dict) -> str:
    return ("- **ППОС ОНЕУ:** [[Що таке профспілка]] · [[Структура ППОС ОНЕУ]] · [[Терміни легітимності]] · [[Новини]]\n"
            "- **Документи:** [[Основні документи]] · [[Положення про ППОС ОНЕУ]] · [[Інструкція з діловодства]] · [[Бланки ППОС ОНЕУ]] · [[Статут ППОНУ (витяг)]]\n"
            "- **Органи:** [[Профспілкова конференція]] · [[Профспілковий комітет]] · [[Голова ППОС ОНЕУ]] · [[Профспілкові бюро факультетів]] · [[Склад профспілкового комітету]]\n"
            "- **Комісії:** [[Комісія масових заходів|КМЗ]] · [[Комісія масових комунікацій|КМК]] · [[Комісія захисту прав студентів|КЗПС]] · [[Фінансово-економічна комісія|ФЕК]] · [[Ревізійна комісія|Ревізійна]]\n"
            "- **Фінанси:** [[Фінанси Профспілки]] · [[Архів фінансів]]\n")


BLOCKS = {"director": blk_director, "members": blk_members, "news-latest": blk_news_latest, "news-feed": blk_news_feed,
          "finance": blk_finance, "finance-archive": blk_finance_archive, "finance-monthly": blk_finance_monthly, "people": blk_people, "maindocs": blk_maindocs,
          "doc-status": blk_doc_status, "nav": blk_nav}


def render_note(text: str, live: dict) -> str:
    def repl(m: re.Match) -> str:
        name, argstr = m.group(1), m.group(2) or ""
        fn = BLOCKS.get(name)
        if not fn:
            return m.group(0)
        args = dict(ARG_RE.findall(argstr))
        return f"%% ppos:{name}{argstr} %%\n{fn(live, args)}%% /ppos:{name} %%"
    return BLOCK_RE.sub(repl, text)


def apply(vault: Path, live: dict | None = None) -> list[str]:
    """Переписує згенеровані блоки у всіх нотатках; повертає змінені шляхи."""
    live = live if live is not None else load(vault)
    changed = []
    for p in sorted((vault / "Вікі").rglob("*.md")):
        s = p.read_text(encoding="utf-8")
        if "%% ppos:" not in s:
            continue
        n = render_note(s, live)
        if n != s:
            p.write_text(n, encoding="utf-8")
            changed.append(str(p.relative_to(vault)))
    return changed


if __name__ == "__main__":
    import sys
    v = Path(sys.argv[1] if len(sys.argv) > 1 else "vault")
    for c in apply(v):
        print("оновлено:", c)
