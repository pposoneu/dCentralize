#!/usr/bin/env bash
# Strike — керування на Linux-сервері (те саме, що strike.ps1 на Windows). Запускати з будь-якої теки:
#   bash Strike/strike.sh start                 — перший запуск / оновлення (збирає й запускає все)
#   bash Strike/strike.sh stop                  — зупинити
#   bash Strike/strike.sh status                — стан контейнерів і синхронізації
#   bash Strike/strike.sh sync [--force]        — синхронізувати з SPILKA зараз
#   bash Strike/strike.sh regenerate a@b.c ...  — нові паролі вказаним особам (архів — в особисті Strike Голові)
#   bash Strike/strike.sh regenerate-all        — нові паролі ВСІМ (з підтвердженням)
#   bash Strike/strike.sh archive-password      — пароль до архівів з обліковими даними
#   bash Strike/strike.sh shared-secret         — спільний секрет для .env SPILKA (STRIKE_SHARED_SECRET)
#   bash Strike/strike.sh notify-secret [vnesok] — секрет сповіщень для .env VNESOK (STRIKE_NOTIFY_SECRET)
#   bash Strike/strike.sh logs [сервіс]         — журнали (напр. strike-core, synapse, caddy)
#   bash Strike/strike.sh trust                 — тестовий режим (tls internal): довіряти сертифікату Caddy
set -euo pipefail
cd "$(dirname "$0")"

ensure_env() {
  if [ ! -f .env ]; then
    cp .env.example .env && chmod 600 .env
    echo "Створено .env із зразка. Заповніть домен (або bash ../server/configure.sh) і запустіть ще раз."
    exit 1
  fi
  mkdir -p secrets generated export recordings ../server/public/source
  chmod 700 secrets
  for n in dcentralized-link dcentralized-web; do
    docker network inspect "$n" >/dev/null 2>&1 || docker network create "$n" >/dev/null
  done
}

cmd="${1:-status}"; shift || true
case "$cmd" in
  start)
    ensure_env
    # спершу конфігурація (init), потім решта: інакше Docker створює теки на місці ще не згенерованих файлів
    docker compose build
    docker compose run --rm init
    docker compose up -d --remove-orphans
    # змонтовані конфігурації (homeserver.yaml, strike_guard, Caddyfile) Docker сам не перечитує — перезапуск
    # Element копіює config.json (теми, модуль) лише під час запуску контейнера — перезапускаємо й його
    docker compose restart synapse caddy element >/dev/null
    echo "Strike запускається. Перший старт — кілька хвилин (база, сертифікати)."
    echo "Архів із логінами й паролями — у теці export/credentials (найперший — лише там)."
    if grep -Eq '^\s*CADDY_TLS_DIRECTIVE\s*=\s*tls internal' .env; then
      echo "Тестовий сертифікат (tls internal): один раз виконайте bash strike.sh trust."
    fi ;;
  trust)   # тестовий режим (tls internal): кореневий сертифікат Caddy — у довірені цього комп'ютера
    mkdir -p secrets
    docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt secrets/caddy-local-root.crt \
      || { echo "Сертифіката ще немає: запустіть Strike і відкрийте його в браузері один раз."; exit 1; }
    if [ -d /usr/local/share/ca-certificates ]; then
      sudo cp secrets/caddy-local-root.crt /usr/local/share/ca-certificates/caddy-local-root.crt && sudo update-ca-certificates
    else
      echo "Додайте secrets/caddy-local-root.crt до довірених сертифікатів системи вручну."
    fi
    echo "Chrome/Firefox у Linux мають власне сховище: Налаштування → Сертифікати → Центри сертифікації → Імпорт." ;;
  stop) docker compose down ;;
  status)
    docker compose ps
    docker compose exec -T strike-core python -m strike_core status ;;
  sync) docker compose exec -T strike-core python -m strike_core sync "$@" ;;
  regenerate)
    [ $# -gt 0 ] || { echo "Вкажіть e-mail: bash strike.sh regenerate person@pposoneu.org"; exit 2; }
    docker compose exec -T strike-core python -m strike_core regenerate "$@" ;;
  regenerate-all)
    read -r -p "Усі посадові особи отримають нові паролі, старі сеанси завершаться. Напишіть ТАК: " answer
    [ "$answer" = "ТАК" ] || { echo "Скасовано."; exit 1; }
    docker compose exec -T strike-core python -m strike_core regenerate --all --confirm ТАК ;;
  archive-password) cat secrets/credentials_archive_password; echo ;;
  shared-secret) cat secrets/strike_shared_secret; echo ;;
  notify-secret)
    f="secrets/notify_${1:-vnesok}_secret"
    [ -f "$f" ] || { echo "Секрету ще немає: запустіть Strike і перевірте STRIKE_NOTIFY_CLIENTS у .env."; exit 1; }
    cat "$f"; echo ;;
  notify)   # bash strike.sh notify адресат@pposoneu.org "текст" — повідомлення від бота Strike (нагляд за сервером)
    to="${1:?адресат}"; shift
    docker compose exec -T strike-core python -m strike_core notify --to "$to" --text "$*" ;;
  logs) if [ $# -gt 0 ]; then docker compose logs -f --tail 200 "$@"; else docker compose logs -f --tail 100; fi ;;
  *) sed -n '2,13p' "$0"; exit 2 ;;
esac
