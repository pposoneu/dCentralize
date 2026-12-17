#!/usr/bin/env python3
"""SPILKA · ППОС ОНЕУ — накладання змін на бекенд Paperless-ngx у Docker-образі.

    python3 install_overlay.py /usr/src/paperless/src

* маршрут /corp/ (проксі до рушія SPILKA і публічна сторінка підписанта) у paperless/urls.py;
* оформлення SPILKA у index.html (стилі, шрифти, скрипт сторінок, логотип завантаження)
  і на сторінці входу (paperless-ngx/base.html);
* значок вкладки (favicon).
Кожна заміна перевіряється: якщо розмітку оригіналу змінено, збірка зупиняється з
«[corp-overlay] ПОМИЛКА» замість тихого пропуску.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else "/usr/src/paperless/src")
MARK = "SPILKA-overlay"


def fail(msg: str) -> None:
    print(f"[corp-overlay] ПОМИЛКА: {msg}", file=sys.stderr)
    sys.exit(1)


def edit(rel: str, fn) -> None:
    f = SRC / rel
    if not f.exists():
        fail(f"немає файлу {rel}")
    before = f.read_text(encoding="utf-8")
    if MARK in before:
        print(f"[corp-overlay] {rel}: уже застосовано")
        return
    after = fn(before)
    if after == before or MARK not in after:
        fail(f"файл {rel} не змінено")
    f.write_text(after, encoding="utf-8")
    print(f"[corp-overlay] {rel}: OK")


def sub_once(pattern: str, repl, s: str, what: str, flags=re.S) -> str:
    new, n = re.subn(pattern, repl, s, count=1, flags=flags)
    if n != 1:
        fail(f"не знайдено місце для «{what}»")
    return new


# 1. Маршрути
def urls(s: str) -> str:
    return sub_once(
        r'(\n(\s*)re_path\(r"\^share/)',
        lambda m: f'\n{m.group(2)}# {MARK}: SPILKA — проксі до рушія та сторінка підписанта\n'
                  f'{m.group(2)}re_path(r"^corp/", include("corp.urls")),{m.group(1)}',
        s, "маршрут /corp/",
    )


CSS = (
    "\t<!-- {mark}: оформлення SPILKA -->\n"
    "\t<link rel=\"stylesheet\" href=\"{{% static 'corp/lib/bootstrap-icons/bootstrap-icons.min.css' %}}\">\n"
    "\t<link rel=\"stylesheet\" href=\"{{% static 'corp/fonts/ppos-fonts.css' %}}\">\n"
    "\t<link rel=\"stylesheet\" href=\"{{% static 'corp/theme/spilka.css' %}}\">\n"
    "\t<link rel=\"stylesheet\" href=\"{{% static 'corp/corp.css' %}}\">\n"
).format(mark=MARK)


# 2. Головна сторінка застосунку
def index(s: str) -> str:
    s = sub_once(r'<html lang="en"', '<html lang="uk"', s, "мова сторінки")
    s = sub_once(r"<title>Paperless-ngx</title>", "<title>SPILKA · ППОС ОНЕУ</title>", s, "заголовок")
    s = sub_once(r'<link rel="icon" type="image/x-icon" href="favicon.ico">',
                 "<link rel=\"icon\" type=\"image/png\" href=\"{% static 'corp/theme/favicon.png' %}\">", s, "значок")
    s = sub_once(r'(<link rel="stylesheet" href="\{% static styles_css %\}">\n)', lambda m: m.group(1) + CSS, s, "стилі")
    s = sub_once(
        r'\{% include "paperless-ngx/snippets/svg_logo.html"[^%]*%\}\s*<h6 class="m-auto">\{% translate "Paperless-ngx is loading..." %\}</h6>',
        "<img src=\"{% static 'corp/theme/spilka-logo.png' %}\" alt=\"\" style=\"height:6em\" class=\"mb-2\">\n"
        "\t\t\t\t<h6 class=\"m-auto\">SPILKA завантажується…</h6>",
        s, "екран завантаження",
    )
    s = sub_once(r'(\s*<script src="\{% static polyfills_js %\}" type="module"></script>)',
                 lambda m: "\n\t<script src=\"{% static 'corp/corp.js' %}\" defer></script>" + m.group(1), s, "скрипт сторінок")
    return s


# 3. Сторінка входу
def login(s: str) -> str:
    s = sub_once(r'(<link href="\{% static \'base.css\' %\}" rel="stylesheet">\n)',
                 lambda m: m.group(1)
                 + f"        <!-- {MARK} -->\n"
                 + "        <link href=\"{% static 'corp/fonts/ppos-fonts.css' %}\" rel=\"stylesheet\">\n"
                 + "        <link href=\"{% static 'corp/theme/spilka.css' %}\" rel=\"stylesheet\">\n"
                 + "        <link rel=\"icon\" type=\"image/png\" href=\"{% static 'corp/theme/favicon.png' %}\">\n",
                 s, "стилі входу")
    s = sub_once(
        r"\{% if not APP_LOGO and not APP_TITLE %\}.*?\{% endif %\}\s*\{% endif %\}(\s*\{% for message in messages %\})",
        lambda m: "<div class=\"corp-login-brand\"><img src=\"{% static 'corp/theme/spilka-logo.png' %}\" alt=\"\">"
                  "<span class=\"brand-text\">SPILKA</span></div>\n"
                  "                <div class=\"corp-login-sub\">Діловодство ППОС ОНЕУ</div>" + m.group(1),
        s, "логотип входу",
    )
    return s


# 4. Український переклад бекенду (сторінки входу, повідомлення API, назви завдань і значків)
def po_uk(po_path: Path, tsv_path: Path) -> None:
    if MARK in po_path.read_text(encoding="utf-8"):
        print("[corp-overlay] django.po (uk_UA): уже застосовано")
        return
    table = {}
    for line in tsv_path.read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            mid, tr = line.split("\t", 1)
            table[mid] = tr
    text = po_path.read_text(encoding="utf-8")
    blocks = text.split("\n\n")
    done = 0
    for i, b in enumerate(blocks):
        m = re.search(r'^msgid ((?:".*"\n)+)msgstr ((?:".*"(?:\n|$))+)', b, re.M)
        if not m:
            continue
        mid = "".join(re.findall(r'"(.*)"', m.group(1)))
        msgstr = "".join(re.findall(r'"(.*)"', m.group(2)))
        new = table.get(mid) if mid and not msgstr else None
        if new is None:
            new = msgstr.replace("Paperless-ngx", "SPILKA") if "Paperless-ngx" in msgstr else None
        if new is None:
            continue
        blocks[i] = b[:m.start(2)] + '"' + new + '"' + ("\n" if m.group(2).endswith("\n") else "") + b[m.end(2):]
        blocks[i] = blocks[i].replace("#, fuzzy\n", "")
        done += 1
    out = "\n\n".join(blocks)
    out = out.replace("msgid \"\"\nmsgstr \"\"\n", f"# {MARK}: доповнено перекладом SPILKA\nmsgid \"\"\nmsgstr \"\"\n", 1)
    if MARK not in out:
        fail("не вдалося позначити django.po")
    po_path.write_text(out, encoding="utf-8")
    print(f"[corp-overlay] django.po (uk_UA): оновлено рядків {done}")


def main() -> None:
    if not (SRC / "manage.py").exists():
        fail(f"{SRC} — не каталог src Paperless-ngx")
    corp = SRC / "corp"
    if not (corp / "urls.py").exists():
        fail("застосунок corp не скопійовано в src (COPY paperless/corp → src/corp)")
    edit("paperless/urls.py", urls)
    edit("documents/templates/index.html", index)
    edit("documents/templates/paperless-ngx/base.html", login)
    fav = SRC / "paperless/static/paperless/img/favicon.ico"
    if fav.parent.exists():
        shutil.copyfile(SRC / "corp/static/corp/theme/favicon.ico", fav)
        print("[corp-overlay] favicon.ico: OK")
    po = SRC / "locale/uk_UA/LC_MESSAGES/django.po"
    tsv = Path(__file__).resolve().parent / "i18n/django_uk_UA.tsv"
    if po.exists() and tsv.exists():
        po_uk(po, tsv)
    else:
        fail(f"немає {po} або {tsv}")
    print("[corp-overlay] бекенд підготовлено")


if __name__ == "__main__":
    main()
