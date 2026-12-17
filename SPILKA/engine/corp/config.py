"""Налаштування рушія SPILKA з оточення (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_HERE = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name, default).strip().strip('"').strip("'")
    return "" if v.lower() == "null" else v


def _env_bool(name: str, default: bool = False) -> bool:
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes", "on", "так")


def _env_list(name: str, default: str = "") -> list[str]:
    return [x.strip().lower() for x in _env(name, default).split(",") if x.strip()]


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("CORP_DATA_DIR", "/data")))
    templates_dir: Path = field(default_factory=lambda: Path(_env("CORP_TEMPLATES_DIR", str(_HERE / "templates"))))
    shared_dir: Path = field(default_factory=lambda: Path(_env("CORP_SHARED_DIR", "/corp-shared")))

    engine_secret: str = field(default_factory=lambda: _env("CORP_ENGINE_SECRET"))
    # Вікі ППОС ОНЕУ (PPOSwiki): окремий токен лише для читання /api/wiki/* (без нього експорт вимкнено)
    wiki_token: str = field(default_factory=lambda: _env("CORP_WIKI_TOKEN"))
    # «ШІ-діловод»: скільки символів джерел передавати мовній моделі (для малих локальних моделей — 6000–8000)
    assistant_context_chars: int = field(default_factory=lambda: int(_env("ASSISTANT_CONTEXT_CHARS", "12000") or 12000))
    # Тека PPOSwiki, змонтована лише для читання (docker-compose: ../PPOSwiki → /pposwiki); порожньо — вікі не читається
    pposwiki_dir: str = field(default_factory=lambda: _env("PPOSWIKI_DIR"))
    # Адреса HTML-вікі для посилань ШІ-діловода; порожньо — той самий хост, що й SPILKA, порт 8090
    pposwiki_url: str = field(default_factory=lambda: _env("PPOSWIKI_URL").rstrip("/"))
    # Пакети імпорту архіву (тека import/ збірки, змонтована лише для читання): import/<пакет>/manifest.json
    import_dir: Path = field(default_factory=lambda: Path(_env("CORP_IMPORT_DIR", "/import")))
    # Телеграм-бот profBOT: спільний секрет каналу link v1 /api/link/bot (той самий рядок у .env бота; порожньо — вимкнено)
    profbot_secret: str = field(default_factory=lambda: _env("PROFBOT_SECRET"))
    profbot_link_pubkey: str = field(default_factory=lambda: _env("PROFBOT_LINK_PUBKEY"))   # ключ бота (інакше — перший обмін)
    timezone: str = field(default_factory=lambda: _env("TZ", "Europe/Kyiv"))
    public_url: str = field(default_factory=lambda: _env("PAPERLESS_URL", "http://localhost:8000").rstrip("/"))

    # Організація
    edrpou: str = field(default_factory=lambda: _env("CORP_EDRPOU", "35991611"))
    director_email: str = field(default_factory=lambda: _env("CORP_DIRECTOR_EMAIL", "comitee@pposoneu.org").lower())

    # Paperless-ngx (внутрішня мережа Docker)
    paperless_url: str = field(default_factory=lambda: _env("PAPERLESS_INTERNAL_URL", "http://webserver:8000").rstrip("/"))
    paperless_token: str = field(default_factory=lambda: _env("PAPERLESS_API_TOKEN"))

    # VNESOK (корпоративна збірка Firefly III) — необов'язково
    vnesok_url: str = field(default_factory=lambda: _env("VNESOK_ENGINE_URL").rstrip("/"))
    vnesok_secret: str = field(default_factory=lambda: _env("VNESOK_ENGINE_SECRET"))
    # Реєстр членів → VNESOK захищеним каналом (corp/vnesok_link.py). Порожньо — секрет виводиться з VNESOK_ENGINE_SECRET
    vnesok_link_secret: str = field(default_factory=lambda: _env("VNESOK_LINK_SECRET"))
    vnesok_link_pubkey: str = field(default_factory=lambda: _env("VNESOK_LINK_PUBKEY"))
    wiki_link_pubkey: str = field(default_factory=lambda: _env("PPOSWIKI_LINK_PUBKEY"))   # ключ PPOSwiki (інакше — перший обмін)

    # Strike (робочий простір на Matrix, тека D:\dcentralized\Strike) — необов'язково.
    # Адреса strike-core у спільній мережі dcentralized-link (задає docker-compose.yml) і спільний секрет підпису запитів
    strike_url: str = field(default_factory=lambda: _env("STRIKE_URL").rstrip("/"))
    strike_secret: str = field(default_factory=lambda: _env("STRIKE_SHARED_SECRET"))
    # Адреса Strike для посилань у SPILKA (як її відкривають користувачі)
    strike_public_url: str = field(default_factory=lambda: _env("STRIKE_PUBLIC_URL").rstrip("/"))
    # Надсилати документи на підпис і в особисті повідомлення Strike (за наявності акаунта в підписанта)
    strike_sign: bool = field(default_factory=lambda: _env_bool("STRIKE_SIGN_DM", True))

    # monoКЕП (Corporate Open API monobank) — необов'язково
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
    # режим «роздумів» моделей, що його мають (Gemma 4, Qwen): none — вимкнено (відповідь одразу); порожньо — не передавати
    ai_reasoning_effort: str = field(default_factory=lambda: _env("AI_REASONING_EFFORT", "none"))
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    ai_classify_incoming: bool = field(default_factory=lambda: _env_bool("AI_CLASSIFY_INCOMING", True))

    # ЄДР
    opendatabot_key: str = field(default_factory=lambda: _env("OPENDATABOT_API_KEY"))
    edr_check_hours: int = field(default_factory=lambda: int(_env("EDR_CHECK_EVERY_HOURS", "24") or 24))

    # Пошта (SMTP — листи на підпис)
    smtp_host: str = field(default_factory=lambda: _env("MAIL_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("MAIL_PORT", "587") or 587))
    smtp_user: str = field(default_factory=lambda: _env("MAIL_USERNAME"))
    smtp_password: str = field(default_factory=lambda: _env("MAIL_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: _env("MAIL_FROM", "comitee@pposoneu.org"))
    smtp_tls: str = field(default_factory=lambda: _env("MAIL_ENCRYPTION", "tls"))
    sign_link_days: int = field(default_factory=lambda: int(_env("SIGN_LINK_DAYS", "14") or 14))
    # гостьовий доступ: скільки документів гість може надіслати на підпис за добу (захист службової пошти від зловживань)
    guest_sign_per_day: int = field(default_factory=lambda: int(_env("GUEST_SIGN_PER_DAY", "10") or 10))
    sign_reminder_days: int = field(default_factory=lambda: int(_env("SIGN_REMINDER_DAYS", "3") or 3))

    libreoffice: str = field(default_factory=lambda: _env("LIBREOFFICE_BIN", "soffice"))
    scheduler_enabled: bool = field(default_factory=lambda: _env_bool("CORP_SCHEDULER", True))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "spilka.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"


settings = Settings()


def reload() -> Settings:
    global settings
    settings = Settings()
    return settings
