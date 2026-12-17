#!/usr/bin/env bash
# dcentralized: резервна копія. Щодня о 03:30 (systemd: dcentralized-backup.timer); вручну: sudo bash server/backup.sh
# Входить: дампи баз (Postgres SPILKA і Strike, MariaDB VNESOK), знімки SQLite рушіїв і бота, томи Docker із файлами
# (архів Paperless, вкладення Firefly, медіа Synapse, ключі каналів link v1, сертифікати Caddy) і теки модулів
# (.env, secrets, пакети імпорту, дані бота, записи засідань). Моделі Ollama не копіюються (завантажуються знову).
# Шифрування — AES-256 (openssl, пароль із BACKUP_PASSPHRASE_FILE). Відновлення — server/README.md.
set -euo pipefail
SRV="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SRV")"
[ -f "$SRV/server.env" ] && { set -a; . "$SRV/server.env"; set +a; }
BACKUP_DIR="${BACKUP_DIR:-/var/backups/dcentralized}"
KEEP="${BACKUP_KEEP_DAYS:-14}"
PASS="${BACKUP_PASSPHRASE_FILE:-}"
TS="$(date +%Y-%m-%d_%H%M)"
OUT="$BACKUP_DIR/$TS"
umask 077
mkdir -p "$OUT"
errors=()

compose() {
  local m="$1"; shift
  if [ "$m" = profBOT ]; then (cd "$ROOT/profBOT" && docker compose -p profbot --env-file .env "$@")
  else (cd "$ROOT/$m" && docker compose "$@"); fi
}
running() { [ -f "$ROOT/$1/docker-compose.yml" ] && compose "$1" ps --status running --services 2>/dev/null | grep -qx "$2"; }
envval() { grep -E "^$2=" "$ROOT/$1" 2>/dev/null | tail -1 | cut -d= -f2- || true; }
step() { local name="$1"; shift; if "$@"; then echo "  ✓ $name"; else echo "  ✗ $name"; errors+=("$name"); fi; }

dump_spilka() {
  local u n; u="$(envval SPILKA/.env PAPERLESS_DBUSER)"; n="$(envval SPILKA/.env PAPERLESS_DBNAME)"
  compose SPILKA exec -T db pg_dump -U "${u:-paperless}" -Fc "${n:-paperless}" > "$OUT/spilka-postgres.dump"
}
dump_strike() { compose Strike exec -T postgres pg_dump -U synapse -Fc synapse > "$OUT/strike-postgres.dump"; }
dump_vnesok() {
  local u p n; u="$(envval VNESOK/.env DB_USERNAME)"; p="$(envval VNESOK/.env DB_PASSWORD)"; n="$(envval VNESOK/.env DB_DATABASE)"
  compose VNESOK exec -T -e MYSQL_PWD="$p" db mariadb-dump --single-transaction --routines --triggers \
    -u "${u:-firefly}" "${n:-firefly}" | zstd -q -T0 > "$OUT/vnesok-mariadb.sql.zst"
}
snapshot() {   # узгоджені копії SQLite (рушії, бот) поруч з оригіналами — потрапляють у копію тому/теки
  compose "$1" exec -T "$2" python - "$3" <<'PY'
import sqlite3, sys
from pathlib import Path
root = Path(sys.argv[1])
out = root / "_backup_snapshot"
out.mkdir(exist_ok=True)
n = 0
for p in root.rglob("*.db"):
    if out in p.parents:
        continue
    dst = out / str(p.relative_to(root)).replace("/", "__")
    src = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    src.backup(d)
    d.close(); src.close(); n += 1
print(f"    знімків SQLite: {n}")
PY
}
volumes() {
  local m proj v key
  for m in SPILKA VNESOK PPOSwiki Strike; do
    [ -f "$ROOT/$m/docker-compose.yml" ] || continue
    proj="$(cd "$ROOT/$m" && docker compose config --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')" || continue
    for v in $(docker volume ls -q --filter "label=com.docker.compose.project=$proj"); do
      key="$(docker volume inspect -f '{{index .Labels "com.docker.compose.volume"}}' "$v")"
      case "$key" in pgdata|pg|firefly_db|redisdata|caddy_config) continue ;; esac   # бази — дампами вище
      step "том $v" docker run --rm -v "$v":/v:ro -v "$OUT":/out docker.io/library/alpine:3.24.4 \
        sh -c "tar -C /v -cf - . | gzip -1 > /out/volume-$v.tar.gz"
    done
  done
}
files() {
  local excl=(--exclude='*/node_modules' --exclude='*/__pycache__' --exclude='./_backup' --exclude='./_patches'
              --exclude='./server/public/source')
  [ "${BACKUP_RECORDINGS:-1}" = 1 ] || excl+=(--exclude='./Strike/recordings')
  tar -C "$ROOT" "${excl[@]}" -cf - . | zstd -q -T0 > "$OUT/dcentralized-files.tar.zst"
}

echo "dcentralized: резервна копія $TS → $OUT"
running SPILKA db && step "SPILKA: база Postgres" dump_spilka
running VNESOK db && step "VNESOK: база MariaDB" dump_vnesok
running Strike postgres && step "Strike: база Postgres" dump_strike
running SPILKA docs-engine && step "SPILKA: знімок SQLite" snapshot SPILKA docs-engine /data
running VNESOK corp-engine && step "VNESOK: знімок SQLite" snapshot VNESOK corp-engine /data
running Strike strike-core && step "Strike: знімок SQLite" snapshot Strike strike-core /data
running profBOT bot && step "profBOT: знімок SQLite" snapshot profBOT bot /app/data
volumes
step "теки модулів (.env, secrets, імпорт, дані бота, записи)" files

if [ -n "$PASS" ] && [ -s "$PASS" ]; then
  for f in "$OUT"/*; do
    openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:$PASS" -in "$f" -out "$f.enc" && rm -f "$f" \
      || errors+=("шифрування $(basename "$f")")
  done
  enc=true
else
  echo "  ! без шифрування (BACKUP_PASSPHRASE_FILE не задано)"; enc=false
fi
(cd "$OUT" && sha256sum -- * > SHA256SUMS)
size="$(du -sh "$OUT" | cut -f1)"

find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime +"$KEEP" -exec rm -rf {} +
if [ -n "${BACKUP_RSYNC_TARGET:-}" ]; then
  step "копія на $BACKUP_RSYNC_TARGET" rsync -a --delete "$BACKUP_DIR/" "$BACKUP_RSYNC_TARGET/"
fi

ok=true; [ ${#errors[@]} -eq 0 ] || ok=false
python3 - "$BACKUP_DIR/last.json" "$TS" "$OUT" "$ok" "$enc" "$size" "${errors[@]+"${errors[@]}"}" <<'PY'
import json, sys, time
path, ts, out, ok, enc, size, *errors = sys.argv[1:]
json.dump({"at": time.time(), "name": ts, "dir": out, "ok": ok == "true", "encrypted": enc == "true", "size": size,
           "errors": errors}, open(path, "w"), ensure_ascii=False, indent=1)
PY
if $ok; then echo "Готово: $size."; else echo "Завершено з помилками: ${errors[*]}"; exit 1; fi
