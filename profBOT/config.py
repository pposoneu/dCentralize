# config.py
# ==========================================
# НАЛАШТУВАННЯ profBOT
# Усе, чим бойовий бот відрізняється від тестового, задається у файлі .env
# (бойовий) або .env.test (тестовий). У коді немає жодного токена, ID чату
# чи таблиці.
#
# Який файл читати:
#   python ONEU_Profsouz_Bot.py --env .env.test
#   або змінна оточення PROFBOT_ENV_FILE=.env.test
#   (без параметрів читається .env)
# ==========================================

import os
import sys
from pathlib import Path
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent


def _pick_env_file() -> Path:
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == "--env" and i + 1 < len(argv):
            return Path(argv[i + 1])
        if arg.startswith("--env="):
            return Path(arg.split("=", 1)[1])
    return Path(os.environ.get("PROFBOT_ENV_FILE", ".env"))


def _load_env_file(path: Path) -> bool:
    """Мінімальний читач .env: KEY=VALUE, коментарі #, лапки знімаються.
    Значення, вже задані в оточенні (наприклад, Docker), не перезаписуються."""
    if not path.is_absolute():
        path = BASE_DIR / path
    if not path.exists():
        return False
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)
    return True


ENV_FILE = _pick_env_file()
ENV_FILE_LOADED = _load_env_file(ENV_FILE)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    raw = env(name, "")
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "on", "так")


