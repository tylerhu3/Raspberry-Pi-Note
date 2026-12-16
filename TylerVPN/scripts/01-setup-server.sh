#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — 01-setup-server.sh
# Automated, idempotent Native WireGuard server setup for Raspberry Pi 2
# (Tailored for Raspbian 13 Trixie / NetworkManager / Tailscale coexistence)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RUNTIME_ENV="/etc/wireguard/tylervpn.env"

# Colors for readable output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }

# 1. Require root
if [[ "${EUID}" -ne 0 ]]; then
  error "Please run as root: sudo $0"
fi

# 2. Load defaults, then optional config.env overrides
WG_INTERFACE="wg0"
WG_PORT="51820"
WG_SUBNET="10.66.66.0/24"
WG_SERVER_IP="10.66.66.1"
ADBLOCK_ENABLED="1"
WG_UPSTREAM_DNS="1.1.1.1, 1.0.0.1"
WG_DNS=""
ADBLOCK_LISTS="https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/dnsmasq/light.txt"
WG_ENDPOINT=""
WG_OUT_INTERFACE=""
WG_LAN_SUBNET=""
WG_DEFAULT_TUNNEL_MODE="split"
WG_MTU="1420"
WG_KEEPALIVE="25"
XRAY_ENABLED="1"
XRAY_PORT="443"
XRAY_SERVER_NAME="www.microsoft.com"
XRAY_DEST=""
XRAY_FINGERPRINT="chrome"
DASHBOARD_ENABLED="1"
DASHBOARD_HOST="0.0.0.0"
DASHBOARD_PORT="5052"

if [[ -f "${RUNTIME_ENV}" ]]; then
  info "Loading existing runtime settings from ${RUNTIME_ENV}..."
  # shellcheck disable=SC1090
  source "${RUNTIME_ENV}"
fi

if [[ -f "${PROJECT_DIR}/config.env" ]]; then
  info "Loading custom overrides from ${PROJECT_DIR}/config.env..."
  # shellcheck disable=SC1091
  source "${PROJECT_DIR}/config.env"
fi

# Validate default tunnel mode
case "${WG_DEFAULT_TUNNEL_MODE}" in
  split|full) ;;
  *) error "Invalid WG_DEFAULT_TUNNEL_MODE '${WG_DEFAULT_TUNNEL_MODE}'. Use 'split' or 'full'." ;;
esac

# Resolve effective client DNS based on ADBLOCK_ENABLED unless explicitly overridden
if [[ -z "${WG_DNS}" ]]; then
  if [[ "${ADBLOCK_ENABLED}" == "1" ]]; then
    WG_DNS="${WG_SERVER_IP}"
  else
    WG_DNS="${WG_UPSTREAM_DNS}"
  fi
fi

# 3. Install required packages
info "Installing WireGuard tools and dependencies..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq wireguard-tools qrencode iptables curl ca-certificates
ok "Packages installed: wireguard-tools, qrencode, iptables, curl"

# 4. Verify kernel WireGuard module
info "Checking kernel WireGuard module..."
if ! modprobe wireguard 2>/dev/null; then
  error "Failed to load the wireguard kernel module. Try updating your kernel with 'sudo apt full-upgrade' and rebooting."
fi
ok "Kernel WireGuard module loaded."

# 5. Auto-detect outbound interface, LAN subnet, and public IP
if [[ -z "${WG_OUT_INTERFACE}" ]]; then
  WG_OUT_INTERFACE="$(ip -4 route show default | awk '/default/ {print $5; exit}')"
  [[ -n "${WG_OUT_INTERFACE}" ]] || error "Could not detect default outbound interface. Set WG_OUT_INTERFACE in config.env."
fi
info "Outbound interface: ${WG_OUT_INTERFACE}"

if [[ -z "${WG_LAN_SUBNET}" ]]; then
  WG_LAN_SUBNET="$(ip -o -4 route show dev "${WG_OUT_INTERFACE}" proto kernel scope link | awk '{print $1; exit}' || true)"
  if [[ -z "${WG_LAN_SUBNET}" ]]; then
    WG_LAN_SUBNET="192.168.2.0/24"
    warn "Could not auto-detect LAN subnet; defaulting to ${WG_LAN_SUBNET}"
  fi
fi
info "Home LAN subnet:    ${WG_LAN_SUBNET}"

if [[ -z "${WG_ENDPOINT}" ]]; then
  info "Auto-detecting public IPv4 address..."
  WG_ENDPOINT="$(curl -4 -fsS --max-time 6 https://api.ipify.org 2>/dev/null || curl -4 -fsS --max-time 6 https://ifconfig.me/ip 2>/dev/null || true)"
  if [[ -z "${WG_ENDPOINT}" ]]; then
    warn "Could not auto-detect public IPv4. Set WG_ENDPOINT in ${RUNTIME_ENV} before adding clients."
    WG_ENDPOINT="YOUR_PUBLIC_IP_OR_DDNS"
  fi
