# TylerVPN — Easy User Setup Guide

Everything on the Raspberry Pi 2 is automated by `scripts/01-setup-server.sh`.
Only **3 quick steps** need your hands-on input.

---

## Before You Start: Find Your Current IPs

IP addresses can change across routers, subnets, or DHCP leases. Run these commands on your Raspberry Pi to get the exact values for your network:

```bash
# 1. Router / Gateway IP (<ROUTER_IP>) — e.g., 192.168.1.254
ip -4 route show default | awk '/default/ {print $3; exit}'

# 2. Pi's Local LAN IP (<PI_LAN_IP>) — works for both Wi-Fi and Ethernet
ip -4 route get 1.1.1.1 | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}'

# 3. Pi's Hostname (<PI_HOSTNAME>) — how it appears in your router's device list
hostname

# 4. Current Public IP (optional — what remote clients connect to if not using DuckDNS)
curl -4 -s https://api.ipify.org && echo
```

*(Tip: `sudo ./scripts/01-setup-server.sh` also prints your detected Pi LAN IP and VPN endpoint in its summary, and `sudo tylervpn doctor` shows your live public IP anytime.)*

---

## Step 1: Forward UDP Port `51820` on Your Router (~2 min)

Your router (`<ROUTER_IP>`) needs to forward incoming WireGuard traffic to your Pi (`<PI_LAN_IP>`). The steps below use **AT&T gateway** menu names (other routers use similar *Port Forwarding* / *Virtual Servers* menus):

1. Open **`http://<ROUTER_IP>`** in a browser on your home Wi-Fi.
2. Click **Firewall** → **NAT/Gaming**.
   - When prompted for the **Device Access Code**, enter the 10-digit code printed on the sticker on the side/back of your AT&T gateway.
3. Click **Custom Services**:
   - **Service Name**: `TylerVPN`
   - **Global Port Range**: `51820` - `51820`
   - **Base Host Port**: `51820`
   - **Protocol**: `UDP`
   - Click **Add**, then click **Return to NAT/Gaming**.
4. Under **Select a Service**, choose **`TylerVPN`**.
5. Under **Needed by Device**, choose your Pi (**`<PI_HOSTNAME>`** / **`<PI_LAN_IP>`**).
6. Click **Add**, then **Save**.

### Keep Your Pi's Local IP Fixed (Recommended)
So your port forward never breaks after a reboot, pick **one** of these:
- **Option A (Easiest — in AT&T router UI)**: Go to **Home Network** → **IP Allocation** → find **`<PI_HOSTNAME>`** → click **Allocate** (sets a permanent DHCP reservation for `<PI_LAN_IP>`).
- **Option B (On the Pi via NetworkManager)**: Run `sudo ./scripts/02-static-ip.sh`. It auto-detects your current interface, `<PI_LAN_IP>`, and `<ROUTER_IP>` — just press Enter to confirm.

---

## Step 2 (Optional): Set Up Free Dynamic DNS with DuckDNS (~2 min)

Residential AT&T public IP addresses can change occasionally. If you want your VPN to keep working without re-scanning QR codes:

1. Go to **https://www.duckdns.org** and sign in (Google, GitHub, etc.).
2. Type a subdomain you like (e.g., `tylerhome`) and click **add domain** → you now own `tylerhome.duckdns.org`.
3. Copy your **token** from the top of the page.
4. On your Raspberry Pi, run:
   ```bash
   sudo ./scripts/03-ddns-setup.sh
   ```
5. Paste your subdomain and token when prompted. The script sets up an automatic 5-minute updater and updates TylerVPN so all new clients use `tylerhome.duckdns.org:51820`.

*(If you skip this step, TylerVPN works right away using your current public IP.)*

---

## Step 3: Connect Your Phone or Laptop (~1 min)

### iPhone / Android
1. Install the official **WireGuard** app from the App Store or Google Play.
2. On your Pi, create a client profile:
   ```bash
   # Default: split tunnel (routes home LAN + Pi apps + DNS ad blocking; faster normal browsing):
   sudo tylervpn add iphone

   # OR full tunnel (routes all internet + home LAN + ad blocking through your Pi):
   sudo tylervpn add iphone-full --full

   # Optional flags: --split (overrides WG_DEFAULT_TUNNEL_MODE="full"), --no-adblock (bypass ad blocking)
   ```
3. Open the **WireGuard** app → tap **`+`** → **Create from QR code** → scan the QR code printed in your terminal.
4. Name the tunnel (e.g., `TylerVPN`) and toggle it **ON**!

*(Tip: You can switch any existing client between split-tunnel and full-tunnel later without changing its keys or IP by running `sudo tylervpn mode <name> <split|full>`, then re-scanning the printed QR code or updating `AllowedIPs` in the WireGuard app.)*

