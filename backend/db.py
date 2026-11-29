"""Lightweight SQLite database layer for Raspberry Notes.

Designed for Raspberry Pi 2: zero external dependencies, WAL journal mode
for SD-card friendliness and concurrent reads, and compact JSON storage.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

VALID_COLORS = {"pink", "yellow", "mint", "lavender", "sky", "peach", "cream"}
VALID_PATTERNS = {"plain", "dots", "lines", "grid", "gingham", "hearts"}
VALID_FRAMES = {"none", "tape", "stitch", "scallop", "ribbon"}
VALID_FONTS = {"rounded", "handwritten", "serif", "mono"}
VALID_BULLETS = {"heart", "star", "flower", "berry", "check"}
VALID_THEMES = {"strawberry", "matcha", "lavender", "peach", "sky", "starry"}
VALID_NOTE_TYPES = {"note", "checklist"}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def hash_pin(pin: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt.encode("utf-8"), 60_000).hex()
    return f"{salt}${digest}"


def verify_pin(pin: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    candidate = hash_pin(pin, salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


class NotesDB:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '',
                    note_type TEXT NOT NULL DEFAULT 'note',
                    checklist TEXT NOT NULL DEFAULT '[]',
                    category TEXT NOT NULL DEFAULT 'Personal',
                    color TEXT NOT NULL DEFAULT 'pink',
                    pattern TEXT NOT NULL DEFAULT 'plain',
                    frame TEXT NOT NULL DEFAULT 'tape',
                    font TEXT NOT NULL DEFAULT 'rounded',
                    bullet_style TEXT NOT NULL DEFAULT 'heart',
                    stickers TEXT NOT NULL DEFAULT '[]',
                    doodle TEXT DEFAULT NULL,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    reminder TEXT DEFAULT NULL,
                    locked INTEGER NOT NULL DEFAULT 0,
                    pin_hash TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_notes_pinned_updated
                    ON notes (pinned DESC, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_notes_category
                    ON notes (category);
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('theme', 'strawberry')"
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('seeded', '0')"
            )

            seeded = conn.execute(
                "SELECT value FROM settings WHERE key = 'seeded'"
            ).fetchone()
            note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
            if seeded and seeded["value"] == "0" and note_count == 0:
                self._seed_welcome_notes(conn)
                conn.execute(
                    "UPDATE settings SET value = '1' WHERE key = 'seeded'"
                )

    def _seed_welcome_notes(self, conn: sqlite3.Connection) -> None:
        now = utc_now_iso()
        samples = [
            (
                "Welcome to Raspberry Notes!",
                "Your super cute, lightweight note board running right on your Raspberry Pi 2!\n\n"
                "Try tapping the + button to make a new memo, pick a pastel paper pattern, "
                "add kawaii stickers, or sketch a tiny doodle!",
                "note",
                "[]",
                "Personal",
                "pink",
                "dots",
                "tape",
                "rounded",
                "heart",
                json.dumps(["raspberry", "sparkle"]),
                None,
                1,
                None,
                0,
                None,
                now,
                now,
            ),
            (
                "Today's Sweet To-Do",
                "",
                "checklist",
                json.dumps(
                    [
                        {"id": "t1", "text": "Brew a cozy cup of tea or boba", "done": True},
                        {"id": "t2", "text": "Decorate my first cute note", "done": False},
                        {"id": "t3", "text": "Try the doodle pad & stickers", "done": False},
                        {"id": "t4", "text": "Bookmark Raspberry Notes on my phone", "done": False},
                    ]
                ),
                "To-Do",
                "mint",
                "lines",
                "stitch",
                "rounded",
                "heart",
                json.dumps(["boba", "star"]),
                None,
                1,
                None,
                0,
                None,
                now,
                now,
            ),
            (
                "Cozy Ideas & Recipes",
                "Strawberry milk recipe:\n- Fresh strawberries mashed with a little sugar\n"
                "- Cold milk + ice cubes\n- Top with cute vibes!\n\n"
                "Tip: You can lock private diary notes with a 4-digit PIN!",
                "note",
                "[]",
                "Ideas",
                "lavender",
                "gingham",
                "ribbon",
                "handwritten",
                "flower",
                json.dumps(["strawberry", "cat"]),
                None,
                0,
                None,
                0,
                None,
                now,
                now,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO notes (
                title, content, note_type, checklist, category, color, pattern,
                frame, font, bullet_style, stickers, doodle, pinned, reminder,
                locked, pin_hash, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            samples,
        )

    @staticmethod
    def _serialize_note(row: sqlite3.Row, reveal_locked: bool = False) -> Dict[str, Any]:
        is_locked = bool(row["locked"])
        hide = is_locked and not reveal_locked

        try:
            checklist = json.loads(row["checklist"]) if not hide else []
        except (ValueError, TypeError):
            checklist = []

        try:
            stickers = json.loads(row["stickers"])
        except (ValueError, TypeError):
            stickers = []

        return {
            "id": row["id"],
            "title": row["title"],
            "content": "" if hide else row["content"],
            "note_type": row["note_type"],
            "checklist": checklist,
            "category": row["category"],
            "color": row["color"],
            "pattern": row["pattern"],
            "frame": row["frame"],
            "font": row["font"],
            "bullet_style": row["bullet_style"],
            "stickers": stickers,
            "doodle": None if hide else row["doodle"],
            "has_doodle": bool(row["doodle"]),
            "pinned": bool(row["pinned"]),
            "reminder": row["reminder"],
            "locked": is_locked,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _sanitize_checklist(items: Any) -> List[Dict[str, Any]]:
        if not isinstance(items, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        for idx, item in enumerate(items[:200]):
            if not isinstance(item, dict):
                continue
            text = str(item.get("text", "")).strip()[:500]
            item_id = str(item.get("id") or f"item-{idx}")[:40]
            done = bool(item.get("done", False))
            cleaned.append({"id": item_id, "text": text, "done": done})
        return cleaned

    @staticmethod
    def _sanitize_stickers(stickers: Any) -> List[str]:
        if not isinstance(stickers, list):
            return []
        return [str(s)[:32] for s in stickers[:8] if isinstance(s, str) and s.strip()]

    def list_notes(
        self,
        category: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM notes WHERE 1=1"
        params: List[Any] = []
        if category and category != "All":
            sql += " AND category = ?"
            params.append(category)
        if query:
            like = f"%{query.strip()}%"
            # Do not leak locked note contents via search; only match title/category for locked notes
            sql += (
                " AND (title LIKE ? OR category LIKE ? "
                "OR (locked = 0 AND (content LIKE ? OR checklist LIKE ?)))"
            )
            params.extend([like, like, like, like])
        sql += " ORDER BY pinned DESC, updated_at DESC, id DESC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._serialize_note(r, reveal_locked=False) for r in rows]

    def get_note(self, note_id: int, reveal_locked: bool = False) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            return None
        return self._serialize_note(row, reveal_locked=reveal_locked)

    def _get_raw_note(self, note_id: int) -> Optional[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()

    def create_note(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        title = str(data.get("title", "")).strip()[:200]
        content = str(data.get("content", ""))[:20_000]
        note_type = data.get("note_type", "note")
        if note_type not in VALID_NOTE_TYPES:
            note_type = "note"
        checklist = self._sanitize_checklist(data.get("checklist", []))
        category = str(data.get("category", "Personal")).strip()[:40] or "Personal"
        color = data.get("color", "pink")
        if color not in VALID_COLORS:
            color = "pink"
        pattern = data.get("pattern", "plain")
        if pattern not in VALID_PATTERNS:
            pattern = "plain"
        frame = data.get("frame", "tape")
        if frame not in VALID_FRAMES:
            frame = "tape"
        font = data.get("font", "rounded")
        if font not in VALID_FONTS:
            font = "rounded"
        bullet_style = data.get("bullet_style", "heart")
        if bullet_style not in VALID_BULLETS:
            bullet_style = "heart"
        stickers = self._sanitize_stickers(data.get("stickers", []))

        doodle = data.get("doodle")
        if isinstance(doodle, str) and doodle.startswith("data:image/png;base64,") and len(doodle) <= 350_000:
            clean_doodle: Optional[str] = doodle
        else:
            clean_doodle = None

        pinned = 1 if data.get("pinned") else 0
        reminder = data.get("reminder")
        clean_reminder = str(reminder).strip()[:40] if reminder else None

        pin = data.get("pin")
        locked = 0
        pin_hash = None
        if data.get("locked") and isinstance(pin, str) and len(pin.strip()) >= 4:
            locked = 1
            pin_hash = hash_pin(pin.strip())

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO notes (
                    title, content, note_type, checklist, category, color, pattern,
                    frame, font, bullet_style, stickers, doodle, pinned, reminder,
                    locked, pin_hash, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    content,
                    note_type,
                    json.dumps(checklist),
                    category,
                    color,
                    pattern,
                    frame,
                    font,
                    bullet_style,
                    json.dumps(stickers),
                    clean_doodle,
                    pinned,
                    clean_reminder,
                    locked,
                    pin_hash,
                    now,
                    now,
                ),
            )
            note_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return self._serialize_note(row, reveal_locked=False)

    def update_note(self, note_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        row = self._get_raw_note(note_id)
        if row is None:
            raise KeyError("Note not found")

        currently_locked = bool(row["locked"])
        provided_pin = str(data.get("current_pin") or data.get("pin") or "").strip()

        # If note is locked, require valid PIN for any edits except simple pin-to-top toggle
        editable_keys = set(data.keys()) - {"pinned", "current_pin", "pin"}
        if currently_locked and editable_keys:
            if not verify_pin(provided_pin, row["pin_hash"]):
                raise PermissionError("Valid PIN required to edit a locked note")

        title = str(data["title"]).strip()[:200] if "title" in data else row["title"]
        content = str(data["content"])[:20_000] if "content" in data else row["content"]
        note_type = data.get("note_type", row["note_type"])
        if note_type not in VALID_NOTE_TYPES:
            note_type = row["note_type"]

        if "checklist" in data:
            checklist_json = json.dumps(self._sanitize_checklist(data["checklist"]))
        else:
            checklist_json = row["checklist"]

        category = (
            (str(data["category"]).strip()[:40] or "Personal")
            if "category" in data
            else row["category"]
        )
        color = data.get("color", row["color"])
        if color not in VALID_COLORS:
            color = row["color"]
        pattern = data.get("pattern", row["pattern"])
        if pattern not in VALID_PATTERNS:
            pattern = row["pattern"]
        frame = data.get("frame", row["frame"])
        if frame not in VALID_FRAMES:
            frame = row["frame"]
        font = data.get("font", row["font"])
        if font not in VALID_FONTS:
            font = row["font"]
        bullet_style = data.get("bullet_style", row["bullet_style"])
        if bullet_style not in VALID_BULLETS:
            bullet_style = row["bullet_style"]

        if "stickers" in data:
            stickers_json = json.dumps(self._sanitize_stickers(data["stickers"]))
        else:
            stickers_json = row["stickers"]

        if "doodle" in data:
            doodle = data["doodle"]
            if (
                isinstance(doodle, str)
                and doodle.startswith("data:image/png;base64,")
                and len(doodle) <= 350_000
            ):
                clean_doodle: Optional[str] = doodle
            else:
                clean_doodle = None
        else:
            clean_doodle = row["doodle"]

        pinned = (1 if data["pinned"] else 0) if "pinned" in data else row["pinned"]
        if "reminder" in data:
            clean_reminder = str(data["reminder"]).strip()[:40] if data["reminder"] else None
        else:
            clean_reminder = row["reminder"]

        locked = row["locked"]
        pin_hash = row["pin_hash"]
        if "locked" in data:
            want_locked = bool(data["locked"])
            if want_locked:
                new_pin = str(data.get("new_pin") or data.get("pin") or "").strip()
                if not currently_locked:
                    if len(new_pin) < 4:
                        raise ValueError("PIN must be at least 4 characters")
                    locked = 1
                    pin_hash = hash_pin(new_pin)
                elif new_pin and len(new_pin) >= 4:
                    locked = 1
                    pin_hash = hash_pin(new_pin)
            else:
                if currently_locked and not verify_pin(provided_pin, row["pin_hash"]):
                    raise PermissionError("Valid PIN required to unlock note")
                locked = 0
                pin_hash = None

        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE notes SET
                    title = ?, content = ?, note_type = ?, checklist = ?,
                    category = ?, color = ?, pattern = ?, frame = ?, font = ?,
                    bullet_style = ?, stickers = ?, doodle = ?, pinned = ?,
                    reminder = ?, locked = ?, pin_hash = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    content,
                    note_type,
                    checklist_json,
                    category,
                    color,
                    pattern,
                    frame,
                    font,
                    bullet_style,
                    stickers_json,
                    clean_doodle,
                    pinned,
                    clean_reminder,
                    locked,
                    pin_hash,
                    now,
                    note_id,
                ),
            )
            updated = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return self._serialize_note(updated, reveal_locked=bool(provided_pin))

    def unlock_note(self, note_id: int, pin: str) -> Dict[str, Any]:
        row = self._get_raw_note(note_id)
        if row is None:
            raise KeyError("Note not found")
        if not row["locked"]:
            return self._serialize_note(row, reveal_locked=True)
        if not verify_pin(pin.strip(), row["pin_hash"]):
            raise PermissionError("Incorrect PIN")
        return self._serialize_note(row, reveal_locked=True)

    def delete_note(self, note_id: int, pin: Optional[str] = None) -> bool:
        row = self._get_raw_note(note_id)
        if row is None:
            return False
        if row["locked"]:
            if not verify_pin((pin or "").strip(), row["pin_hash"]):
                raise PermissionError("Valid PIN required to delete a locked note")
        with self._connect() as conn:
            conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        return True

    def list_categories(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT category, COUNT(*) as count FROM notes GROUP BY category ORDER BY count DESC, category ASC"
            ).fetchall()
        return [{"name": r["category"], "count": r["count"]} for r in rows]

    def get_settings(self) -> Dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings WHERE key != 'seeded'").fetchall()
        result = {r["key"]: r["value"] for r in rows}
        result.setdefault("theme", "strawberry")
        return result

    def update_settings(self, data: Dict[str, Any]) -> Dict[str, str]:
        allowed = {}
        if "theme" in data and data["theme"] in VALID_THEMES:
            allowed["theme"] = data["theme"]
        if "board_title" in data:
            allowed["board_title"] = str(data["board_title"]).strip()[:50] or "Raspberry Notes"

        if allowed:
            with self._connect() as conn:
                for key, val in allowed.items():
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, val),
                    )
        return self.get_settings()
