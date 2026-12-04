#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — 02-static-ip.sh (Optional)
# Pins the Raspberry Pi 2's LAN IP using NetworkManager (nmcli) so router
# port forwarding to your Pi never breaks after a reboot.
#
# Tip: Alternatively, you can set a Fixed IP Allocation directly in your AT&T
# router UI (http://192.168.2.254 -> Home Network -> IP Allocation).
# ==============================================================================
set -euo pipefail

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

if ! command -v nmcli >/dev/null 2>&1 || ! systemctl is-active --quiet NetworkManager; then
  error "NetworkManager (nmcli) is not active on this system. Set a DHCP reservation in your router instead."
fi

# Detect active outbound device and NetworkManager connection name
OUT_DEV="$(ip -4 route show default | awk '/default/ {print $5; exit}')"
[[ -n "${OUT_DEV}" ]] || error "Could not detect active default network interface."

CONN_NAME="$(nmcli -t -f NAME,DEVICE connection show --active | awk -F: -v dev="${OUT_DEV}" '$2==dev {print $1; exit}')"
[[ -n "${CONN_NAME}" ]] || error "Could not find active NetworkManager connection for ${OUT_DEV}."

CURRENT_CIDR="$(ip -o -4 addr show dev "${OUT_DEV}" | awk '{print $4; exit}')"
CURRENT_GW="$(ip -4 route show default dev "${OUT_DEV}" | awk '{print $3; exit}')"

echo ""
echo "Detected active NetworkManager connection:"
echo "  Connection Name: ${CONN_NAME}"
echo "  Device:          ${OUT_DEV}"
echo "  Current IP/CIDR: ${CURRENT_CIDR}"
echo "  Current Gateway: ${CURRENT_GW}"
echo ""

read -r -p "Static IP/CIDR to assign [${CURRENT_CIDR}]: " STATIC_CIDR
STATIC_CIDR="${STATIC_CIDR:-${CURRENT_CIDR}}"

read -r -p "Gateway IP [${CURRENT_GW}]: " STATIC_GW
STATIC_GW="${STATIC_GW:-${CURRENT_GW}}"

read -r -p "DNS servers [1.1.1.1 1.0.0.1]: " STATIC_DNS
STATIC_DNS="${STATIC_DNS:-1.1.1.1 1.0.0.1}"

echo ""
warn "This will switch '${CONN_NAME}' from DHCP to manual static IP (${STATIC_CIDR})."
warn "If you are connected over SSH and change the IP, your SSH session will reconnect on the new IP."
read -r -p "Continue? [y/N]: " CONFIRM
if [[ ! "${CONFIRM}" =~ ^[Yy]$ ]]; then
  info "Cancelled. No changes made."
  exit 0
fi

info "Updating NetworkManager profile '${CONN_NAME}'..."
nmcli connection modify "${CONN_NAME}" \
  ipv4.method manual \
  ipv4.addresses "${STATIC_CIDR}" \
  ipv4.gateway "${STATIC_GW}" \
  ipv4.dns "${STATIC_DNS}"

info "Re-applying connection '${CONN_NAME}'..."
nmcli connection up "${CONN_NAME}" >/dev/null

ok "Static IP ${STATIC_CIDR} configured on '${CONN_NAME}' (${OUT_DEV})."
echo "To revert back to DHCP later:"
echo "  sudo nmcli connection modify \"${CONN_NAME}\" ipv4.method auto ipv4.addresses \"\" ipv4.gateway \"\" ipv4.dns \"\""
echo "  sudo nmcli connection up \"${CONN_NAME}\""
