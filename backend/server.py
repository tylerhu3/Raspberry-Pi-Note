"""Lightweight HTTP server for Raspberry Notes (Python 3 stdlib only).

Serves both the REST API (/api/*) and the static frontend (frontend/*)
in a single tiny process suitable for a Raspberry Pi 2.
"""

from __future__ import annotations

import argparse
import gzip
import json
import mimetypes
import os
import re
import socket
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from backend.db import NotesDB

MAX_BODY_BYTES = 512 * 1024  # 512 KB (plenty for notes + small doodle PNG)
NOTE_ID_RE = re.compile(r"^/api/notes/(\d+)$")
NOTE_UNLOCK_RE = re.compile(r"^/api/notes/(\d+)/unlock$")


def make_handler(db: NotesDB, frontend_dir: str):
    frontend_root = os.path.abspath(frontend_dir)

    class RaspberryNotesHandler(BaseHTTPRequestHandler):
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
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _read_json_body(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                return None, "Invalid Content-Length"
            if length < 0 or length > MAX_BODY_BYTES:
                return None, "Request body too large"
            if length == 0:
                return {}, None
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return None, "Invalid JSON payload"
            if not isinstance(parsed, dict):
                return None, "JSON body must be an object"
            return parsed, None

        def _serve_static(self, path: str) -> None:
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.abspath(os.path.join(frontend_root, rel))
            if not full.startswith(frontend_root + os.sep) and full != frontend_root:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
                return
            if not os.path.isfile(full):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            mime, _ = mimetypes.guess_type(full)
            if not mime:
                mime = "application/octet-stream"
            if mime.startswith("text/") or mime in ("application/javascript", "image/svg+xml"):
                mime = f"{mime}; charset=utf-8"
            with open(full, "rb") as fh:
                data = fh.read()
            cache = "public, max-age=300" if rel != "index.html" else "no-cache"
            self._send_bytes(HTTPStatus.OK, data, mime, cache_control=cache)

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {"status": "ok", "app": "Raspberry Notes", "hostname": socket.gethostname()},
                )
                return

            if path == "/api/notes":
                category = qs.get("category", [None])[0]
                query = qs.get("q", [None])[0]
                notes = db.list_notes(category=category, query=query)
                self._send_json(HTTPStatus.OK, {"notes": notes})
                return

            match = NOTE_ID_RE.match(path)
            if match:
                note = db.get_note(int(match.group(1)), reveal_locked=False)
                if note is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Note not found"})
                    return
                self._send_json(HTTPStatus.OK, {"note": note})
                return

            if path == "/api/categories":
                self._send_json(HTTPStatus.OK, {"categories": db.list_categories()})
                return

            if path == "/api/settings":
                self._send_json(HTTPStatus.OK, {"settings": db.get_settings()})
                return

            if path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
                return

            self._serve_static(path)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err or "Bad request"})
                return

            if path == "/api/notes":
                note = db.create_note(body)
                self._send_json(HTTPStatus.CREATED, {"note": note})
                return

            unlock_match = NOTE_UNLOCK_RE.match(path)
            if unlock_match:
                note_id = int(unlock_match.group(1))
                pin = str(body.get("pin", ""))
                try:
                    note = db.unlock_note(note_id, pin)
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Note not found"})
                    return
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"note": note})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err or "Bad request"})
                return

            if path == "/api/settings":
                settings = db.update_settings(body)
                self._send_json(HTTPStatus.OK, {"settings": settings})
                return

            match = NOTE_ID_RE.match(path)
            if match:
                note_id = int(match.group(1))
                try:
                    note = db.update_note(note_id, body)
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Note not found"})
                    return
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"note": note})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            match = NOTE_ID_RE.match(path)
            if not match:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
                return

            note_id = int(match.group(1))
            pin = self.headers.get("X-Note-Pin") or qs.get("pin", [None])[0]
            try:
                deleted = db.delete_note(note_id, pin=pin)
            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                return
            if not deleted:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Note not found"})
                return
            self._send_json(HTTPStatus.OK, {"deleted": True, "id": note_id})

    return RaspberryNotesHandler


def create_server(host: str, port: int, db_path: str, frontend_dir: str) -> ThreadingHTTPServer:
    db = NotesDB(db_path)
    handler = make_handler(db, frontend_dir)
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description="Raspberry Notes lightweight web server")
    parser.add_argument("--host", default=os.environ.get("RN_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("RN_PORT", "5050")))
    parser.add_argument(
        "--db",
        default=os.environ.get("RN_DB", os.path.join(base_dir, "data", "notes.db")),
    )
    parser.add_argument(
        "--frontend",
        default=os.path.join(base_dir, "frontend"),
    )
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.db, args.frontend)
    print(f"🍓 Raspberry Notes running at http://{args.host}:{args.port} (DB: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Raspberry Notes...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
