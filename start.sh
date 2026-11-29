#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
HOST="${RN_HOST:-0.0.0.0}"
PORT="${RN_PORT:-5050}"

exec python3 -m backend.server --host "$HOST" --port "$PORT"
