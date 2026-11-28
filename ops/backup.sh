#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AGE_RECIPIENT:?Set AGE_RECIPIENT to an age public recipient}"
: "${LIFECUT_BACKUP_DIR:?Set LIFECUT_BACKUP_DIR to a private backup directory}"
umask 077
mkdir -p "$LIFECUT_BACKUP_DIR"
file="$LIFECUT_BACKUP_DIR/lifecut-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
temp="$(mktemp "$LIFECUT_BACKUP_DIR/.lifecut-backup.XXXXXX")"
trap 'rm -f "$temp"' EXIT
docker compose exec -T db pg_dump -U lifecut -d lifecut --format=custom --no-owner |
  age --encrypt --recipient "$AGE_RECIPIENT" > "$temp"
mv "$temp" "$file"
find "$LIFECUT_BACKUP_DIR" -type f -name 'lifecut-*.dump.age' -mtime +6 -delete
printf '%s\n' "$file"
