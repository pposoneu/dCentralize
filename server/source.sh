#!/usr/bin/env bash
# dcentralized: архів вихідного коду запущеної версії — для посилання «Вихідний код (AGPL)» (https://<будь-який сайт>/source/).
# GNU AGPL-3.0, розділ 13: користувачам змінених програм у мережі (VNESOK на основі Firefly III, Strike на основі
# Synapse/Element, SPILKA) треба запропонувати вихідний код. Архів роздає Caddy з server/public/source.
# До архіву НЕ потрапляють: .env, secrets, ключі, дані, імпорт, експорт, записи, резервні копії, вміст вікі й документи
# (дані, не код).
# Запускайте після кожного оновлення коду: bash server/source.sh
set -euo pipefail
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
DEST="${SOURCE_DEST:-$SRV/public/source}"
mkdir -p "$DEST"
STAMP="$(date +%Y-%m-%d)"
REV=""
[ -d "$ROOT/.git" ] && REV="-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || true)"
NAME="dcentralized-source-$STAMP$REV.tar.gz"
TMP="$(mktemp)"
tar -C "$ROOT" \
  --exclude='.env' --exclude='.env.test' --exclude='.db.env' --exclude='*.env.local' --exclude='server.env' \
  --exclude='*/secrets' --exclude='*/keys' --exclude='*.key' --exclude='*.pem' --exclude='credentials*.json' \
  --exclude='./SPILKA/import' --exclude='./SPILKA/export' --exclude='./SPILKA/consume' \
  --exclude='./VNESOK/import' --exclude='./profBOT/data' --exclude='./profBOT/secrets' \
  --exclude='./Strike/export' --exclude='./Strike/recordings' --exclude='./Strike/generated' \
  --exclude='./_backup' --exclude='./_patches' --exclude='./Claude outputs' --exclude='./server/public' \
  --exclude='.git' --exclude='*/node_modules' --exclude='*/__pycache__' --exclude='*.pyc' --exclude='*.db' \
  --exclude='*.db-wal' --exclude='*.db-shm' --exclude='*.sqlite' --exclude='*.log' \
  --exclude='./profBOT/.python' --exclude='*/_to_delete' --exclude='./profBOT/documents' \
  --exclude='./PPOSwiki/vault' --exclude='./PPOSwiki/site' --exclude='./PPOSwiki/*.html' \
  -czf "$TMP" .
# запобіжник: жодного файлу з секретами чи приватними ключами
if tar -tzf "$TMP" | grep -Eiq '(^|/)(\.env|\.db\.env|server\.env)$|\.(key|pem)$|(^|/)secrets/'; then
  rm -f "$TMP"; echo "Зупинено: в архів потрапив файл із секретами — перевірте винятки."; exit 1
fi
if tar -xzOf "$TMP" 2>/dev/null | grep -aq -- '-----BEGIN [A-Z ]*PRIVATE KEY-----'; then
  rm -f "$TMP"; echo "Зупинено: в архіві знайдено приватний ключ — перевірте файли."; exit 1
fi
mv "$TMP" "$DEST/$NAME"
chmod 644 "$DEST/$NAME"
(cd "$DEST" && sha256sum "$NAME" > "$NAME.sha256")
ls -1t "$DEST"/dcentralized-source-*.tar.gz | tail -n +4 | while read -r old; do rm -f "$old" "$old.sha256"; done
cat > "$DEST/README.txt" <<TXT
dcentralized (ППОС ОНЕУ) — вихідний код запущеної версії.
Власний код: GNU AGPL-3.0-or-later (файл LICENSE в архіві); сторонні компоненти й винятки — NOTICE.md.
Не входять: вміст вікі, документи й дані модулів.
Останній архів: $NAME ($(du -h "$DEST/$NAME" | cut -f1)), контрольна сума — $NAME.sha256.
TXT
echo "Готово: $DEST/$NAME — доступно за адресою https://<сайт>/source/"
