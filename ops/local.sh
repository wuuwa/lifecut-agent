#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
artifacts="$root/artifacts"
container=lifecut-v2-local-db
mkdir -p "$artifacts"
export APP_ORIGIN=http://localhost:5173 SECURE_COOKIE=false
export DATABASE_URL="postgresql+psycopg://lifecut:lifecut@127.0.0.1:55432/lifecut"

running() {
  local file="$1"
  local marker="$2"
  [[ -f "$file" ]] && ps -p "$(cat "$file")" -o command= | grep -Fq "$marker"
}

stop_service() {
  local name="$1"
  local marker="$2"
  if running "$artifacts/$name.pid" "$marker"; then kill "$(cat "$artifacts/$name.pid")"; fi
  rm -f "$artifacts/$name.pid"
}

model_env=()
if [[ -f "$root/.env.model.local" ]]; then
  model_env=(uv run --locked --no-sync --env-file "$root/.env.model.local" --)
fi

case "${1:-start}" in
  start|reload-model)
    if [[ "${1:-}" == "reload-model" ]]; then
      stop_service worker lifecut.worker
      stop_service api lifecut.api:app
      for ((i=0; i<20; i++)); do
        if ! curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1; then break; fi
        sleep .25
      done
    fi
    if ! docker inspect "$container" >/dev/null 2>&1; then
      docker run -d --name "$container" -e POSTGRES_DB=lifecut -e POSTGRES_USER=lifecut \
        -e POSTGRES_PASSWORD=lifecut -p 127.0.0.1:55432:5432 -v "$container:/var/lib/postgresql" postgres:18-alpine >/dev/null
    elif [[ "$(docker inspect -f '{{.State.Running}}' "$container")" != "true" ]]; then
      docker start "$container" >/dev/null
    fi
    for ((i=0; i<30; i++)); do
      if docker exec "$container" pg_isready -h 127.0.0.1 -U lifecut -d lifecut -q; then break; fi
      sleep 1
    done
    (cd backend && uv sync --locked && .venv/bin/alembic upgrade head)
    if [[ ! -f "$artifacts/local-login.txt" ]]; then
      (umask 077; backend/.venv/bin/python -c 'import secrets; print("lifecut"); print(secrets.token_urlsafe(20))' > "$artifacts/local-login.txt")
    fi
    (cd backend && LIFECUT_USERNAME="$(sed -n '1p' "$artifacts/local-login.txt")" \
      LIFECUT_PASSWORD="$(sed -n '2p' "$artifacts/local-login.txt")" .venv/bin/python -m lifecut.admin init)
    if [[ ! -d frontend/node_modules ]]; then (cd frontend && npm ci --no-fund); fi
    (
      cd backend
      if ! running "$artifacts/api.pid" "lifecut.api:app"; then
        nohup "${model_env[@]}" .venv/bin/uvicorn lifecut.api:app --host 127.0.0.1 --port 8000 --no-access-log > "$artifacts/api.log" 2>&1 &
        echo $! > "$artifacts/api.pid"
      fi
      if ! running "$artifacts/worker.pid" "lifecut.worker"; then
        nohup "${model_env[@]}" .venv/bin/python -m lifecut.worker > "$artifacts/worker.log" 2>&1 &
        echo $! > "$artifacts/worker.pid"
      fi
    )
    (
      cd frontend
      if ! running "$artifacts/frontend.pid" "vite"; then
        nohup node node_modules/vite/bin/vite.js --strictPort > "$artifacts/frontend.log" 2>&1 &
        echo $! > "$artifacts/frontend.pid"
      fi
    )
    for ((i=0; i<20; i++)); do
      if curl -fsS "$APP_ORIGIN/readyz" >/dev/null 2>&1; then
        printf 'LifeCut is ready at %s\nLocal login file: %s\n' "$APP_ORIGIN" "$artifacts/local-login.txt"
        exit 0
      fi
      sleep .5
    done
    printf 'Local startup failed. Check %s/*.log and ports 5173/8000/55432.\n' "$artifacts" >&2
    exit 1
    ;;
  stop)
    stop_service frontend vite
    stop_service worker lifecut.worker
    stop_service api lifecut.api:app
    if docker inspect "$container" >/dev/null 2>&1; then docker stop "$container" >/dev/null; fi
    ;;
  status)
    curl -fsS "$APP_ORIGIN/readyz"
    printf '\n'
    if running "$artifacts/worker.pid" "lifecut.worker"; then printf 'Worker is running.\n'; fi
    ;;
  *)
    printf 'Usage: %s [start|reload-model|stop|status]\n' "$0" >&2
    exit 2
    ;;
esac
