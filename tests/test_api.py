"""Automated API & SQLite tests for Raspberry Notes."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.server import create_server


class RaspberryNotesAPITest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_notes.db")
        frontend_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"
        )
        self.server = create_server("127.0.0.1", 0, self.db_path, frontend_dir)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def _req(self, method: str, path: str, body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        req = Request(url, data=data, headers=hdrs, method=method)
        try:
            with urlopen(req) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw) if raw else {}

    def test_health_and_seeded_notes(self) -> None:
        status, data = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")

        status, data = self._req("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["notes"]), 3)

    def test_crud_note_and_checklist(self) -> None:
        status, created = self._req(
            "POST",
            "/api/notes",
            {
                "title": "Strawberry Shopping",
                "note_type": "checklist",
                "checklist": [
                    {"id": "1", "text": "Fresh strawberries", "done": False},
                    {"id": "2", "text": "Oat milk", "done": True},
                ],
                "category": "Shopping",
                "color": "peach",
                "pattern": "gingham",
                "frame": "ribbon",
                "stickers": ["strawberry", "boba"],
                "pinned": True,
            },
        )
        self.assertEqual(status, 201)
        note = created["note"]
        note_id = note["id"]
        self.assertEqual(note["color"], "peach")
        self.assertEqual(note["pattern"], "gingham")
        self.assertEqual(len(note["checklist"]), 2)

        # Search
        status, found = self._req("GET", "/api/notes?q=strawberries")
        self.assertEqual(status, 200)
        self.assertTrue(any(n["id"] == note_id for n in found["notes"]))

        # Update
        status, updated = self._req(
            "PUT",
            f"/api/notes/{note_id}",
            {"title": "Berry Shopping Updated", "color": "mint"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["note"]["title"], "Berry Shopping Updated")
        self.assertEqual(updated["note"]["color"], "mint")

        # Delete
        status, deleted = self._req("DELETE", f"/api/notes/{note_id}")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

    def test_locked_note_pin_protection(self) -> None:
        status, created = self._req(
            "POST",
            "/api/notes",
            {
                "title": "Secret Diary",
                "content": "Super secret thoughts",
                "category": "Diary",
                "locked": True,
                "pin": "2468",
            },
        )
        self.assertEqual(status, 201)
        note_id = created["note"]["id"]
        self.assertTrue(created["note"]["locked"])
        self.assertEqual(created["note"]["content"], "")

        # Wrong PIN rejected
        status, _ = self._req("POST", f"/api/notes/{note_id}/unlock", {"pin": "0000"})
        self.assertEqual(status, 403)

        # Correct PIN reveals content
        status, unlocked = self._req("POST", f"/api/notes/{note_id}/unlock", {"pin": "2468"})
        self.assertEqual(status, 200)
        self.assertEqual(unlocked["note"]["content"], "Super secret thoughts")

        # Delete without PIN rejected, with PIN succeeds
        status, _ = self._req("DELETE", f"/api/notes/{note_id}")
        self.assertEqual(status, 403)

        status, _ = self._req("DELETE", f"/api/notes/{note_id}", headers={"X-Note-Pin": "2468"})
        self.assertEqual(status, 200)

    def test_settings_theme(self) -> None:
        status, res = self._req("PUT", "/api/settings", {"theme": "matcha"})
        self.assertEqual(status, 200)
        self.assertEqual(res["settings"]["theme"], "matcha")

        status, res = self._req("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(res["settings"]["theme"], "matcha")

    def test_static_frontend_served(self) -> None:
        url = f"http://127.0.0.1:{self.port}/"
        with urlopen(url) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("Raspberry Notes", html)


if __name__ == "__main__":
    unittest.main()
