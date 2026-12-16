# TylerVPN

A lightweight, native **WireGuard VPN** server with built-in **DNS ad blocking** and a PiVPN-style management CLI (`tylervpn`) built for **Raspberry Pi 2** running **Raspbian 13 (Trixie)** with **NetworkManager**.

Designed to coexist cleanly alongside **Tailscale**, **Raspberry Notes** (`:5050`), and **Daily Pi Journal** (`:5051`) with zero external bloat.

---

## Project Structure

```text
TylerVPN/
├── README.md                  # Quick start & CLI reference
├── .gitignore                 # Keeps keys & client configs out of Git
├── config.env.example         # Optional settings (port, subnet, DNS, adblock, endpoint)
├── docs/
│   └── USER_SETUP_GUIDE.md    # Easy checklist for AT&T router, DuckDNS & phone/laptop
├── web/                       # Constant-running Web Status & Setup Dashboard (:5052)
│   ├── backend/               # Zero-dependency Python 3 status collector & HTTP server
│   ├── frontend/              # Live status UI + interactive Easy Setup Guide
│   ├── tests/                 # Automated unit & API tests
│   └── start.sh               # Quick local launcher (supports --demo)
├── tylervpn-dashboard.service # Reference systemd unit for the web dashboard
└── scripts/
    ├── 01-setup-server.sh     # Automated, idempotent WireGuard + ad-block + Xray + dashboard setup
    ├── 02-static-ip.sh        # Optional: pin Pi LAN IP via NetworkManager (nmcli)
    ├── 03-ddns-setup.sh       # Optional: free DuckDNS auto-updater (systemd timer)
    ├── 04-adblock-setup.sh    # Standalone/automatic dnsmasq ad-blocking setup
    ├── 05-xray-setup.sh       # Standalone/automatic Xray (VLESS + REALITY) setup
    ├── 06-dashboard-setup.sh  # Standalone/automatic systemd web dashboard setup (:5052)
    ├── tylervpn.sh            # PiVPN-style CLI (installed to /usr/local/bin/tylervpn)
    └── deploy-to-pi.sh        # Syncs TylerVPN/ from your Mac to the Pi
```

---

## Quick Start

### 1. Upload `TylerVPN/` to your Raspberry Pi 2
From your Mac (inside `TylerVPN/`):

```bash
./scripts/deploy-to-pi.sh
```

*(Or use `git push` / `git pull` on the Pi if you commit `TylerVPN/` to your repo.)*

### 2. Run the Server Setup Script on the Pi
SSH into your Pi and run the idempotent setup script:

```bash
ssh tyler@tylerspie.attlocal.net
cd ~/Projects/Raspberry-Pi-Note/TylerVPN

# (Optional) Customize port/DNS/endpoint first:
# cp config.env.example config.env && nano config.env

sudo ./scripts/01-setup-server.sh
```

### 3. Complete the 3 Quick Manual Steps
See **[docs/USER_SETUP_GUIDE.md](docs/USER_SETUP_GUIDE.md)** for the easy walkthrough covering:
1. Forwarding **UDP port `51820`** on your AT&T router (`http://192.168.2.254`).
2. *(Optional)* Setting up free **DuckDNS** so your VPN keeps working if AT&T changes your home IP.
3. Adding your phone/laptop and scanning the QR code.

---

## `tylervpn` CLI Reference

Once `01-setup-server.sh` finishes, `tylervpn` is available from any directory:

| Command | Description |
| :--- | :--- |
| `sudo tylervpn add <name>` | Add a client using the default tunnel mode (`split` by default: `10.66.66.0/24` + home LAN + DNS ad blocking; configurable via `WG_DEFAULT_TUNNEL_MODE`) and print a QR code. |
| `sudo tylervpn add <name> --full` | Add a full-tunnel client (routes all internet + home LAN + ad blocking through your Pi). |
| `sudo tylervpn add <name> --split` | Explicitly add a split-tunnel client (overrides `WG_DEFAULT_TUNNEL_MODE="full"`). |
| `sudo tylervpn add <name> --no-adblock` | Add a client that bypasses ad blocking and uses upstream DNS directly. |
| `sudo tylervpn mode <name> <split\|full>` | Switch an existing client between split-tunnel and full-tunnel without changing its keys or IP, and print the updated QR code. |
| `sudo tylervpn qr <name>` | Re-display the QR code for an existing client. |
| `sudo tylervpn list` | List all configured clients, their VPN IPs, tunnel mode, and ad-block status. |
| `sudo tylervpn revoke <name>` | Remove a client and hot-reload WireGuard without dropping other devices. |
| `sudo tylervpn status` | Show `wg0` status, active peers, latest handshakes, and transfer stats. |
| `sudo tylervpn adblock status` | Show ad-blocking state, blocked domain count, and daily updater status. |
| `sudo tylervpn adblock enable \| disable` | Toggle ad blocking on/off for all clients without dropping DNS. |
| `sudo tylervpn adblock allow \| deny <domain>` | Add a domain to your custom allowlist or denylist (instant reload). |
| `sudo tylervpn adblock update` | Immediately refresh blocklists from upstream sources. |
| `sudo tylervpn adblock test <domain>` | Test whether a domain is currently blocked by TylerVPN DNS. |
| `sudo tylervpn xray add <name>` | Add an Xray (VLESS + REALITY) client and print its `vless://` link + QR code. |
| `sudo tylervpn xray qr \| link <name>` | Re-display the QR code or raw `vless://` URI for an existing Xray client. |
| `sudo tylervpn xray list \| revoke <name>` | List or revoke Xray clients and reload `tylervpn-xray.service`. |
| `sudo tylervpn xray status \| restart` | Show Xray service status/port/SNI or validate & restart Xray. |
| `sudo tylervpn dashboard status \| restart \| logs` | Check Web Dashboard URLs/service state, restart it, or view logs. |
| `sudo tylervpn doctor` | Run a full Pi-side diagnostic check (WireGuard, IP forwarding, NAT, DNS ad block, Xray, Web Dashboard, public IP). |
| `sudo tylervpn uninstall` | Cleanly disable and remove TylerVPN (including ad-blocking DNS and Xray) from the Pi. |

