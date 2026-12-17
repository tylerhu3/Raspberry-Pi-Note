"""Unit and HTTP integration tests for TylerVPN Web Dashboard."""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

WEB_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if WEB_ROOT not in sys.path:
    sys.path.insert(0, WEB_ROOT)

from backend.collector import (
    VPNCollector,
    _probe_path,
    mask_uuid,
    parse_client_conf_metadata,
    parse_wg_conf_peer_names,
    parse_wg_dump,
    validate_domain,
)
from backend.server import create_server


class CollectorUnitTests(unittest.TestCase):
    def test_parse_wg_conf_peer_names_ignores_secrets(self) -> None:
        sample = """
[Interface]
PrivateKey = SUPER_SECRET_SERVER_KEY
ListenPort = 51820

# BEGIN_PEER iphone
[Peer]
PublicKey = PUBKEY_IPHONE_1234567890
PresharedKey = SECRET_PSK_1
AllowedIPs = 10.66.66.2/32
# END_PEER iphone

# BEGIN_PEER macbook
[Peer]
PublicKey = PUBKEY_MACBOOK_0987654321
PresharedKey = SECRET_PSK_2
AllowedIPs = 10.66.66.3/32
# END_PEER macbook
"""
        mapping = parse_wg_conf_peer_names(sample)
        self.assertEqual(
            mapping,
            {
                "PUBKEY_IPHONE_1234567890": "iphone",
                "PUBKEY_MACBOOK_0987654321": "macbook",
            },
        )
        self.assertNotIn("SUPER_SECRET_SERVER_KEY", mapping)

    def test_parse_client_conf_metadata(self) -> None:
        full_adblock = """
[Interface]
PrivateKey = NEVER_EXPOSE
Address = 10.66.66.2/32
DNS = 10.66.66.1

[Peer]
AllowedIPs = 0.0.0.0/0, ::/0
"""
        meta = parse_client_conf_metadata(full_adblock, "10.66.66.1")
        self.assertEqual(meta["vpn_ip"], "10.66.66.2")
        self.assertEqual(meta["tunnel_mode"], "full-tunnel")
        self.assertTrue(meta["adblock"])

        split_no_adblock = """
[Interface]
Address = 10.66.66.5/32
DNS = 1.1.1.1, 1.0.0.1

[Peer]
AllowedIPs = 10.66.66.0/24, 192.168.2.0/24
"""
        meta2 = parse_client_conf_metadata(split_no_adblock, "10.66.66.1")
        self.assertEqual(meta2["vpn_ip"], "10.66.66.5")
        self.assertEqual(meta2["tunnel_mode"], "split-tunnel")
        self.assertFalse(meta2["adblock"])

    def test_parse_wg_dump_classifies_states_and_strips_private_keys(self) -> None:
        now = 1_700_000_000
        dump = "\n".join(
            [
                "SERVER_PRIV_SECRET\tSERVER_PUB_KEY_ABCDEF1234\t51820\toff",
                f"PUB_ONLINE_12345678\tPSK_SECRET\t1.2.3.4:5555\t10.66.66.2/32\t{now - 30}\t1000\t2000\t25",
                f"PUB_IDLE_1234567890\tPSK_SECRET\t5.6.7.8:4444\t10.66.66.3/32\t{now - 600}\t500\t800\t25",
                "PUB_NEVER_123456789\tPSK_SECRET\t(none)\t10.66.66.4/32\t0\t0\t0\toff",
            ]
        )
        iface, peers = parse_wg_dump(
            dump,
            pubkey_to_name={
                "PUB_ONLINE_12345678": "iphone",
                "PUB_IDLE_1234567890": "ipad",
                "PUB_NEVER_123456789": "laptop",
            },
            now=now,
        )
        self.assertEqual(iface["listen_port"], 51820)
        self.assertNotIn("private_key", iface)
        self.assertEqual([p["name"] for p in peers], ["iphone", "ipad", "laptop"])
        self.assertEqual([p["state"] for p in peers], ["online", "idle", "never"])
        self.assertEqual(peers[0]["rx_bytes"], 1000)
        self.assertEqual(peers[0]["tx_bytes"], 2000)
        serialized = json.dumps({"iface": iface, "peers": peers})
        self.assertNotIn("SERVER_PRIV_SECRET", serialized)
        self.assertNotIn("PSK_SECRET", serialized)

    def test_validate_domain_and_mask_uuid(self) -> None:
        self.assertEqual(validate_domain("https://DoubleClick.NET/path"), "doubleclick.net")
        self.assertIsNone(validate_domain("not a domain; rm -rf /"))
        self.assertIsNone(validate_domain("localhost"))
        self.assertEqual(mask_uuid("9f8c2a1b-1234-5678-9abc-def012344e7d"), "9f8c2a1b…4e7d")

    def test_probe_path_distinguishes_permission_denied(self) -> None:
        with mock.patch("backend.collector.os.stat", side_effect=PermissionError(13, "Permission denied")):
            exists, perm_denied = _probe_path("/etc/wireguard/tylervpn.env")
        self.assertFalse(exists)
        self.assertTrue(perm_denied)

        with mock.patch("backend.collector.os.stat", side_effect=FileNotFoundError(2, "No such file")):
            exists, perm_denied = _probe_path("/etc/wireguard/tylervpn.env")
        self.assertFalse(exists)
        self.assertFalse(perm_denied)

    def test_live_status_reports_permission_error_instead_of_uninitialized(self) -> None:
        collector = VPNCollector(demo_mode=False)
        with (
            mock.patch("backend.collector._probe_path", return_value=(False, True)),
            mock.patch("backend.collector._systemctl_is_active", return_value="active"),
            mock.patch("backend.collector._run_cmd", return_value=(1, "", "Operation not permitted")),
            mock.patch.object(collector, "_get_public_ip", return_value="1.2.3.4"),
        ):
            status = collector._build_live_status()

        self.assertTrue(status["permission_denied"])
        self.assertEqual(status["overall_health"], "permission_error")
        self.assertTrue(status["wireguard"]["permission_denied"])
        self.assertEqual(status["wireguard"]["service_state"], "active")
        self.assertEqual(status["diagnostics"][0]["id"], "permissions")
        self.assertEqual(status["diagnostics"][0]["status"], "error")


class DashboardHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = create_server(host="127.0.0.1", port=0, demo_mode=True)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _get(self, path: str):
        req = urllib.request.Request(f"{self.base_url}{path}")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")

    def test_health_endpoint(self) -> None:
        status, ctype, body = self._get("/api/health")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertTrue(data["ok"])

    def test_status_endpoint_demo_payload(self) -> None:
        status, _, body = self._get("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["demo"])
        self.assertFalse(data["permission_denied"])
        self.assertEqual(data["overall_health"], "healthy")
        self.assertEqual(data["wireguard"]["online_count"], 2)
        self.assertEqual(data["wireguard"]["peer_count"], 4)
        self.assertEqual(data["wireguard"]["default_tunnel_mode"], "split")
        self.assertTrue(data["adblock"]["blocking_enabled"])
        self.assertTrue(data["xray"]["active"])
        self.assertGreaterEqual(len(data["diagnostics"]), 5)

    def test_adblock_domain_tester(self) -> None:
        status, _, body = self._get("/api/adblock/test?domain=doubleclick.net")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertTrue(data["blocked"])
        self.assertEqual(data["status_code"], "NOERROR")
        self.assertEqual(data["answers"], ["0.0.0.0"])

        status2, _, body2 = self._get("/api/adblock/test?domain=example.com")
        self.assertEqual(status2, 200)
        data2 = json.loads(body2)
        self.assertTrue(data2["ok"])
        self.assertFalse(data2["blocked"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/adblock/test?domain=bad%20domain!")
        self.assertEqual(ctx.exception.code, 400)

    def test_static_frontend_assets(self) -> None:
        for path, expected_snippet in (
            ("/", "Split Tunnel — Default"),
            ("/styles.css", "--bg-card"),
            ("/app.js", "tylervpn mode"),
            ("/app.js", "permission_denied"),
        ):
            status, _, body = self._get(path)
            self.assertEqual(status, 200)
            self.assertIn(expected_snippet, body)


if __name__ == "__main__":
    unittest.main()
