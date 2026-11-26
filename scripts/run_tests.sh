#!/usr/bin/env bash
# Run backend scenario tests against a dedicated throwaway database.
set -euo pipefail
cd "$(dirname "$0")/../backend"
export PGPASSWORD="${PGPASSWORD:-ccdev}"
PSQL="${PSQL:-/opt/postgresql-18/bin/psql}"
HOST="${PGHOST:-127.0.0.1}"; PORT="${PGPORT:-5432}"; USER="${PGUSER:-ccdev}"
DB=cutplan_test
"$PSQL" -h "$HOST" -p "$PORT" -U "$USER" -d postgres -c "DROP DATABASE IF EXISTS $DB WITH (FORCE);" >/dev/null
"$PSQL" -h "$HOST" -p "$PORT" -U "$USER" -d postgres -c "CREATE DATABASE $DB;" >/dev/null
CUTPLAN_DATABASE_URL="postgresql+asyncpg://$USER:$PGPASSWORD@$HOST:$PORT/$DB" \
CUTPLAN_DB_NULLPOOL=1 CUTPLAN_AUTO_SEED=0 \
  ./.venv/bin/python -m pytest -q "$@"