fi
info "VPN Endpoint:       ${WG_ENDPOINT}:${WG_PORT}"

# 6. Enable persistent IPv4 forwarding
info "Enabling persistent IPv4 packet forwarding..."
cat > /etc/sysctl.d/99-tylervpn.conf <<EOF
# Managed by TylerVPN — allow WireGuard clients to reach LAN and Internet
net.ipv4.ip_forward = 1
EOF
sysctl -q -p /etc/sysctl.d/99-tylervpn.conf
ok "IPv4 forwarding enabled (net.ipv4.ip_forward = 1)."

# 7. Prepare secure WireGuard directories and server keys
umask 077
mkdir -p /etc/wireguard /etc/wireguard/keys /etc/wireguard/clients
chmod 700 /etc/wireguard /etc/wireguard/keys /etc/wireguard/clients

SERVER_PRIV_FILE="/etc/wireguard/keys/server.key"
SERVER_PUB_FILE="/etc/wireguard/keys/server.pub"

if [[ ! -f "${SERVER_PRIV_FILE}" ]]; then
  info "Generating new WireGuard server keypair..."
  wg genkey | tee "${SERVER_PRIV_FILE}" | wg pubkey > "${SERVER_PUB_FILE}"
  chmod 600 "${SERVER_PRIV_FILE}" "${SERVER_PUB_FILE}"
  ok "Server keypair generated."
else
  ok "Existing server keypair found — preserving keys."
fi

SERVER_PRIV_KEY="$(cat "${SERVER_PRIV_FILE}")"

# 8. Write /etc/wireguard/wg0.conf (preserving existing [Peer] blocks if re-run)
WG_CONF="/etc/wireguard/${WG_INTERFACE}.conf"
SUBNET_PREFIX="${WG_SUBNET#*/}"

if [[ ! -f "${WG_CONF}" ]]; then
  info "Creating ${WG_CONF}..."
  cat > "${WG_CONF}" <<EOF
# Managed by TylerVPN
[Interface]
Address = ${WG_SERVER_IP}/${SUBNET_PREFIX}
ListenPort = ${WG_PORT}
PrivateKey = ${SERVER_PRIV_KEY}
MTU = ${WG_MTU}

# Scoped strictly to %i (${WG_INTERFACE}) & ${WG_OUT_INTERFACE} so Tailscale and local apps remain untouched
PostUp = iptables -A FORWARD -i %i -j ACCEPT; iptables -A FORWARD -o %i -j ACCEPT; iptables -t nat -A POSTROUTING -s ${WG_SUBNET} -o ${WG_OUT_INTERFACE} -j MASQUERADE
PostDown = iptables -D FORWARD -i %i -j ACCEPT; iptables -D FORWARD -o %i -j ACCEPT; iptables -t nat -D POSTROUTING -s ${WG_SUBNET} -o ${WG_OUT_INTERFACE} -j MASQUERADE
EOF
  chmod 600 "${WG_CONF}"
  ok "Created ${WG_CONF}."
else
  ok "${WG_CONF} already exists — keeping existing interface & client peers intact."
fi

# 9. Save runtime config for tylervpn CLI, DDNS helper, and ad-blocking updater
cat > "${RUNTIME_ENV}" <<EOF
# Auto-generated by TylerVPN 01-setup-server.sh
WG_INTERFACE="${WG_INTERFACE}"
WG_PORT="${WG_PORT}"
WG_SUBNET="${WG_SUBNET}"
WG_SERVER_IP="${WG_SERVER_IP}"
WG_DNS="${WG_DNS}"
WG_UPSTREAM_DNS="${WG_UPSTREAM_DNS}"
ADBLOCK_ENABLED="${ADBLOCK_ENABLED}"
ADBLOCK_LISTS="${ADBLOCK_LISTS}"
WG_ENDPOINT="${WG_ENDPOINT}"
WG_OUT_INTERFACE="${WG_OUT_INTERFACE}"
WG_LAN_SUBNET="${WG_LAN_SUBNET}"
WG_DEFAULT_TUNNEL_MODE="${WG_DEFAULT_TUNNEL_MODE}"
WG_MTU="${WG_MTU}"
WG_KEEPALIVE="${WG_KEEPALIVE}"
XRAY_ENABLED="${XRAY_ENABLED}"
XRAY_PORT="${XRAY_PORT}"
XRAY_SERVER_NAME="${XRAY_SERVER_NAME}"
XRAY_DEST="${XRAY_DEST}"
XRAY_FINGERPRINT="${XRAY_FINGERPRINT}"
DASHBOARD_ENABLED="${DASHBOARD_ENABLED}"
DASHBOARD_HOST="${DASHBOARD_HOST}"
DASHBOARD_PORT="${DASHBOARD_PORT}"
PROJECT_DIR="${PROJECT_DIR}"
EOF
chmod 600 "${RUNTIME_ENV}"

