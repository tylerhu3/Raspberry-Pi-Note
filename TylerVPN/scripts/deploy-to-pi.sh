#!/usr/bin/env bash
# ==============================================================================
# TylerVPN — deploy-to-pi.sh
# Convenience script to upload TylerVPN/ from your Mac to your Raspberry Pi 2.
#
# Usage (from your Mac):
#   ./scripts/deploy-to-pi.sh
#   PI_HOST=tyler@192.168.2.9 ./scripts/deploy-to-pi.sh
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

PI_HOST="${PI_HOST:-tyler@tylerspie.attlocal.net}"
PI_DEST="${PI_DEST:-/home/tyler/Projects/Raspberry-Pi-Note/TylerVPN}"

echo "Uploading TylerVPN to ${PI_HOST}:${PI_DEST} ..."
ssh "${PI_HOST}" "mkdir -p '${PI_DEST}'"
rsync -avz --delete \
  --exclude 'config.env' \
  --exclude '*.key' \
  --exclude '*.pub' \
  --exclude '*.conf' \
  --exclude 'clients/' \
  --exclude '.DS_Store' \
  "${PROJECT_DIR}/" "${PI_HOST}:${PI_DEST}/"

echo ""
echo "Upload complete! Next, SSH into your Pi and run:"
echo "  ssh ${PI_HOST}"
echo "  cd ${PI_DEST}"
echo "  sudo ./scripts/01-setup-server.sh"
