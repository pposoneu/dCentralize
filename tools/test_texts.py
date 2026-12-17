"""Тести tools/texts.py: тексти знаходяться, перевірки спрацьовують, запис дає коректний код."""
import texts as T

PY = '''import logging
log = logging.getLogger(__name__)


def greet(name):
    """Опис функції — не вивантажується."""
    log.info("службове повідомлення")
    return f"Вітаємо, {name}! Ви в <b>ППОС ОНЕУ</b>."
'''
JS = "const html = `<div class=\"card\"><h3>Права доступу</h3><p>Власник: ${esc(x.name)}</p></div>`;\n" \
     "if (s === 'Готово') toast('Збережено');\n"
TSV = "Save\tЗберегти\nCancel\t Скасувати \n"


def by_raw(units):
    return {u.raw: u for u in units}


def test_python_units_and_kinds():
    us = by_raw(T.units_of("m/a.py", PY))
    assert "Опис функції — не вивантажується." not in us
    assert us["службове повідомлення"].kind.startswith("Службове")
    assert "Вітаємо, {name}! Ви в <b>ППОС ОНЕУ</b>." in us


def test_js_template_split_by_block_tags_and_key_flag():
    us = by_raw(T.units_of("m/a.js", JS))
    assert "Права доступу" in us and "Власник: ${esc(x.name)}" in us
    assert "ключ" in us["Готово"].flags
    assert "Збережено" in us


def test_tsv_keeps_outer_spaces():
    us = by_raw(T.units_of("m/a.tsv", TSV))
    u = us["Скасувати"]
    assert TSV[u.start - 1] == " " and TSV[u.end] == " "


def test_checks_and_escaping():
    u = by_raw(T.units_of("m/a.py", PY))["Вітаємо, {name}! Ви в <b>ППОС ОНЕУ</b>."]
    assert T.placeholders("Привіт, {name}", u) == ["{name}"]
    assert T.tags("Ви в <b>ППОС</b>") == ["<b>", "</b>"]
    new = 'Раді бачити, {name}! "ППОС" — це <b>ми</b>.'
    out = PY[:u.start] + T.escape(new, u) + PY[u.end:]
    assert T.check_code("m/a.py", out) is None
    ns = {}
    exec(compile(out, "a.py", "exec"), ns)
    assert ns["greet"]("Іван") == 'Раді бачити, Іван! "ППОС" — це <b>ми</b>.'


def test_match_keeps_ids_when_code_above_changes():
    old_text = 'a = "Перший"\nb = "Другий"\nc = "Перший"\n'
    new_text = 'z = "Новий рядок"\na = "Перший"\nb = "Другий"\nc = "Перший"\nd = "Перший"\n'
    old = [dict(T.asdict(u), id=f"X-{i}") for i, u in enumerate(T.units_of("m/a.py", old_text))]
    new = T.units_of("m/a.py", new_text)
    m = T.match(old, new)
    assert m["X-0"].raw == "Перший" and m["X-0"].line == 2 and m["X-2"].line == 4
    assert m["X-1"].raw == "Другий" and len(m) == 3