### macOS / Windows Laptop
1. Install the official **WireGuard** app from the Mac App Store or `https://www.wireguard.com/install/`.
2. On your Pi, create a client:
   ```bash
   sudo tylervpn add macbook            # split tunnel (default)
   # or: sudo tylervpn add macbook --full
   ```
3. Print the config on the Pi (`sudo cat /etc/wireguard/clients/macbook.conf`), save it locally as `macbook.conf`, and import it in the WireGuard app (**Import tunnel(s) from file**).
   *(To switch an existing laptop profile later, run `sudo tylervpn mode macbook full` or `sudo tylervpn mode macbook split` and re-import the updated config.)*

---

## Quick Verification Test

1. Turn **OFF Wi-Fi** on your phone (switch to cellular/5G).
2. Toggle **TylerVPN ON** in the WireGuard app.
3. On your Pi, run:
   ```bash
   sudo tylervpn status
   ```
   You should see a **`latest handshake`** (e.g., `5 seconds ago`) and bytes received/sent!
4. Open **`http://10.66.66.1:5050`** (or `http://<PI_LAN_IP>:5050`) for Raspberry Notes, or **`http://10.66.66.1:5051`** (or `http://<PI_LAN_IP>:5051`) for Daily Pi Journal on your phone over cellular — it should load right up. *(Using the Pi's fixed VPN IP `10.66.66.1` works even if your home LAN IP changes.)*
5. Verify ad blocking from your Pi:
   ```bash
   sudo tylervpn adblock status
   sudo tylervpn adblock test doubleclick.net
   ```
   You should see **`BLOCKED (NXDOMAIN): doubleclick.net`**. If a legitimate site ever breaks, allow it anytime with `sudo tylervpn adblock allow <domain>`, or temporarily pause blocking with `sudo tylervpn adblock disable`.

### Upgrading an Existing TylerVPN Install to Add Ad Blocking
If you already ran `01-setup-server.sh` before ad blocking was added:
1. Run `sudo ./scripts/04-adblock-setup.sh` on your Pi.
2. On any **existing** phone/laptop WireGuard profile, edit the tunnel and change **DNS servers** to `10.66.66.1` (or your custom `WG_SERVER_IP` from `/etc/wireguard/tylervpn.env`; all newly created clients get this automatically).

---

## Optional: Xray (VLESS + REALITY) Alongside WireGuard (For Travel / Restrictive Networks)

Standard WireGuard (`UDP 51820`) can be blocked on strict networks (such as China's firewall). TylerVPN includes **Xray (VLESS + REALITY)** on **TCP port `443`** so you can switch to it whenever needed while keeping WireGuard for everyday use.

### 1. Install Xray on an Existing Pi (No Need to Re-run `01-setup-server.sh`)
*(Fresh runs of `01-setup-server.sh` install Xray automatically.)*
```bash
sudo ./scripts/05-xray-setup.sh
```
*(Safe to re-run anytime — preserves your Reality keys and existing clients. Pass `--upgrade` to update the Xray binary.)*

### 2. Forward TCP Port `443` on Your Router
Repeat Step 1 on your AT&T router (**Firewall** → **NAT/Gaming** → **Custom Services**) to add a second rule for your Pi (`<PI_LAN_IP>`):
- **Service Name**: `TylerVPN-Xray`
- **Global Port Range**: `443` - `443`
- **Base Host Port**: `443`
- **Protocol**: **`TCP`**

### 3. Add a Device & Scan the QR Code
1. Install an Xray-compatible client app:
   - **iPhone / iPad**: **Streisand** (free) or **Shadowrocket**
   - **Android**: **v2rayNG**
   - **macOS / Windows**: **FoXray**, **Hiddify**, or **v2rayN**
2. On your Pi, create an Xray client profile:
   ```bash
   sudo tylervpn xray add iphone
   ```
3. Scan the printed QR code (or copy the `vless://...` link) into your app and toggle it **ON**.
   *(Tip: In Streisand/Shadowrocket/v2rayNG, enable China GeoIP/GeoSite routing rules when in China so local Chinese apps go direct while YouTube, Google, and your Pi apps go through your home Pi.)*

### Troubleshooting
Run the built-in self-check on the Pi:
```bash
sudo tylervpn doctor
```
If all Pi checks are green but cellular still can't handshake:
- Double-check your router's port forwarding rule forwards **UDP** (not TCP) port `51820` to your Pi's current `<PI_LAN_IP>`.
- Verify your Pi's current LAN IP still matches the router's port-forward target:
  ```bash
  ip -4 route get 1.1.1.1 | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}'
  ```
- If you are not using DuckDNS, verify your public IP hasn't changed (`curl -4 -s https://api.ipify.org`) compared to the endpoint shown in `sudo tylervpn status`.
