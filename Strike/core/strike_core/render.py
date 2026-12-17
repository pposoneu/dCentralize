"""Генерація конфігурацій усього стека з .env і створення секретів (запускається сервісом «init»)."""
from __future__ import annotations

import base64
import json
import os
import secrets
import string
import sys
from pathlib import Path

from .config import secret

ROOT = Path(os.environ.get("STRIKE_TEMPLATES", "/templates"))
OUT = Path(os.environ.get("STRIKE_GENERATED", "/generated"))
SECRETS = Path(os.environ.get("STRIKE_SECRETS_DIR", "/secrets"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def signing_key(path: Path) -> None:
    if path.exists():
        return
    seed = secrets.token_bytes(32)
    version = "a_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(4))
    path.write_text(f"ed25519 {version} {base64.b64encode(seed).decode().rstrip('=')}\n")
    path.chmod(0o600)


def livekit_key() -> str:
    if env("LIVEKIT_KEY"):
        return env("LIVEKIT_KEY")
    path = SECRETS / "livekit_key"
    if path.exists():
        return path.read_text().strip()
    return "strike" + secrets.token_hex(6)


def theme_name(brand: dict, mode: str) -> str:
    """Назва власної теми в меню Element («Світла» / «Темна»; web/brand.json → theme_names)."""
    return (brand.get("theme_names") or {}).get(mode) or ("Темна" if mode == "dark" else "Світла")


def element_theme(brand: dict, mode: str) -> dict:
    """Власна тема Element (custom_themes) з web/brand.json: кольори dcentralized, шрифти Cuprum/Le Murmure."""
    t = brand[mode]
    name = theme_name(brand, mode)
    theme = {
        "name": name, "is_dark": mode == "dark",
        "colors": {
            "accent-color": t["accent"], "primary-color": t["accent"], "warning-color": t["danger"],
            "sidebar-color": t["sidebar"], "roomlist-background-color": t["soft"],
            "roomlist-text-color": t["fg"], "roomlist-text-secondary-color": t["muted"],
            "roomlist-highlights-color": t["bg"], "roomlist-separator-color": t["line"],
            "timeline-background-color": t["bg"], "timeline-text-color": t["fg"],
            "timeline-text-secondary-color": t["muted"], "timeline-highlights-color": t["soft"],
            "username-colors": [t["accent"], t["warning"], "#2e7d6b", "#3b6db3", t["brand"], "#a8476a", "#7a6a2a",
                                "#5b5fc7"],
            "avatar-background-colors": [t.get("brand_deep", t["accent"]), t["accent"], t.get("orange", t["warning"])],
        },
        "compound": {
            "--cpd-color-text-action-accent": t["accent"], "--cpd-color-text-link-external": t["accent"],
            "--cpd-color-icon-accent-primary": t["accent"], "--cpd-color-icon-accent-tertiary": t["accent"],
            "--cpd-color-bg-accent-rest": t["accent"], "--cpd-color-bg-accent-hovered": t.get("accent_hover", t["accent"]),
            "--cpd-color-bg-action-primary-rest": t["accent"],
            "--cpd-color-bg-action-primary-hovered": t.get("accent_hover", t["accent"]),
            "--cpd-color-bg-action-primary-pressed": t.get("accent_hover", t["accent"]),
            "--cpd-color-text-on-solid-primary": t["accent_fg"], "--cpd-color-icon-on-solid-primary": t["accent_fg"],
            "--cpd-color-border-interactive-hovered": t["accent"], "--cpd-color-border-focused": t["accent"],
            "--cpd-color-bg-subtle-secondary": t["soft"], "--cpd-color-bg-canvas-default": t["bg"],
            "--cpd-color-text-critical-primary": t["danger"], "--cpd-color-bg-critical-primary": t["danger"],
        },
    }
    font = brand.get("font") or {}
    fonts = {k: font[k] for k in ("general", "monospace", "faces") if font.get(k)}
    if fonts:
        theme["fonts"] = fonts
    return theme


FACE_KEYS = ("font-family", "font-weight", "font-style", "font-display", "unicode-range", "font-stretch")


def tokens_css(brand: dict) -> str:
    """Змінні для панелі «Засідання», шапки й домашньої сторінки (generated/brand/tokens.css)."""
    def block(t: dict) -> str:
        return (f"--bg: {t['bg']}; --fg: {t['fg']}; --muted: {t['muted']}; --line: {t['line']}; --soft: {t['soft']};\n"
                f"  --accent: {t['accent']}; --accent-hover: {t.get('accent_hover', t['accent'])}; "
                f"--accent-fg: {t['accent_fg']}; --accent-soft: {t['accent_soft']};\n"
                f"  --brand: {t.get('brand', t['accent'])}; --brand-deep: {t.get('brand_deep', t['fg'])}; "
                f"--orange: {t.get('orange', t['warning'])};\n"
                f"  --rec: {t['danger']}; --rec-soft: {t['danger_soft']}; --warn: {t['warning']}; "
                f"--warn-soft: {t['warning_soft']};")
    font = brand.get("font") or {}
    faces = ""
    for f in font.get("faces", []):
        props = []
        for k in FACE_KEYS:
            if f.get(k):
                v = f[k]
                props.append(f"{k}: {v if k != 'font-family' else repr(v).replace(chr(39), chr(34))};")
        src = ", ".join(f"url('{x['url']}') format('{x.get('format', 'woff2')}')" for x in f["src"])
        faces += "@font-face { " + " ".join(props) + f" src: {src}; }}\n"
    return (f"/* Згенеровано з web/brand.json — не редагуйте вручну */\n{faces}"
            f":root {{\n  {block(brand['light'])}\n  --radius: {brand.get('radius', '0px')}; "
            f"--font: {font.get('general', 'system-ui')}; --font-display: {font.get('display') or font.get('general', 'system-ui')};"
            "\n  color-scheme: light;\n}\n"
            f":root[data-theme=\"dark\"] {{\n  {block(brand['dark'])}\n  color-scheme: dark;\n}}\n"
            "html, body { font-family: var(--font); }\n")


def element_css(brand: dict) -> str:
    """Токени Compound для Element поза шарами CSS (generated/brand/element.css, підключає модуль strike).
    Element додає власну тему раніше, ніж підвантажує стилі Compound, тож її шар compound-tokens програє; правила
    без шару завжди сильніші. Тема Element ставить на <body> клас cpd-theme-light / cpd-theme-dark."""
    out = ["/* Згенеровано з web/brand.json — не редагуйте вручну */"]
    for mode in ("light", "dark"):
        tokens = element_theme(brand, mode)["compound"]
        out.append(f".cpd-theme-{mode} {{ " + " ".join(f"{k}: {v};" for k, v in tokens.items()) + " }")
    return "\n".join(out) + "\n"


def free_file_path(dst: Path) -> None:
    """Docker створює відсутній файл bind-монтування як порожню теку (docker compose up створює контейнери раніше,
    ніж init згенерує конфігурацію). Порожню теку на місці файлу прибираємо; тека з вмістом — помилка з поясненням."""
    if dst.is_dir():
        try:
            dst.rmdir()
        except OSError as e:
            raise SystemExit(f"На місці файлу {dst} — тека з вмістом. Видаліть її вручну й запустіть ще раз ({e}).") from e


def fill(template: str, values: dict[str, str]) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("${" + k + "}", v)
    if "${" in out:
        missing = sorted({part.split("}")[0] for part in out.split("${")[1:]})
        raise SystemExit(f"Незаповнені змінні в шаблоні: {', '.join(missing)}")
    return out


def main() -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    domain = env("STRIKE_DOMAIN", "strike.pposoneu.org")
    scheme = "http" if domain in {"localhost", "127.0.0.1"} else "https"
    public_url = env("STRIKE_PUBLIC_URL", f"{scheme}://{domain}").rstrip("/")
    values = {
        "STRIKE_SERVER_NAME": env("STRIKE_SERVER_NAME", domain),
        "STRIKE_PUBLIC_URL": public_url,
        "STRIKE_BOT_LOCALPART": env("STRIKE_BOT_LOCALPART", "strike"),
        "STRIKE_E2EE_DMS": "false" if env("STRIKE_E2EE_DMS", "true").lower() in ("0", "false", "no") else "true",
        "STRIKE_MAX_UPLOAD_MB": env("STRIKE_MAX_UPLOAD_MB", "1024"),
        "STRIKE_ORG_NAME": env("STRIKE_ORG_NAME", "ППОС ОНЕУ"),
        "STRIKE_ORG_URL": env("STRIKE_ORG_URL", "https://pposoneu.org"),
        "SPILKA_PUBLIC_URL": env("SPILKA_PUBLIC_URL", ""),
        "POSTGRES_PASSWORD": secret(SECRETS, "postgres_password", "POSTGRES_PASSWORD"),
        "SYNAPSE_REGISTRATION_SECRET": secret(SECRETS, "synapse_registration_secret", "SYNAPSE_REGISTRATION_SECRET"),
        "SYNAPSE_MACAROON_SECRET": secret(SECRETS, "synapse_macaroon_secret", ""),
        "SYNAPSE_FORM_SECRET": secret(SECRETS, "synapse_form_secret", ""),
        "LIVEKIT_KEY": livekit_key(),
        "LIVEKIT_SECRET": secret(SECRETS, "livekit_secret", "LIVEKIT_SECRET", 32),
        "LIVEKIT_UDP_START": env("LIVEKIT_UDP_START", "50100"),
        "LIVEKIT_UDP_END": env("LIVEKIT_UDP_END", "50200"),
        "LIVEKIT_USE_EXTERNAL_IP": "true" if env("LIVEKIT_USE_EXTERNAL_IP", "false").lower() in ("1", "true", "yes") else "false",
        "LIVEKIT_NODE_IP_LINE": f"  node_ip: {env('LIVEKIT_NODE_IP')}" if env("LIVEKIT_NODE_IP") else "",
    }
    # ключ LiveKit зберігаємо таким, яким його вперше згенерували
    (SECRETS / "livekit_key").write_text(values["LIVEKIT_KEY"] + "\n")
    # інші секрети strike-core (створюються, якщо їх ще немає)
    secret(SECRETS, "strike_shared_secret", "STRIKE_SHARED_SECRET")
    secret(SECRETS, "credentials_archive_password", "STRIKE_ARCHIVE_PASSWORD", 24)
    secret(SECRETS, "strike_session_secret", "", 32)
    signing_key(SECRETS / "synapse.signing.key")
    # lk-jwt-service читає ключі з файлів
    (SECRETS / "livekit_keys.yaml").write_text(f"{values['LIVEKIT_KEY']}: {values['LIVEKIT_SECRET']}\n")

    files = {
        ROOT / "synapse/homeserver.yaml.tmpl": OUT / "synapse/homeserver.yaml",
        ROOT / "livekit/livekit.yaml.tmpl": OUT / "livekit/livekit.yaml",
        ROOT / "livekit/egress.yaml.tmpl": OUT / "livekit/egress.yaml",
        ROOT / "web/config.json.tmpl": OUT / "element/config.json",
    }
    for src, dst in files.items():
        dst.parent.mkdir(parents=True, exist_ok=True)
        free_file_path(dst)
        dst.write_text(fill(src.read_text(encoding="utf-8"), values), encoding="utf-8")
    # дизайн: тема Element і змінні для панелі «Засідання» — з одного файлу web/brand.json
    brand = json.loads((ROOT / "web/brand.json").read_text(encoding="utf-8"))
    cfg_path = OUT / "element/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    sd = cfg.setdefault("setting_defaults", {})
    sd["custom_themes"] = [element_theme(brand, "light"), element_theme(brand, "dark")]
    if brand.get("base_font_size"):
        sd["baseFontSizeV2"] = int(brand["base_font_size"])
    cfg["default_theme"] = "custom-" + theme_name(brand, "light")
    # модуль strike: «Як у системі» — ці теми замість вбудованих «light» / «dark» Element
    cfg.setdefault("org.pposoneu.strike", {})["themes"] = {m: "custom-" + theme_name(brand, m) for m in ("light", "dark")}
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=4), encoding="utf-8")
    (OUT / "brand").mkdir(parents=True, exist_ok=True)
    (OUT / "brand/tokens.css").write_text(tokens_css(brand), encoding="utf-8")
    (OUT / "brand/element.css").write_text(element_css(brand), encoding="utf-8")
    (OUT / "synapse/log.config").write_text((ROOT / "synapse/log.config").read_text(encoding="utf-8"))
    for p in SECRETS.iterdir():
        try:
            p.chmod(0o644 if p.name in ("synapse.signing.key", "livekit_keys.yaml", "livekit_key", "livekit_secret",
                                        "postgres_password") else 0o600)
        except OSError:
            pass
    # права на томи: Synapse працює як 991:991, Egress пише записи від власного користувача
    for spec in filter(None, env("STRIKE_CHOWN_DIRS").split(",")):
        path, uid, gid = (spec.split(":") + ["991", "991"])[:3]
        if os.path.isdir(path) and os.geteuid() == 0:
            for root, dirs, files in os.walk(path):
                for name in [root] + [os.path.join(root, f) for f in dirs + files]:
                    try:
                        os.chown(name, int(uid), int(gid))
                    except OSError:
                        pass
    for path in filter(None, env("STRIKE_OPEN_DIRS").split(",")):
        if os.path.isdir(path):
            try:
                os.chmod(path, 0o777)
            except OSError:
                pass
    print(f"Strike: конфігурацію згенеровано в {OUT} (сервер {values['STRIKE_SERVER_NAME']}, адреса {public_url})")


if __name__ == "__main__":
    sys.exit(main())