def env_int(name: str, default: int) -> int:
    raw = env(name, "")
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def env_ids(name: str) -> set[int]:
    out = set()
    for part in env(name, "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def env_map(name: str, default: dict[str, str]) -> dict[str, str]:
    """Формат: КЛЮЧ:значення,КЛЮЧ2:значення2"""
    raw = env(name, "")
    if not raw:
        return dict(default)
    out = {}
    for part in raw.split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


# ------------------------------------------
# Режим
# ------------------------------------------
MODE = env("PROFBOT_MODE", "test").lower()          # test | prod
IS_TEST = MODE != "prod"

BOT_TOKEN = env("BOT_TOKEN")

# Дані (SQLite, кеш file_id, ключ шифрування) — окремо для кожного режиму
DATA_DIR = Path(env("PROFBOT_DATA_DIR", "data/test" if IS_TEST else "data/prod"))
if not DATA_DIR.is_absolute():
    DATA_DIR = BASE_DIR / DATA_DIR

# ------------------------------------------
# Чати й адміністратори
# Службові чати призначає Голова в SPILKA («Налаштування ППОС → Телеграм-бот → Чати бота»; chats.py забирає їх
# під час старту й кожні 5 хв). Значення з .env — запасні: діють, доки в SPILKA роль не призначено, і завжди —
# у тестовому режимі без SPILKA. config.ADMIN_CHAT_ID тощо повертають поточне значення (див. __getattr__ нижче).
# ------------------------------------------
def _env_chat(name: str) -> int:
    value = env(name, "")
    return int(value) if value.lstrip("-").isdigit() else 0


ENV_CHATS = {
    "admin": _env_chat("ADMIN_CHAT_ID"),            # заяви на вступ/вихід, комісії, службові повідомлення
    "aid": _env_chat("AID_CHAT_ID"),                # матеріальна допомога
    "complaints": _env_chat("COMPLAINTS_CHAT_ID"),  # скарги
    "attendance": _env_chat("ATTENDANCE_CHAT_ID"),  # відвідуваність клубів
    "dues": _env_chat("DUES_CHAT_ID"),              # повідомлення про внески (збої списань)
}
ENV_FACULTY_CHATS = {k: int(v) for k, v in env_map("FACULTY_CHATS", {}).items() if v.lstrip("-").isdigit()}
_SPILKA_CHATS: dict[str, int] = {}
_SPILKA_FACULTY: dict[str, int] = {}
_CHAT_ATTRS = {"ADMIN_CHAT_ID": "admin", "AID_CHAT_ID": "aid", "COMPLAINTS_CHAT_ID": "complaints",
               "ATTENDANCE_CHAT_ID": "attendance", "DUES_CHAT_ID": "dues"}


def chat_id(role: str) -> int:
    """Чат ролі: з SPILKA, інакше з .env; не задано — адмін-чат."""
    value = _SPILKA_CHATS.get(role) or ENV_CHATS.get(role) or 0
    if not value and role != "admin":
        return chat_id("admin")
    return value


def faculty_admin_chats() -> dict[str, int]:
    return {**ENV_FACULTY_CHATS, **_SPILKA_FACULTY}


def set_spilka_chats(roles: dict | None, faculty: dict | None) -> None:
    """Призначення з SPILKA (chats.py); порожні ролі — з .env."""
    global _SPILKA_CHATS, _SPILKA_FACULTY
    _SPILKA_CHATS = {k: int(v) for k, v in (roles or {}).items() if k in ENV_CHATS and v}
    _SPILKA_FACULTY = {k: int(v) for k, v in (faculty or {}).items() if v}


def __getattr__(name: str):
    if name in _CHAT_ATTRS:
        return chat_id(_CHAT_ATTRS[name])
    if name == "FACULTY_ADMIN_CHATS":
        return faculty_admin_chats()
    raise AttributeError(f"module 'config' has no attribute {name!r}")


FACULTIES = ["ФМЕ", "ФЕУП", "ФФБС", "ФМОІТ", "ЗФН"]
# Контакти профбюро (Telegram-нікнейми) — лише з .env (FACULTY_CONTACTS=ФМЕ:@нік,ФЕУП:@нік,…), не в коді:
# код публікується, а нікнейми — персональні дані. Без контакту бот пише «профбюро свого факультету».
FACULTY_CONTACTS = env_map("FACULTY_CONTACTS", {})
# Чати ППОС (група факультету й загальний чат): персональні посилання-заявки, бот схвалює лише членів
# (faculty_groups.py). Самі чати призначаються в адмін-чаті кнопками, тут — лише строк дії посилання (днів).
FACULTY_LINK_DAYS = max(1, int(env("FACULTY_LINK_DAYS", "7") or 7))
CHAT_CLEANUP_ENABLED = env_bool("CHAT_CLEANUP_ENABLED", True)   # щоденне прибирання особистих чатів (screens.py)
CHAT_CLEANUP_HOUR = min(23, max(0, env_int("CHAT_CLEANUP_HOUR", 5)))   # година за Києвом


def faculty_chat(faculty: str) -> int:
    return faculty_admin_chats().get(faculty) or chat_id("admin")


def all_admin_chats() -> set[int]:
    chats = {chat_id(r) for r in ENV_CHATS}
    chats.update(faculty_admin_chats().values())
    chats.discard(0)
    return chats


BOT_ADMIN_IDS = env_ids("BOT_ADMIN_IDS")
DOCUMENTS_ADMIN_IDS = env_ids("DOCUMENTS_ADMIN_IDS") or BOT_ADMIN_IDS
BROADCAST_ADMIN_IDS = env_ids("BROADCAST_ADMIN_IDS") or BOT_ADMIN_IDS

# ------------------------------------------
# Google Sheets (необов'язково; реєстр членів тепер у SPILKA)
# ------------------------------------------
SHEETS_ENABLED = env_bool("SHEETS_ENABLED", False)
GOOGLE_SHEET_ID = env("GOOGLE_SHEET_ID")
GOOGLE_CREDENTIALS_FILE = env("GOOGLE_CREDENTIALS_FILE", "credentials.json")

# ------------------------------------------
# SPILKA (реєстр членів, документи, комісії, клуби)
# ------------------------------------------
REGISTRY_BACKEND = env("REGISTRY_BACKEND", "local" if IS_TEST else "spilka")   # local | spilka
SPILKA_BOT_URL = env("SPILKA_BOT_URL", "http://docs-engine:8000")
PROFBOT_SECRET = env("PROFBOT_SECRET")
SPILKA_BOT_PUBKEY = env("SPILKA_BOT_PUBKEY")        # необов'язково: закріплений ключ (інакше — перший обмін)

# ------------------------------------------
# VNESOK (витрати за місяцями, внески члена)
# ------------------------------------------
FINANCE_BACKEND = env("FINANCE_BACKEND", "local" if IS_TEST else "vnesok")    # local | vnesok
VNESOK_BOT_URL = env("VNESOK_BOT_URL", "http://corp-engine:8000")
PROFBOT_PAY_SECRET = env("PROFBOT_PAY_SECRET")
VNESOK_BOT_PUBKEY = env("VNESOK_BOT_PUBKEY")
EXPENSES_MONTHS = env_int("EXPENSES_MONTHS", 6)

# ------------------------------------------
# monobank: регулярні платежі (підписка на внески)
# ------------------------------------------
MONO_TOKEN = env("MONO_TOKEN")
MONO_API_URL = env("MONO_API_URL", "https://api.monobank.ua")
DUES_MONTHLY_UAH = env_int("DUES_MONTHLY_UAH", 40)
DUES_INTERVAL = env("DUES_INTERVAL", "1m")
DUES_PURPOSE = env("DUES_PURPOSE", "Членський профспілковий внесок")
MONO_LINK_VALIDITY_S = env_int("MONO_LINK_VALIDITY_S", 24 * 3600)
MONO_POLL_MINUTES = env_int("MONO_POLL_MINUTES", 10)
MONO_WEBHOOK_BASE_URL = env("MONO_WEBHOOK_BASE_URL")   # публічна https-адреса; порожньо → лише опитування
MONO_WEBHOOK_LISTEN = env("MONO_WEBHOOK_LISTEN", "0.0.0.0:8085")
DUES_NOTIFY_CHARGES = env_bool("DUES_NOTIFY_CHARGES", True)

# Заява про відрахування внесків зі стипендії для бюджетників.
# Тепер усі сплачують підпискою, тому типово вимкнено (інакше подвійна сплата).
STIPEND_DEDUCTION_DOCS = env_bool("STIPEND_DEDUCTION_DOCS", False)

# ------------------------------------------
# ШІ-агент (Ollama dcentralized, OpenAI-сумісний API)
# ------------------------------------------
AI_ENABLED = env_bool("AI_ENABLED", bool(env("AI_BASE_URL")))
AI_BASE_URL = env("AI_BASE_URL", "http://ollama:11434/v1")
AI_MODEL = env("AI_MODEL", "gemma4:e2b-it-qat")
AI_TIMEOUT = env_int("AI_TIMEOUT", 600)
AI_REASONING_EFFORT = env("AI_REASONING_EFFORT", "none")   # «роздуми» Gemma 4: none — вимкнено, відповідь одразу

# ------------------------------------------
# Вікі
# ------------------------------------------
WIKI_BASE_URL = env("WIKI_BASE_URL", "https://wiki.pposoneu.org")
# Як з назви сторінки зробити адресу. {base} — WIKI_BASE_URL, {page} — назва (закодована)
WIKI_ROUTE = env("WIKI_ROUTE", "{base}/#/{page}")
WIKI_PAGE_HOME = env("WIKI_PAGE_HOME", "Головна")
WIKI_PAGE_WHAT_IS = env("WIKI_PAGE_WHAT_IS", "Що таке профспілка")
WIKI_PAGE_FINANCE = env("WIKI_PAGE_FINANCE", "Фінанси Профспілки")
WIKI_PAGE_PAYOUTS = env("WIKI_PAGE_PAYOUTS", "Положення про виплати")
WIKI_PAGE_KZPS = env("WIKI_PAGE_KZPS", "Комісія захисту прав студентів")
# Статичні посилання на сторінки комісій: скорочена назва підрозділу в SPILKA → сторінка вікі
# (назви нотаток PPOSwiki: vault/Вікі/Комісії/*.md)
WIKI_COMMISSION_PAGES = env_map("WIKI_COMMISSION_PAGES", {
    "КЗПС": "Комісія захисту прав студентів",
    "КМЗ": "Комісія масових заходів",
    "КМК": "Комісія масових комунікацій",
    "ФЕК": "Фінансово-економічна комісія",
    "Ревізійна": "Ревізійна комісія",
})


def wiki_url(page: str) -> str:
    return WIKI_ROUTE.format(base=WIKI_BASE_URL.rstrip("/"), page=quote(page, safe=""))


# ------------------------------------------
# Запобіжники: тестовий бот не повинен торкатися бойового
# ------------------------------------------
# Бойові ідентифікатори не зашиті в код (код публікується): їх беруть із бойового .env поруч (PROFBOT_PROD_ENV,
# типово .env) — токен бота, Google-таблиця, адмін-чати — плюс явні PROD_BOT_IDS / PROD_SHEET_IDS / PROD_CHAT_IDS.
_PROD_CHAT_KEYS = ("ADMIN_CHAT_ID", "AID_CHAT_ID", "COMPLAINTS_CHAT_ID", "DUES_CHAT_ID", "ATTENDANCE_CHAT_ID")


def _read_env_values(path: Path) -> dict[str, str]:
    if not path.is_absolute():
        path = BASE_DIR / path
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k.strip()] = v
    return out


