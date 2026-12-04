#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — 06-dashboard-setup.sh
# Installs & starts the constant-running TylerVPN Status & Setup Web Dashboard
# as a hardened systemd service (default port 5052).
# Safe to re-run anytime (idempotent).
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
WEB_DIR="${PROJECT_DIR}/web"
RUNTIME_ENV="/etc/wireguard/tylervpn.env"
SERVICE_NAME="tylervpn-dashboard.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }

if [[ "${EUID}" -ne 0 ]]; then
  error "Please run as root: sudo $0"
fi

if [[ ! -f "${WEB_DIR}/backend/server.py" ]]; then
  error "Dashboard files not found in ${WEB_DIR}. Make sure TylerVPN/web/ is deployed."
fi

# Load defaults, runtime env, and optional config.env
DASHBOARD_HOST="0.0.0.0"
DASHBOARD_PORT="5052"
WG_INTERFACE="wg0"
WG_SERVER_IP="10.66.66.1"

if [[ -f "${RUNTIME_ENV}" ]]; then
  # shellcheck disable=SC1090
  source "${RUNTIME_ENV}"
fi
if [[ -f "${PROJECT_DIR}/config.env" ]]; then
  # shellcheck disable=SC1091
  source "${PROJECT_DIR}/config.env"
fi

if ! command -v python3 >/dev/null 2>&1; then
  info "Installing python3..."
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3
fi

chmod +x "${WEB_DIR}/start.sh"

info "Installing systemd service ${SERVICE_PATH}..."
cat > "${SERVICE_PATH}" <<EOF
[Unit]
Description=TylerVPN Status & Setup Web Dashboard
After=network-online.target wg-quick@${WG_INTERFACE}.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${WEB_DIR}
Environment=TVPN_HOST=${DASHBOARD_HOST}
Environment=TVPN_PORT=${DASHBOARD_PORT}
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 -m backend.server
Restart=always
RestartSec=3

# Read-only hardening: dashboard only inspects VPN status and never writes files
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=true
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}" >/dev/null
systemctl restart "${SERVICE_NAME}"

# Wait briefly and verify active
sleep 1
if systemctl is-active --quiet "${SERVICE_NAME}"; then
  ok "${SERVICE_NAME} is active and enabled on boot (port ${DASHBOARD_PORT})."
else
  warn "${SERVICE_NAME} did not report active immediately. Check: sudo journalctl -u ${SERVICE_NAME} -n 30"
  exit 1
fi

# Advertise the dashboard automatically when a new SSH/console session starts on the Pi
MOTD_PATH="/etc/update-motd.d/95-tylervpn-dashboard"
info "Installing login banner at ${MOTD_PATH}..."
mkdir -p /etc/update-motd.d
cat > "${MOTD_PATH}" <<EOF
#!/usr/bin/env bash
# Managed by TylerVPN (06-dashboard-setup.sh) — advertises the Web Dashboard on login

DASH_PORT="${DASHBOARD_PORT}"
WG_IP="${WG_SERVER_IP}"
WG_IFACE="${WG_INTERFACE}"

LAN_IP="\$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if (\$i=="src") {print \$(i+1); exit}}')"
DASH_STATE="\$(systemctl is-active tylervpn-dashboard.service 2>/dev/null || echo inactive)"
WG_STATE="\$(systemctl is-active "wg-quick@\${WG_IFACE}" 2>/dev/null || echo inactive)"

if [[ "\${DASH_STATE}" == "active" ]]; then
  DASH_BADGE="\033[0;32m● RUNNING\033[0m"
else
  DASH_BADGE="\033[0;31m● \${DASH_STATE}\033[0m"
fi

if [[ "\${WG_STATE}" == "active" ]]; then
  WG_BADGE="\033[0;32mactive\033[0m"
else
  WG_BADGE="\033[1;33m\${WG_STATE}\033[0m"
fi

echo ""
echo -e "\033[1;36m=== TylerVPN Web Dashboard & Setup Guide ===\033[0m  [\${DASH_BADGE}]"
echo -e "  LAN / Wi-Fi :  \033[1mhttp://\${LAN_IP:-<pi-lan-ip>}:\${DASH_PORT}\033[0m"
echo -e "  Over VPN    :  \033[1mhttp://\${WG_IP}:\${DASH_PORT}\033[0m"
echo -e "  WireGuard   :  \${WG_IFACE} (\${WG_BADGE})  |  CLI: sudo tylervpn status / doctor"
echo ""
EOF
chmod 755 "${MOTD_PATH}"
ok "Installed SSH/console login banner: ${MOTD_PATH}"

# Preview the login banner now
"${MOTD_PATH}"
