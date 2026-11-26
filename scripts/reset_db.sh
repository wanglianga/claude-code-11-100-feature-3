#!/usr/bin/env bash
# Reset the demo database to a clean seeded state (dev only).
set -euo pipefail
PSQL="${PSQL:-/opt/postgresql-18/bin/psql}"
export PGPASSWORD="${PGPASSWORD:-ccdev}"
HOST="${PGHOST:-127.0.0.1}"; PORT="${PGPORT:-5432}"; USER="${PGUSER:-ccdev}"; DB="${PGDATABASE:-cutplan}"
$PSQL -h "$HOST" -p "$PORT" -U "$USER" -d postgres -c "DROP DATABASE IF EXISTS $DB WITH (FORCE);" >/dev/null
$PSQL -h "$HOST" -p "$PORT" -U "$USER" -d postgres -c "CREATE DATABASE $DB;" >/dev/null
echo "database $DB recreated; restart backend to seed demo stock"
