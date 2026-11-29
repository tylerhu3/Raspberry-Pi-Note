"""Lightweight HTTP server for Daily Pi Journal (Python 3 stdlib only).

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

from backend.db import JournalDB

MAX_BODY_BYTES = 512 * 1024  # 512 KB
ENTRY_ID_RE = re.compile(r"^/api/entries/(\d+)$")
ENTRY_UNLOCK_RE = re.compile(r"^/api/entries/(\d+)/unlock$")
ENTRY_DATE_RE = re.compile(r"^/api/entries/date/(\d{4}-\d{2}-\d{2})$")
QUESTION_ID_RE = re.compile(r"^/api/questions/(\d+)$")


def make_handler(db: JournalDB, frontend_dir: str):
    frontend_root = os.path.abspath(frontend_dir)

    class DailyPiJournalHandler(BaseHTTPRequestHandler):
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
            extra_headers: Optional[Dict[str, str]] = None,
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
            if extra_headers:
                for key, val in extra_headers.items():
                    self.send_header(key, val)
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
                    {"status": "ok", "app": "Daily Pi Journal", "hostname": socket.gethostname()},
                )
                return

            if path == "/api/entries":
                mood = qs.get("mood", [None])[0]
                month = qs.get("month", [None])[0]
                query = qs.get("q", [None])[0]
                entries = db.list_entries(mood=mood, month=month, query=query)
                self._send_json(HTTPStatus.OK, {"entries": entries})
                return

            if path == "/api/entries/dates":
                start = qs.get("start", [None])[0]
                end = qs.get("end", [None])[0]
                try:
                    dates = db.list_entry_dates(start_date=start, end_date=end)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"dates": dates})
                return

            if path == "/api/entries/random":
                exclude = qs.get("exclude", [None])[0]
                try:
                    entry = db.get_random_entry(exclude_date=exclude)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if entry is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "No unlocked entries to revisit"})
                    return
                self._send_json(HTTPStatus.OK, {"entry": entry})
                return

            date_match = ENTRY_DATE_RE.match(path)
            if date_match:
                try:
                    entry = db.get_entry_by_date(date_match.group(1), reveal_locked=False)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if entry is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "No entry for this date"})
                    return
                self._send_json(HTTPStatus.OK, {"entry": entry})
                return

            entry_match = ENTRY_ID_RE.match(path)
            if entry_match:
                entry = db.get_entry(int(entry_match.group(1)), reveal_locked=False)
                if entry is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Journal entry not found"})
                    return
                self._send_json(HTTPStatus.OK, {"entry": entry})
                return

            if path == "/api/questions":
                active_only = qs.get("active", ["0"])[0] in ("1", "true", "yes")
                self._send_json(
                    HTTPStatus.OK, {"questions": db.list_questions(active_only=active_only)}
                )
                return

            if path == "/api/stats":
                self._send_json(HTTPStatus.OK, {"stats": db.get_stats()})
                return

            if path == "/api/export/markdown":
                md = db.export_markdown().encode("utf-8")
                self._send_bytes(
                    HTTPStatus.OK,
                    md,
                    "text/markdown; charset=utf-8",
                    extra_headers={
                        "Content-Disposition": 'attachment; filename="daily-pi-journal.md"'
                    },
                )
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

            if path == "/api/entries":
                try:
                    entry = db.create_or_upsert_entry(body)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.CREATED, {"entry": entry})
                return

            unlock_match = ENTRY_UNLOCK_RE.match(path)
            if unlock_match:
                entry_id = int(unlock_match.group(1))
                pin = str(body.get("pin", ""))
                try:
                    entry = db.unlock_entry(entry_id, pin)
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Journal entry not found"})
                    return
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"entry": entry})
                return

            if path == "/api/questions":
                try:
                    question = db.create_question(body)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.CREATED, {"question": question})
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

            entry_match = ENTRY_ID_RE.match(path)
            if entry_match:
                entry_id = int(entry_match.group(1))
                try:
                    entry = db.update_entry(entry_id, body)
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Journal entry not found"})
                    return
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"entry": entry})
                return

            q_match = QUESTION_ID_RE.match(path)
            if q_match:
                question_id = int(q_match.group(1))
                try:
                    question = db.update_question(question_id, body)
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Question not found"})
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"question": question})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            entry_match = ENTRY_ID_RE.match(path)
            if entry_match:
                entry_id = int(entry_match.group(1))
                pin = self.headers.get("X-Entry-Pin") or qs.get("pin", [None])[0]
                try:
                    deleted = db.delete_entry(entry_id, pin=pin)
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    return
                if not deleted:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Journal entry not found"})
                    return
                self._send_json(HTTPStatus.OK, {"deleted": True, "id": entry_id})
                return

            q_match = QUESTION_ID_RE.match(path)
            if q_match:
                question_id = int(q_match.group(1))
                deleted = db.delete_question(question_id)
                if not deleted:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Question not found"})
                    return
                self._send_json(HTTPStatus.OK, {"deleted": True, "id": question_id})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    return DailyPiJournalHandler


def create_server(host: str, port: int, db_path: str, frontend_dir: str) -> ThreadingHTTPServer:
    db = JournalDB(db_path)
    handler = make_handler(db, frontend_dir)
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description="Daily Pi Journal lightweight web server")
    parser.add_argument("--host", default=os.environ.get("DPJ_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("DPJ_PORT", "5051")))
    parser.add_argument(
        "--db",
        default=os.environ.get("DPJ_DB", os.path.join(base_dir, "data", "journal.db")),
    )
    parser.add_argument(
        "--frontend",
        default=os.path.join(base_dir, "frontend"),
    )
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.db, args.frontend)
    print(f"Daily Pi Journal running at http://{args.host}:{args.port} (DB: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Daily Pi Journal...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
