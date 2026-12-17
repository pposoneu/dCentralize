"""Налаштування strike-core: усе береться зі змінних середовища (.env) і файлів секретів."""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _bool(name: str, default: bool) -> bool:
    raw = _env(name, "")
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "так", "on"}


def _int(name: str, default: int) -> int:
    raw = _env(name, "")
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _list(name: str) -> list[str]:
    return [x.strip() for x in _env(name).replace(";", ",").split(",") if x.strip()]


def secret(secrets_dir: Path, name: str, env_name: str = "", nbytes: int = 32, create: bool = True) -> str:
    """Секрет зі змінної середовища, інакше з файлу /secrets/<name>; за потреби створюється."""
    if env_name and _env(env_name):
        return _env(env_name)
    if env_name and _env(env_name + "_FILE"):
        return Path(_env(env_name + "_FILE")).read_text(encoding="utf-8").strip()
    path = secrets_dir / name
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    if not create:
        return ""
    secrets_dir.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(nbytes)
    path.write_text(value + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


@dataclass
class Settings:
    # Matrix
    server_name: str
    public_url: str
    homeserver_url: str
    bot_localpart: str
    bot_displayname: str
    # Каталоги
    data_dir: Path
    export_dir: Path
    wiki_dir: Path
    secrets_dir: Path
    recordings_dir: Path
    egress_out_dir: str
    # SPILKA
    spilka_url: str
    spilka_public_url: str
    directory_path: str
    directory_file: str
    agenda_path: str
    meetings_path: str
    questions_path: str
    signatures_path: str
    sync_interval: int
    # Підписання й розсилки
    sign_poll_interval: float
    sign_max_mb: int
    # Модулі dcentralized, що надсилають сповіщення через бота Strike (POST /strike/api/notify): назва → підпис у повідомленні
    notify_clients: dict
    # Політика акаунтів і кімнат
    head_email: str
    head_power: int
    head_server_admin: bool
    head_in_all_units: bool
    manager_power: int
    deactivate_removed: bool
    max_deactivate_share: float
    encrypt_dms: bool
    password_length: int
    org_name: str
    # Облікові дані
    credentials_to: list[str]
    # Пошта
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_from: str
    smtp_security: str  # starttls | ssl | none
    # LiveKit
    livekit_url: str
    record_mode: str  # video | audio
    max_upload_mb: int
    # Розпізнавання мовлення
    transcribe: str  # local | openai | off
    whisper_model: str
    whisper_language: str
    transcribe_api_url: str
    transcribe_api_key: str
    transcribe_model: str
    # ШІ (запасний варіант, якщо SPILKA не відповів)
    ai_provider: str
    ai_model: str
    ai_api_key: str
    ai_base_url: str
    ai_timeout: int
    ai_reasoning_effort: str
    # Секрети (заповнюються в load())
    shared_secret: str = ""
    registration_secret: str = ""
    archive_password: str = ""
    session_secret: str = ""
    livekit_key: str = ""
    livekit_secret: str = ""
    notify_secrets: dict = field(default_factory=dict)   # модуль → секрет підпису (лише для /strike/api/notify)
    extra: dict = field(default_factory=dict)

    @property
    def bot_user_id(self) -> str:
        return f"@{self.bot_localpart}:{self.server_name}"

    @property
    def widget_url(self) -> str:
        return self.public_url.rstrip("/") + "/strike/widget/"

    @property
    def api_public_url(self) -> str:
        return self.public_url.rstrip("/") + "/strike/api"


def _notify_clients(raw: str) -> dict[str, str]:
    """«vnesok:VNESOK · фінанси, other» → {"vnesok": "VNESOK · фінанси", ...}."""
    out = {}
    for part in (raw or "").split(","):
        name, _, label = part.strip().partition(":")
        name = re.sub(r"[^a-z0-9_-]", "", name.strip().lower())
        if name:
            out[name] = label.strip() or name
    return out


def load() -> Settings:
    domain = _env("STRIKE_DOMAIN", "strike.pposoneu.org")
    scheme = "http" if domain in {"localhost", "127.0.0.1"} else "https"
    public_url = _env("STRIKE_PUBLIC_URL", f"{scheme}://{domain}")
    data_dir = Path(_env("STRIKE_DATA_DIR", "/data"))
    secrets_dir = Path(_env("STRIKE_SECRETS_DIR", "/secrets"))
    head_email = _env("STRIKE_HEAD_EMAIL", "comitee@pposoneu.org").lower()
    s = Settings(
        server_name=_env("STRIKE_SERVER_NAME", domain),
        public_url=public_url,
        homeserver_url=_env("STRIKE_HOMESERVER_URL", "http://synapse:8008"),
        bot_localpart=_env("STRIKE_BOT_LOCALPART", "strike"),
        bot_displayname=_env("STRIKE_BOT_DISPLAYNAME", "Strike"),
        data_dir=data_dir,
        export_dir=Path(_env("STRIKE_EXPORT_DIR", str(data_dir))),
        wiki_dir=Path(_env("STRIKE_WIKI_DIR", "/pposwiki")),    # тека PPOSwiki (лише читання): аватарки з вікі
        secrets_dir=secrets_dir,
        recordings_dir=Path(_env("STRIKE_RECORDINGS_DIR", "/recordings")),
        egress_out_dir=_env("STRIKE_EGRESS_OUT_DIR", "/out"),
        spilka_url=_env("SPILKA_URL", "").rstrip("/"),
        spilka_public_url=_env("SPILKA_PUBLIC_URL", _env("SPILKA_URL", "")).rstrip("/"),
        directory_path=_env("SPILKA_DIRECTORY_PATH", "/api/strike-link/directory"),
        directory_file=_env("STRIKE_DIRECTORY_FILE", ""),
        agenda_path=_env("SPILKA_AGENDA_PATH", "/api/strike-link/agenda"),
        meetings_path=_env("SPILKA_MEETINGS_PATH", "/api/strike-link/meetings"),
        questions_path=_env("SPILKA_QUESTIONS_PATH", "/api/strike-link/questions"),
        signatures_path=_env("SPILKA_SIGNATURES_PATH", "/api/strike-link/signatures"),
        sign_poll_interval=max(1.0, float(_env("STRIKE_SIGN_POLL_SECONDS", "4") or 4)),
        sign_max_mb=_int("STRIKE_SIGN_MAX_MB", 25),
        notify_clients=_notify_clients(_env("STRIKE_NOTIFY_CLIENTS", "vnesok:VNESOK · фінанси")),
        sync_interval=_int("STRIKE_SYNC_INTERVAL", 600),
        head_email=head_email,
        head_power=_int("STRIKE_HEAD_POWER", 90),
        head_server_admin=_bool("STRIKE_HEAD_SERVER_ADMIN", False),
        head_in_all_units=_bool("STRIKE_HEAD_IN_ALL_UNITS", True),
        manager_power=_int("STRIKE_MANAGER_POWER", 50),
        deactivate_removed=_bool("STRIKE_DEACTIVATE_REMOVED", True),
        max_deactivate_share=float(_env("STRIKE_MAX_DEACTIVATE_SHARE", "0.5") or 0.5),
        encrypt_dms=_bool("STRIKE_E2EE_DMS", True),
        password_length=max(32, _int("STRIKE_PASSWORD_LENGTH", 127)),
        org_name=_env("STRIKE_ORG_NAME", "ППОС ОНЕУ"),
        credentials_to=[e.lower() for e in _list("STRIKE_CREDENTIALS_TO")] or [head_email],
        smtp_host=_env("SMTP_HOST"),
        smtp_port=_int("SMTP_PORT", 587),
        smtp_user=_env("SMTP_USER"),
        smtp_password=_env("SMTP_PASSWORD"),
        smtp_from=_env("SMTP_FROM", f"Strike <noreply@{domain}>"),
        smtp_security=_env("SMTP_SECURITY", "starttls").lower(),
        livekit_url=_env("LIVEKIT_API_URL", "http://livekit:7880").rstrip("/"),
        record_mode=_env("STRIKE_RECORD_MODE", "video").lower(),
        max_upload_mb=_int("STRIKE_MAX_UPLOAD_MB", 1024),
        transcribe=_env("STRIKE_TRANSCRIBE", "local").lower(),
        whisper_model=_env("STRIKE_WHISPER_MODEL", "medium"),
        whisper_language=_env("STRIKE_WHISPER_LANGUAGE", "uk"),
        transcribe_api_url=_env("TRANSCRIBE_API_URL", "https://api.openai.com/v1").rstrip("/"),
        transcribe_api_key=_env("TRANSCRIBE_API_KEY"),
        transcribe_model=_env("TRANSCRIBE_MODEL", "whisper-1"),
        ai_provider=_env("AI_PROVIDER", "").lower(),
        ai_model=_env("AI_MODEL", ""),
        ai_api_key=_env("AI_API_KEY") or _env("ANTHROPIC_API_KEY") or _env("OPENAI_API_KEY"),
        ai_base_url=_env("AI_BASE_URL", "").rstrip("/"),
        ai_timeout=_int("AI_TIMEOUT", 600),
        ai_reasoning_effort=_env("AI_REASONING_EFFORT", "none"),
    )
    s.shared_secret = secret(secrets_dir, "strike_shared_secret", "STRIKE_SHARED_SECRET")
    s.registration_secret = secret(secrets_dir, "synapse_registration_secret", "SYNAPSE_REGISTRATION_SECRET")
    s.archive_password = secret(secrets_dir, "credentials_archive_password", "STRIKE_ARCHIVE_PASSWORD", 24)
    s.session_secret = secret(secrets_dir, "strike_session_secret", "", 32)
    s.livekit_key = secret(secrets_dir, "livekit_key", "LIVEKIT_KEY", 12)
    s.livekit_secret = secret(secrets_dir, "livekit_secret", "LIVEKIT_SECRET", 32)
    s.notify_secrets = {c: secret(secrets_dir, f"notify_{c}_secret", f"STRIKE_NOTIFY_SECRET_{c.upper()}")
                        for c in s.notify_clients}
    for d in (data_dir, s.recordings_dir, s.export_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
