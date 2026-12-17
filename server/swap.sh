#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  dcentralized · файл підкачки (swap) для сервера Ubuntu 24.04
#
#  Запуск на сервері:   sudo bash swap.sh          (типово 4 ГБ)
#                        sudo bash swap.sh 6G       (інший розмір)
#
#  Що робить: створює /swapfile, вмикає його, додає в /etc/fstab (діє після
#  перезавантаження) і налаштовує ядро так, щоб swap був лише запасом на піки
#  (vm.swappiness=10): Ollama, розпізнавання мовлення і запис засідань Strike
#  одночасно можуть на хвилину перевищити 10 ГБ пам'яті — тоді сервер не
#  «вбиває» процеси, а тимчасово скидає неактивні сторінки на диск.
#  Повторний запуск безпечний: якщо swap уже є, нічого не змінюється.
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SIZE="${1:-4G}"
SWAPFILE=/swapfile
SYSCTL_FILE=/etc/sysctl.d/99-dcentralized-swap.conf

say()  { printf '\033[1;35m[swap]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[swap] ПОМИЛКА:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "запустіть через sudo: sudo bash $0 ${SIZE}"

[[ "$SIZE" =~ ^[1-9][0-9]*[GM]$ ]] || fail "розмір вказується як 4G або 4096M (зараз: ${SIZE})"
if [[ "$SIZE" == *G ]]; then SIZE_MB=$(( ${SIZE%G} * 1024 )); else SIZE_MB=${SIZE%M}; fi

# 1. Swap уже є?
if [ -n "$(swapon --show --noheadings)" ]; then
    say "swap уже ввімкнено — нічого не змінюю:"
    swapon --show
    free -h
    exit 0
fi

# 2. Чи дозволяє віртуалізація swap (у контейнерах OpenVZ/LXC — ні)
VIRT="$(systemd-detect-virt 2>/dev/null || true)"
case "$VIRT" in
    openvz|lxc|lxc-libvirt)
        fail "сервер працює в контейнері (${VIRT}) — власний swap там заборонений; попросіть хостинг увімкнути його або перейдіть на KVM-тариф" ;;
esac

# 3. Чи вистачає місця на диску (розмір swap + 5 ГБ запасу)
FREE_MB=$(df --output=avail -m / | tail -1 | tr -d ' ')
NEED_MB=$(( SIZE_MB + 5120 ))
[ "$FREE_MB" -ge "$NEED_MB" ] || fail "на диску вільно ${FREE_MB} МБ, потрібно щонайменше ${NEED_MB} МБ"

# 4. Створення файлу
if [ -e "$SWAPFILE" ]; then
    fail "${SWAPFILE} уже існує, але не ввімкнений — перевірте вручну (swapon ${SWAPFILE} або видаліть його)"
fi
FSTYPE="$(findmnt -no FSTYPE /)"
say "створюю ${SWAPFILE} (${SIZE}, файлова система ${FSTYPE})…"
if [ "$FSTYPE" = "btrfs" ]; then
    btrfs filesystem mkswapfile --size "${SIZE_MB}m" "$SWAPFILE"
else
    fallocate -l "${SIZE_MB}M" "$SWAPFILE" 2>/dev/null \
        || dd if=/dev/zero of="$SWAPFILE" bs=1M count="$SIZE_MB" status=progress
    chmod 600 "$SWAPFILE"
    mkswap "$SWAPFILE" >/dev/null
fi
chmod 600 "$SWAPFILE"
swapon "$SWAPFILE"

# 5. Автоматичне ввімкнення після перезавантаження
if ! grep -qE "^[[:space:]]*${SWAPFILE}[[:space:]]" /etc/fstab; then
    cp /etc/fstab /etc/fstab.bak-dcentralized
    echo "${SWAPFILE} none swap sw 0 0" >> /etc/fstab
    say "додано в /etc/fstab (копія попереднього — /etc/fstab.bak-dcentralized)"
fi

# 6. Swap — лише запас: ядро тримає робочі дані в пам'яті, доки це можливо
cat > "$SYSCTL_FILE" <<'EOF'
# dcentralized: swap лише на піки навантаження
vm.swappiness=10
vm.vfs_cache_pressure=50
EOF
sysctl -q -p "$SYSCTL_FILE"

say "готово:"
swapon --show
free -h
