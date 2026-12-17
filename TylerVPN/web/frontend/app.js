/* TylerVPN Status & Setup Dashboard — Vanilla JS Frontend */

(function () {
  "use strict";

  const REFRESH_INTERVAL_MS = 10000;
  const CHECKLIST_STORAGE_KEY = "tylervpn_setup_checklist_v1";
  const DEFAULT_DEVICE_NAMES = {
    ios: "iphone",
    android: "android",
    macos: "macbook",
    windows: "windows",
    xray: "travel",
  };

  let latestData = null;
  let activeDeviceTab = "ios";
  let refreshTimer = null;

  // ---------- Formatters ----------
  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val >= 100 || idx === 0 ? val.toFixed(0) : val.toFixed(2)} ${units[idx]}`;
  }

  function formatDuration(seconds) {
    if (seconds == null || seconds < 0) return "Never";
    if (seconds < 60) return `${seconds}s ago`;
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    if (mins < 60) return `${mins}m ${secs}s ago`;
    const hrs = Math.floor(mins / 60);
    const remMins = mins % 60;
    if (hrs < 24) return `${hrs}h ${remMins}m ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ${hrs % 24}h ago`;
  }

  function formatUptime(seconds) {
    if (!seconds || seconds <= 0) return "—";
    const days = Math.floor(seconds / 86400);
    const hrs = Math.floor((seconds % 86400) / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    if (days > 0) return `${days}d ${hrs}h ${mins}m`;
    if (hrs > 0) return `${hrs}h ${mins}m`;
    return `${mins}m`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeDeviceName(raw) {
    const cleaned = String(raw || "")
      .trim()
      .replace(/[^a-zA-Z0-9_-]/g, "");
    return cleaned || DEFAULT_DEVICE_NAMES[activeDeviceTab] || "iphone";
  }

  // ---------- Toast & Clipboard ----------
  let toastTimeout = null;
  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimeout);
    toastTimeout = setTimeout(() => el.classList.add("hidden"), 2200);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      showToast("Copied to clipboard!");
    } catch {
      showToast("Copy failed — select text manually.");
    }
  }

  // ---------- Pill helper ----------
  function setPill(el, variant, text, withDot = false) {
    el.className = `pill pill-${variant}`;
    if (withDot) {
      const dotClass =
        variant === "ok" ? "dot-ok" : variant === "warn" ? "dot-warn" : variant === "err" ? "dot-err" : "dot-muted";
      el.innerHTML = `<span class="dot ${dotClass}"></span>${escapeHtml(text)}`;
    } else {
      el.textContent = text;
    }
  }

  // ---------- Render Live Status ----------
  function renderStatus(data) {
    latestData = data;
    const { wireguard: wg, adblock: ab, xray: xr, network: net, system: sys, diagnostics, pi_apps } = data;

    // Header badges
    const overallBadge = document.getElementById("overall-badge");
    if (data.overall_health === "healthy") {
      setPill(overallBadge, "ok", "All Systems Healthy", true);
    } else if (data.overall_health === "degraded") {
      setPill(overallBadge, "warn", `${data.issues_count} Warning(s)`, true);
    } else if (data.overall_health === "permission_error") {
      setPill(overallBadge, "err", "Permission Needed", true);
    } else if (data.overall_health === "setup") {
      setPill(overallBadge, "info", "Setup Needed", true);
    } else {
      setPill(overallBadge, "err", "VPN Offline", true);
    }

    document.getElementById("demo-badge").classList.toggle("hidden", !data.demo);
    document.getElementById("header-subtitle").textContent =
      `${net.hostname} • ${wg.endpoint} • UDP ${wg.port}` + (xr.installed ? ` / TCP ${xr.port}` : "");

    // Alert banner
    const alertBanner = document.getElementById("alert-banner");
    if (data.permission_denied && !wg.installed) {
      alertBanner.className = "alert-banner alert-err";
      alertBanner.innerHTML = `
        <span><strong>Dashboard cannot read <code class="inline-code">/etc/wireguard</code> (permission denied).</strong> TylerVPN appears to be installed, but this dashboard process is running without root privileges. Start it via systemd with <code class="inline-code">sudo ./scripts/06-dashboard-setup.sh</code> or <code class="inline-code">sudo systemctl restart tylervpn-dashboard.service</code>.</span>
      `;
    } else if (!wg.installed) {
      alertBanner.className = "alert-banner";
      alertBanner.innerHTML = `
        <span><strong>TylerVPN is not initialized on this Pi yet.</strong> Run <code class="inline-code">sudo ./scripts/01-setup-server.sh</code> on your Pi, then follow the Easy Setup Guide.</span>
        <button class="btn btn-secondary btn-sm" id="banner-goto-setup" type="button">Open Setup Guide</button>
      `;
      document.getElementById("banner-goto-setup").addEventListener("click", () => switchTab("setup"));
    } else if (net.public_ip_mismatch) {
      alertBanner.className = "alert-banner";
      alertBanner.innerHTML = `
        <span><strong>Public IP changed!</strong> Live IP is <code class="inline-code">${escapeHtml(net.public_ip)}</code>, but TylerVPN endpoint is <code class="inline-code">${escapeHtml(net.endpoint)}</code>. Consider setting up free DuckDNS.</span>
        <button class="btn btn-secondary btn-sm" id="banner-goto-ddns" type="button">DuckDNS Setup</button>
      `;
      document.getElementById("banner-goto-ddns").addEventListener("click", () => switchTab("setup"));
    } else if (!wg.active) {
      alertBanner.className = "alert-banner alert-err";
      alertBanner.innerHTML = `
        <span><strong>WireGuard service (${escapeHtml(wg.service)}) is not active.</strong> Run <code class="inline-code">sudo systemctl restart ${escapeHtml(wg.service)}</code> or <code class="inline-code">sudo tylervpn doctor</code> on your Pi.</span>
      `;
    } else {
      alertBanner.className = "alert-banner hidden";
      alertBanner.innerHTML = "";
    }

    // KPI 1: WireGuard
    const wgPillVariant = wg.active
      ? "ok"
      : wg.permission_denied
      ? "err"
      : wg.installed
      ? "err"
      : "muted";
    const wgPillText = wg.active
      ? "Active"
      : wg.permission_denied
      ? wg.service_state === "active"
        ? "Active (No Root)"
        : "No Root Access"
      : wg.installed
      ? wg.service_state
      : "Not Installed";
    setPill(document.getElementById("kpi-wg-pill"), wgPillVariant, wgPillText, true);
    document.getElementById("kpi-wg-peers").textContent = wg.permission_denied
      ? "Root required"
      : `${wg.online_count} / ${wg.peer_count} online`;
    const defaultModeLabel = wg.default_tunnel_mode === "full" ? "full-tunnel" : "split-tunnel";
    document.getElementById("kpi-wg-meta").textContent =
      `UDP ${wg.port} • Default ${defaultModeLabel} • MTU ${wg.mtu}`;

    // KPI 2: Traffic
    document.getElementById("kpi-iface-pill").textContent = wg.interface;
    document.getElementById("kpi-traffic-total").textContent = formatBytes(wg.total_rx_bytes + wg.total_tx_bytes);
    document.getElementById("kpi-traffic-meta").textContent =
      `↓ ${formatBytes(wg.total_rx_bytes)} received  •  ↑ ${formatBytes(wg.total_tx_bytes)} sent`;

    // KPI 3: AdBlock
    const abPill = document.getElementById("kpi-adblock-pill");
    const abDetailPill = document.getElementById("adblock-detail-pill");
    if (!ab.installed) {
      setPill(abPill, "muted", "Not Installed");
      setPill(abDetailPill, "muted", "Not Installed");
      document.getElementById("kpi-adblock-count").textContent = "—";
      document.getElementById("kpi-adblock-meta").textContent = "Run 04-adblock-setup.sh to enable";
    } else if (ab.service_state !== "active") {
      setPill(abPill, "err", "Stopped", true);
      setPill(abDetailPill, "err", "Stopped", true);
      document.getElementById("kpi-adblock-count").textContent = ab.blocked_domains.toLocaleString();
      document.getElementById("kpi-adblock-meta").textContent = `DNS service ${ab.service_state}`;
    } else if (!ab.blocking_enabled) {
      setPill(abPill, "warn", "Paused", true);
      setPill(abDetailPill, "warn", "Paused", true);
      document.getElementById("kpi-adblock-count").textContent = "Paused";
      document.getElementById("kpi-adblock-meta").textContent = `DNS forwarding active on ${ab.dns_address}`;
    } else {
      setPill(abPill, "ok", "Blocking", true);
      setPill(abDetailPill, "ok", "Active", true);
      document.getElementById("kpi-adblock-count").textContent = ab.blocked_domains.toLocaleString();
      document.getElementById("kpi-adblock-meta").textContent = `domains blocked • Auto-update ${ab.timer_state}`;
    }

    // KPI 4: Xray
    const xrPill = document.getElementById("kpi-xray-pill");
    const xrDetailPill = document.getElementById("xray-detail-pill");
    if (xr.permission_denied && !xr.installed) {
      const xrPermText = xr.active ? "Active (No Root)" : "No Root Access";
      setPill(xrPill, "err", xrPermText, true);
      setPill(xrDetailPill, "err", xrPermText, true);
      document.getElementById("kpi-xray-clients").textContent = "Root required";
      document.getElementById("kpi-xray-meta").textContent = "Run dashboard as root via systemd";
    } else if (!xr.installed) {
      setPill(xrPill, "muted", "Not Installed");
      setPill(xrDetailPill, "muted", "Not Installed");
      document.getElementById("kpi-xray-clients").textContent = "—";
      document.getElementById("kpi-xray-meta").textContent = "Optional censorship-resistant fallback";
    } else {
      setPill(xrPill, xr.active ? "ok" : "err", xr.active ? "Active" : xr.service_state, true);
      setPill(xrDetailPill, xr.active ? "ok" : "err", xr.active ? "Active" : xr.service_state, true);
      document.getElementById("kpi-xray-clients").textContent =
        `${xr.client_count} client${xr.client_count === 1 ? "" : "s"}`;
      document.getElementById("kpi-xray-meta").textContent = `TCP ${xr.port} • SNI ${xr.sni}`;
    }

    // Peers Table
    document.getElementById("wg-endpoint-chip").textContent = wg.endpoint;
    const tbody = document.getElementById("peers-tbody");
    if (!wg.peers || wg.peers.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="7" class="empty-cell">
            No WireGuard devices configured yet. Add your first device on the Pi with
            <code class="inline-code">sudo tylervpn add iphone</code>.
          </td>
        </tr>
      `;
    } else {
      tbody.innerHTML = wg.peers
        .map((p) => {
          const statePill =
            p.state === "online"
              ? `<span class="pill pill-ok"><span class="dot dot-ok"></span>Online</span>`
              : p.state === "idle"
              ? `<span class="pill pill-warn"><span class="dot dot-warn"></span>Idle</span>`
              : `<span class="pill pill-muted"><span class="dot dot-muted"></span>Never</span>`;

          const modeTag =
            p.tunnel_mode === "split-tunnel"
              ? `<span class="mini-tag">Split Tunnel</span>`
              : `<span class="mini-tag">Full Tunnel</span>`;

          const adTag = p.adblock
            ? `<span class="mini-tag tag-ok">AdBlock On</span>`
            : `<span class="mini-tag">AdBlock Off</span>`;

          return `
            <tr>
              <td>
                <div class="peer-name">${escapeHtml(p.name)}</div>
                <div class="peer-key">${escapeHtml(p.public_key_short)}</div>
              </td>
              <td>${statePill}</td>
              <td class="mono">${escapeHtml(p.vpn_ip || "—")}</td>
              <td><div class="tag-row">${modeTag}${adTag}</div></td>
              <td>${escapeHtml(formatDuration(p.handshake_age_seconds))}</td>
              <td class="mono small-text">↓ ${formatBytes(p.rx_bytes)}<br/>↑ ${formatBytes(p.tx_bytes)}</td>
              <td class="mono small-text">${escapeHtml(p.endpoint || "—")}</td>
            </tr>
          `;
        })
        .join("");
    }

    // AdBlock details
    document.getElementById("ab-dns").textContent = ab.dns_address || "—";
    document.getElementById("ab-upstream").textContent = ab.upstream_dns || "—";
    document.getElementById("ab-blocked").textContent = ab.installed
      ? ab.blocked_domains.toLocaleString()
      : "—";
    document.getElementById("ab-custom").textContent = ab.installed
      ? `${ab.custom_allowlist} allowed / ${ab.custom_denylist} denied`
      : "—";
    document.getElementById("ab-timer").textContent = ab.installed ? ab.timer_state : "—";
    document.getElementById("ab-updated").textContent = ab.installed ? ab.last_updated : "—";

    // Xray details
    document.getElementById("xr-endpoint").textContent = xr.installed ? xr.endpoint : "Not installed";
    document.getElementById("xr-sni").textContent = xr.installed ? xr.sni : "—";
    document.getElementById("xr-fp").textContent = xr.installed ? xr.fingerprint : "—";
    document.getElementById("xr-version").textContent = xr.installed ? (xr.version || "Installed") : "—";

    const xrList = document.getElementById("xray-clients-list");
    if (xr.permission_denied && !xr.installed) {
      xrList.innerHTML = `<span class="muted-small">Dashboard needs root permission to read <code class="inline-code">/etc/tylervpn/xray</code>.</span>`;
    } else if (!xr.installed) {
      xrList.innerHTML = `<span class="muted-small">Install with <code class="inline-code">sudo ./scripts/05-xray-setup.sh</code></span>`;
    } else if (!xr.clients || xr.clients.length === 0) {
      xrList.innerHTML = `<span class="muted-small">No Xray clients yet — run <code class="inline-code">sudo tylervpn xray add iphone</code></span>`;
    } else {
      xrList.innerHTML = xr.clients
        .map(
          (c) => `
          <div class="client-chip">
            <strong>${escapeHtml(c.name)}</strong>
            <span class="uuid">${escapeHtml(c.uuid_short)}</span>
          </div>
        `
        )
        .join("");
    }

    // Diagnostics
    const diagPill = document.getElementById("diag-summary-pill");
    if (data.issues_count === 0) {
      setPill(diagPill, "ok", "All Passed");
    } else {
      setPill(diagPill, "warn", `${data.issues_count} Issue${data.issues_count === 1 ? "" : "s"}`);
    }

    const diagList = document.getElementById("diag-list");
    diagList.innerHTML = (diagnostics || [])
      .map((c) => {
        const symbol = c.status === "ok" ? "✓" : c.status === "warn" ? "!" : c.status === "error" ? "✕" : "i";
        return `
          <li class="diag-item diag-${escapeHtml(c.status)}">
            <span class="diag-icon" aria-hidden="true">${symbol}</span>
            <div>
              <div class="diag-title">${escapeHtml(c.label)}</div>
              <div class="diag-detail">${escapeHtml(c.detail)}</div>
            </div>
          </li>
        `;
      })
      .join("");

    // Network & System
    document.getElementById("tailscale-pill").classList.toggle("hidden", !net.tailscale_active);
    document.getElementById("net-hostname").textContent = net.hostname || "—";
    document.getElementById("net-lan-ip").textContent = `${net.lan_ip} (${net.out_interface})`;
    document.getElementById("net-router-ip").textContent = net.router_ip || "—";
    document.getElementById("net-public-ip").textContent = net.public_ip || "Unavailable";
    document.getElementById("net-ddns").textContent = net.is_ddns
      ? `${net.endpoint} (${net.ddns_timer})`
      : `Not configured (${net.ddns_timer})`;
    document.getElementById("sys-uptime").textContent = formatUptime(sys.uptime_seconds);
    document.getElementById("sys-temp").textContent =
      sys.cpu_temp_c != null ? `${sys.cpu_temp_c.toFixed(1)} °C` : "N/A";
    document.getElementById("sys-load").textContent =
      Array.isArray(sys.load_avg) ? sys.load_avg.join(" / ") : "—";

    const memPct = Math.min(100, Math.max(0, sys.memory_percent || 0));
    document.getElementById("sys-mem-text").textContent =
      sys.memory_total_mb > 0
        ? `${sys.memory_used_mb} MB / ${sys.memory_total_mb} MB (${memPct.toFixed(1)}%)`
        : "N/A";
    document.getElementById("sys-mem-bar").style.width = `${memPct}%`;

    // Pi Apps quick links
    const appsGrid = document.getElementById("pi-apps-grid");
    const host = window.location.hostname || net.lan_ip;
    const notesUrl = `http://${host}:${pi_apps.raspberry_notes.port}`;
    const journalUrl = `http://${host}:${pi_apps.daily_pi_journal.port}`;
    appsGrid.innerHTML = `
      <a class="app-link-card" href="${escapeHtml(notesUrl)}" target="_blank" rel="noopener">
        <div class="app-link-title">Raspberry Notes</div>
        <div class="app-link-url">${escapeHtml(pi_apps.raspberry_notes.vpn_url)}</div>
        <div class="muted-small">LAN: ${escapeHtml(pi_apps.raspberry_notes.lan_url)}</div>
      </a>
      <a class="app-link-card" href="${escapeHtml(journalUrl)}" target="_blank" rel="noopener">
        <div class="app-link-title">Daily Pi Journal</div>
        <div class="app-link-url">${escapeHtml(pi_apps.daily_pi_journal.vpn_url)}</div>
        <div class="muted-small">LAN: ${escapeHtml(pi_apps.daily_pi_journal.lan_url)}</div>
      </a>
    `;

    // Timestamp & Footer
    const nowTime = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    document.getElementById("last-updated").textContent = `Updated ${nowTime}`;
    document.getElementById("footer-server-info").textContent =
      `${net.hostname} • Port ${pi_apps.vpn_dashboard.port}`;

    // Keep Setup Guide dynamic values synced
    renderSetupDynamicValues(data);
  }

  // ---------- Render Dynamic Setup Guide ----------
  function renderSetupDynamicValues(data) {
    const { wireguard: wg, xray: xr, network: net, pi_apps } = data;

    // Detected network grid
    const items = [
      { label: "Router / Gateway IP", value: net.router_ip },
      { label: "Pi Local LAN IP", value: net.lan_ip },
      { label: "Pi Hostname", value: net.hostname },
      { label: "VPN Endpoint", value: net.endpoint },
      { label: "WireGuard Port (UDP)", value: String(wg.port) },
      { label: "Xray Port (TCP)", value: String(xr.port) },
    ];
    const grid = document.getElementById("detected-network-grid");
    grid.innerHTML = items
      .map(
        (it) => `
        <div class="detected-item">
          <div>
            <div class="detected-label">${escapeHtml(it.label)}</div>
            <div class="detected-value">${escapeHtml(it.value)}</div>
          </div>
          <button class="btn-copy" data-copy="${escapeHtml(it.value)}" type="button">Copy</button>
        </div>
      `
      )
      .join("");

    // Inline dynamic spans
    document.querySelectorAll(".dyn-wg-port").forEach((el) => (el.textContent = String(wg.port)));
    document.querySelectorAll(".dyn-lan-ip").forEach((el) => (el.textContent = net.lan_ip));
    document.querySelectorAll(".dyn-hostname").forEach((el) => (el.textContent = net.hostname));
    document.querySelectorAll(".dyn-public-ip").forEach((el) => (el.textContent = net.public_ip || net.endpoint));
    document.querySelectorAll(".dyn-router-link").forEach((el) => {
      el.href = `http://${net.router_ip}`;
      el.textContent = `http://${net.router_ip}`;
    });
    document.querySelectorAll(".dyn-notes-vpn").forEach((el) => (el.textContent = pi_apps.raspberry_notes.vpn_url));
    document.querySelectorAll(".dyn-journal-vpn").forEach((el) => (el.textContent = pi_apps.daily_pi_journal.vpn_url));

    renderDeviceInstructions();
    renderCliCheatSheet();
  }

  function renderDeviceInstructions() {
    const panel = document.getElementById("device-instructions");
    const name = sanitizeDeviceName(document.getElementById("device-name-input").value);
    const mode = document.getElementById("tunnel-mode-select").value;
    const defaultMode = (latestData && latestData.wireguard && latestData.wireguard.default_tunnel_mode) || "split";

    const flags = [];
    if (mode === "full" || mode === "full-noadblock") {
      if (defaultMode !== "full") flags.push("--full");
    } else if (mode === "split" || mode === "split-noadblock") {
      if (defaultMode === "full") flags.push("--split");
    }
    if (mode === "split-noadblock" || mode === "full-noadblock") {
      flags.push("--no-adblock");
    }
    const flagStr = flags.length ? ` ${flags.join(" ")}` : "";
    const addCmd = `sudo tylervpn add ${name}${flagStr}`;
    const switchTarget = mode.startsWith("full") ? "split" : "full";
    const modeCmd = `sudo tylervpn mode ${name} ${switchTarget}`;
    const catCmd = `sudo cat /etc/wireguard/clients/${name}.conf`;
    const xrayCmd = `sudo tylervpn xray add ${name}`;
    const xrPort = latestData ? latestData.xray.port : 443;
    const lanIp = latestData ? latestData.network.lan_ip : "192.168.2.9";

    if (activeDeviceTab === "ios" || activeDeviceTab === "android") {
      const store = activeDeviceTab === "ios" ? "Apple App Store" : "Google Play Store";
      panel.innerHTML = `
        <ol class="instruction-list">
          <li>Install the official <strong>WireGuard</strong> app from the ${store}.</li>
          <li>SSH into your Pi and create a profile (this prints a scannable QR code right in your terminal):
            <div class="code-row">
              <code>${escapeHtml(addCmd)}</code>
              <button class="btn-copy" data-copy="${escapeHtml(addCmd)}" type="button">Copy</button>
            </div>
          </li>
          <li>Open <strong>WireGuard</strong> → tap <strong>+</strong> → <strong>Create from QR code</strong> → scan the terminal QR code.</li>
          <li>Name the tunnel <strong>TylerVPN</strong> and toggle it <strong>ON</strong>!</li>
        </ol>
        <p class="muted-small">Tip: Switch an existing device between split and full tunnel later without changing keys or IP: <code class="inline-code">${escapeHtml(modeCmd)}</code></p>
      `;
    } else if (activeDeviceTab === "macos" || activeDeviceTab === "windows") {
      const dl =
        activeDeviceTab === "macos"
          ? "the Mac App Store"
          : '<a href="https://www.wireguard.com/install/" target="_blank" rel="noopener">wireguard.com/install</a>';
      panel.innerHTML = `
        <ol class="instruction-list">
          <li>Install the official <strong>WireGuard</strong> app from ${dl}.</li>
          <li>SSH into your Pi and generate the client profile:
            <div class="code-row">
              <code>${escapeHtml(addCmd)}</code>
              <button class="btn-copy" data-copy="${escapeHtml(addCmd)}" type="button">Copy</button>
            </div>
          </li>
          <li>Print the generated config on the Pi, copy it into a local file named <code class="inline-code">${escapeHtml(name)}.conf</code>:
            <div class="code-row">
              <code>${escapeHtml(catCmd)}</code>
              <button class="btn-copy" data-copy="${escapeHtml(catCmd)}" type="button">Copy</button>
            </div>
          </li>
          <li>In the WireGuard app, click <strong>Import tunnel(s) from file</strong>, pick <code class="inline-code">${escapeHtml(name)}.conf</code>, and click <strong>Activate</strong>.</li>
        </ol>
        <p class="muted-small">Tip: Switch an existing device between split and full tunnel later without changing keys or IP: <code class="inline-code">${escapeHtml(modeCmd)}</code></p>
      `;
    } else {
      panel.innerHTML = `
        <ol class="instruction-list">
          <li>Make sure <strong>TCP port ${xrPort}</strong> is forwarded to <code class="inline-code">${escapeHtml(lanIp)}</code> on your router (same NAT/Gaming menu as Step 1, but Protocol: <strong>TCP</strong>).</li>
          <li>Install an Xray-compatible client app:
            <strong>iPhone/iPad:</strong> Streisand (free) or Shadowrocket •
            <strong>Android:</strong> v2rayNG •
            <strong>macOS/Windows:</strong> FoXray, Hiddify, or v2rayN.
          </li>
          <li>Generate an Xray (VLESS + REALITY) profile on your Pi:
            <div class="code-row">
              <code>${escapeHtml(xrayCmd)}</code>
              <button class="btn-copy" data-copy="${escapeHtml(xrayCmd)}" type="button">Copy</button>
            </div>
          </li>
          <li>Scan the printed QR code (or paste the <code class="inline-code">vless://...</code> link) into your app and toggle it <strong>ON</strong>.</li>
        </ol>
      `;
    }
  }

  function renderCliCheatSheet() {
    const commands = [
      { desc: "Add a WireGuard device (split tunnel default) + QR", cmd: "sudo tylervpn add iphone" },
      { desc: "Add a full-tunnel WireGuard device + QR", cmd: "sudo tylervpn add iphone-full --full" },
      { desc: "Switch an existing device between split & full tunnel", cmd: "sudo tylervpn mode iphone full" },
      { desc: "Re-display QR code for existing device", cmd: "sudo tylervpn qr iphone" },
      { desc: "List all WireGuard clients", cmd: "sudo tylervpn list" },
      { desc: "Revoke a lost/old device", cmd: "sudo tylervpn revoke old-phone" },
      { desc: "Temporarily pause / resume ad blocking", cmd: "sudo tylervpn adblock disable" },
      { desc: "Allow a blocked domain immediately", cmd: "sudo tylervpn adblock allow example.com" },
      { desc: "Add a travel Xray (VLESS + REALITY) client", cmd: "sudo tylervpn xray add iphone" },
      { desc: "Run full Pi-side self-diagnostics", cmd: "sudo tylervpn doctor" },
    ];
    document.getElementById("cli-cheat-grid").innerHTML = commands
      .map(
        (c) => `
        <div class="cheat-item">
          <div class="cheat-desc">${escapeHtml(c.desc)}</div>
          <div class="code-row">
            <code>${escapeHtml(c.cmd)}</code>
            <button class="btn-copy" data-copy="${escapeHtml(c.cmd)}" type="button">Copy</button>
          </div>
        </div>
      `
      )
      .join("");
  }

  // ---------- AdBlock Domain Tester ----------
  async function runDomainTest(domain) {
    const resultEl = document.getElementById("adblock-test-result");
    const btn = document.getElementById("adblock-test-btn");
    const cleaned = (domain || "").trim();
    if (!cleaned) return;

    btn.disabled = true;
    resultEl.className = "test-result";
    resultEl.textContent = `Querying VPN DNS for ${cleaned}…`;

    try {
      const resp = await fetch(`/api/adblock/test?domain=${encodeURIComponent(cleaned)}`);
      const data = await resp.json();
      if (!data.ok) {
        resultEl.className = "test-result res-error";
        resultEl.textContent = data.error || "Lookup failed.";
      } else if (data.blocked) {
        const sinkhole = (data.answers || []).find((a) => a === "0.0.0.0" || a === "::");
        const blockReason = sinkhole || data.status_code;
        resultEl.className = "test-result res-blocked";
        resultEl.innerHTML = `<strong>BLOCKED (${escapeHtml(blockReason)})</strong> — <code class="inline-code">${escapeHtml(data.domain)}</code> is sinkholed by ${escapeHtml(data.dns_server)}.`;
      } else {
        const ips = (data.answers || []).join(", ") || "no A record";
        resultEl.className = "test-result res-allowed";
        resultEl.innerHTML = `<strong>ALLOWED (${escapeHtml(data.status_code)})</strong> — <code class="inline-code">${escapeHtml(data.domain)}</code> resolved to <span class="mono">${escapeHtml(ips)}</span>.`;
      }
    } catch {
      resultEl.className = "test-result res-error";
      resultEl.textContent = "Could not reach dashboard backend.";
    } finally {
      btn.disabled = false;
    }
  }

  // ---------- Tabs & Checklist Persistence ----------
  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function loadChecklist() {
    let saved = {};
    try {
      saved = JSON.parse(localStorage.getItem(CHECKLIST_STORAGE_KEY) || "{}");
    } catch {
      saved = {};
    }
    document.querySelectorAll(".step-checkbox").forEach((cb) => {
      const checked = Boolean(saved[cb.dataset.step]);
      cb.checked = checked;
      const card = cb.closest(".setup-step");
      if (card) card.classList.toggle("completed", checked);
    });
  }

  function saveChecklist() {
    const state = {};
    document.querySelectorAll(".step-checkbox").forEach((cb) => {
      state[cb.dataset.step] = cb.checked;
      const card = cb.closest(".setup-step");
      if (card) card.classList.toggle("completed", cb.checked);
    });
    try {
      localStorage.setItem(CHECKLIST_STORAGE_KEY, JSON.stringify(state));
    } catch {
      // Ignore storage quota errors
    }
  }

  // ---------- Polling ----------
  async function fetchStatus() {
    const refreshBtn = document.getElementById("refresh-btn");
    refreshBtn.disabled = true;
    try {
      const resp = await fetch("/api/status", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      renderStatus(data);
    } catch (err) {
      setPill(document.getElementById("overall-badge"), "err", "Dashboard Offline", true);
    } finally {
      refreshBtn.disabled = false;
    }
  }

  function scheduleRefresh() {
    clearInterval(refreshTimer);
    if (document.getElementById("auto-refresh-checkbox").checked) {
      refreshTimer = setInterval(fetchStatus, REFRESH_INTERVAL_MS);
    }
  }

  // ---------- Event Wiring ----------
  function init() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.getElementById("jump-add-device").addEventListener("click", () => {
      switchTab("setup");
      const stepEl = document.querySelector('[data-step-id="step-device"]');
      if (stepEl) stepEl.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    // Refresh controls
    document.getElementById("refresh-btn").addEventListener("click", fetchStatus);
    document.getElementById("auto-refresh-checkbox").addEventListener("change", scheduleRefresh);

    // AdBlock tester
    document.getElementById("adblock-test-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runDomainTest(document.getElementById("adblock-test-input").value);
    });
    document.querySelectorAll("[data-test-domain]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dom = btn.dataset.testDomain;
        document.getElementById("adblock-test-input").value = dom;
        runDomainTest(dom);
      });
    });

    // Device tabs & command builder
    const deviceNameInput = document.getElementById("device-name-input");
    const builtInNames = new Set(Object.values(DEFAULT_DEVICE_NAMES));
    document.querySelectorAll(".device-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeDeviceTab = btn.dataset.device;
        const currentVal = deviceNameInput.value.trim();
        if (!currentVal || builtInNames.has(currentVal)) {
          deviceNameInput.value = DEFAULT_DEVICE_NAMES[activeDeviceTab] || "iphone";
        }
        document.querySelectorAll(".device-tab").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        renderDeviceInstructions();
      });
    });
    deviceNameInput.addEventListener("input", renderDeviceInstructions);
    document.getElementById("tunnel-mode-select").addEventListener("change", renderDeviceInstructions);

    // Checklist persistence
    loadChecklist();
    document.querySelectorAll(".step-checkbox").forEach((cb) => {
      cb.addEventListener("change", saveChecklist);
    });
    document.getElementById("reset-progress-btn").addEventListener("click", () => {
      document.querySelectorAll(".step-checkbox").forEach((cb) => (cb.checked = false));
      saveChecklist();
      showToast("Setup checklist reset");
    });

    // Delegated copy buttons
    document.addEventListener("click", (e) => {
      const btn = e.target.closest(".btn-copy");
      if (btn && btn.dataset.copy) {
        copyText(btn.dataset.copy);
      }
    });

    // Initial render & start auto-refresh
    renderDeviceInstructions();
    renderCliCheatSheet();
    fetchStatus();
    scheduleRefresh();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
