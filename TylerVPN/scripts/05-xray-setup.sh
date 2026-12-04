#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — 05-xray-setup.sh
# Installs and configures Xray-core (VLESS + REALITY + xtls-rprx-vision) to run
# alongside WireGuard on Raspberry Pi 2 (or any armv7/arm64/x86_64 Linux host).
#
# - Idempotent: safe to re-run anytime; preserves existing Reality keys,
#   shortId, and all Xray clients.
# - Can be run standalone on an existing TylerVPN install without re-running
#   01-setup-server.sh:  sudo ./scripts/05-xray-setup.sh
# - Pass --upgrade to re-download the latest Xray-core release binary.
# - Listens on TCP 443 by default (zero conflict with WireGuard on UDP 51820).
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RUNTIME_ENV="/etc/wireguard/tylervpn.env"

XRAY_DIR="/etc/tylervpn/xray"
XRAY_ENV="${XRAY_DIR}/xray.env"
XRAY_CONF="${XRAY_DIR}/config.json"
XRAY_CLIENTS="${XRAY_DIR}/clients.tsv"
XRAY_BIN="/usr/local/bin/xray"
XRAY_SERVICE="tylervpn-xray.service"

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

UPGRADE_BIN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --upgrade) UPGRADE_BIN=1; shift ;;
    -h|--help)
      echo "Usage: sudo $0 [--upgrade]"
      echo "  --upgrade   Download and install the latest Xray-core binary even if already installed"
      exit 0
      ;;
    *) error "Unknown option: $1" ;;
  esac
done

# 2. Load defaults, existing runtime env, existing xray.env, and optional config.env overrides
XRAY_ENABLED="1"
XRAY_PORT="443"
XRAY_SERVER_NAME="www.microsoft.com"
XRAY_DEST=""
XRAY_FINGERPRINT="chrome"
WG_ENDPOINT=""

if [[ -f "${RUNTIME_ENV}" ]]; then
  # shellcheck disable=SC1090
  source "${RUNTIME_ENV}"
fi

if [[ -f "${XRAY_ENV}" ]]; then
  # shellcheck disable=SC1090
  source "${XRAY_ENV}"
fi

if [[ -f "${PROJECT_DIR}/config.env" ]]; then
  # shellcheck disable=SC1091
  source "${PROJECT_DIR}/config.env"
fi

XRAY_DEST="${XRAY_DEST:-${XRAY_SERVER_NAME}:443}"

# 3. Install lightweight dependencies
info "Installing dependencies (curl, unzip, jq, qrencode, openssl)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl unzip jq qrencode openssl ca-certificates
ok "Dependencies installed."

# 4. Detect CPU architecture and install Xray-core binary
detect_xray_arch() {
  local arch
  arch="$(uname -m)"
  case "${arch}" in
    armv7l|armv7*) echo "arm32-v7a" ;;
    aarch64|arm64) echo "arm64-v8a" ;;
    x86_64|amd64)  echo "64" ;;
    armv6l)        echo "arm32-v6" ;;
    *) error "Unsupported CPU architecture for Xray-core: ${arch}" ;;
  esac
}

if [[ ! -x "${XRAY_BIN}" || "${UPGRADE_BIN}" -eq 1 ]]; then
  XRAY_ARCH="$(detect_xray_arch)"
  XRAY_ZIP_NAME="Xray-linux-${XRAY_ARCH}.zip"
  XRAY_URL="https://github.com/XTLS/Xray-core/releases/latest/download/${XRAY_ZIP_NAME}"

  info "Downloading Xray-core (${XRAY_ZIP_NAME})..."
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "${TMP_DIR}"' EXIT

  if ! curl -fsSL --max-time 120 --retry 2 "${XRAY_URL}" -o "${TMP_DIR}/${XRAY_ZIP_NAME}"; then
    error "Failed to download ${XRAY_URL}. Check internet access and try again."
  fi

  unzip -qo "${TMP_DIR}/${XRAY_ZIP_NAME}" xray -d "${TMP_DIR}"
  install -m 755 "${TMP_DIR}/xray" "${XRAY_BIN}"
  ok "Installed ${XRAY_BIN} ($("${XRAY_BIN}" version | head -n1))"
