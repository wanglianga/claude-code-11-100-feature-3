#!/usr/bin/env bash
# Vite dev server with /api proxy to the backend
set -euo pipefail
cd "$(dirname "$0")/../frontend"
export VITE_API_TARGET="${VITE_API_TARGET:-http://127.0.0.1:8000}"
exec /opt/node-22/bin/npm run dev -- --host 0.0.0.0 --port "${PORT:-5173}"
