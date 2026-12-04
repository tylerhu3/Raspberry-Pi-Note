#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — tylervpn.sh
# PiVPN-style CLI for managing Native WireGuard clients on Raspberry Pi 2
# Installed to /usr/local/bin/tylervpn by 01-setup-server.sh
# ==============================================================================
set -euo pipefail

RUNTIME_ENV="/etc/wireguard/tylervpn.env"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }

require_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    error "Please run with sudo: sudo tylervpn $*"
  fi
}

load_env() {
  if [[ ! -f "${RUNTIME_ENV}" ]]; then
    error "TylerVPN is not initialized yet (${RUNTIME_ENV} missing). Run: sudo ./scripts/01-setup-server.sh"
  fi
  # shellcheck disable=SC1090
  source "${RUNTIME_ENV}"
  WG_CONF="/etc/wireguard/${WG_INTERFACE}.conf"
  CLIENTS_DIR="/etc/wireguard/clients"
  SERVER_PUB_FILE="/etc/wireguard/keys/server.pub"
}

validate_name() {
  local name="$1"
  if [[ ! "${name}" =~ ^[a-zA-Z0-9_-]{1,32}$ ]]; then
    error "Invalid client name '${name}'. Use 1–32 letters, numbers, hyphens, or underscores."
  fi
}

reload_wg() {
  if wg show "${WG_INTERFACE}" >/dev/null 2>&1; then
    wg syncconf "${WG_INTERFACE}" <(wg-quick strip "${WG_INTERFACE}")
  else
    systemctl restart "wg-quick@${WG_INTERFACE}"
  fi
}

next_client_ip() {
  local base_ip="${WG_SERVER_IP%.*}"
  local server_octet="${WG_SERVER_IP##*.}"
  local used_ips
  used_ips="$(grep -oE "${base_ip}\.[0-9]+" "${WG_CONF}" 2>/dev/null | sort -u || true)"

  for octet in $(seq 2 254); do
    [[ "${octet}" -eq "${server_octet}" ]] && continue
    local candidate="${base_ip}.${octet}"
    if ! grep -qx "${candidate}" <<< "${used_ips}"; then
      echo "${candidate}"
      return 0
    fi
  done
  error "No free IP addresses left in ${WG_SUBNET}."
}

cmd_add() {
  require_root "add $*"
  load_env

  local name=""
  local split_mode=0

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --split) split_mode=1; shift ;;
      -*) error "Unknown option: $1" ;;
      *)
        if [[ -z "${name}" ]]; then
          name="$1"
        else
          error "Unexpected argument: $1"
        fi
        shift
        ;;
    esac
  done

  if [[ -z "${name}" ]]; then
    read -r -p "Enter a name for the new device (e.g., iphone, macbook): " name
  fi
  validate_name "${name}"

  local client_conf="${CLIENTS_DIR}/${name}.conf"
  if [[ -f "${client_conf}" ]] || grep -q "^# BEGIN_PEER ${name}$" "${WG_CONF}"; then
    error "Client '${name}' already exists. Use 'sudo tylervpn qr ${name}' or revoke it first."
  fi

  local client_ip
  client_ip="$(next_client_ip)"

  local server_pub
  server_pub="$(cat "${SERVER_PUB_FILE}")"

  umask 077
  local client_priv client_pub client_psk
  client_priv="$(wg genkey)"
  client_pub="$(printf '%s' "${client_priv}" | wg pubkey)"
  client_psk="$(wg genpsk)"

  local allowed_ips mode_label
  if [[ "${split_mode}" -eq 1 ]]; then
    allowed_ips="${WG_SUBNET}, ${WG_LAN_SUBNET}"
    mode_label="split-tunnel (VPN + home LAN ${WG_LAN_SUBNET} only)"
  else
    allowed_ips="0.0.0.0/0, ::/0"
    mode_label="full-tunnel (all internet + home LAN)"
  fi

  # Append peer to server config
  cat >> "${WG_CONF}" <<EOF

# BEGIN_PEER ${name}
[Peer]
PublicKey = ${client_pub}
PresharedKey = ${client_psk}
AllowedIPs = ${client_ip}/32
# END_PEER ${name}
EOF

  # Write client config
  mkdir -p "${CLIENTS_DIR}"
  cat > "${client_conf}" <<EOF
# TylerVPN client config for: ${name}
# Mode: ${mode_label}
[Interface]
PrivateKey = ${client_priv}
Address = ${client_ip}/32
DNS = ${WG_DNS}
MTU = ${WG_MTU}

