"""Lightweight HTTP server for TylerVPN Status & Setup Dashboard (Python 3 stdlib only).

Serves both the read-only status REST API (/api/*) and the static frontend (frontend/*)
in a single tiny process suitable for a Raspberry Pi 2 alongside Raspberry Notes (:5050)
and Daily Pi Journal (:5051).
"""

from __future__ import annotations

import argparse
import gzip
import json
import mimetypes
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.collector import VPNCollector


def make_handler(collector: VPNCollector, frontend_dir: str):
    frontend_root = os.path.abspath(frontend_dir)

    class TylerVPNDashboardHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            sys.stderr.write(
                f"[{self.log_date_time_string()}] {self.address_string()} {format % args}\n"
            )

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            cache_control: str = "no-store",
        ) -> None:
            accept_enc = self.headers.get("Accept-Encoding", "")
            compressed = False
            if "gzip" in accept_enc and len(body) > 512:
                body = gzip.compress(body, compresslevel=5)
                compressed = True

            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _serve_static(self, path: str) -> None:
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.abspath(os.path.join(frontend_root, rel))
            if not full.startswith(frontend_root + os.sep) and full != frontend_root:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
                return
            if not os.path.isfile(full):
                # Fallback to index.html for unknown non-API routes
                full = os.path.join(frontend_root, "index.html")
                if not os.path.isfile(full):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return

            ctype, _ = mimetypes.guess_type(full)
            if not ctype:
                ctype = "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype = f"{ctype}; charset=utf-8"

            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Failed to read file"})
                return

            cache = "no-cache" if full.endswith(".html") else "public, max-age=300"
            self._send_bytes(HTTPStatus.OK, data, ctype, cache_control=cache)

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "service": "tylervpn-dashboard"})
                return

            if path == "/api/status":
                try:
                    payload = collector.get_status()
                    self._send_json(HTTPStatus.OK, payload)
                except Exception as exc:  # pragma: no cover - defensive
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": f"Failed to collect VPN status: {exc}"},
                    )
                return

            if path == "/api/adblock/test":
                qs = parse_qs(parsed.query)
                domain = (qs.get("domain") or [""])[0]
                result = collector.test_adblock_domain(domain)
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(status, result)
                return

            if path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
                return

            self._serve_static(path)

    return TylerVPNDashboardHandler


def create_server(
    host: str = "0.0.0.0",
    port: int = 5052,
    demo_mode: bool | None = None,
    frontend_dir: str | None = None,
) -> ThreadingHTTPServer:
    if frontend_dir is None:
        frontend_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "frontend")
        )
    collector = VPNCollector(demo_mode=demo_mode)
    handler = make_handler(collector, frontend_dir)

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    return ReusableThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="TylerVPN Status & Setup Dashboard")
    parser.add_argument("--host", default=os.environ.get("TVPN_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TVPN_PORT", "5052")))
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run with realistic sample VPN data (useful for previewing off-Pi).",
    )
    args = parser.parse_args()

    demo_mode = True if args.demo else None
    server = create_server(host=args.host, port=args.port, demo_mode=demo_mode)
    print(f"TylerVPN Dashboard listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
