"""Налаштування рушія з оточення (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name, default).strip().strip('"').strip("'")
    return "" if v.lower() == "null" else v


def _env_bool(name: str, default: bool = False) -> bool:
    v = _env(name, "1" if default else "0").lower()
    return v in ("1", "true", "yes", "on", "так")


def _env_list(name: str, default: str = "") -> list[str]:
    return [x.strip().lower() for x in _env(name, default).split(",") if x.strip()]


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("CORP_DATA_DIR", "/data")))
    templates_dir: Path = field(default_factory=lambda: Path(_env("CORP_TEMPLATES_DIR", str(Path(__file__).resolve().parent.parent / "templates"))))
    import_dir: Path = field(default_factory=lambda: Path(_env("CORP_IMPORT_DIR", str(Path(__file__).resolve().parent.parent / "import"))))

    engine_secret: str = field(default_factory=lambda: _env("CORP_ENGINE_SECRET"))
    # Вікі ППОС ОНЕУ (PPOSwiki): окремий токен лише для читання /api/wiki/export (без нього експорт вимкнено)
    wiki_token: str = field(default_factory=lambda: _env("CORP_WIKI_TOKEN"))
    timezone: str = field(default_factory=lambda: _env("TZ", "Europe/Kyiv"))

    # Організація
    edrpou: str = field(default_factory=lambda: _env("CORP_EDRPOU", "35991611"))
    director_email: str = field(default_factory=lambda: _env("CORP_DIRECTOR_EMAIL", "comitee@pposoneu.org").lower())
    editor_emails: list[str] = field(default_factory=lambda: _env_list("CORP_EDITOR_EMAILS"))
    public_url: str = field(default_factory=lambda: _env("APP_URL", "http://localhost"))

    # Firefly III
    firefly_url: str = field(default_factory=lambda: _env("FIREFLY_INTERNAL_URL", "http://app:8080").rstrip("/"))
    firefly_token: str = field(default_factory=lambda: _env("FIREFLY_PAT"))

    # monobank
    mono_token: str = field(default_factory=lambda: _env("MONO_TOKEN"))
    mono_api_mode: str = field(default_factory=lambda: _env("MONO_API_MODE", "auto"))  # auto|business|personal
    mono_sync_days: int = field(default_factory=lambda: int(_env("MONO_SYNC_EVERY_DAYS", "6") or 6))
    mono_backfill_from: str = field(default_factory=lambda: _env("MONO_BACKFILL_FROM", "2023-01-01"))
    mono_iban: str = field(default_factory=lambda: _env("MONO_IBAN", "UA503220010000026003700023549"))

    # monoКЕП (Corporate Open API)
    monokep_private_key_path: Path = field(default_factory=lambda: Path(_env("MONOKEP_PRIVATE_KEY") or
                                                                       str(Path(_env("CORP_DATA_DIR", "/data")) / "keys" / "monokep_private.pem")))
    monokep_api_url: str = field(default_factory=lambda: _env("MONOKEP_API_URL", "https://api.monobank.ua").rstrip("/"))

    # ШІ
    ai_provider: str = field(default_factory=lambda: _env("AI_PROVIDER", "openai"))  # openai|anthropic|none
    # типово — Ollama, модуль dcentralized у мережі dcentralized-link
    ai_base_url: str = field(default_factory=lambda: _env("AI_BASE_URL", "http://ollama:11434/v1").rstrip("/"))
    ai_api_key: str = field(default_factory=lambda: _env("AI_API_KEY"))
    ai_model: str = field(default_factory=lambda: _env("AI_MODEL", "gemma4:e2b-it-qat"))
    # локальна модель на процесорі відповідає повільно — скільки секунд чекати відповіді
    ai_timeout: float = field(default_factory=lambda: float(_env("AI_TIMEOUT", "600") or 600))
    # режим «роздумів» моделей, що його мають (Gemma 4, Qwen): none — вимкнено; порожньо — не передавати
    ai_reasoning_effort: str = field(default_factory=lambda: _env("AI_REASONING_EFFORT", "none"))
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5"))

    # ЄДР
    opendatabot_key: str = field(default_factory=lambda: _env("OPENDATABOT_API_KEY"))
    edr_check_hours: int = field(default_factory=lambda: int(_env("EDR_CHECK_EVERY_HOURS", "24") or 24))

    # Пошта
    smtp_host: str = field(default_factory=lambda: _env("MAIL_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("MAIL_PORT", "587") or 587))
    smtp_user: str = field(default_factory=lambda: _env("MAIL_USERNAME"))
    smtp_password: str = field(default_factory=lambda: _env("MAIL_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: _env("MAIL_FROM", "comitee@pposoneu.org"))
    smtp_tls: str = field(default_factory=lambda: _env("MAIL_ENCRYPTION", "tls"))

    # Реєстр членів із SPILKA (захищений канал dcentralized link v1, див. corp/linkproto.py)
    # за замовчуванням — рушій SPILKA у спільній мережі dcentralized-link; «off» — вимкнути
    spilka_link_url: str = field(default_factory=lambda: _env("SPILKA_LINK_URL", "http://docs-engine:8000").rstrip("/"))
    spilka_link_secret: str = field(default_factory=lambda: _env("SPILKA_LINK_SECRET"))
    spilka_link_pubkey: str = field(default_factory=lambda: _env("SPILKA_LINK_PUBKEY"))
    wiki_link_pubkey: str = field(default_factory=lambda: _env("PPOSWIKI_LINK_PUBKEY"))   # ключ PPOSwiki (інакше — перший обмін)
    # Телеграм-бот profBOT (D:\dcentralized\profBOT): канал link v1 /api/link/bot — витрати за місяцями, внески члена,
    # списання підписки monobank. Той самий рядок — PROFBOT_PAY_SECRET у .env бота; порожньо — вимкнено
    profbot_secret: str = field(default_factory=lambda: _env("PROFBOT_PAY_SECRET"))
    profbot_link_pubkey: str = field(default_factory=lambda: _env("PROFBOT_LINK_PUBKEY"))
    spilka_sync_minutes: int = field(default_factory=lambda: int(_env("SPILKA_SYNC_EVERY_MINUTES", "60") or 60))

    # Справи про виключення за несплату внесків: кому надсилати документи
    expel_emails: list[str] = field(default_factory=lambda: _env_list("CORP_EXPEL_EMAILS", "comitee@pposoneu.org,finance@pposoneu.org"))
    # Strike (робочий простір ППОС ОНЕУ на Matrix, тека D:\dcentralized\Strike): сповіщення надсилає бот Strike
    # (окремого бота VNESOK немає) через strike-core: адреса в мережі dcentralized-link і секрет модуля
    # (.\strike.ps1 notify-secret vnesok), що дає право лише на сповіщення
    strike_url: str = field(default_factory=lambda: _env("STRIKE_URL").rstrip("/"))
    strike_secret: str = field(default_factory=lambda: _env("STRIKE_NOTIFY_SECRET"))
    # адресати — e-mail посадових осіб (або Matrix ID); за замовчуванням ті самі, що для пакетів справ (CORP_EXPEL_EMAILS)
    strike_notify_to: list[str] = field(default_factory=lambda: _env_list("STRIKE_NOTIFY_TO", "") or _env_list(
        "STRIKE_NOTIFY_USERS", "") or _env_list("CORP_EXPEL_EMAILS", "comitee@pposoneu.org,finance@pposoneu.org"))

    libreoffice: str = field(default_factory=lambda: _env("LIBREOFFICE_BIN", "soffice"))
    scheduler_enabled: bool = field(default_factory=lambda: _env_bool("CORP_SCHEDULER", True))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "corp.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"


settings = Settings()


def reload() -> Settings:
    global settings
    settings = Settings()
    return settings
