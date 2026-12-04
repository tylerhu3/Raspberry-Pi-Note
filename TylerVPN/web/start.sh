#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export TVPN_HOST="${TVPN_HOST:-0.0.0.0}"
export TVPN_PORT="${TVPN_PORT:-5052}"
exec python3 -m backend.server "$@"