---

## Built-In Ad Blocking

TylerVPN includes a lightweight, isolated **`dnsmasq-base`** DNS sinkhole (`tylervpn-dns.service`) enabled by default:
- **Zero bloat & zero conflicts**: Listens strictly on `10.66.66.1:53` (`wg0` only) — never touches `/etc/resolv.conf`, NetworkManager, LAN DNS, or Tailscale MagicDNS.
- **Auto-updated daily**: Pulls **HaGeZi Multi Light** (ads, trackers, telemetry, malware) via `tylervpn-adblock-update.timer` and validates before reloading.
- **Instant pause/resume**: `sudo tylervpn adblock disable` pauses blocking while keeping DNS forwarding active so connected devices never lose internet.
- **Already set up TylerVPN before?** Deploy the updated scripts and run `sudo ./scripts/04-adblock-setup.sh` on your Pi.

---

## Xray (VLESS + REALITY) Coexistence

TylerVPN also includes an idempotent **Xray-core (VLESS + REALITY + `xtls-rprx-vision`)** server (`tylervpn-xray.service`) that runs alongside WireGuard:
- **Zero conflict with WireGuard**: Listens on **TCP port `443`** (WireGuard uses **UDP `51820`**).
- **Censorship-resistant**: Camouflages traffic as a normal TLS 1.3 HTTPS connection (`www.microsoft.com` by default), making it suitable for restrictive networks or travel (e.g., China) where standard WireGuard UDP handshakes may be blocked.
- **Already set up TylerVPN before?** No need to re-run `01-setup-server.sh` — just deploy the updated scripts and run `sudo ./scripts/05-xray-setup.sh` on your Pi, then forward **TCP port `443`** on your router.

---

## Constant-Running Web Status & Setup Dashboard (`:5052`)

TylerVPN includes a lightweight, read-only web dashboard (`tylervpn-dashboard.service`) built with Python 3 stdlib (zero pip dependencies) that runs continuously alongside Raspberry Notes (`:5050`) and Daily Pi Journal (`:5051`):
- **Live Status**: WireGuard health & active peers (online/idle state, handshakes, RX/TX bandwidth), DNS Ad Blocking stats + live domain block tester, Xray (VLESS + REALITY) status & clients, Pi-side `doctor` diagnostics, and Pi vitals (uptime, CPU temp, RAM, load).
- **Easy Setup Guide**: Auto-fills your Pi's live Router IP, LAN IP, Hostname, Public IP/Endpoint, and ports into an interactive step-by-step checklist with an OS-specific command builder and one-click copy buttons.
- **Read-only & private**: Never exposes WireGuard private keys, preshared keys, or full Xray UUIDs.
- **Auto-advertised on login**: Installs a lightweight MOTD hook (`/etc/update-motd.d/95-tylervpn-dashboard`) so every new SSH or console session on the Pi 2 displays the live dashboard URLs and WireGuard status.
- **Already set up TylerVPN before?** Deploy the updated folder and run `sudo ./scripts/06-dashboard-setup.sh` on your Pi.
- **Preview locally on your Mac**: Run `./web/start.sh --demo` and open `http://localhost:5052`.

---

## Accessing Your Pi Apps Over VPN

Once connected to TylerVPN from anywhere in the world:
- **Raspberry Notes**: `http://192.168.2.9:5050` (or `http://10.66.66.1:5050`)
- **Daily Pi Journal**: `http://192.168.2.9:5051` (or `http://10.66.66.1:5051`)
- **TylerVPN Dashboard**: `http://192.168.2.9:5052` (or `http://10.66.66.1:5052`)
- **SSH**: `ssh tyler@10.66.66.1`
