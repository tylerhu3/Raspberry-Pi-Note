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
  WG_DEFAULT_TUNNEL_MODE="${WG_DEFAULT_TUNNEL_MODE:-split}"
  WG_UPSTREAM_DNS="${WG_UPSTREAM_DNS:-1.1.1.1, 1.0.0.1}"
  ADBLOCK_ENABLED="${ADBLOCK_ENABLED:-0}"
  ADBLOCK_DIR="/etc/tylervpn/adblock"
  ADBLOCK_ENABLED_DIR="${ADBLOCK_DIR}/enabled.d"
  ADBLOCK_DNSMASQ_CONF="/etc/tylervpn/dnsmasq.conf"
  ADBLOCK_UPDATER="/usr/local/bin/tylervpn-adblock-update"
  XRAY_ENABLED="${XRAY_ENABLED:-0}"
  XRAY_DIR="/etc/tylervpn/xray"
  XRAY_ENV="${XRAY_DIR}/xray.env"
  XRAY_CONF="${XRAY_DIR}/config.json"
  XRAY_CLIENTS="${XRAY_DIR}/clients.tsv"
  XRAY_BIN="/usr/local/bin/xray"
  XRAY_SERVICE="tylervpn-xray.service"
  DASHBOARD_PORT="${DASHBOARD_PORT:-5052}"
  DASHBOARD_SERVICE="tylervpn-dashboard.service"
}

validate_domain() {
  local raw="$1"
  local dom
  dom="$(echo "${raw}" | tr '[:upper:]' '[:lower:]' | sed -E 's|^https?://||; s|/.*$||; s|^\.+||; s|\.+$||')"
  if [[ ! "${dom}" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]]; then
    error "Invalid domain name '${raw}'."
  fi
  echo "${dom}"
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
  local tunnel_mode="${WG_DEFAULT_TUNNEL_MODE}"
  local no_adblock=0

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --split) tunnel_mode="split"; shift ;;
      --full) tunnel_mode="full"; shift ;;
      --no-adblock) no_adblock=1; shift ;;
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

  case "${tunnel_mode}" in
    split|full) ;;
    *) error "Invalid tunnel mode '${tunnel_mode}'. Expected 'split' or 'full'." ;;
  esac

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

  local allowed_ips mode_label client_dns adblock_label
  if [[ "${tunnel_mode}" == "split" ]]; then
    allowed_ips="${WG_SUBNET}, ${WG_LAN_SUBNET}"
    mode_label="split-tunnel (VPN + home LAN ${WG_LAN_SUBNET} only)"
  else
    allowed_ips="0.0.0.0/0, ::/0"
    mode_label="full-tunnel (all internet + home LAN)"
  fi

  if [[ "${no_adblock}" -eq 1 ]]; then
    client_dns="${WG_UPSTREAM_DNS}"
    adblock_label="off (direct DNS: ${client_dns})"
  else
    client_dns="${WG_DNS}"
    if [[ "${client_dns}" == "${WG_SERVER_IP}" ]]; then
      adblock_label="on (DNS: ${client_dns})"
    else
      adblock_label="off (DNS: ${client_dns})"
    fi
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
# AdBlock: ${adblock_label}
[Interface]
PrivateKey = ${client_priv}
Address = ${client_ip}/32
DNS = ${client_dns}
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

  ok "Created client '${name}' (${client_ip}) — ${mode_label} | AdBlock: ${adblock_label}"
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