[Peer]
PublicKey = ${server_pub}
PresharedKey = ${client_psk}
Endpoint = ${WG_ENDPOINT}:${WG_PORT}
AllowedIPs = ${allowed_ips}
PersistentKeepalive = ${WG_KEEPALIVE}
EOF
  chmod 600 "${client_conf}"

  reload_wg

  ok "Created client '${name}' (${client_ip}) — ${mode_label}"
  echo "Config saved to: ${client_conf}"
  echo ""
  echo -e "${BOLD}Scan this QR code in the WireGuard mobile app:${NC}"
  echo ""
  qrencode -t ansiutf8 < "${client_conf}"
  echo ""
  echo "For a laptop/desktop, copy the file with:"
  echo "  scp tyler@tylerspie.attlocal.net:${client_conf} ."
  echo "  (Note: requires root read permission, or run 'sudo cat ${client_conf}' on the Pi.)"
}

cmd_qr() {
  require_root "qr $*"
  load_env

  local name="${1:-}"
  [[ -n "${name}" ]] || error "Usage: sudo tylervpn qr <client-name>"
  validate_name "${name}"

  local client_conf="${CLIENTS_DIR}/${name}.conf"
  [[ -f "${client_conf}" ]] || error "Client config not found: ${client_conf}"

  echo -e "${BOLD}QR Code for '${name}':${NC}"
  echo ""
  qrencode -t ansiutf8 < "${client_conf}"
}