else
  ok "Xray-core already installed: $("${XRAY_BIN}" version | head -n1) (use --upgrade to update)."
fi

# 5. Prepare secure Xray directory and preserve/generate Reality keypair & shortId
umask 077
mkdir -p "${XRAY_DIR}"
chmod 700 "${XRAY_DIR}"

if [[ -z "${XRAY_PRIVATE_KEY:-}" || -z "${XRAY_PUBLIC_KEY:-}" ]]; then
  info "Generating new X25519 Reality keypair..."
  KEY_OUT="$("${XRAY_BIN}" x25519)"
  # Supports modern (PrivateKey:/Password (PublicKey):/Password:) and legacy (Private key:/Public key:) output
  XRAY_PRIVATE_KEY="$(echo "${KEY_OUT}" | awk -F': *' '/^[Pp]rivate ?[Kk]ey[^:]*:/ {print $2; exit}' | xargs)"
  XRAY_PUBLIC_KEY="$(echo "${KEY_OUT}" | awk -F': *' '/^([Pp]ublic ?[Kk]ey|[Pp]assword)[^:]*:/ {print $2; exit}' | xargs)"
  if [[ -z "${XRAY_PRIVATE_KEY}" || -z "${XRAY_PUBLIC_KEY}" ]]; then
    error "Failed to parse 'xray x25519' output:\n${KEY_OUT}"
  fi
  ok "Reality X25519 keypair generated."
else
  ok "Existing Reality X25519 keypair found — preserving keys."
fi

if [[ -z "${XRAY_SHORT_ID:-}" ]]; then
  XRAY_SHORT_ID="$(openssl rand -hex 8)"
  ok "Generated Reality shortId."
else
  ok "Existing Reality shortId found — preserving."
fi

# Create clients registry if missing
if [[ ! -f "${XRAY_CLIENTS}" ]]; then
  : > "${XRAY_CLIENTS}"
  chmod 600 "${XRAY_CLIENTS}"
fi

# Save Xray runtime settings
cat > "${XRAY_ENV}" <<EOF
# Auto-generated by TylerVPN 05-xray-setup.sh
XRAY_PORT="${XRAY_PORT}"
XRAY_SERVER_NAME="${XRAY_SERVER_NAME}"
XRAY_DEST="${XRAY_DEST}"
XRAY_FINGERPRINT="${XRAY_FINGERPRINT}"
XRAY_PRIVATE_KEY="${XRAY_PRIVATE_KEY}"
XRAY_PUBLIC_KEY="${XRAY_PUBLIC_KEY}"
XRAY_SHORT_ID="${XRAY_SHORT_ID}"
EOF
chmod 600 "${XRAY_ENV}"

# 6. Check if another service is already bound to TCP XRAY_PORT
if ss -tlnp 2>/dev/null | grep -E ":${XRAY_PORT}\b" | grep -qv '"xray"'; then
  warn "Another process appears to be listening on TCP port ${XRAY_PORT}!"
  warn "If tylervpn-xray.service fails to start, set a different XRAY_PORT in config.env and re-run this script."
fi

# 7. Build /etc/tylervpn/xray/config.json (preserving all existing clients)
info "Writing ${XRAY_CONF}..."
CLIENTS_JSON="[]"
if [[ -s "${XRAY_CLIENTS}" ]]; then
  CLIENTS_JSON="$(jq -Rn '[inputs | select(length > 0) | split("\t") | {id: .[1], flow: "xtls-rprx-vision", email: .[0]}]' "${XRAY_CLIENTS}")"
fi

jq -n \
  --argjson port "${XRAY_PORT}" \
  --argjson clients "${CLIENTS_JSON}" \
  --arg dest "${XRAY_DEST}" \
  --arg sni "${XRAY_SERVER_NAME}" \
  --arg priv "${XRAY_PRIVATE_KEY}" \
  --arg sid "${XRAY_SHORT_ID}" \
  '{
    log: {
      loglevel: "warning"
    },
    inbounds: [
      {
        tag: "vless-reality",
        listen: "0.0.0.0",
        port: $port,
        protocol: "vless",
        settings: {
          clients: $clients,
          decryption: "none"
        },
        streamSettings: {
          network: "tcp",
          security: "reality",
          realitySettings: {
            show: false,
            dest: $dest,
            xver: 0,
            serverNames: [$sni],
            privateKey: $priv,
            shortIds: [$sid]
          }
        },
        sniffing: {
          enabled: true,
          destOverride: ["http", "tls", "quic"]
        }
      }
    ],
    outbounds: [
      {
        tag: "direct",
        protocol: "freedom"
      }
    ]
  }' > "${XRAY_CONF}"
