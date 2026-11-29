"""Automated API & SQLite tests for Daily Pi Journal."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.server import create_server


class DailyPiJournalAPITest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_journal.db")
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

    def _req(self, method: str, path: str, body=None, headers=None, expect_json: bool = True):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        req = Request(url, data=data, headers=hdrs, method=method)
        try:
            with urlopen(req) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if (expect_json and raw) else raw)
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, (json.loads(raw) if (expect_json and raw) else raw)

    def test_health_and_seeded_questions_and_entry(self) -> None:
        status, data = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["app"], "Daily Pi Journal")

        status, entries = self._req("GET", "/api/entries")
        self.assertEqual(status, 200)
        self.assertEqual(len(entries["entries"]), 1)

        status, qs = self._req("GET", "/api/questions")
        self.assertEqual(status, 200)
        self.assertEqual(len(qs["questions"]), 6)
        self.assertEqual(qs["questions"][0]["prompt"], "What did I do today?")

    def test_deep_entry_crud_search_dates_random_and_export(self) -> None:
        status, created = self._req(
            "POST",
            "/api/entries",
            {
                "entry_date": "2026-11-29",
                "title": "A Quiet Breakthrough",
                "mood": "reflective",
                "fulfillment": 5,
                "responses": {
                    "did_today": "Built my Raspberry Pi journal and took a long walk.",
                    "learned_today": "Simplicity makes daily habits stick.",
                    "grew_today": "Stayed patient when debugging a tricky detail.",
                },
                "deep_prompt": "When did I feel most like myself today?",
                "deep_answer": "While walking slowly in the cool evening air.",
                "freewrite": "Grateful for steady momentum.",
                "tags": ["growth", "evening"],
            },
        )
        self.assertEqual(status, 201)
        entry = created["entry"]
        entry_id = entry["id"]
        self.assertEqual(entry["mood"], "reflective")
        self.assertEqual(entry["fulfillment"], 5)
        self.assertEqual(entry["answered_count"], 4)

        # Fetch by date
        status, by_date = self._req("GET", "/api/entries/date/2026-11-29")
        self.assertEqual(status, 200)
        self.assertEqual(by_date["entry"]["id"], entry_id)

        # Date range query for week strip
        status, dates_resp = self._req(
            "GET", "/api/entries/dates?start=2026-11-23&end=2026-11-29"
        )
        self.assertEqual(status, 200)
        self.assertIn("2026-11-29", dates_resp["dates"])

        # Search inside responses & mood filter
        status, found = self._req("GET", "/api/entries?mood=reflective&q=Simplicity")
        self.assertEqual(status, 200)
        self.assertTrue(any(e["id"] == entry_id for e in found["entries"]))

        # Random memory
        status, mem = self._req("GET", "/api/entries/random?exclude=2026-11-29")
        self.assertEqual(status, 200)
        self.assertNotEqual(mem["entry"]["entry_date"], "2026-11-29")

        # Update
        status, updated = self._req(
            "PUT",
            f"/api/entries/{entry_id}",
            {"title": "A Quiet Breakthrough (Edited)", "fulfillment": 4},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["entry"]["title"], "A Quiet Breakthrough (Edited)")
        self.assertEqual(updated["entry"]["fulfillment"], 4)

        # Export markdown includes question prompt & answer
        status, md = self._req("GET", "/api/export/markdown", expect_json=False)
        self.assertEqual(status, 200)
        self.assertIn("What did I learn today?", md)
        self.assertIn("Simplicity makes daily habits stick.", md)

        # Delete
        status, deleted = self._req("DELETE", f"/api/entries/{entry_id}")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

    def test_locked_entry_pin_protection(self) -> None:
        status, created = self._req(
            "POST",
            "/api/entries",
            {
                "entry_date": "2026-11-20",
                "title": "Private Page",
                "responses": {"did_today": "Secret story"},
                "freewrite": "Only for my eyes",
                "mood": "weary",
                "locked": True,
                "pin": "4321",
            },
        )
        self.assertEqual(status, 201)
        entry_id = created["entry"]["id"]
        self.assertTrue(created["entry"]["locked"])
        self.assertEqual(created["entry"]["responses"], {})
        self.assertEqual(created["entry"]["freewrite"], "")

        # Wrong PIN rejected
        status, _ = self._req("POST", f"/api/entries/{entry_id}/unlock", {"pin": "0000"})
        self.assertEqual(status, 403)

        # Correct PIN reveals answers
        status, unlocked = self._req("POST", f"/api/entries/{entry_id}/unlock", {"pin": "4321"})
        self.assertEqual(status, 200)
        self.assertEqual(unlocked["entry"]["responses"]["did_today"], "Secret story")
        self.assertEqual(unlocked["entry"]["freewrite"], "Only for my eyes")

        # Delete without PIN rejected, with PIN succeeds
        status, _ = self._req("DELETE", f"/api/entries/{entry_id}")
        self.assertEqual(status, 403)
        status, deleted = self._req(
            "DELETE", f"/api/entries/{entry_id}", headers={"X-Entry-Pin": "4321"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

    def test_custom_questions_and_stats_and_settings(self) -> None:
        status, created = self._req(
            "POST",
            "/api/questions",
            {"prompt": "What gave me energy today?", "hint": "People, projects, or rest."},
        )
        self.assertEqual(status, 201)
        q_id = created["question"]["id"]
        self.assertTrue(created["question"]["active"])

        # Pause and flip tone
        status, updated = self._req(
            "PUT", f"/api/questions/{q_id}", {"active": False, "tone": "sage"}
        )
        self.assertEqual(status, 200)
        self.assertFalse(updated["question"]["active"])
        self.assertEqual(updated["question"]["tone"], "sage")

        # Delete custom question
        status, deleted = self._req("DELETE", f"/api/questions/{q_id}")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

        # Stats & settings
        status, stats = self._req("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertIn("avg_fulfillment", stats["stats"])

        status, settings = self._req("PUT", "/api/settings", {"theme": "moss"})
        self.assertEqual(status, 200)
        self.assertEqual(settings["settings"]["theme"], "moss")

    def test_static_frontend_served(self) -> None:
        status, html = self._req("GET", "/", expect_json=False)
        self.assertEqual(status, 200)
        self.assertIn("Daily Pi Journal", html)


if __name__ == "__main__":
    unittest.main()