def _prod_ids() -> tuple[set[int], set[str], set[int]]:
    # бойовий бот ППОС ОНЕУ (ID бота — публічний, не секрет): запобіжник діє, навіть коли в бойовому .env ще немає токена
    bots = env_ids("PROD_BOT_IDS") or {8914025013}
    sheets, chats = {s for s in env("PROD_SHEET_IDS", "").split(",") if s}, env_ids("PROD_CHAT_IDS")
    prod_path = Path(env("PROFBOT_PROD_ENV", ".env"))
    if (BASE_DIR / prod_path if not prod_path.is_absolute() else prod_path).resolve() != \
            (BASE_DIR / ENV_FILE if not ENV_FILE.is_absolute() else ENV_FILE).resolve():
        prod = _read_env_values(prod_path)
        head = prod.get("BOT_TOKEN", "").split(":", 1)[0]
        if head.isdigit():
            bots.add(int(head))
        if prod.get("GOOGLE_SHEET_ID"):
            sheets.add(prod["GOOGLE_SHEET_ID"])
        for k in _PROD_CHAT_KEYS:
            if prod.get(k, "").lstrip("-").isdigit():
                chats.add(int(prod[k]))
        for part in prod.get("FACULTY_CHATS", "").split(","):
            v = part.split(":", 1)[-1].strip()
            if v.lstrip("-").isdigit():
                chats.add(int(v))
    return bots, sheets, chats