chmod 600 "${XRAY_CONF}"

# Validate config before starting service
if ! "${XRAY_BIN}" run -test -config "${XRAY_CONF}" >/dev/null 2>&1; then
  "${XRAY_BIN}" run -test -config "${XRAY_CONF}" >&2 || true
  error "Xray configuration validation failed!"
fi
ok "Validated ${XRAY_CONF}."

# 8. Install systemd service (tylervpn-xray.service)
info "Installing ${XRAY_SERVICE}..."
cat > "/etc/systemd/system/${XRAY_SERVICE}" <<EOF
[Unit]
Description=TylerVPN Xray VLESS+REALITY Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=${XRAY_BIN} run -test -config ${XRAY_CONF}
ExecStart=${XRAY_BIN} run -config ${XRAY_CONF}
Restart=on-failure
RestartSec=3
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${XRAY_SERVICE}" >/dev/null
if systemctl is-active --quiet "${XRAY_SERVICE}"; then
  systemctl restart "${XRAY_SERVICE}"
else
  systemctl start "${XRAY_SERVICE}"
fi
ok "${XRAY_SERVICE} is active and enabled on boot (TCP port ${XRAY_PORT})."

# 9. Ensure tylervpn CLI symlink is up to date (handy when running standalone)
chmod +x "${SCRIPT_DIR}/tylervpn.sh" "${SCRIPT_DIR}/05-xray-setup.sh"
ln -sf "${SCRIPT_DIR}/tylervpn.sh" /usr/local/bin/tylervpn

# 10. Update /etc/wireguard/tylervpn.env if present
if [[ -f "${RUNTIME_ENV}" ]]; then
  set_env_var() {
    local key="$1" val="$2"
    if grep -q "^${key}=" "${RUNTIME_ENV}"; then
      sed -i "s|^${key}=.*|${key}=\"${val}\"|" "${RUNTIME_ENV}"
    else
      echo "${key}=\"${val}\"" >> "${RUNTIME_ENV}"
    fi
  }
  set_env_var "XRAY_ENABLED" "1"
  set_env_var "XRAY_PORT" "${XRAY_PORT}"
  set_env_var "XRAY_SERVER_NAME" "${XRAY_SERVER_NAME}"
  set_env_var "XRAY_DEST" "${XRAY_DEST}"
  set_env_var "XRAY_FINGERPRINT" "${XRAY_FINGERPRINT}"
  ok "Updated ${RUNTIME_ENV} with Xray settings."
fi

PI_LAN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}' || true)"
ENDPOINT_SHOW="${WG_ENDPOINT:-<YOUR_PUBLIC_IP_OR_DDNS>}"

echo ""
echo -e "${GREEN}==================================================================${NC}"
echo -e "${GREEN}  TylerVPN Xray (VLESS + REALITY) Ready!${NC}"
echo -e "${GREEN}==================================================================${NC}"
echo "  Service:       ${XRAY_SERVICE} (active)"
echo "  Listening:     TCP port ${XRAY_PORT}"
echo "  Camouflage:    ${XRAY_SERVER_NAME} -> ${XRAY_DEST}"
echo "  Endpoint:      ${ENDPOINT_SHOW}:${XRAY_PORT}"
echo "  Pi LAN IP:     ${PI_LAN_IP:-unknown}"
echo ""
echo "  Next steps:"
echo "    1. Forward TCP port ${XRAY_PORT} -> ${PI_LAN_IP:-<pi-ip>} on your router."
echo "    2. Add an Xray client & scan QR:  sudo tylervpn xray add iphone"
echo "    3. Check health anytime:          sudo tylervpn doctor"
echo ""
