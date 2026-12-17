#!/usr/bin/env bash
# dcentralized: керування всіма модулями на сервері (Linux).
#   bash server/dcentralized.sh start            — запустити / оновити все (у правильному порядку)
#   bash server/dcentralized.sh stop             — зупинити все
#   bash server/dcentralized.sh restart
#   bash server/dcentralized.sh status           — стан контейнерів
#   bash server/dcentralized.sh update           — git pull (якщо код у git), перезбирання, запуск, прибирання образів
#   bash server/dcentralized.sh logs <модуль> [сервіс]   — журнали (SPILKA, VNESOK, PPOSwiki, Strike, profBOT, Ollama)
#   bash server/dcentralized.sh backup | health | source
set -euo pipefail
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
MODULES=(Ollama SPILKA VNESOK PPOSwiki Strike profBOT)

compose() {   # compose <модуль> <аргументи docker compose…>
  local m="$1"; shift
  if [ "$m" = profBOT ]; then
    (cd "$ROOT/profBOT" && docker compose -p profbot --env-file .env "$@")
  else
    (cd "$ROOT/$m" && docker compose "$@")
  fi
}

present() { [ -f "$ROOT/$1/docker-compose.yml" ]; }

networks() {
  for n in dcentralized-link dcentralized-web; do
    docker network inspect "$n" >/dev/null 2>&1 || docker network create "$n" >/dev/null
  done
  mkdir -p "$SRV/public/source"
}

start_one() {
  local m="$1"
  present "$m" || return 0
  if [ "$m" != Ollama ] && [ ! -f "$ROOT/$m/.env" ]; then
    echo "  $m: немає .env — пропущено (bash server/configure.sh, потім заповніть секрети)"; return 0
  fi
  echo "▶ $m"
  case "$m" in
    Strike) bash "$ROOT/Strike/strike.sh" start ;;
    Ollama) compose Ollama up -d
            compose Ollama run --rm model-pull >/dev/null 2>&1 || echo "  Ollama: модель не завантажено (немає мережі?) — повторіть пізніше" ;;
    *)      compose "$m" up -d --build --remove-orphans ;;
  esac
}

cmd="${1:-status}"; shift || true
case "$cmd" in
  start)
    networks
    for m in "${MODULES[@]}"; do start_one "$m"; done
    echo "Готово. Стан: bash server/dcentralized.sh status" ;;
  stop)
    for ((i=${#MODULES[@]}-1; i>=0; i--)); do m="${MODULES[$i]}"; present "$m" && { echo "■ $m"; compose "$m" stop; }; done ;;
  restart)
    "$0" stop; "$0" start ;;
  status)
    for m in "${MODULES[@]}"; do
      present "$m" || continue
      echo "── $m"
      compose "$m" ps --format 'table {{.Name}}\t{{.State}}\t{{.Status}}' 2>/dev/null | tail -n +2 | sed 's/^/  /'
    done ;;
  update)
    if [ -d "$ROOT/.git" ]; then git -C "$ROOT" pull --ff-only; else echo "Код не в git — оновіть файли вручну (rsync із ПК)."; fi
    "$0" start
    docker image prune -f >/dev/null && echo "Старі образи прибрано." ;;
  logs)
    m="${1:?Вкажіть модуль: SPILKA, VNESOK, PPOSwiki, Strike, profBOT, Ollama}"; shift || true
    compose "$m" logs -f --tail 200 "$@" ;;
  backup) bash "$SRV/backup.sh" ;;
  health) bash "$SRV/healthcheck.sh" ;;
  source) bash "$SRV/source.sh" ;;
  *) sed -n '2,10p' "$0"; exit 2 ;;
esac
