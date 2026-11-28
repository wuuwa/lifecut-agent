#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
  printf '%s\n' 'Usage: restore-drill.sh backup.dump.age /path/to/age-identity' >&2
  exit 2
fi
backup="$1"
key="$2"
instance="lifecut-restore-$(date +%s)-$$"
start=$SECONDS
docker run -d --rm --name "$instance" -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18-alpine >/dev/null
trap 'docker stop "$instance" >/dev/null' EXIT
for ((i=0; i<30; i++)); do
  if docker exec "$instance" pg_isready -h 127.0.0.1 -q; then break; fi
  sleep 1
done
docker exec "$instance" createdb -U postgres lifecut_drill
age --decrypt --identity "$key" "$backup" |
  docker exec -i "$instance" pg_restore -U postgres -d lifecut_drill --exit-on-error --no-owner
docker exec "$instance" psql -U postgres -d lifecut_drill -v ON_ERROR_STOP=1 -c   'SELECT version_num FROM alembic_version; SELECT count(*) FROM accounts; SELECT count(*) FROM resources; SELECT count(*) FROM messages;'
printf 'Restore elapsed seconds: %s\n' "$((SECONDS - start))"
