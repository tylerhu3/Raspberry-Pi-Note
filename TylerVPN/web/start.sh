#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ "$(uname -s)" == "Linux" && "${EUID}" -ne 0 && " $* " != *" --demo "* && "${TYLERVPN_DEMO:-0}" != "1" ]]; then
  echo "[WARN] Running TylerVPN dashboard without root privileges." >&2
  echo "       Live WireGuard/Xray status requires root to read /etc/wireguard and /etc/tylervpn/xray." >&2
  echo "       Use: sudo ./start.sh  (or run via systemd: sudo systemctl restart tylervpn-dashboard.service)" >&2
fi

export TVPN_HOST="${TVPN_HOST:-0.0.0.0}"
export TVPN_PORT="${TVPN_PORT:-5052}"
exec python3 -m backend.server "$@"
