#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
HOST="${DPJ_HOST:-0.0.0.0}"
PORT="${DPJ_PORT:-5051}"

exec python3 -m backend.server --host "$HOST" --port "$PORT"
