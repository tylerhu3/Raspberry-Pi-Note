# TylerVPN

A lightweight, native **WireGuard VPN** server and PiVPN-style management CLI (`tylervpn`) built for **Raspberry Pi 2** running **Raspbian 13 (Trixie)** with **NetworkManager**.

Designed to coexist cleanly alongside **Tailscale**, **Raspberry Notes** (`:5050`), and **Daily Pi Journal** (`:5051`) with zero external bloat.

---

## Project Structure

```text
TylerVPN/
├── README.md                  # Quick start & CLI reference
├── .gitignore                 # Keeps keys & client configs out of Git
├── config.env.example         # Optional settings (port, subnet, DNS, endpoint)
├── docs/
│   └── USER_SETUP_GUIDE.md    # Easy checklist for AT&T router, DuckDNS & phone/laptop
└── scripts/
    ├── 01-setup-server.sh     # Automated, idempotent WireGuard server setup
    ├── 02-static-ip.sh        # Optional: pin Pi LAN IP via NetworkManager (nmcli)
    ├── 03-ddns-setup.sh       # Optional: free DuckDNS auto-updater (systemd timer)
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
| `sudo tylervpn add <name>` | Add a full-tunnel client (routes all internet + home LAN) and print a QR code. |
| `sudo tylervpn add <name> --split` | Add a split-tunnel client (only routes `10.66.66.0/24` + home LAN `192.168.2.0/24`). |
| `sudo tylervpn qr <name>` | Re-display the QR code for an existing client. |
| `sudo tylervpn list` | List all configured clients, their VPN IPs, and tunnel mode. |
| `sudo tylervpn revoke <name>` | Remove a client and hot-reload WireGuard without dropping other devices. |
| `sudo tylervpn status` | Show `wg0` status, active peers, latest handshakes, and transfer stats. |
| `sudo tylervpn doctor` | Run a full Pi-side diagnostic check (kernel module, IP forwarding, NAT, public IP). |
| `sudo tylervpn uninstall` | Cleanly disable and remove TylerVPN from the Pi. |

---

## Accessing Your Pi Apps Over VPN

Once connected to TylerVPN from anywhere in the world:
- **Raspberry Notes**: `http://192.168.2.9:5050` (or `http://10.66.66.1:5050`)
- **Daily Pi Journal**: `http://192.168.2.9:5051` (or `http://10.66.66.1:5051`)
- **SSH**: `ssh tyler@10.66.66.1`