cmd_mode() {
  require_root "mode $*"
  load_env

  local name="${1:-}"
  local target_mode="${2:-}"
  if [[ -z "${name}" || -z "${target_mode}" || $# -gt 2 ]]; then
    error "Usage: sudo tylervpn mode <client-name> <split|full>"
  fi
  validate_name "${name}"

  local allowed_ips mode_label
  case "${target_mode}" in
    split)
      allowed_ips="${WG_SUBNET}, ${WG_LAN_SUBNET}"
      mode_label="split-tunnel (VPN + home LAN ${WG_LAN_SUBNET} only)"
      ;;
    full)
      allowed_ips="0.0.0.0/0, ::/0"
      mode_label="full-tunnel (all internet + home LAN)"
      ;;
    *)
      error "Invalid mode '${target_mode}'. Use 'split' or 'full'."
      ;;
  esac

  local client_conf="${CLIENTS_DIR}/${name}.conf"
  [[ -f "${client_conf}" ]] || error "Client config not found: ${client_conf}"

  umask 077
  local tmp_conf
  tmp_conf="$(mktemp)"
  awk -v mode_line="# Mode: ${mode_label}" -v allowed_line="AllowedIPs = ${allowed_ips}" '
    /^# Mode:/ { print mode_line; seen_mode=1; next }
    /^\[Interface\]/ && !seen_mode { print mode_line; seen_mode=1 }
    /^AllowedIPs[[:space:]]*=/ { print allowed_line; seen_allowed=1; next }
    { print }
    END { if (!seen_allowed) exit 2 }
  ' "${client_conf}" > "${tmp_conf}" || {
    rm -f "${tmp_conf}"
    error "Could not find an AllowedIPs line in ${client_conf}."
  }

  chmod 600 "${tmp_conf}"
  mv "${tmp_conf}" "${client_conf}"

  ok "Updated '${name}' to ${mode_label} (keys and IP unchanged)."
  echo "Config updated: ${client_conf}"
  echo ""
  echo -e "${BOLD}Re-import this QR code in the WireGuard app (or set AllowedIPs to '${allowed_ips}'):${NC}"
  echo ""
  qrencode -t ansiutf8 < "${client_conf}"
  echo ""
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
  printf "  %-20s %-16s %-14s %-10s\n" "NAME" "VPN IP" "TUNNEL MODE" "ADBLOCK"
  printf "  %-20s %-16s %-14s %-10s\n" "--------------------" "----------------" "--------------" "----------"

  local found=0
  shopt -s nullglob
  for conf in "${CLIENTS_DIR}"/*.conf; do
    found=1
    local cname cip callowed cmode cdns cadblock
    cname="$(basename "${conf}" .conf)"
    cip="$(awk -F'= ' '/^Address/ {print $2; exit}' "${conf}" | cut -d/ -f1)"
    callowed="$(awk -F'= ' '/^AllowedIPs/ {print $2; exit}' "${conf}")"
    cdns="$(awk -F'= ' '/^DNS/ {print $2; exit}' "${conf}" | xargs)"
    if [[ "${callowed}" == *"0.0.0.0/0"* ]]; then
      cmode="full-tunnel"
    else
      cmode="split-tunnel"
    fi
    if [[ "${cdns}" == "${WG_SERVER_IP}" ]]; then
      cadblock="on"
    else
      cadblock="off"
    fi
    printf "  %-20s %-16s %-14s %-10s\n" "${cname}" "${cip:-?}" "${cmode}" "${cadblock}"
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

  # 7. Built-in DNS Ad Blocking checks
  if [[ -f "${ADBLOCK_DNSMASQ_CONF}" || "${ADBLOCK_ENABLED}" == "1" ]]; then
    if systemctl is-active --quiet tylervpn-dns.service; then
      ok "Ad-blocking DNS service (tylervpn-dns.service) is active."
    else
      warn "Ad-blocking DNS service (tylervpn-dns.service) is NOT active."
      issues=$((issues + 1))
    fi

    if ss -ulnp | grep -q "${WG_SERVER_IP}:53 "; then
      ok "Ad-blocking DNS is listening on ${WG_SERVER_IP}:53."
    else
      warn "Nothing is listening on ${WG_SERVER_IP}:53."
      issues=$((issues + 1))
    fi

    if [[ -L "${ADBLOCK_ENABLED_DIR}/10-blocklist.conf" ]]; then
      local bcount
      bcount="$(grep -cE '^(local|address)=/' "${ADBLOCK_DIR}/blocklist.conf" 2>/dev/null || echo 0)"
      if [[ "${bcount}" -gt 0 ]]; then
        ok "Ad-blocking rules active (${bcount} blocked domains)."
      else
        warn "Ad-blocking is enabled but blocklist is empty. Run: sudo tylervpn adblock update"
        issues=$((issues + 1))
      fi
    else
      info "Ad-blocking is currently PAUSED (DNS forwarding active). Run 'sudo tylervpn adblock enable' to resume."
    fi

    if systemctl is-active --quiet tylervpn-adblock-update.timer; then
      ok "Daily blocklist auto-updater (tylervpn-adblock-update.timer) is active."
    else
      warn "Daily blocklist auto-updater timer is NOT active."
    fi
  fi

  # 8. Xray (VLESS + REALITY) checks
  if [[ -f "${XRAY_CONF}" || "${XRAY_ENABLED}" == "1" ]]; then
    if [[ -f "${XRAY_ENV}" ]]; then
      # shellcheck disable=SC1090
      source "${XRAY_ENV}"
    fi
    local xport="${XRAY_PORT:-443}"

    if systemctl is-active --quiet "${XRAY_SERVICE}"; then
      ok "Xray VLESS+REALITY service (${XRAY_SERVICE}) is active."
    else
      warn "Xray VLESS+REALITY service (${XRAY_SERVICE}) is NOT active."
      issues=$((issues + 1))
    fi

    if ss -tlnp | grep -qE ":${xport}\b"; then
      ok "Xray is listening on TCP port ${xport}."
    else
      warn "Nothing is listening on TCP port ${xport}."
      issues=$((issues + 1))
    fi

    if [[ -x "${XRAY_BIN}" && -f "${XRAY_CONF}" ]]; then
      if "${XRAY_BIN}" run -test -config "${XRAY_CONF}" >/dev/null 2>&1; then
        local xcount
        xcount="$(grep -cE '\S' "${XRAY_CLIENTS}" 2>/dev/null || echo 0)"
        ok "Xray config valid (${xcount} client(s) configured)."
      else
        warn "Xray config test failed! Check ${XRAY_CONF}."
        issues=$((issues + 1))
      fi
    fi
  fi

  # 9. Web Status Dashboard check
  if systemctl list-unit-files | grep -q "^${DASHBOARD_SERVICE}"; then
    if systemctl is-active --quiet "${DASHBOARD_SERVICE}"; then
      ok "Web Status Dashboard (${DASHBOARD_SERVICE}) is active on TCP port ${DASHBOARD_PORT}."
    else
      warn "Web Status Dashboard (${DASHBOARD_SERVICE}) is NOT active."
      issues=$((issues + 1))
    fi
  fi

  # 10. Tailscale coexistence note
  if ip link show tailscale0 >/dev/null 2>&1; then
    ok "Tailscale (tailscale0) detected and coexisting cleanly."
  fi

  echo ""
  if [[ "${issues}" -eq 0 ]]; then
    if [[ -f "${XRAY_CONF}" ]]; then
      ok "All Pi-side checks passed! Make sure UDP ${WG_PORT} (WireGuard) and TCP ${XRAY_PORT:-443} (Xray) are forwarded on your router."
    else
      ok "All Pi-side checks passed! If remote clients still can't connect, double-check UDP ${WG_PORT} port forwarding on your router (192.168.2.254)."
    fi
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
  fi

  if systemctl list-unit-files | grep -q '^tylervpn-dns.service'; then
    systemctl disable --now tylervpn-dns.service 2>/dev/null || true
    rm -f /etc/systemd/system/tylervpn-dns.service
  fi

  if systemctl list-unit-files | grep -q '^tylervpn-adblock-update.timer'; then
    systemctl disable --now tylervpn-adblock-update.timer 2>/dev/null || true
    rm -f /etc/systemd/system/tylervpn-adblock-update.timer /etc/systemd/system/tylervpn-adblock-update.service /usr/local/bin/tylervpn-adblock-update
  fi

  if systemctl list-unit-files | grep -q "^${XRAY_SERVICE}"; then
    systemctl disable --now "${XRAY_SERVICE}" 2>/dev/null || true
    rm -f "/etc/systemd/system/${XRAY_SERVICE}"
  fi
  rm -f "${XRAY_BIN}"

  if systemctl list-unit-files | grep -q "^${DASHBOARD_SERVICE}"; then
    systemctl disable --now "${DASHBOARD_SERVICE}" 2>/dev/null || true
    rm -f "/etc/systemd/system/${DASHBOARD_SERVICE}"
  fi
  rm -f /etc/update-motd.d/95-tylervpn-dashboard

  rm -rf /etc/tylervpn
  systemctl daemon-reload

  if [[ "${DEL_KEYS}" =~ ^[Yy]$ ]]; then
    rm -rf /etc/wireguard
    ok "Removed /etc/wireguard."
  else
    info "Kept /etc/wireguard keys and configs."
  fi

  ok "TylerVPN uninstalled."
}

adblock_require_installed() {
  if [[ ! -f "${ADBLOCK_DNSMASQ_CONF}" ]]; then
    error "Ad blocking is not installed yet. Run: sudo ${PROJECT_DIR}/scripts/04-adblock-setup.sh"
  fi
}

adblock_reload_dns() {
  if ! /usr/sbin/dnsmasq --test --conf-file="${ADBLOCK_DNSMASQ_CONF}" >/dev/null 2>&1; then
    error "dnsmasq config test failed! Check ${ADBLOCK_DNSMASQ_CONF}."
  fi
  systemctl restart tylervpn-dns.service
}

cmd_adblock() {
  local action="${1:-status}"
  shift || true

  case "${action}" in
    status)
      require_root "adblock status"
      load_env
      adblock_require_installed

      local svc_state timer_state rules_state block_cnt allow_cnt deny_cnt last_upd
      svc_state="$(systemctl is-active tylervpn-dns.service 2>/dev/null || echo inactive)"
      timer_state="$(systemctl is-active tylervpn-adblock-update.timer 2>/dev/null || echo inactive)"
      if [[ -L "${ADBLOCK_ENABLED_DIR}/10-blocklist.conf" ]]; then
        rules_state="${GREEN}ENABLED${NC}"
      else
        rules_state="${YELLOW}PAUSED (DNS forwarding still active)${NC}"
      fi
      block_cnt="$(grep -cE '^(local|address)=/' "${ADBLOCK_DIR}/blocklist.conf" 2>/dev/null || echo 0)"
      allow_cnt="$(grep -c '^server=/' "${ADBLOCK_DIR}/allowlist.conf" 2>/dev/null || echo 0)"
      deny_cnt="$(grep -cE '^(local|address)=/' "${ADBLOCK_DIR}/denylist.conf" 2>/dev/null || echo 0)"
      last_upd="$(cat "${ADBLOCK_DIR}/last_updated" 2>/dev/null || echo 'never')"

      echo -e "${BOLD}=== TylerVPN Ad Blocking Status ===${NC}"
      echo -e "  Blocking:        ${rules_state}"
      echo "  DNS Service:     tylervpn-dns.service (${svc_state}) on ${WG_SERVER_IP}:53"
      echo "  Upstream DNS:    ${WG_UPSTREAM_DNS}"
      echo "  Blocked Domains: ${block_cnt} (blocklist) + ${deny_cnt} (custom denylist)"
      echo "  Allowed Domains: ${allow_cnt} (custom allowlist)"
      echo "  Last Updated:    ${last_upd}"
      echo "  Auto-Update:     tylervpn-adblock-update.timer (${timer_state})"
      ;;

    enable)
      require_root "adblock enable"
      load_env
      adblock_require_installed
      ln -sf "${ADBLOCK_DIR}/blocklist.conf" "${ADBLOCK_ENABLED_DIR}/10-blocklist.conf"
      ln -sf "${ADBLOCK_DIR}/denylist.conf"  "${ADBLOCK_ENABLED_DIR}/20-denylist.conf"
      ln -sf "${ADBLOCK_DIR}/allowlist.conf" "${ADBLOCK_ENABLED_DIR}/30-allowlist.conf"
      adblock_reload_dns
      ok "Ad blocking ENABLED for all VPN clients using ${WG_SERVER_IP}."
      ;;

    disable|pause)
      require_root "adblock disable"
      load_env
      adblock_require_installed
      rm -f "${ADBLOCK_ENABLED_DIR}"/*.conf
      adblock_reload_dns
      ok "Ad blocking PAUSED. DNS forwarding on ${WG_SERVER_IP} remains active."
      ;;

    update)
      require_root "adblock update"
      load_env
      adblock_require_installed
      "${ADBLOCK_UPDATER}"
      ;;

    allow|whitelist)
      require_root "adblock allow $*"
      load_env
      adblock_require_installed
      [[ -n "${1:-}" ]] || error "Usage: sudo tylervpn adblock allow <domain>"
      local dom
      dom="$(validate_domain "$1")"
      if grep -qx "${dom}" "${ADBLOCK_DIR}/allowlist.txt" 2>/dev/null; then
        info "'${dom}' is already in the allowlist."
      else
        echo "${dom}" >> "${ADBLOCK_DIR}/allowlist.txt"
        ok "Added '${dom}' to allowlist."
      fi
      # Also remove from custom denylist if present
      if grep -qx "${dom}" "${ADBLOCK_DIR}/denylist.txt" 2>/dev/null; then
        sed -i "/^${dom//./\\.}$/d" "${ADBLOCK_DIR}/denylist.txt"
      fi
      "${ADBLOCK_UPDATER}" --local-only
      ;;

    unallow|unwhitelist)
      require_root "adblock unallow $*"
      load_env
      adblock_require_installed
      [[ -n "${1:-}" ]] || error "Usage: sudo tylervpn adblock unallow <domain>"
      local dom
      dom="$(validate_domain "$1")"
      if grep -qx "${dom}" "${ADBLOCK_DIR}/allowlist.txt" 2>/dev/null; then
        sed -i "/^${dom//./\\.}$/d" "${ADBLOCK_DIR}/allowlist.txt"
        ok "Removed '${dom}' from allowlist."
        "${ADBLOCK_UPDATER}" --local-only
        info "Note: Run 'sudo tylervpn adblock update' if '${dom}' should be restored to the main blocklist."
      else
        info "'${dom}' was not in the allowlist."
      fi
      ;;

    deny|blacklist|block)
      require_root "adblock deny $*"
      load_env
      adblock_require_installed
      [[ -n "${1:-}" ]] || error "Usage: sudo tylervpn adblock deny <domain>"
      local dom
      dom="$(validate_domain "$1")"
      if grep -qx "${dom}" "${ADBLOCK_DIR}/denylist.txt" 2>/dev/null; then
        info "'${dom}' is already in the denylist."
      else
        echo "${dom}" >> "${ADBLOCK_DIR}/denylist.txt"
        ok "Added '${dom}' to denylist."
      fi
      # Also remove from allowlist if present
      if grep -qx "${dom}" "${ADBLOCK_DIR}/allowlist.txt" 2>/dev/null; then
        sed -i "/^${dom//./\\.}$/d" "${ADBLOCK_DIR}/allowlist.txt"
      fi
      "${ADBLOCK_UPDATER}" --local-only
      ;;

    undeny|unblacklist|unblock)
      require_root "adblock undeny $*"
      load_env
      adblock_require_installed
      [[ -n "${1:-}" ]] || error "Usage: sudo tylervpn adblock undeny <domain>"
      local dom
      dom="$(validate_domain "$1")"
      if grep -qx "${dom}" "${ADBLOCK_DIR}/denylist.txt" 2>/dev/null; then
        sed -i "/^${dom//./\\.}$/d" "${ADBLOCK_DIR}/denylist.txt"
        ok "Removed '${dom}' from denylist."
        "${ADBLOCK_UPDATER}" --local-only
      else
        info "'${dom}' was not in the denylist."
      fi
      ;;

    list)
      require_root "adblock list"
      load_env
      adblock_require_installed
      echo -e "${BOLD}Custom Allowlist (${ADBLOCK_DIR}/allowlist.txt):${NC}"
      grep -Ev '^[[:space:]]*(#|$)' "${ADBLOCK_DIR}/allowlist.txt" 2>/dev/null | sed 's/^/  /' || echo "  (empty)"
      echo ""
      echo -e "${BOLD}Custom Denylist (${ADBLOCK_DIR}/denylist.txt):${NC}"
      grep -Ev '^[[:space:]]*(#|$)' "${ADBLOCK_DIR}/denylist.txt" 2>/dev/null | sed 's/^/  /' || echo "  (empty)"
      ;;

    test)
      require_root "adblock test $*"
      load_env
      adblock_require_installed
      [[ -n "${1:-}" ]] || error "Usage: sudo tylervpn adblock test <domain>"
      local dom
      dom="$(validate_domain "$1")"
      info "Querying ${WG_SERVER_IP} for '${dom}'..."
      if command -v dig >/dev/null 2>&1; then
        local dig_out status_code answers
        dig_out="$(dig "@${WG_SERVER_IP}" +time=2 +tries=1 "${dom}" A 2>&1 || true)"
        status_code="$(echo "${dig_out}" | awk -F'status: ' '/status:/ {print $2; exit}' | cut -d',' -f1)"
        answers="$(dig "@${WG_SERVER_IP}" +short +time=2 +tries=1 "${dom}" A 2>/dev/null | tr '\n' ' ' | xargs || true)"
        if [[ "${status_code}" == "NXDOMAIN" ]]; then
          ok "BLOCKED (${status_code}): ${dom}"
        elif [[ "${answers}" == "0.0.0.0" || "${answers}" == "::" ]]; then
          ok "BLOCKED (${answers}): ${dom}"
        elif [[ -n "${answers}" ]]; then
          info "ALLOWED (${status_code:-NOERROR}): ${dom} -> ${answers}"
        else
          warn "Query returned status '${status_code:-unknown}' with no A record (check 'sudo tylervpn adblock status')."
        fi
      elif command -v nslookup >/dev/null 2>&1; then
        nslookup "${dom}" "${WG_SERVER_IP}" || true
      else
        error "Neither 'dig' nor 'nslookup' is installed. Install dnsutils: sudo apt-get install -y dnsutils"
      fi
      ;;

    help|-h|--help)
      cat <<EOF
TylerVPN Ad Blocking Commands:
  sudo tylervpn adblock status              Show ad-blocking status & domain counts
  sudo tylervpn adblock enable              Enable ad blocking for VPN clients
  sudo tylervpn adblock disable             Pause ad blocking (keeps DNS working)
  sudo tylervpn adblock update              Download & apply latest blocklists now
  sudo tylervpn adblock allow <domain>      Allow a domain (overrides blocklist)
  sudo tylervpn adblock unallow <domain>    Remove a domain from the allowlist
  sudo tylervpn adblock deny <domain>       Always block a domain & its subdomains
  sudo tylervpn adblock undeny <domain>     Remove a domain from the denylist
  sudo tylervpn adblock list                Show custom allowlist & denylist
  sudo tylervpn adblock test <domain>       Test whether a domain is blocked
EOF
      ;;

    *)
      error "Unknown adblock action '${action}'. Run 'tylervpn adblock help' for usage."
      ;;
  esac
}

xray_require_installed() {
  if [[ ! -f "${XRAY_ENV}" || ! -f "${XRAY_CONF}" || ! -x "${XRAY_BIN}" ]]; then
    error "Xray (VLESS + REALITY) is not installed yet. Run: sudo ${PROJECT_DIR}/scripts/05-xray-setup.sh"
  fi
  # shellcheck disable=SC1090
  source "${XRAY_ENV}"
}

xray_sync_and_reload() {
  local clients_json="[]"
  if [[ -s "${XRAY_CLIENTS}" ]]; then
    clients_json="$(jq -Rn '[inputs | select(length > 0) | split("\t") | {id: .[1], flow: "xtls-rprx-vision", email: .[0]}]' "${XRAY_CLIENTS}")"
  fi

  local tmp_conf
  tmp_conf="$(mktemp)"
  jq --argjson clients "${clients_json}" '.inbounds[0].settings.clients = $clients' "${XRAY_CONF}" > "${tmp_conf}"

  if ! "${XRAY_BIN}" run -test -config "${tmp_conf}" >/dev/null 2>&1; then
    "${XRAY_BIN}" run -test -config "${tmp_conf}" >&2 || true
    rm -f "${tmp_conf}"
    error "Xray config validation failed; keeping existing config."
  fi

  chmod 600 "${tmp_conf}"
  mv "${tmp_conf}" "${XRAY_CONF}"
  systemctl restart "${XRAY_SERVICE}"
}

xray_build_uri() {
  local name="$1"
  local uuid="$2"
  local fp="${XRAY_FINGERPRINT:-chrome}"
  printf 'vless://%s@%s:%s?encryption=none&flow=xtls-rprx-vision&security=reality&sni=%s&fp=%s&pbk=%s&sid=%s&type=tcp&headerType=none#TylerVPN-%s\n' \
    "${uuid}" "${WG_ENDPOINT}" "${XRAY_PORT}" "${XRAY_SERVER_NAME}" "${fp}" "${XRAY_PUBLIC_KEY}" "${XRAY_SHORT_ID}" "${name}"
}

cmd_xray() {
  local action="${1:-status}"
  shift || true

  case "${action}" in
    add)
      require_root "xray add $*"
      load_env
      xray_require_installed

      local name="${1:-}"
      if [[ -z "${name}" ]]; then
        read -r -p "Enter a name for the new Xray device (e.g., iphone, macbook): " name
      fi
      validate_name "${name}"

      if awk -F'\t' -v n="${name}" '$1 == n {found=1} END {exit !found}' "${XRAY_CLIENTS}" 2>/dev/null; then
        error "Xray client '${name}' already exists. Use 'sudo tylervpn xray qr ${name}' or revoke it first."
      fi

      local uuid uri
      uuid="$("${XRAY_BIN}" uuid)"
      printf '%s\t%s\n' "${name}" "${uuid}" >> "${XRAY_CLIENTS}"
      chmod 600 "${XRAY_CLIENTS}"

      xray_sync_and_reload
      uri="$(xray_build_uri "${name}" "${uuid}")"

      ok "Created Xray (VLESS + REALITY) client '${name}' (${uuid})"
      echo ""
      echo -e "${BOLD}Shareable VLESS Link (import into Streisand / Shadowrocket / v2rayNG / v2rayN):${NC}"
      echo "${uri}"
      echo ""
      echo -e "${BOLD}Scan this QR code in your Xray mobile app:${NC}"
      echo ""
      qrencode -t ansiutf8 <<< "${uri}"
      echo ""
      ;;

    qr)
      require_root "xray qr $*"
      load_env
      xray_require_installed

      local name="${1:-}"
      [[ -n "${name}" ]] || error "Usage: sudo tylervpn xray qr <client-name>"
      validate_name "${name}"

      local uuid uri
      uuid="$(awk -F'\t' -v n="${name}" '$1 == n {print $2; exit}' "${XRAY_CLIENTS}" 2>/dev/null || true)"
      [[ -n "${uuid}" ]] || error "Xray client '${name}' not found."

      uri="$(xray_build_uri "${name}" "${uuid}")"
      echo -e "${BOLD}VLESS Link for '${name}':${NC}"
      echo "${uri}"
      echo ""
      echo -e "${BOLD}QR Code for '${name}':${NC}"
      echo ""
      qrencode -t ansiutf8 <<< "${uri}"
      ;;

    link|uri)
      require_root "xray link $*"
      load_env
      xray_require_installed

      local name="${1:-}"
      [[ -n "${name}" ]] || error "Usage: sudo tylervpn xray link <client-name>"
      validate_name "${name}"

      local uuid
      uuid="$(awk -F'\t' -v n="${name}" '$1 == n {print $2; exit}' "${XRAY_CLIENTS}" 2>/dev/null || true)"
      [[ -n "${uuid}" ]] || error "Xray client '${name}' not found."

      xray_build_uri "${name}" "${uuid}"
      ;;

    list|ls)
      require_root "xray list"
      load_env
      xray_require_installed

      echo -e "${BOLD}Configured Xray (VLESS + REALITY) Clients:${NC}"
      printf "  %-20s %-38s\n" "NAME" "UUID"
      printf "  %-20s %-38s\n" "--------------------" "--------------------------------------"

      if [[ -s "${XRAY_CLIENTS}" ]]; then
        while IFS=$'\t' read -r cname cuuid; do
          [[ -n "${cname}" ]] && printf "  %-20s %-38s\n" "${cname}" "${cuuid}"
        done < "${XRAY_CLIENTS}"
      else
        echo "  (no Xray clients yet — run: sudo tylervpn xray add iphone)"
      fi
      ;;

    revoke|rm)
      require_root "xray revoke $*"
      load_env
      xray_require_installed

      local name="${1:-}"
      [[ -n "${name}" ]] || error "Usage: sudo tylervpn xray revoke <client-name>"
      validate_name "${name}"

      if ! awk -F'\t' -v n="${name}" '$1 == n {found=1} END {exit !found}' "${XRAY_CLIENTS}" 2>/dev/null; then
        error "Xray client '${name}' does not exist."
      fi

      local tmp_clients
      tmp_clients="$(mktemp)"
      awk -F'\t' -v n="${name}" '$1 != n {print}' "${XRAY_CLIENTS}" > "${tmp_clients}"
      chmod 600 "${tmp_clients}"
      mv "${tmp_clients}" "${XRAY_CLIENTS}"

      xray_sync_and_reload
      ok "Revoked Xray client '${name}' and reloaded ${XRAY_SERVICE}."
      ;;

    status)
      require_root "xray status"
      load_env
      xray_require_installed

      local svc_state xver xcnt
      svc_state="$(systemctl is-active "${XRAY_SERVICE}" 2>/dev/null || echo inactive)"
      xver="$("${XRAY_BIN}" version 2>/dev/null | head -n1 || echo unknown)"
      xcnt="$(grep -cE '\S' "${XRAY_CLIENTS}" 2>/dev/null || echo 0)"

      echo -e "${BOLD}=== TylerVPN Xray (VLESS + REALITY) Status ===${NC}"
      echo "  Service:       ${XRAY_SERVICE} (${svc_state})"
      echo "  Version:       ${xver}"
      echo "  Listening:     TCP port ${XRAY_PORT}"
      echo "  Endpoint:      ${WG_ENDPOINT}:${XRAY_PORT}"
      echo "  Camouflage:    ${XRAY_SERVER_NAME} -> ${XRAY_DEST}"
      echo "  Clients:       ${xcnt}"
      ;;

    restart)
      require_root "xray restart"
      load_env
      xray_require_installed
      if ! "${XRAY_BIN}" run -test -config "${XRAY_CONF}" >/dev/null 2>&1; then
        "${XRAY_BIN}" run -test -config "${XRAY_CONF}" >&2 || true
        error "Xray config test failed!"
      fi
      systemctl restart "${XRAY_SERVICE}"
      ok "Restarted ${XRAY_SERVICE}."
      ;;

    help|-h|--help)
      cat <<EOF
TylerVPN Xray (VLESS + REALITY) Commands:
  sudo tylervpn xray add <name>     Add an Xray client & print VLESS link + QR code
  sudo tylervpn xray qr <name>      Re-display VLESS link & QR code for a client
  sudo tylervpn xray link <name>    Print only the raw vless:// URI for copy-paste
  sudo tylervpn xray list           List all configured Xray clients
  sudo tylervpn xray revoke <name>  Revoke an Xray client and reload Xray
  sudo tylervpn xray status         Show Xray service status, port, SNI & client count
  sudo tylervpn xray restart        Validate config and restart tylervpn-xray.service
EOF
      ;;

    *)
      error "Unknown xray action '${action}'. Run 'tylervpn xray help' for usage."
      ;;
  esac
}

cmd_dashboard() {
  local action="${1:-status}"
  shift || true

  case "${action}" in
    status)
      require_root "dashboard status"
      load_env
      local svc_state lan_ip
      svc_state="$(systemctl is-active "${DASHBOARD_SERVICE}" 2>/dev/null || echo inactive)"
      lan_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}' || true)"
      echo -e "${BOLD}=== TylerVPN Web Dashboard ===${NC}"
      echo "  Service:  ${DASHBOARD_SERVICE} (${svc_state})"
      echo "  Port:     TCP ${DASHBOARD_PORT}"
      echo "  LAN URL:  http://${lan_ip:-<pi-lan-ip>}:${DASHBOARD_PORT}"
      echo "  VPN URL:  http://${WG_SERVER_IP}:${DASHBOARD_PORT}"
      ;;
    start|stop|restart)
      require_root "dashboard ${action}"
      load_env
      systemctl "${action}" "${DASHBOARD_SERVICE}"
      ok "Executed '${action}' on ${DASHBOARD_SERVICE}."
      ;;
    logs)
      require_root "dashboard logs"
      load_env
      journalctl -u "${DASHBOARD_SERVICE}" -n 50 --no-pager
      ;;
    help|-h|--help)
      cat <<EOF
TylerVPN Web Dashboard Commands:
  sudo tylervpn dashboard status   Show dashboard service state & URLs
  sudo tylervpn dashboard start    Start the web dashboard service
  sudo tylervpn dashboard stop     Stop the web dashboard service
  sudo tylervpn dashboard restart  Restart the web dashboard service
  sudo tylervpn dashboard logs     Show recent dashboard logs
EOF
      ;;
    *)
      error "Unknown dashboard action '${action}'. Run 'tylervpn dashboard help' for usage."
      ;;
  esac
}

cmd_help() {
  cat <<EOF
TylerVPN — Native WireGuard + Xray (VLESS + REALITY) Manager

Usage:
  sudo tylervpn add <name> [--split|--full] [--no-adblock]
                                       Add a WireGuard client & print its QR code
                                       (default mode from WG_DEFAULT_TUNNEL_MODE: split)
                                       (--split: only route VPN + home LAN/Pi + DNS)
                                       (--full: route all internet + home LAN through Pi)
                                       (--no-adblock: bypass ad-blocking DNS)
  sudo tylervpn mode <name> <split|full>
                                       Switch client between split/full tunnel & print QR
  sudo tylervpn qr <name>              Re-display QR code for a WireGuard client
  sudo tylervpn list                   List all configured WireGuard clients
  sudo tylervpn revoke <name>          Revoke a WireGuard client and hot-reload
  sudo tylervpn status                 Show WireGuard interface & active peers
  sudo tylervpn adblock <action>       Manage DNS ad blocking (run 'tylervpn adblock help')
  sudo tylervpn xray <action>          Manage Xray VLESS+REALITY (run 'tylervpn xray help')
  sudo tylervpn dashboard <action>     Manage Web Status & Setup Dashboard (port 5052)
  sudo tylervpn doctor                 Run Pi-side health & network diagnostics
  sudo tylervpn uninstall              Cleanly remove TylerVPN from this Pi
  tylervpn help                        Show this help message
EOF
}

SUBCMD="${1:-help}"
shift || true

case "${SUBCMD}" in
  add)       cmd_add "$@" ;;
  mode)      cmd_mode "$@" ;;
  qr)        cmd_qr "$@" ;;
  list|ls)   cmd_list "$@" ;;
  revoke|rm) cmd_revoke "$@" ;;
  status)    cmd_status "$@" ;;
  adblock)   cmd_adblock "$@" ;;
  xray)      cmd_xray "$@" ;;
  dashboard) cmd_dashboard "$@" ;;
  doctor)    cmd_doctor "$@" ;;
  uninstall) cmd_uninstall "$@" ;;
  help|-h|--help) cmd_help ;;
  *) error "Unknown command '${SUBCMD}'. Run 'tylervpn help' for usage." ;;
esac
