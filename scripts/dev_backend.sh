#!/usr/bin/env bash
# Local dev backend launcher (no docker)
set -euo pipefail
cd "$(dirname "$0")/../backend"
export CUTPLAN_DATABASE_URL="${CUTPLAN_DATABASE_URL:-postgresql+asyncpg://ccdev:ccdev@127.0.0.1:5432/cutplan}"
exec ./.venv/bin/uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" ${CUTPLAN_RELOAD:+--reload}
