#!/usr/bin/env bash
# Start the full local dev stack: PostgreSQL + WAHA + FastAPI backend + worker.
# Usage: bash scripts/start-dev.sh
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p .run

echo "==> Starting PostgreSQL + WAHA (docker compose)..."
docker compose up -d

echo "==> Waiting for PostgreSQL..."
for i in $(seq 1 30); do
  if docker exec "$(docker compose ps -q db)" pg_isready -U app -d app >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "==> Starting FastAPI backend (uvicorn) on :8000 ..."
(cd backend && setsid nohup .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 > ../.run/backend.log 2>&1 < /dev/null & echo $! > ../.run/backend.pid)

echo "==> Starting background worker..."
(cd backend && setsid nohup .venv/bin/python -m app.jobs.worker > ../.run/worker.log 2>&1 < /dev/null & echo $! > ../.run/worker.pid)

sleep 3
echo "==> Backend /ready: $(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/ready || echo down)"
echo "==> Logs: .run/backend.log, .run/worker.log  (stop: kill \$(cat .run/backend.pid) \$(cat .run/worker.pid))"
echo "==> Done. WAHA dashboard: http://127.0.0.1:3000"