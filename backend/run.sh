#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
uvicorn app:app --host 127.0.0.1 --port 8099 --reload
