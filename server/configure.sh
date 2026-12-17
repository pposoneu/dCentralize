#!/usr/bin/env bash
# dcentralized: вписує адреси сервера (server/server.env) у .env модулів — HTTPS через Caddy, порти лише на 127.0.0.1.
# Інші рядки .env не змінюються; відсутній .env створюється з .env.example (секрети заповніть самі).
# Запуск: bash server/configure.sh
set -euo pipefail
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
cd "$SRV"
if [ ! -f server.env ]; then
  cp server.env.example server.env && chmod 600 server.env
  echo "Створено server/server.env — заповніть домени й запустіть ще раз."
  exit 1
fi
set -a; . ./server.env; set +a

python3 - "$ROOT" <<'PY'
import os, re, stat, sys
from pathlib import Path

root = Path(sys.argv[1])
E = os.environ
https = lambda h: f"https://{h}"
plan = {
    "SPILKA/.env": {"PAPERLESS_URL": https(E["SPILKA_HOST"]), "HTTP_BIND": "127.0.0.1",
                    "PAPERLESS_PROXY_SSL_HEADER": '["HTTP_X_FORWARDED_PROTO", "https"]',
                    "STRIKE_PUBLIC_URL": https(E["STRIKE_HOST"]), "PPOSWIKI_URL": https(E["WIKI_HOST"])},
    "VNESOK/.env": {"APP_URL": https(E["VNESOK_HOST"]), "TRUSTED_PROXIES": "**", "HTTP_BIND": "127.0.0.1"},
    "PPOSwiki/.env": {"WIKI_BIND": "127.0.0.1"},
    "Strike/.env": {"STRIKE_DOMAIN": E["STRIKE_HOST"], "CADDY_TLS_DIRECTIVE": "",
                    "CADDY_GLOBAL_OPTIONS": f"email {E['ACME_EMAIL']}" if E.get("ACME_EMAIL") else "",
                    "STRIKE_HTTP_PORT": "80", "STRIKE_HTTPS_PORT": "443",
                    "SPILKA_PUBLIC_URL": https(E["SPILKA_HOST"]), "SPILKA_SITE_ADDRESS": E["SPILKA_HOST"],
                    "VNESOK_SITE_ADDRESS": E["VNESOK_HOST"], "WIKI_SITE_ADDRESS": E["WIKI_HOST"]},
    "profBOT/.env": {"WIKI_BASE_URL": https(E["WIKI_HOST"])},
}
for rel, keys in plan.items():
    f = root / rel
    if not f.parent.exists():
        continue
    created = False
    if not f.exists():
        ex = f.with_name(".env.example")
        f.write_text(ex.read_text(encoding="utf-8") if ex.exists() else "", encoding="utf-8")
        created = True
    if rel == "Strike/.env":
        cur = re.search(r"^STRIKE_SERVER_NAME=(.*)$", f.read_text(encoding="utf-8"), re.M)
        if created or not cur or cur.group(1).strip() in ("", "strike.localhost"):
            keys = {**keys, "STRIKE_SERVER_NAME": E["STRIKE_HOST"]}
        elif cur.group(1).strip() != E["STRIKE_HOST"]:
            print(f"  ! Strike: STRIKE_SERVER_NAME={cur.group(1).strip()} не змінено (після першого запуску змінювати не можна)")
    lines = f.read_text(encoding="utf-8").splitlines()
    changed = []
    for k, v in keys.items():
        idx = [i for i, l in enumerate(lines) if re.match(rf"^{re.escape(k)}=", l)]
        new = f"{k}={v}"
        if idx:
            for i in idx[:-1]:
                lines[i] = "#" + lines[i] + "   # (дубль — діє останній рядок)"
            if lines[idx[-1]] != new:
                lines[idx[-1]] = new
                changed.append(k)
        else:
            lines.append(new)
            changed.append(k)
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    f.chmod(stat.S_IRUSR | stat.S_IWUSR)
    print(f"  {rel}: {'створено з .env.example; ' if created else ''}{', '.join(changed) or 'без змін'}")
    if created:
        print(f"    ↳ заповніть секрети в {rel} (паролі, токени) перед першим запуском")
PY
echo "Готово. Далі: bash server/dcentralized.sh start"
