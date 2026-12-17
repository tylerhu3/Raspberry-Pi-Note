"""System & VPN telemetry collector for the TylerVPN Web Dashboard.

Strictly read-only. Never reads or exposes WireGuard private keys,
preshared keys, Xray private keys, or full client UUIDs.
"""

from __future__ import annotations

import os
import platform
import re
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

RUNTIME_ENV_PATH = "/etc/wireguard/tylervpn.env"
ADBLOCK_DIR = "/etc/tylervpn/adblock"
ADBLOCK_ENABLED_DIR = f"{ADBLOCK_DIR}/enabled.d"
ADBLOCK_DNSMASQ_CONF = "/etc/tylervpn/dnsmasq.conf"
XRAY_DIR = "/etc/tylervpn/xray"
XRAY_ENV_PATH = f"{XRAY_DIR}/xray.env"
XRAY_CONF_PATH = f"{XRAY_DIR}/config.json"
XRAY_CLIENTS_PATH = f"{XRAY_DIR}/clients.tsv"
XRAY_BIN_PATH = "/usr/local/bin/xray"

DOMAIN_RE = re.compile(
    r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$"
)
IPV4_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")

ONLINE_THRESHOLD_SECONDS = 180  # WireGuard rekeys every ~120s
PUBLIC_IP_CACHE_TTL = 300       # Cache external IP lookup for 5 minutes
XRAY_VER_CACHE_TTL = 3600       # Cache xray version string for 1 hour


def parse_env_file(path: str) -> Dict[str, str]:
    """Parse a simple KEY="VALUE" shell env file without executing it."""
    data: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                data[key] = val
    except OSError:
        pass
    return data


def parse_wg_conf_peer_names(conf_text: str) -> Dict[str, str]:
    """Map WireGuard peer PublicKey -> friendly name from # BEGIN_PEER blocks.

    Ignores PrivateKey and PresharedKey lines.
    """
    pubkey_to_name: Dict[str, str] = {}
    current_name: Optional[str] = None
    for raw in conf_text.splitlines():
        line = raw.strip()
        if line.startswith("# BEGIN_PEER "):
            current_name = line[len("# BEGIN_PEER "):].strip()
        elif line.startswith("# END_PEER "):
            current_name = None
        elif current_name and line.startswith("PublicKey"):
            parts = line.split("=", 1)
            if len(parts) == 2:
                pubkey = parts[1].strip()
                if pubkey:
                    pubkey_to_name[pubkey] = current_name
    return pubkey_to_name


def parse_client_conf_metadata(conf_text: str, server_ip: str) -> Dict[str, Any]:
    """Extract non-sensitive metadata (VPN IP, tunnel mode, adblock) from a client .conf."""
    vpn_ip = ""
    allowed_ips = ""
    dns = ""
    for raw in conf_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if key == "Address" and not vpn_ip:
            vpn_ip = val.split(",")[0].split("/")[0].strip()
        elif key == "AllowedIPs" and not allowed_ips:
            allowed_ips = val
        elif key == "DNS" and not dns:
            dns = val
    tunnel_mode = "full-tunnel" if "0.0.0.0/0" in allowed_ips else "split-tunnel"
    adblock = bool(server_ip and dns == server_ip)
    return {
        "vpn_ip": vpn_ip,
        "tunnel_mode": tunnel_mode,
        "adblock": adblock,
        "dns": dns,
    }


