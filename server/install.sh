#!/usr/bin/env bash
# dcentralized: підготовка VPS (Ubuntu 24.04 LTS). Повторний запуск безпечний.
#   sudo bash server/install.sh
# Встановлює: Docker Engine + Compose (офіційний репозиторій Docker), git, ufw, fail2ban, unattended-upgrades,
# rsync, zstd, jq, openssl; вмикає брандмауер, автоматичні оновлення безпеки, swap 4 ГБ, мережі Docker,
# щоденні резервні копії й нагляд (systemd-таймери). Caddy окремо не встановлюється — він працює в контейнері
# Strike (єдина точка входу HTTPS для strike., spilka., vnesok., wiki.).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Запустіть через sudo: sudo bash $0"; exit 1; }
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
. /etc/os-release
[ "${ID:-}" = ubuntu ] || echo "Увага: скрипт перевірено на Ubuntu 24.04 LTS (тут — ${PRETTY_NAME:-невідома система})"
export DEBIAN_FRONTEND=noninteractive

step() { printf '\n\033[1;35m▶ %s\033[0m\n' "$*"; }

step "Пакети системи"
apt-get update -q
apt-get -y -q upgrade
apt-get install -y -q ca-certificates curl gnupg git ufw fail2ban unattended-upgrades rsync zstd jq python3 openssl

step "Docker Engine + Compose"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
if [ ! -f /etc/docker/daemon.json ]; then
  # журнали контейнерів не розростаються; контейнери живуть під час оновлення самого Docker
  printf '{\n  "log-driver": "local",\n  "log-opts": {"max-size": "20m", "max-file": "5"},\n  "live-restore": true\n}\n' > /etc/docker/daemon.json
fi
systemctl enable docker >/dev/null
systemctl restart docker
docker version --format 'Docker {{.Server.Version}}'
docker compose version
for n in dcentralized-link dcentralized-web; do
  docker network inspect "$n" >/dev/null 2>&1 || docker network create "$n" >/dev/null
done
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
  usermod -aG docker "$SUDO_USER" && echo "Користувача $SUDO_USER додано до групи docker (діє після нового входу)"
fi

step "Брандмауер (ufw)"
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow OpenSSH >/dev/null
ufw allow 80/tcp >/dev/null           # HTTP → HTTPS, видача сертифікатів
ufw allow 443/tcp >/dev/null          # HTTPS
ufw allow 443/udp >/dev/null          # HTTP/3
ufw allow 7881/tcp >/dev/null         # LiveKit (відеозасідання через TCP)
ufw allow 50100:50200/udp >/dev/null  # LiveKit (медіа)
ufw --force enable >/dev/null
ufw status | sed -n '1,20p'
echo "Порти 8000/8080/8090 (SPILKA, VNESOK, вікі) слухають лише 127.0.0.1 — ззовні тільки через HTTPS."

step "Автоматичні оновлення безпеки, fail2ban"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF
systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true
systemctl enable --now fail2ban >/dev/null 2>&1 || true

step "Swap"
bash "$SRV/swap.sh" || true

step "Каталоги, пароль резервних копій"
mkdir -p /var/backups/dcentralized /var/lib/dcentralized "$SRV/public/source"
chmod 700 /var/backups/dcentralized /var/lib/dcentralized
if [ ! -s /root/.dcentralized-backup-pass ]; then
  (umask 077; openssl rand -base64 33 > /root/.dcentralized-backup-pass)
  echo "Створено /root/.dcentralized-backup-pass — ЗБЕРЕЖІТЬ копію цього пароля окремо від сервера:"
  echo "  sudo cat /root/.dcentralized-backup-pass"
fi
chmod +x "$SRV"/*.sh "$ROOT/Strike/strike.sh" 2>/dev/null || true
[ -f "$SRV/server.env" ] || { cp "$SRV/server.env.example" "$SRV/server.env"; chmod 600 "$SRV/server.env"; }

step "Щоденні резервні копії й нагляд (systemd)"
for u in "$SRV"/systemd/*.service "$SRV"/systemd/*.timer; do
  sed "s|@ROOT@|$ROOT|g" "$u" > "/etc/systemd/system/$(basename "$u")"
done
systemctl daemon-reload
systemctl enable --now dcentralized-backup.timer dcentralized-health.timer >/dev/null
systemctl list-timers 'dcentralized-*' --no-pager | sed -n '1,5p'

cat <<NEXT

Готово. Далі:
  1. DNS: A-записи strike., spilka., vnesok., wiki.pposoneu.org → IP цього сервера.
  2. nano $SRV/server.env      — домени й пошта (за потреби)
  3. bash $SRV/configure.sh    — адреси в .env модулів (секрети в .env заповніть, якщо .env щойно створено)
  4. Перенесіть дані з ПК (див. server/README.md, «Перенесення»), потім: bash $SRV/dcentralized.sh start
  5. bash $SRV/source.sh       — архів вихідного коду для посилання «Вихідний код (AGPL)»
Рекомендовано: вхід лише за SSH-ключем (PasswordAuthentication no у /etc/ssh/sshd_config.d/), окремий користувач із sudo.
NEXT