PROD_BOT_IDS, PROD_SHEET_IDS, PROD_CHAT_IDS = _prod_ids()


def bot_id_from_token(token: str) -> int | None:
    head = token.split(":", 1)[0]
    return int(head) if head.isdigit() else None


def safety_problems() -> list[str]:
    """Повертає перелік причин, з яких бот НЕ можна запускати в поточному режимі."""
    problems = []
    if not BOT_TOKEN:
        problems.append(f"BOT_TOKEN порожній (файл налаштувань: {ENV_FILE}, знайдено: {ENV_FILE_LOADED})")
    if not chat_id("admin") and not IS_TEST and REGISTRY_BACKEND != "spilka":
        problems.append("ADMIN_CHAT_ID не задано")      # з SPILKA адмін-чат призначається в «Телеграм-бот → Чати бота»
    if MODE not in ("test", "prod"):
        problems.append("PROFBOT_MODE має бути test або prod")
    if REGISTRY_BACKEND == "spilka" and not PROFBOT_SECRET:
        problems.append("REGISTRY_BACKEND=spilka, але PROFBOT_SECRET порожній")
    if FINANCE_BACKEND == "vnesok" and not PROFBOT_PAY_SECRET:
        problems.append("FINANCE_BACKEND=vnesok, але PROFBOT_PAY_SECRET порожній")
    if IS_TEST:
        if bot_id_from_token(BOT_TOKEN) in PROD_BOT_IDS:
            problems.append("тестовий режим з токеном БОЙОВОГО бота — заборонено")
        if SHEETS_ENABLED and GOOGLE_SHEET_ID in PROD_SHEET_IDS:
            problems.append("тестовий режим пише в БОЙОВУ Google-таблицю — заборонено (створіть копію)")
        clash = all_admin_chats() & PROD_CHAT_IDS
        if clash:
            problems.append(f"тестовий режим використовує бойові адмін-чати {sorted(clash)} — заборонено")
        if DATA_DIR.resolve() == (BASE_DIR / "data/prod").resolve():
            problems.append("тестовий режим із теки даних data/prod — заборонено")
    return problems
