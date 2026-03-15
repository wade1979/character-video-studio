#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="$ROOT/.run"
PID_FILE="$RUN_DIR/server.pid"
LOG_FILE="$RUN_DIR/server.log"

mkdir -p "$RUN_DIR"

if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE")"
  if kill -0 "$PID" 2>/dev/null; then
    echo "Server already running (pid=$PID)"
    echo "Log: $LOG_FILE"
    exit 0
  fi
fi

cd "$ROOT/backend"
nohup python3 -m uvicorn app:app --host 127.0.0.1 --port 8099 --reload > "$LOG_FILE" 2>&1 &
PID=$!
echo "$PID" > "$PID_FILE"

echo "Server started: pid=$PID"
echo "URL: http://127.0.0.1:8099"
echo "Log: $LOG_FILE"
