#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — 03-ddns-setup.sh (Optional)
# Configures free DuckDNS Dynamic DNS with a lightweight systemd timer (every
# 5 minutes) so your VPN stays reachable even if AT&T changes your home IP.
# ==============================================================================
set -euo pipefail

RUNTIME_ENV="/etc/wireguard/tylervpn.env"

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

echo ""
echo "=== TylerVPN DuckDNS Setup ==="
echo "1. Sign in at https://www.duckdns.org"
echo "2. Create a free subdomain (e.g., 'tylerhome' -> tylerhome.duckdns.org)"
echo "3. Copy your account Token from the top of the DuckDNS page."
echo ""

read -r -p "DuckDNS subdomain (without .duckdns.org): " DUCK_SUBDOMAIN
DUCK_SUBDOMAIN="${DUCK_SUBDOMAIN%.duckdns.org}"
[[ -n "${DUCK_SUBDOMAIN}" ]] || error "Subdomain cannot be empty."

read -r -s -p "DuckDNS token (hidden): " DUCK_TOKEN
echo ""
[[ -n "${DUCK_TOKEN}" ]] || error "Token cannot be empty."

DUCK_DOMAIN="${DUCK_SUBDOMAIN}.duckdns.org"

# 1. Test the DuckDNS API before saving
info "Testing DuckDNS update for ${DUCK_DOMAIN}..."
RESP="$(curl -4 -fsS --max-time 10 "https://www.duckdns.org/update?domains=${DUCK_SUBDOMAIN}&token=${DUCK_TOKEN}&ip=" || true)"
if [[ "${RESP}" != "OK" ]]; then
  error "DuckDNS returned '${RESP:-empty}' (expected 'OK'). Double-check your subdomain and token."
fi
ok "DuckDNS update succeeded! ${DUCK_DOMAIN} now points to your current home IP."

# 2. Store credentials securely (root-only)
umask 077
mkdir -p /etc/tylervpn
cat > /etc/tylervpn/duckdns.env <<EOF
DUCK_SUBDOMAIN="${DUCK_SUBDOMAIN}"
DUCK_TOKEN="${DUCK_TOKEN}"
EOF
chmod 600 /etc/tylervpn/duckdns.env

# 3. Create updater script
cat > /usr/local/bin/tylervpn-ddns-update <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
source /etc/tylervpn/duckdns.env
RESP="$(curl -4 -fsS --max-time 10 "https://www.duckdns.org/update?domains=${DUCK_SUBDOMAIN}&token=${DUCK_TOKEN}&ip=")"
if [[ "${RESP}" != "OK" ]]; then
  echo "DuckDNS update failed: ${RESP}" >&2
  exit 1
fi
EOF
chmod 700 /usr/local/bin/tylervpn-ddns-update

# 4. Install systemd service + 5-minute timer
cat > /etc/systemd/system/tylervpn-ddns.service <<EOF
[Unit]
Description=TylerVPN DuckDNS IP Updater
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/tylervpn-ddns-update
EOF

cat > /etc/systemd/system/tylervpn-ddns.timer <<EOF
[Unit]
Description=Run TylerVPN DuckDNS Updater every 5 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now tylervpn-ddns.timer
ok "Enabled tylervpn-ddns.timer (updates every 5 minutes)."

# 5. Update TylerVPN runtime endpoint so future clients use the DuckDNS domain
if [[ -f "${RUNTIME_ENV}" ]]; then
  if grep -q '^WG_ENDPOINT=' "${RUNTIME_ENV}"; then
    sed -i "s|^WG_ENDPOINT=.*|WG_ENDPOINT=\"${DUCK_DOMAIN}\"|" "${RUNTIME_ENV}"
  else
    echo "WG_ENDPOINT=\"${DUCK_DOMAIN}\"" >> "${RUNTIME_ENV}"
  fi
  ok "Updated ${RUNTIME_ENV} -> WG_ENDPOINT=\"${DUCK_DOMAIN}\""
  echo ""
  echo "Any NEW clients created with 'sudo tylervpn add <name>' will automatically use:"
  echo "  Endpoint = ${DUCK_DOMAIN}:$(grep '^WG_PORT=' "${RUNTIME_ENV}" | cut -d'"' -f2)"
  echo "(If you already created clients before running this, update their Endpoint or re-add them.)"
else
  warn "${RUNTIME_ENV} not found yet. Set WG_ENDPOINT=\"${DUCK_DOMAIN}\" in config.env before running 01-setup-server.sh."
fi
