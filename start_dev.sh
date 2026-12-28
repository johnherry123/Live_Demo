#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${ROOT}/.venv/bin/python"
if [ ! -x "$PY" ]; then PY="python3"; fi

echo "[1/2] Starting ByStream Streaming Server on http://127.0.0.1:8000 ..."
(cd "$ROOT/services/stream-server" && "$PY" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 30) &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT

echo "[2/2] Starting Next.js Web Center on http://localhost:3000/luong-live ..."
cd "$ROOT/apps/web"
npm run dev
