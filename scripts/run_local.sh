#!/usr/bin/env bash
# One-shot local dev stack: Postgres check -> backend (serves built frontend).
set -euo pipefail
cd "$(dirname "$0")/.."

PSQL="${PSQL:-/opt/postgresql-18/bin/psql}"
export PGPASSWORD="${PGPASSWORD:-ccdev}"
PGHOST="${PGHOST:-127.0.0.1}"; PGPORT="${PGPORT:-5432}"
PGUSER="${PGUSER:-ccdev}"; PGDATABASE="${PGDATABASE:-cutplan}"

if ! "$PSQL" -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -tAc "select 1" >/dev/null 2>&1; then
  echo "PostgreSQL 未就绪：$PGHOST:$PGPORT (用户 $PGUSER)。请先启动数据库。" >&2
  exit 1
fi

"$PSQL" -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -tAc \
  "SELECT 1 FROM pg_database WHERE datname='$PGDATABASE'" | grep -q 1 \
  || "$PSQL" -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -c "CREATE DATABASE $PGDATABASE" >/dev/null

if [ ! -x backend/.venv/bin/uvicorn ]; then
  /opt/python-3.12/bin/python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements.txt
fi

if [ ! -d frontend/node_modules ]; then
  (cd frontend && /opt/node-22/bin/npm install --cache "${TMPDIR:-/tmp}/cutplan-npm-cache" --no-audit --no-fund)
fi
if [ ! -d frontend/dist ]; then
  (cd frontend && /opt/node-22/bin/npm run build)
fi

echo "启动后端（同时托管已构建前端）： http://localhost:${PORT:-8000}"
exec "$(dirname "$0")/dev_backend.sh"
