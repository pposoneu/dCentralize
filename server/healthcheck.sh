#!/usr/bin/env bash
# dcentralized: нагляд. Кожні 15 хв (systemd: dcentralized-health.timer); вручну: bash server/healthcheck.sh
# Перевіряє контейнери всіх модулів, HTTPS-адреси, строк дії сертифікатів, місце на диску, пам'ять і останню
# резервну копію. Коли перелік проблем змінюється (нова або все відновилось) — повідомлення від бота Strike
# (HEALTH_NOTIFY у server.env). Код виходу 1, якщо є проблеми.
set -uo pipefail
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
[ -f "$SRV/server.env" ] && { set -a; . "$SRV/server.env"; set +a; }
STATE_DIR=/var/lib/dcentralized; [ -w "$STATE_DIR" ] || STATE_DIR="$SRV"
STATE="$STATE_DIR/health.state"
problems=()
add() { problems+=("$*"); }

compose() {
  local m="$1"; shift
  if [ "$m" = profBOT ]; then (cd "$ROOT/profBOT" && docker compose -p profbot --env-file .env "$@")
  else (cd "$ROOT/$m" && docker compose "$@"); fi
}

docker info >/dev/null 2>&1 || add "Docker не відповідає"
for m in Ollama SPILKA VNESOK PPOSwiki Strike profBOT; do
  [ -f "$ROOT/$m/docker-compose.yml" ] || continue
  [ "$m" = Ollama ] || [ -f "$ROOT/$m/.env" ] || continue
  out="$(compose "$m" ps -a --format '{{.Service}}|{{.State}}|{{.Health}}' 2>/dev/null)" || { add "$m: docker compose не відповідає"; continue; }
  [ -n "$out" ] || { add "$m: не запущено"; continue; }
  while IFS='|' read -r svc st health; do
    case "$svc" in init|model-pull) continue ;; esac
    [ "$st" = running ] || add "$m/$svc: $st"
    [ "$health" = unhealthy ] && add "$m/$svc: несправний (healthcheck)"
  done <<< "$out"
done

url() {   # url <назва> <адреса>: будь-яка відповідь < 500 — сервіс живий (вхід, переадресація)
  local code
  code="$(curl -sS -o /dev/null -m 20 -w '%{http_code}' "$2" 2>/dev/null)" || code=000
  { [ "$code" -ge 200 ] && [ "$code" -lt 500 ]; } || add "$1: $2 → HTTP $code"
}
cert() {
  local end days
  end="$(echo | timeout 15 openssl s_client -servername "$1" -connect "$1:443" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)"
  [ -n "$end" ] || { add "$1: сертифікат не прочитано"; return; }
  days=$(( ( $(date -d "$end" +%s) - $(date +%s) ) / 86400 ))
  [ "$days" -ge "${HEALTH_CERT_DAYS:-14}" ] || add "$1: сертифікат діє ще $days дн."
}
[ -n "${STRIKE_HOST:-}" ] && { url Strike "https://$STRIKE_HOST/_matrix/client/versions"; cert "$STRIKE_HOST"; }
[ -n "${SPILKA_HOST:-}" ] && { url SPILKA "https://$SPILKA_HOST/"; cert "$SPILKA_HOST"; }
[ -n "${VNESOK_HOST:-}" ] && { url VNESOK "https://$VNESOK_HOST/"; cert "$VNESOK_HOST"; }
[ -n "${WIKI_HOST:-}" ] && { url PPOSwiki "https://$WIKI_HOST/"; cert "$WIKI_HOST"; }

for d in / "$(docker info -f '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)"; do
  [ -d "$d" ] || continue
  used="$(df -P "$d" | awk 'NR==2{gsub("%","",$5); print $5}')"
  [ "${used:-0}" -lt 90 ] || add "диск $d заповнено на ${used}%"
done
avail_mb=$(( $(awk '/MemAvailable/{print $2}' /proc/meminfo) / 1024 ))
[ "$avail_mb" -ge 300 ] || add "вільної пам'яті лише ${avail_mb} МБ"

last="${BACKUP_DIR:-/var/backups/dcentralized}/last.json"
if [ -f "$last" ]; then
  python3 - "$last" <<'PY' || add "резервна копія: $(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print('помилки — ' + ', '.join(d.get('errors') or []) if not d.get('ok') else 'остання — понад 30 год тому')" "$last" 2>/dev/null)"
import json, sys, time
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("ok") and time.time() - d.get("at", 0) < 30 * 3600 else 1)
PY
else
  add "резервних копій ще не було (server/backup.sh)"
fi

summary="$(printf '%s\n' "${problems[@]+"${problems[@]}"}" | sed '/^$/d' | sort)"
old="$(cat "$STATE" 2>/dev/null || true)"
if [ -n "$summary" ]; then echo "Проблеми:"; echo "$summary" | sed 's/^/  • /'; else echo "Усе працює."; fi
if [ "$summary" != "$old" ]; then
  printf '%s' "$summary" > "$STATE"
  if [ -n "${HEALTH_NOTIFY:-}" ] && [ -f "$ROOT/Strike/.env" ]; then
    if [ -n "$summary" ]; then
      text="⚠️ Сервер dcentralized ($(hostname)): є проблеми"$'\n'"$(echo "$summary" | sed 's/^/• /')"
    else
      text="✅ Сервер dcentralized ($(hostname)): усе знову працює"
    fi
    bash "$ROOT/Strike/strike.sh" notify "$HEALTH_NOTIFY" "$text" >/dev/null 2>&1 \
      || echo "(сповіщення не надіслано — Strike недоступний; див. журнал: journalctl -u dcentralized-health)"
  fi
fi
[ -z "$summary" ]