cmd_list() {
  require_root "list"
  load_env

  echo -e "${BOLD}Configured TylerVPN Clients:${NC}"
  printf "  %-20s %-16s %-14s\n" "NAME" "VPN IP" "TUNNEL MODE"
  printf "  %-20s %-16s %-14s\n" "--------------------" "----------------" "--------------"

  local found=0
  shopt -s nullglob
  for conf in "${CLIENTS_DIR}"/*.conf; do
    found=1
    local cname cip callowed cmode
    cname="$(basename "${conf}" .conf)"
    cip="$(awk -F'= ' '/^Address/ {print $2; exit}' "${conf}" | cut -d/ -f1)"
    callowed="$(awk -F'= ' '/^AllowedIPs/ {print $2; exit}' "${conf}")"
    if [[ "${callowed}" == *"0.0.0.0/0"* ]]; then
      cmode="full-tunnel"
    else
      cmode="split-tunnel"
    fi
    printf "  %-20s %-16s %-14s\n" "${cname}" "${cip:-?}" "${cmode}"
  done
  shopt -u nullglob

  if [[ "${found}" -eq 0 ]]; then
    echo "  (no clients yet — run: sudo tylervpn add iphone)"
  fi
}

cmd_revoke() {
  require_root "revoke $*"
  load_env

  local name="${1:-}"
  [[ -n "${name}" ]] || error "Usage: sudo tylervpn revoke <client-name>"
  validate_name "${name}"

  if ! grep -q "^# BEGIN_PEER ${name}$" "${WG_CONF}" && [[ ! -f "${CLIENTS_DIR}/${name}.conf" ]]; then
    error "Client '${name}' does not exist."
  fi

  # Remove exact peer block cleanly
  local tmp_conf
  tmp_conf="$(mktemp)"
  awk -v peer="${name}" '
    $0 == "# BEGIN_PEER " peer { skip=1; next }
    $0 == "# END_PEER " peer   { skip=0; next }
    !skip { print }
  ' "${WG_CONF}" > "${tmp_conf}"

  # Clean up any trailing blank lines
  sed -i -e :a -e '/^\n*$/{$d;N;ba' -e '}' "${tmp_conf}"
  chmod 600 "${tmp_conf}"
  mv "${tmp_conf}" "${WG_CONF}"

  rm -f "${CLIENTS_DIR}/${name}.conf"
  reload_wg
  ok "Revoked client '${name}' and reloaded ${WG_INTERFACE}."
}

cmd_status() {
  require_root "status"
  load_env

  echo -e "${BOLD}=== TylerVPN Status ===${NC}"
  echo "Service (wg-quick@${WG_INTERFACE}): $(systemctl is-active "wg-quick@${WG_INTERFACE}" || true)"
  echo "Endpoint: ${WG_ENDPOINT}:${WG_PORT}"
  echo ""
  wg show "${WG_INTERFACE}" || warn "Interface ${WG_INTERFACE} is not up."
}

cmd_doctor() {
  require_root "doctor"
  load_env

  local issues=0
  echo -e "${BOLD}=== TylerVPN Self-Diagnostics ===${NC}"

  # 1. Kernel module
  if lsmod | grep -q '^wireguard'; then
    ok "WireGuard kernel module is loaded."
  else
    warn "WireGuard kernel module is NOT loaded."
    issues=$((issues + 1))
  fi

  # 2. IPv4 forwarding
  if [[ "$(sysctl -n net.ipv4.ip_forward)" == "1" ]]; then
    ok "IPv4 forwarding is enabled (net.ipv4.ip_forward = 1)."
  else
    warn "IPv4 forwarding is DISABLED. Run: sudo sysctl -p /etc/sysctl.d/99-tylervpn.conf"
    issues=$((issues + 1))
  fi

  # 3. systemd service
  if systemctl is-active --quiet "wg-quick@${WG_INTERFACE}"; then
    ok "systemd service wg-quick@${WG_INTERFACE} is active."
  else
    warn "systemd service wg-quick@${WG_INTERFACE} is NOT active."
    issues=$((issues + 1))
  fi

  # 4. Listening UDP port
  if ss -ulnp | grep -q ":${WG_PORT} "; then
    ok "WireGuard is listening on UDP port ${WG_PORT}."
  else
    warn "Nothing is listening on UDP port ${WG_PORT}."
    issues=$((issues + 1))
  fi

  # 5. NAT MASQUERADE rule
  if iptables -t nat -C POSTROUTING -s "${WG_SUBNET}" -o "${WG_OUT_INTERFACE}" -j MASQUERADE 2>/dev/null; then
    ok "NAT MASQUERADE rule active (${WG_SUBNET} -> ${WG_OUT_INTERFACE})."
  else
    warn "NAT MASQUERADE rule missing for ${WG_SUBNET} -> ${WG_OUT_INTERFACE}."
    issues=$((issues + 1))
  fi

  # 6. Public IP check
  local live_ip
  live_ip="$(curl -4 -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
  if [[ -n "${live_ip}" ]]; then
    if [[ "${WG_ENDPOINT}" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] && [[ "${WG_ENDPOINT}" != "${live_ip}" ]]; then
      warn "Public IP changed! Live IP is ${live_ip}, but WG_ENDPOINT is ${WG_ENDPOINT}."
      warn "Consider setting up DuckDNS with: sudo ${PROJECT_DIR}/scripts/03-ddns-setup.sh"
      issues=$((issues + 1))
    else
      ok "Endpoint '${WG_ENDPOINT}' (current public IP: ${live_ip})."
    fi
  else
    warn "Could not reach api.ipify.org to check live public IP."
  fi

  # 7. Tailscale coexistence note
  if ip link show tailscale0 >/dev/null 2>&1; then
    ok "Tailscale (tailscale0) detected and coexisting cleanly."
  fi

  echo ""
  if [[ "${issues}" -eq 0 ]]; then
    ok "All Pi-side checks passed! If remote clients still can't connect, double-check UDP ${WG_PORT} port forwarding on your router (192.168.2.254)."
  else
    warn "Found ${issues} issue(s) above."
  fi
}

cmd_uninstall() {
  require_root "uninstall"
  load_env

  warn "This will stop and disable wg-quick@${WG_INTERFACE} and remove /usr/local/bin/tylervpn."
  read -r -p "Also delete all WireGuard keys and client configs in /etc/wireguard? [y/N]: " DEL_KEYS
  read -r -p "Proceed with uninstall? [y/N]: " CONFIRM
  if [[ ! "${CONFIRM}" =~ ^[Yy]$ ]]; then
    info "Uninstall cancelled."
    exit 0
  fi

  systemctl disable --now "wg-quick@${WG_INTERFACE}" 2>/dev/null || true
  rm -f /etc/sysctl.d/99-tylervpn.conf
  rm -f /usr/local/bin/tylervpn

  if systemctl list-unit-files | grep -q '^tylervpn-ddns.timer'; then
    systemctl disable --now tylervpn-ddns.timer 2>/dev/null || true
    rm -f /etc/systemd/system/tylervpn-ddns.timer /etc/systemd/system/tylervpn-ddns.service /usr/local/bin/tylervpn-ddns-update
    rm -rf /etc/tylervpn
    systemctl daemon-reload
  fi

  if [[ "${DEL_KEYS}" =~ ^[Yy]$ ]]; then
    rm -rf /etc/wireguard
    ok "Removed /etc/wireguard."
  else
    info "Kept /etc/wireguard keys and configs."
  fi

  ok "TylerVPN uninstalled."
}

cmd_help() {
  cat <<EOF
TylerVPN — Native WireGuard Manager (PiVPN-style CLI)

Usage:
  sudo tylervpn add <name> [--split]   Add a client & print its QR code
                                       (--split: only route home LAN/Pi, not all internet)
  sudo tylervpn qr <name>              Re-display QR code for an existing client
  sudo tylervpn list                   List all configured clients
  sudo tylervpn revoke <name>          Revoke a client and hot-reload WireGuard
  sudo tylervpn status                 Show WireGuard interface & active peers
  sudo tylervpn doctor                 Run Pi-side health & network diagnostics
  sudo tylervpn uninstall              Cleanly remove TylerVPN from this Pi
  tylervpn help                        Show this help message
EOF
}

SUBCMD="${1:-help}"
shift || true

case "${SUBCMD}" in
  add)       cmd_add "$@" ;;
  qr)        cmd_qr "$@" ;;
  list|ls)   cmd_list "$@" ;;
  revoke|rm) cmd_revoke "$@" ;;
  status)    cmd_status "$@" ;;
  doctor)    cmd_doctor "$@" ;;
  uninstall) cmd_uninstall "$@" ;;
  help|-h|--help) cmd_help ;;
  *) error "Unknown command '${SUBCMD}'. Run 'tylervpn help' for usage." ;;
esac