def parse_wg_dump(
    dump_text: str,
    pubkey_to_name: Optional[Dict[str, str]] = None,
    client_meta: Optional[Dict[str, Dict[str, Any]]] = None,
    now: Optional[float] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Parse `wg show <iface> dump` output into interface info and peer list.

    Strips private_key and preshared_key immediately.
    """
    pubkey_to_name = pubkey_to_name or {}
    client_meta = client_meta or {}
    now_ts = int(now if now is not None else time.time())

    lines = [ln for ln in dump_text.splitlines() if ln.strip()]
    iface_info: Dict[str, Any] = {
        "public_key": "",
        "listen_port": 0,
    }
    peers: List[Dict[str, Any]] = []

    if not lines:
        return iface_info, peers

    first = lines[0].split("\t")
    if len(first) >= 3:
        # first[0] is private key — intentionally discarded
        iface_info["public_key"] = first[1]
        try:
            iface_info["listen_port"] = int(first[2])
        except ValueError:
            iface_info["listen_port"] = 0

    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 8:
            continue
        pub_key = parts[0]
        # parts[1] is preshared key — intentionally discarded
        endpoint = "" if parts[2] == "(none)" else parts[2]
        allowed_ips = parts[3]
        try:
            handshake = int(parts[4])
        except ValueError:
            handshake = 0
        try:
            rx_bytes = int(parts[5])
        except ValueError:
            rx_bytes = 0
        try:
            tx_bytes = int(parts[6])
        except ValueError:
            tx_bytes = 0
        keepalive = 0 if parts[7] == "off" else _safe_int(parts[7], 0)

        name = pubkey_to_name.get(pub_key, f"peer-{pub_key[:6]}")
        meta = client_meta.get(name, {})
        vpn_ip = meta.get("vpn_ip") or allowed_ips.split(",")[0].split("/")[0].strip()

        if handshake <= 0:
            state = "never"
            handshake_age = None
        else:
            handshake_age = max(0, now_ts - handshake)
            state = "online" if handshake_age <= ONLINE_THRESHOLD_SECONDS else "idle"

        peers.append(
            {
                "name": name,
                "public_key_short": f"{pub_key[:8]}…{pub_key[-4:]}" if len(pub_key) > 12 else pub_key,
                "vpn_ip": vpn_ip,
                "tunnel_mode": meta.get("tunnel_mode", "full-tunnel"),
                "adblock": meta.get("adblock", True),
                "endpoint": endpoint,
                "allowed_ips": allowed_ips,
                "latest_handshake": handshake,
                "handshake_age_seconds": handshake_age,
                "rx_bytes": rx_bytes,
                "tx_bytes": tx_bytes,
                "persistent_keepalive": keepalive,
                "state": state,
            }
        )

    # Sort: online first, then idle (most recent handshake first), then never
    state_order = {"online": 0, "idle": 1, "never": 2}
    peers.sort(
        key=lambda p: (
            state_order.get(p["state"], 3),
            -(p["latest_handshake"] or 0),
            p["name"].lower(),
        )
    )
    return iface_info, peers


def mask_uuid(uuid_str: str) -> str:
    """Return a non-sensitive preview of an Xray UUID."""
    clean = uuid_str.strip()
    if len(clean) <= 12:
        return "••••••••"
    return f"{clean[:8]}…{clean[-4:]}"


def validate_domain(raw: str) -> Optional[str]:
    """Normalize and validate a domain name for safe DNS testing."""
    dom = raw.strip().lower()
    dom = re.sub(r"^https?://", "", dom)
    dom = dom.split("/", 1)[0].strip(".")
    if not dom or len(dom) > 253 or not DOMAIN_RE.match(dom):
        return None
    return dom


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _run_cmd(args: List[str], timeout: float = 3.0) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 127, "", ""


def _systemctl_is_active(unit: str) -> str:
    rc, out, _ = _run_cmd(["systemctl", "is-active", unit], timeout=2.0)
    if out:
        return out.splitlines()[0].strip()
    return "active" if rc == 0 else "inactive"


def _probe_path(path: str) -> Tuple[bool, bool]:
    """Return (is_regular_file, permission_denied) without swallowing EACCES."""
    try:
        st = os.stat(path)
        return stat.S_ISREG(st.st_mode), False
    except PermissionError:
        return False, True
    except OSError:
        return False, False


def _count_file_prefix(path: str, prefix: Any) -> int:
    count = 0
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith(prefix):
                    count += 1
    except OSError:
        pass
    return count


class VPNCollector:
    """Collects live TylerVPN, AdBlock, Xray, network, and Pi system status."""

    def __init__(self, demo_mode: Optional[bool] = None) -> None:
        if demo_mode is None:
            env_flag = os.environ.get("TYLERVPN_DEMO", "").strip().lower()
            if env_flag in ("1", "true", "yes"):
                self.demo_mode = True
            elif env_flag in ("0", "false", "no"):
                self.demo_mode = False
            else:
                # Auto-enable demo preview on macOS/Windows when /etc/wireguard/tylervpn.env doesn't exist
                self.demo_mode = (
                    platform.system() != "Linux"
                    and not os.path.isfile(RUNTIME_ENV_PATH)
                )
        else:
            self.demo_mode = demo_mode

        self._public_ip_cache: Tuple[float, str] = (0.0, "")
        self._xray_ver_cache: Tuple[float, str] = (0.0, "")

    def get_status(self) -> Dict[str, Any]:
        if self.demo_mode:
            return self._build_demo_status()
        return self._build_live_status()

    def test_adblock_domain(self, raw_domain: str) -> Dict[str, Any]:
        domain = validate_domain(raw_domain)
        if not domain:
            return {"ok": False, "error": "Please enter a valid domain name (e.g., doubleclick.net)."}

        if self.demo_mode:
            blocked_samples = (
                "doubleclick.net",
                "googlesyndication.com",
                "adservice.google.com",
                "ads.",
                "tracker.",
                "telemetry.",
                "analytics.",
            )
            is_blocked = any(tok in domain for tok in blocked_samples)
            return {
                "ok": True,
                "domain": domain,
                "blocked": is_blocked,
                "status_code": "NOERROR",
                "answers": ["0.0.0.0"] if is_blocked else ["93.184.216.34"],
                "dns_server": "10.66.66.1",
                "demo": True,
            }

        env = parse_env_file(RUNTIME_ENV_PATH)
        dns_ip = env.get("WG_SERVER_IP", "10.66.66.1")
        rc, out, _ = _run_cmd(
            ["dig", f"@{dns_ip}", "+time=2", "+tries=1", domain, "A"],
            timeout=4.0,
        )
        if rc == 127:
            return {
                "ok": False,
                "error": "'dig' is not installed on this Pi. Install with: sudo apt-get install -y dnsutils",
            }

        status_code = "UNKNOWN"
        for line in out.splitlines():
            if "status:" in line:
                m = re.search(r"status:\s*([A-Z]+)", line)
                if m:
                    status_code = m.group(1)
                    break

        _, short_out, _ = _run_cmd(
            ["dig", f"@{dns_ip}", "+short", "+time=2", "+tries=1", domain, "A"],
            timeout=4.0,
        )
        answers = [ln.strip() for ln in short_out.splitlines() if ln.strip()]
        is_blocked = status_code == "NXDOMAIN" or any(a in ("0.0.0.0", "::") for a in answers)
        return {
            "ok": True,
            "domain": domain,
            "blocked": is_blocked,
            "status_code": status_code,
            "answers": answers,
            "dns_server": dns_ip,
            "demo": False,
        }

    # ------------------------------------------------------------------
    # Live Pi collection
    # ------------------------------------------------------------------
    def _get_public_ip(self) -> str:
        now = time.time()
        cached_ts, cached_ip = self._public_ip_cache
        if cached_ip and (now - cached_ts) < PUBLIC_IP_CACHE_TTL:
            return cached_ip

        for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "TylerVPN-Dashboard/1.0"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    ip = resp.read().decode("utf-8", errors="ignore").strip()
                    if IPV4_RE.match(ip):
                        self._public_ip_cache = (now, ip)
                        return ip
            except (urllib.error.URLError, TimeoutError, OSError):
                continue
        return cached_ip

    def _get_xray_version(self) -> str:
        now = time.time()
        cached_ts, cached_ver = self._xray_ver_cache
        if cached_ver and (now - cached_ts) < XRAY_VER_CACHE_TTL:
            return cached_ver
        if os.path.isfile(XRAY_BIN_PATH) and os.access(XRAY_BIN_PATH, os.X_OK):
            rc, out, _ = _run_cmd([XRAY_BIN_PATH, "version"], timeout=2.0)
            if rc == 0 and out:
                ver = out.splitlines()[0].strip()
                self._xray_ver_cache = (now, ver)
                return ver
        return ""

    def _collect_network(self, env: Dict[str, str]) -> Dict[str, Any]:
        hostname = socket.gethostname()
        router_ip = ""
        lan_ip = ""
        out_iface = env.get("WG_OUT_INTERFACE", "")

        rc, out, _ = _run_cmd(["ip", "-4", "route", "show", "default"], timeout=2.0)
        if rc == 0 and out:
            parts = out.splitlines()[0].split()
            if "via" in parts:
                idx = parts.index("via")
                if idx + 1 < len(parts):
                    router_ip = parts[idx + 1]
            if not out_iface and "dev" in parts:
                idx = parts.index("dev")
                if idx + 1 < len(parts):
                    out_iface = parts[idx + 1]

        rc, out, _ = _run_cmd(["ip", "-4", "route", "get", "1.1.1.1"], timeout=2.0)
        if rc == 0 and out:
            parts = out.split()
            if "src" in parts:
                idx = parts.index("src")
                if idx + 1 < len(parts):
                    lan_ip = parts[idx + 1]

        public_ip = self._get_public_ip()
        endpoint = env.get("WG_ENDPOINT", "")
        is_ddns = bool(endpoint and not IPV4_RE.match(endpoint) and endpoint != "YOUR_PUBLIC_IP_OR_DDNS")
        ip_mismatch = bool(
            public_ip and endpoint and IPV4_RE.match(endpoint) and endpoint != public_ip
        )

        ddns_timer = _systemctl_is_active("tylervpn-ddns.timer")
        rc_ts, _, _ = _run_cmd(["ip", "link", "show", "tailscale0"], timeout=1.5)
        tailscale_active = rc_ts == 0

        return {
            "hostname": hostname,
            "lan_ip": lan_ip or "192.168.2.9",
            "router_ip": router_ip or "192.168.2.254",
            "out_interface": out_iface or "eth0",
            "lan_subnet": env.get("WG_LAN_SUBNET", "192.168.2.0/24"),
            "public_ip": public_ip,
            "endpoint": endpoint or public_ip or "YOUR_PUBLIC_IP",
            "is_ddns": is_ddns,
            "ddns_timer": ddns_timer,
            "public_ip_mismatch": ip_mismatch,
            "tailscale_active": tailscale_active,
        }

    def _collect_system(self) -> Dict[str, Any]:
        uptime_seconds = 0
        try:
            with open("/proc/uptime", "r", encoding="utf-8") as f:
                uptime_seconds = int(float(f.read().split()[0]))
        except (OSError, ValueError, IndexError):
            pass

        cpu_temp_c: Optional[float] = None
        try:
            with open("/sys/class/thermal/thermal_zone0/temp", "r", encoding="utf-8") as f:
                cpu_temp_c = round(int(f.read().strip()) / 1000.0, 1)
        except (OSError, ValueError):
            pass

        load_avg = [0.0, 0.0, 0.0]
        try:
            load_avg = [round(x, 2) for x in os.getloadavg()]
        except OSError:
            pass

        mem_total_mb = 0
        mem_used_mb = 0
        mem_percent = 0.0
        try:
            meminfo: Dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        meminfo[k.strip()] = _safe_int(v.strip().split()[0], 0)
            total_kb = meminfo.get("MemTotal", 0)
            avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
            if total_kb > 0:
                used_kb = max(0, total_kb - avail_kb)
                mem_total_mb = round(total_kb / 1024)
                mem_used_mb = round(used_kb / 1024)
                mem_percent = round((used_kb / total_kb) * 100.0, 1)
        except OSError:
            pass

        return {
            "uptime_seconds": uptime_seconds,
            "cpu_temp_c": cpu_temp_c,
            "load_avg": load_avg,
            "memory_used_mb": mem_used_mb,
            "memory_total_mb": mem_total_mb,
            "memory_percent": mem_percent,
        }

    def _build_live_status(self) -> Dict[str, Any]:
        now = time.time()
        installed, wg_perm_denied = _probe_path(RUNTIME_ENV_PATH)
        env = parse_env_file(RUNTIME_ENV_PATH) if installed else {}

        wg_iface = env.get("WG_INTERFACE", "wg0")
        wg_port = _safe_int(env.get("WG_PORT", "51820"), 51820)
        wg_subnet = env.get("WG_SUBNET", "10.66.66.0/24")
        wg_server_ip = env.get("WG_SERVER_IP", "10.66.66.1")
        wg_mtu = _safe_int(env.get("WG_MTU", "1420"), 1420)
        wg_upstream_dns = env.get("WG_UPSTREAM_DNS", "1.1.1.1, 1.0.0.1")
        wg_default_tunnel_mode = env.get("WG_DEFAULT_TUNNEL_MODE", "split")

        network = self._collect_network(env)
        system = self._collect_system()

        # WireGuard status & peers
        wg_service = (
            _systemctl_is_active(f"wg-quick@{wg_iface}")
            if (installed or wg_perm_denied)
            else "not-installed"
        )
        pubkey_to_name: Dict[str, str] = {}
        wg_conf_path = f"/etc/wireguard/{wg_iface}.conf"
        try:
            with open(wg_conf_path, "r", encoding="utf-8") as f:
                pubkey_to_name = parse_wg_conf_peer_names(f.read())
        except OSError:
            pass

        client_meta: Dict[str, Dict[str, Any]] = {}
        clients_dir = "/etc/wireguard/clients"
        if os.path.isdir(clients_dir):
            try:
                for fname in sorted(os.listdir(clients_dir)):
                    if not fname.endswith(".conf"):
                        continue
                    cname = fname[:-5]
                    try:
                        with open(os.path.join(clients_dir, fname), "r", encoding="utf-8") as f:
                            client_meta[cname] = parse_client_conf_metadata(f.read(), wg_server_ip)
                    except OSError:
                        pass
            except OSError:
                pass

        rc_wg, dump_out, _ = _run_cmd(["wg", "show", wg_iface, "dump"], timeout=2.0)
        if rc_wg == 0 and dump_out:
            iface_info, peers = parse_wg_dump(dump_out, pubkey_to_name, client_meta, now=now)
        else:
            iface_info = {"public_key": "", "listen_port": wg_port}
            peers = []

        total_rx = sum(p["rx_bytes"] for p in peers)
        total_tx = sum(p["tx_bytes"] for p in peers)
        online_count = sum(1 for p in peers if p["state"] == "online")

        wireguard = {
            "installed": installed,
            "permission_denied": wg_perm_denied,
            "service": f"wg-quick@{wg_iface}",
            "service_state": wg_service,
            "active": wg_service == "active" and rc_wg == 0,
            "interface": wg_iface,
            "server_ip": wg_server_ip,
            "subnet": wg_subnet,
            "port": iface_info.get("listen_port") or wg_port,
            "mtu": wg_mtu,
            "default_tunnel_mode": wg_default_tunnel_mode,
            "endpoint": f"{network['endpoint']}:{wg_port}",
            "public_key_short": (
                f"{iface_info['public_key'][:10]}…{iface_info['public_key'][-4:]}"
                if len(iface_info.get("public_key", "")) > 14
                else iface_info.get("public_key", "")
            ),
            "peers": peers,
            "peer_count": len(peers),
            "online_count": online_count,
            "total_rx_bytes": total_rx,
            "total_tx_bytes": total_tx,
        }

        # AdBlock status
        adblock_installed = os.path.isfile(ADBLOCK_DNSMASQ_CONF)
        adblock_svc = _systemctl_is_active("tylervpn-dns.service") if adblock_installed else "not-installed"
        adblock_timer = _systemctl_is_active("tylervpn-adblock-update.timer") if adblock_installed else "inactive"
        adblock_rules_active = os.path.islink(os.path.join(ADBLOCK_ENABLED_DIR, "10-blocklist.conf"))
        block_cnt = _count_file_prefix(os.path.join(ADBLOCK_DIR, "blocklist.conf"), ("address=/", "local=/"))
        deny_cnt = _count_file_prefix(os.path.join(ADBLOCK_DIR, "denylist.conf"), ("address=/", "local=/"))
        allow_cnt = _count_file_prefix(os.path.join(ADBLOCK_DIR, "allowlist.conf"), "server=/")
        last_updated = ""
        try:
            with open(os.path.join(ADBLOCK_DIR, "last_updated"), "r", encoding="utf-8") as f:
                last_updated = f.read().strip()
        except OSError:
            pass

        adblock = {
            "installed": adblock_installed,
            "service_state": adblock_svc,
            "blocking_enabled": adblock_installed and adblock_rules_active,
            "timer_state": adblock_timer,
            "dns_address": f"{wg_server_ip}:53",
            "upstream_dns": wg_upstream_dns,
            "blocked_domains": block_cnt,
            "custom_denylist": deny_cnt,
            "custom_allowlist": allow_cnt,
            "last_updated": last_updated or "never",
        }

        # Xray status
        xray_conf_ok, xray_conf_perm_denied = _probe_path(XRAY_CONF_PATH)
        xray_env_ok, xray_env_perm_denied = _probe_path(XRAY_ENV_PATH)
        xray_installed = xray_conf_ok and xray_env_ok
        xray_perm_denied = xray_conf_perm_denied or xray_env_perm_denied
        xray_env = parse_env_file(XRAY_ENV_PATH) if xray_installed else {}
        xray_port = _safe_int(xray_env.get("XRAY_PORT", env.get("XRAY_PORT", "443")), 443)
        xray_sni = xray_env.get("XRAY_SERVER_NAME", env.get("XRAY_SERVER_NAME", "www.microsoft.com"))
        xray_dest = xray_env.get("XRAY_DEST", f"{xray_sni}:443")
        xray_fp = xray_env.get("XRAY_FINGERPRINT", env.get("XRAY_FINGERPRINT", "chrome"))
        xray_svc = (
            _systemctl_is_active("tylervpn-xray.service")
            if (xray_installed or xray_perm_denied)
            else "not-installed"
        )
        xray_clients: List[Dict[str, str]] = []
        if os.path.isfile(XRAY_CLIENTS_PATH):
            try:
                with open(XRAY_CLIENTS_PATH, "r", encoding="utf-8") as f:
                    for raw in f:
                        line = raw.strip()
                        if not line or "\t" not in line:
                            continue
                        cname, cuuid = line.split("\t", 1)
                        if cname:
                            xray_clients.append({"name": cname, "uuid_short": mask_uuid(cuuid)})
            except OSError:
                pass

        xray = {
            "installed": xray_installed,
            "permission_denied": xray_perm_denied,
            "service_state": xray_svc,
            "active": xray_svc == "active",
            "port": xray_port,
            "endpoint": f"{network['endpoint']}:{xray_port}",
            "sni": xray_sni,
            "dest": xray_dest,
            "fingerprint": xray_fp,
            "version": self._get_xray_version() if xray_installed else "",
            "clients": xray_clients,
            "client_count": len(xray_clients),
        }

        permission_denied = wg_perm_denied or xray_perm_denied

        # Diagnostics (mirrors `tylervpn doctor`)
        checks = self._run_diagnostics(
            installed=installed,
            permission_denied=permission_denied,
            wireguard=wireguard,
            adblock=adblock,
            xray=xray,
            network=network,
            env=env,
        )
        issues = sum(1 for c in checks if c["status"] in ("warn", "error"))
        if permission_denied and not installed:
            overall_health = "permission_error"
        elif installed and wireguard["active"] and issues == 0:
            overall_health = "healthy"
        elif not installed:
            overall_health = "setup"
        elif wireguard["active"]:
            overall_health = "degraded"
        else:
            overall_health = "down"

        return {
            "timestamp": int(now),
            "demo": False,
            "permission_denied": permission_denied,
            "overall_health": overall_health,
            "issues_count": issues,
            "wireguard": wireguard,
            "adblock": adblock,
            "xray": xray,
            "network": network,
            "system": system,
            "diagnostics": checks,
            "pi_apps": {
                "raspberry_notes": {"port": 5050, "vpn_url": f"http://{wg_server_ip}:5050", "lan_url": f"http://{network['lan_ip']}:5050"},
                "daily_pi_journal": {"port": 5051, "vpn_url": f"http://{wg_server_ip}:5051", "lan_url": f"http://{network['lan_ip']}:5051"},
                "vpn_dashboard": {"port": _safe_int(os.environ.get("TVPN_PORT", "5052"), 5052), "vpn_url": f"http://{wg_server_ip}:{os.environ.get('TVPN_PORT', '5052')}", "lan_url": f"http://{network['lan_ip']}:{os.environ.get('TVPN_PORT', '5052')}"},
            },
        }

    def _run_diagnostics(
        self,
        installed: bool,
        permission_denied: bool,
        wireguard: Dict[str, Any],
        adblock: Dict[str, Any],
        xray: Dict[str, Any],
        network: Dict[str, Any],
        env: Dict[str, str],
    ) -> List[Dict[str, str]]:
        checks: List[Dict[str, str]] = []
        if permission_denied and not installed:
            checks.append({
                "id": "permissions",
                "label": "Dashboard Root Permissions",
                "status": "error",
                "detail": (
                    "Cannot read /etc/wireguard/tylervpn.env (permission denied). "
                    "Start the dashboard as root via systemd: sudo ./scripts/06-dashboard-setup.sh "
                    "or sudo systemctl restart tylervpn-dashboard.service"
                ),
            })
            if wireguard["service_state"] == "active":
                checks.append({
                    "id": "wg_service",
                    "label": f"WireGuard Service ({wireguard['service']})",
                    "status": "ok",
                    "detail": "Service is active (live peer metrics require root dashboard access)",
                })
            return checks

        if not installed:
            checks.append({
                "id": "installed",
                "label": "TylerVPN Setup",
                "status": "warn",
                "detail": "Not initialized yet. Run: sudo ./scripts/01-setup-server.sh",
            })
            return checks

        # 1. Kernel module
        rc_mod, mod_out, _ = _run_cmd(["lsmod"], timeout=2.0)
        has_wg_mod = rc_mod == 0 and any(ln.startswith("wireguard ") for ln in mod_out.splitlines())
        checks.append({
            "id": "wg_module",
            "label": "WireGuard Kernel Module",
            "status": "ok" if has_wg_mod else "warn",
            "detail": "Loaded" if has_wg_mod else "Not loaded (run modprobe wireguard)",
        })

        # 2. IPv4 forwarding
        ip_fwd = "0"
        try:
            with open("/proc/sys/net/ipv4/ip_forward", "r", encoding="utf-8") as f:
                ip_fwd = f.read().strip()
        except OSError:
            pass
        checks.append({
            "id": "ip_forward",
            "label": "IPv4 Packet Forwarding",
            "status": "ok" if ip_fwd == "1" else "error",
            "detail": "net.ipv4.ip_forward = 1" if ip_fwd == "1" else "Disabled (run sysctl -p /etc/sysctl.d/99-tylervpn.conf)",
        })

        # 3. WireGuard service
        checks.append({
            "id": "wg_service",
            "label": f"WireGuard Service ({wireguard['service']})",
            "status": "ok" if wireguard["active"] else "error",
            "detail": f"Active on UDP {wireguard['port']}" if wireguard["active"] else f"Service is {wireguard['service_state']}",
        })

        # 4. UDP listener
        rc_ss, ss_udp, _ = _run_cmd(["ss", "-ulnp"], timeout=2.0)
        wg_listening = rc_ss == 0 and f":{wireguard['port']} " in ss_udp
        checks.append({
            "id": "wg_port",
            "label": f"UDP Port {wireguard['port']} Listener",
            "status": "ok" if wg_listening else "warn",
            "detail": f"Listening on UDP :{wireguard['port']}" if wg_listening else f"Nothing listening on UDP :{wireguard['port']}",
        })

        # 5. NAT MASQUERADE
        out_iface = env.get("WG_OUT_INTERFACE", network["out_interface"])
        rc_nat, _, _ = _run_cmd(
            ["iptables", "-t", "nat", "-C", "POSTROUTING", "-s", wireguard["subnet"], "-o", out_iface, "-j", "MASQUERADE"],
            timeout=2.0,
        )
        checks.append({
            "id": "nat_rule",
            "label": "NAT MASQUERADE Rule",
            "status": "ok" if rc_nat == 0 else "warn",
            "detail": f"{wireguard['subnet']} -> {out_iface}" if rc_nat == 0 else f"Missing rule for {wireguard['subnet']} -> {out_iface}",
        })

        # 6. Public IP match
        if network["public_ip"]:
            if network["public_ip_mismatch"]:
                checks.append({
                    "id": "public_ip",
                    "label": "Public IP / Endpoint",
                    "status": "warn",
                    "detail": f"Live IP ({network['public_ip']}) differs from configured endpoint ({network['endpoint']}). Consider DuckDNS.",
                })
            else:
                checks.append({
                    "id": "public_ip",
                    "label": "Public IP / Endpoint",
                    "status": "ok",
                    "detail": f"{network['endpoint']} (live IP: {network['public_ip']})",
                })
        else:
            checks.append({
                "id": "public_ip",
                "label": "Public IP / Endpoint",
                "status": "info",
                "detail": "Could not reach api.ipify.org right now",
            })

        # 7. AdBlock DNS
        if adblock["installed"]:
            if adblock["service_state"] != "active":
                checks.append({
                    "id": "adblock",
                    "label": "DNS Ad Blocking",
                    "status": "warn",
                    "detail": f"tylervpn-dns.service is {adblock['service_state']}",
                })
            elif not adblock["blocking_enabled"]:
                checks.append({
                    "id": "adblock",
                    "label": "DNS Ad Blocking",
                    "status": "info",
                    "detail": f"Paused (DNS forwarding active on {adblock['dns_address']})",
                })
            else:
                checks.append({
                    "id": "adblock",
                    "label": "DNS Ad Blocking",
                    "status": "ok",
                    "detail": f"Active ({adblock['blocked_domains']:,} blocked domains on {adblock['dns_address']})",
                })

        # 8. Xray
        if xray["installed"]:
            rc_t, ss_tcp, _ = _run_cmd(["ss", "-tlnp"], timeout=2.0)
            xray_listening = rc_t == 0 and bool(re.search(rf":{xray['port']}\b", ss_tcp))
            if xray["active"] and xray_listening:
                checks.append({
                    "id": "xray",
                    "label": "Xray (VLESS + REALITY)",
                    "status": "ok",
                    "detail": f"Active on TCP :{xray['port']} (SNI: {xray['sni']})",
                })
            else:
                checks.append({
                    "id": "xray",
                    "label": "Xray (VLESS + REALITY)",
                    "status": "warn",
                    "detail": f"Service is {xray['service_state']} (TCP :{xray['port']})",
                })

        # 9. Tailscale coexistence
        if network["tailscale_active"]:
            checks.append({
                "id": "tailscale",
                "label": "Tailscale Coexistence",
                "status": "ok",
                "detail": "tailscale0 detected and coexisting cleanly",
            })

        return checks

    # ------------------------------------------------------------------
    # Demo / Preview mode (for local Mac testing & screenshots)
    # ------------------------------------------------------------------
    def _build_demo_status(self) -> Dict[str, Any]:
        now = int(time.time())
        peers = [
            {
                "name": "iphone",
                "public_key_short": "xK9pLm2Q…8vRz",
                "vpn_ip": "10.66.66.2",
                "tunnel_mode": "full-tunnel",
                "adblock": True,
                "endpoint": "172.58.41.19:49812",
                "allowed_ips": "10.66.66.2/32",
                "latest_handshake": now - 24,
                "handshake_age_seconds": 24,
                "rx_bytes": 184_520_192,
                "tx_bytes": 1_248_910_336,
                "persistent_keepalive": 25,
                "state": "online",
            },
            {
                "name": "macbook",
                "public_key_short": "qR4tYn7W…3mKp",
                "vpn_ip": "10.66.66.3",
                "tunnel_mode": "full-tunnel",
                "adblock": True,
                "endpoint": "73.162.88.14:53104",
                "allowed_ips": "10.66.66.3/32",
                "latest_handshake": now - 92,
                "handshake_age_seconds": 92,
                "rx_bytes": 42_110_400,
                "tx_bytes": 318_740_992,
                "persistent_keepalive": 25,
                "state": "online",
            },
            {
                "name": "ipad-home",
                "public_key_short": "bN8wVc1D…9sLx",
                "vpn_ip": "10.66.66.4",
                "tunnel_mode": "split-tunnel",
                "adblock": True,
                "endpoint": "104.28.19.6:61205",
                "allowed_ips": "10.66.66.4/32",
                "latest_handshake": now - 5400,
                "handshake_age_seconds": 5400,
                "rx_bytes": 9_450_000,
                "tx_bytes": 61_200_000,
                "persistent_keepalive": 25,
                "state": "idle",
            },
            {
                "name": "travel-laptop",
                "public_key_short": "mZ2hFj5P…6kTw",
                "vpn_ip": "10.66.66.5",
                "tunnel_mode": "full-tunnel",
                "adblock": False,
                "endpoint": "",
                "allowed_ips": "10.66.66.5/32",
                "latest_handshake": 0,
                "handshake_age_seconds": None,
                "rx_bytes": 0,
                "tx_bytes": 0,
                "persistent_keepalive": 25,
                "state": "never",
            },
        ]

        return {
            "timestamp": now,
            "demo": True,
            "permission_denied": False,
            "overall_health": "healthy",
            "issues_count": 0,
            "wireguard": {
                "installed": True,
                "permission_denied": False,
                "service": "wg-quick@wg0",
                "service_state": "active",
                "active": True,
                "interface": "wg0",
                "server_ip": "10.66.66.1",
                "subnet": "10.66.66.0/24",
                "port": 51820,
                "mtu": 1420,
                "default_tunnel_mode": "split",
                "endpoint": "tylerhome.duckdns.org:51820",
                "public_key_short": "aB3cDe5FgH…9xYz",
                "peers": peers,
                "peer_count": len(peers),
                "online_count": 2,
                "total_rx_bytes": sum(p["rx_bytes"] for p in peers),
                "total_tx_bytes": sum(p["tx_bytes"] for p in peers),
            },
            "adblock": {
                "installed": True,
                "service_state": "active",
                "blocking_enabled": True,
                "timer_state": "active",
                "dns_address": "10.66.66.1:53",
                "upstream_dns": "1.1.1.1, 1.0.0.1",
                "blocked_domains": 84612,
                "custom_denylist": 3,
                "custom_allowlist": 2,
                "last_updated": "2026-12-04 03:30:12 PST",
            },
            "xray": {
                "installed": True,
                "permission_denied": False,
                "service_state": "active",
                "active": True,
                "port": 443,
                "endpoint": "tylerhome.duckdns.org:443",
                "sni": "www.microsoft.com",
                "dest": "www.microsoft.com:443",
                "fingerprint": "chrome",
                "version": "Xray 25.3.6 (Xray, Penetrates Everything.)",
                "clients": [
                    {"name": "iphone", "uuid_short": "9f8c2a1b…4e7d"},
                    {"name": "macbook", "uuid_short": "3d4e5f6a…8b9c"},
                ],
                "client_count": 2,
            },
            "network": {
                "hostname": "tylerspie",
                "lan_ip": "192.168.2.9",
                "router_ip": "192.168.2.254",
                "out_interface": "eth0",
                "lan_subnet": "192.168.2.0/24",
                "public_ip": "99.118.42.17",
                "endpoint": "tylerhome.duckdns.org",
                "is_ddns": True,
                "ddns_timer": "active",
                "public_ip_mismatch": False,
                "tailscale_active": True,
            },
            "system": {
                "uptime_seconds": 1_238_420,
                "cpu_temp_c": 46.8,
                "load_avg": [0.18, 0.14, 0.11],
                "memory_used_mb": 264,
                "memory_total_mb": 924,
                "memory_percent": 28.6,
            },
            "diagnostics": [
                {"id": "wg_module", "label": "WireGuard Kernel Module", "status": "ok", "detail": "Loaded"},
                {"id": "ip_forward", "label": "IPv4 Packet Forwarding", "status": "ok", "detail": "net.ipv4.ip_forward = 1"},
                {"id": "wg_service", "label": "WireGuard Service (wg-quick@wg0)", "status": "ok", "detail": "Active on UDP 51820"},
                {"id": "wg_port", "label": "UDP Port 51820 Listener", "status": "ok", "detail": "Listening on UDP :51820"},
                {"id": "nat_rule", "label": "NAT MASQUERADE Rule", "status": "ok", "detail": "10.66.66.0/24 -> eth0"},
                {"id": "public_ip", "label": "Public IP / Endpoint", "status": "ok", "detail": "tylerhome.duckdns.org (live IP: 99.118.42.17)"},
                {"id": "adblock", "label": "DNS Ad Blocking", "status": "ok", "detail": "Active (84,612 blocked domains on 10.66.66.1:53)"},
                {"id": "xray", "label": "Xray (VLESS + REALITY)", "status": "ok", "detail": "Active on TCP :443 (SNI: www.microsoft.com)"},
                {"id": "tailscale", "label": "Tailscale Coexistence", "status": "ok", "detail": "tailscale0 detected and coexisting cleanly"},
            ],
            "pi_apps": {
                "raspberry_notes": {"port": 5050, "vpn_url": "http://10.66.66.1:5050", "lan_url": "http://192.168.2.9:5050"},
                "daily_pi_journal": {"port": 5051, "vpn_url": "http://10.66.66.1:5051", "lan_url": "http://192.168.2.9:5051"},
                "vpn_dashboard": {"port": 5052, "vpn_url": "http://10.66.66.1:5052", "lan_url": "http://192.168.2.9:5052"},
            },
        }