# 10. Install tylervpn CLI symlink
chmod +x "${SCRIPT_DIR}/tylervpn.sh" "${SCRIPT_DIR}/04-adblock-setup.sh" "${SCRIPT_DIR}/05-xray-setup.sh" "${SCRIPT_DIR}/06-dashboard-setup.sh"
ln -sf "${SCRIPT_DIR}/tylervpn.sh" /usr/local/bin/tylervpn
ok "Installed CLI command: /usr/local/bin/tylervpn"

# 11. Enable and start WireGuard systemd service
info "Enabling and starting wg-quick@${WG_INTERFACE}..."
systemctl enable "wg-quick@${WG_INTERFACE}" >/dev/null
if systemctl is-active --quiet "wg-quick@${WG_INTERFACE}"; then
  systemctl restart "wg-quick@${WG_INTERFACE}"
else
  systemctl start "wg-quick@${WG_INTERFACE}"
fi
ok "wg-quick@${WG_INTERFACE} is active and enabled on boot."

# 12. Optional: Set up built-in DNS Ad Blocking
if [[ "${ADBLOCK_ENABLED}" == "1" ]]; then
  info "Setting up built-in DNS Ad Blocking..."
  "${SCRIPT_DIR}/04-adblock-setup.sh"
fi

# 13. Optional: Set up Xray (VLESS + REALITY) alongside WireGuard
if [[ "${XRAY_ENABLED}" == "1" ]]; then
  info "Setting up Xray (VLESS + REALITY) alongside WireGuard..."
  "${SCRIPT_DIR}/05-xray-setup.sh"
fi

# 14. Optional: Set up constant-running Web Status & Setup Dashboard
if [[ "${DASHBOARD_ENABLED}" == "1" ]]; then
  info "Setting up TylerVPN Web Status & Setup Dashboard (port ${DASHBOARD_PORT})..."
  "${SCRIPT_DIR}/06-dashboard-setup.sh"
fi

# 15. Summary
PI_LAN_IP="$(ip -o -4 addr show dev "${WG_OUT_INTERFACE}" | awk '{print $4}' | cut -d/ -f1 | head -n1)"
echo ""
echo -e "${GREEN}==================================================================${NC}"
echo -e "${GREEN}  TylerVPN Server Setup Complete!${NC}"
echo -e "${GREEN}==================================================================${NC}"
echo "  Interface:     ${WG_INTERFACE} (${WG_SERVER_IP}/${SUBNET_PREFIX})"
echo "  Listening:     UDP port ${WG_PORT}"
echo "  Pi LAN IP:     ${PI_LAN_IP:-unknown} (on ${WG_OUT_INTERFACE})"
echo "  VPN Endpoint:  ${WG_ENDPOINT}:${WG_PORT}"
echo "  Default Mode:  ${WG_DEFAULT_TUNNEL_MODE}-tunnel"
if [[ "${ADBLOCK_ENABLED}" == "1" ]]; then
  echo "  Ad Blocking:   ENABLED (DNS: ${WG_SERVER_IP} -> ${WG_UPSTREAM_DNS})"
else
  echo "  Ad Blocking:   DISABLED (DNS: ${WG_DNS})"
fi
if [[ "${XRAY_ENABLED}" == "1" ]]; then
  echo "  Xray REALITY:  ENABLED (TCP port ${XRAY_PORT}, SNI: ${XRAY_SERVER_NAME})"
else
  echo "  Xray REALITY:  DISABLED (enable anytime via sudo ${SCRIPT_DIR}/05-xray-setup.sh)"
fi
if [[ "${DASHBOARD_ENABLED}" == "1" ]]; then
  echo "  Web Dashboard: http://${PI_LAN_IP:-<pi-ip>}:${DASHBOARD_PORT} (VPN: http://${WG_SERVER_IP}:${DASHBOARD_PORT})"
fi
echo ""
echo "  Next steps:"
echo "    1. Forward UDP port ${WG_PORT} -> ${PI_LAN_IP:-<pi-ip>} on your router (192.168.2.254)."
if [[ "${XRAY_ENABLED}" == "1" ]]; then
  echo "       Also forward TCP port ${XRAY_PORT} -> ${PI_LAN_IP:-<pi-ip>} for Xray (VLESS + REALITY)."
fi
echo "    2. (Optional) Run: sudo ${SCRIPT_DIR}/03-ddns-setup.sh   # for DuckDNS"
echo "    3. Add your first device:  sudo tylervpn add iphone"
if [[ "${XRAY_ENABLED}" == "1" ]]; then
  echo "       Add an Xray client:     sudo tylervpn xray add iphone"
fi
echo "    4. Verify health anytime:  sudo tylervpn doctor"
echo ""
