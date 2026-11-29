"""Lightweight SQLite database layer for Daily Pi Journal.

Designed for Raspberry Pi 2: zero external dependencies, WAL journal mode
for SD-card friendliness and concurrent reads, and structured JSON storage
for deep daily reflection questions.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

VALID_MOODS = {"grounded", "grateful", "reflective", "stretched", "hopeful", "weary"}
VALID_TONES = {"linen", "sage"}
VALID_THEMES = {"banyan", "clay", "mist", "moss"}

DEFAULT_QUESTIONS = [
    (
        "did_today",
        "What did I do today?",
        "Trace the rhythm of your day — key moments, conversations, and where your time went.",
        "linen",
        0,
    ),
    (
        "learned_today",
        "What did I learn today?",
        "A new idea, skill, observation, or quiet truth you noticed today.",
        "sage",
        1,
    ),
    (
        "grew_today",
        "How did I grow today?",
        "Where were you courageous, patient, accountable, or a little wiser than yesterday?",
        "sage",
        2,
    ),
    (
        "challenged_today",
        "What challenged me or felt heavy?",
        "Unpack any friction, mistakes, or difficult emotions with honesty and kindness.",
        "linen",
        3,
    ),
    (
        "grateful_today",
        "What am I grateful for today?",
        "Small comforts, people, or quiet wins worth holding onto.",
        "linen",
        4,
    ),
    (
        "carry_tomorrow",
        "What will I carry into tomorrow?",
        "One clear intention, boundary, or focus for the day ahead.",
        "sage",
        5,
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def today_iso() -> str:
    return date.today().isoformat()


def hash_pin(pin: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", pin.encode("utf-8"), salt.encode("utf-8"), 60_000
    ).hex()
    return f"{salt}${digest}"


def verify_pin(pin: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    candidate = hash_pin(pin, salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


def _normalize_date(value: Optional[str]) -> str:
    if not value:
        return today_iso()
    cleaned = str(value).strip()[:10]
    try:
        parsed = date.fromisoformat(cleaned)
        return parsed.isoformat()
    except ValueError as exc:
        raise ValueError("entry_date must be YYYY-MM-DD") from exc


def _count_words_from_entry(
    title: str,
    responses: Dict[str, str],
    deep_answer: str,
    freewrite: str,
) -> int:
    parts = [title, deep_answer, freewrite, *responses.values()]
    return sum(len(p.split()) for p in parts if p)


class JournalDB:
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
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_date TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT '',
                    mood TEXT NOT NULL DEFAULT 'grounded',
                    fulfillment INTEGER NOT NULL DEFAULT 3,
                    responses TEXT NOT NULL DEFAULT '{}',
                    deep_prompt TEXT NOT NULL DEFAULT '',
                    deep_answer TEXT NOT NULL DEFAULT '',
                    freewrite TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '[]',
                    word_count INTEGER NOT NULL DEFAULT 0,
                    locked INTEGER NOT NULL DEFAULT 0,
                    pin_hash TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    q_key TEXT NOT NULL UNIQUE,
                    prompt TEXT NOT NULL,
                    hint TEXT NOT NULL DEFAULT '',
                    tone TEXT NOT NULL DEFAULT 'linen',
                    active INTEGER NOT NULL DEFAULT 1,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_entries_date
                    ON entries (entry_date DESC);
                CREATE INDEX IF NOT EXISTS idx_entries_mood
                    ON entries (mood);
                CREATE INDEX IF NOT EXISTS idx_questions_order
                    ON questions (sort_order ASC, id ASC);
                """
            )
            # Migrate smoothly if an older schema existed in data/journal.db
            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(entries)").fetchall()
            }
            migrations = [
                ("fulfillment", "INTEGER NOT NULL DEFAULT 3"),
                ("responses", "TEXT NOT NULL DEFAULT '{}'"),
                ("deep_prompt", "TEXT NOT NULL DEFAULT ''"),
                ("deep_answer", "TEXT NOT NULL DEFAULT ''"),
                ("freewrite", "TEXT NOT NULL DEFAULT ''"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE entries ADD COLUMN {col_name} {col_def}")

            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('theme', 'banyan')"
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('journal_title', 'Daily Pi Journal')"
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('seeded_v2', '0')"
            )

            q_count = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            if q_count == 0:
                now = utc_now_iso()
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO questions (q_key, prompt, hint, tone, active, sort_order, created_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    [(k, p, h, t, o, now) for k, p, h, t, o in DEFAULT_QUESTIONS],
                )

            seeded = conn.execute(
                "SELECT value FROM settings WHERE key = 'seeded_v2'"
            ).fetchone()
            entry_count = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            if seeded and seeded["value"] == "0" and entry_count == 0:
                self._seed_welcome_entry(conn)
                conn.execute(
                    "UPDATE settings SET value = '1' WHERE key = 'seeded_v2'"
                )

    def _seed_welcome_entry(self, conn: sqlite3.Connection) -> None:
        now = utc_now_iso()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        responses = {
            "did_today": "Set up Daily Pi Journal on my Raspberry Pi to create a quiet, distraction-free home for daily reflection.",
            "learned_today": "Slowing down for even five minutes at the end of the day makes it much easier to notice what actually mattered.",
            "grew_today": "Chose intention over autopilot and made space for honest self-check-ins.",
            "challenged_today": "Keeping the habit simple enough that I will actually return to it every day.",
            "grateful_today": "A calm space to think clearly, warm light, and steady progress.",
            "carry_tomorrow": "Stay curious, be patient with my pace, and write honestly without overthinking.",
        }
        deep_prompt = "When did I feel most like myself today?"
        deep_answer = "During the quiet moments when I paused to reflect instead of rushing to the next task."
        freewrite = "Welcome to Daily Pi Journal. Each day knows today's date automatically and auto-saves as you write."
        title = "Starting My Daily Reflection Practice"
        wc = _count_words_from_entry(title, responses, deep_answer, freewrite)

        conn.execute(
            """
            INSERT INTO entries (
                entry_date, title, mood, fulfillment, responses, deep_prompt,
                deep_answer, freewrite, tags, word_count, locked, pin_hash,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)
            """,
            (
                yesterday,
                title,
                "grounded",
                4,
                json.dumps(responses),
                deep_prompt,
                deep_answer,
                freewrite,
                json.dumps(["mindfulness", "first-page"]),
                wc,
                now,
                now,
            ),
        )

    @staticmethod
    def _sanitize_responses(raw: Any) -> Dict[str, str]:
        if not isinstance(raw, dict):
            return {}
        cleaned: Dict[str, str] = {}
        for k, v in list(raw.items())[:30]:
            key = str(k).strip()[:64]
            if not key:
                continue
            cleaned[key] = str(v or "")[:10_000]
        return cleaned

    @staticmethod
    def _sanitize_tags(items: Any) -> List[str]:
        if not isinstance(items, list):
            return []
        cleaned: List[str] = []
        for item in items[:10]:
            if isinstance(item, str):
                tag = item.strip()[:32]
                if tag:
                    cleaned.append(tag)
        return cleaned

    @staticmethod
    def _serialize_entry(row: sqlite3.Row, reveal_locked: bool = False) -> Dict[str, Any]:
        is_locked = bool(row["locked"])
        hide = is_locked and not reveal_locked

        try:
            responses = json.loads(row["responses"]) if not hide else {}
            if not isinstance(responses, dict):
                responses = {}
        except (ValueError, TypeError):
            responses = {}

        try:
            tags = json.loads(row["tags"])
            if not isinstance(tags, list):
                tags = []
        except (ValueError, TypeError):
            tags = []

        answered_count = sum(1 for v in responses.values() if isinstance(v, str) and v.strip())
        if not hide and row["deep_answer"].strip():
            answered_count += 1

        return {
            "id": row["id"],
            "entry_date": row["entry_date"],
            "title": row["title"],
            "mood": row["mood"],
            "fulfillment": row["fulfillment"],
            "responses": responses,
            "deep_prompt": row["deep_prompt"],
            "deep_answer": "" if hide else row["deep_answer"],
            "freewrite": "" if hide else row["freewrite"],
            "tags": tags,
            "word_count": row["word_count"],
            "answered_count": answered_count,
            "locked": is_locked,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _serialize_question(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "q_key": row["q_key"],
            "prompt": row["prompt"],
            "hint": row["hint"],
            "tone": row["tone"],
            "active": bool(row["active"]),
            "sort_order": row["sort_order"],
            "created_at": row["created_at"],
        }

    # --- Journal Entries ---

    def list_entries(
        self,
        mood: Optional[str] = None,
        month: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM entries WHERE 1=1"
        params: List[Any] = []
        if mood and mood != "all" and mood in VALID_MOODS:
            sql += " AND mood = ?"
            params.append(mood)
        if month and len(month.strip()) == 7:
            sql += " AND entry_date LIKE ?"
            params.append(f"{month.strip()}%")
        if query and query.strip():
            like = f"%{query.strip()}%"
            sql += (
                " AND (title LIKE ? OR entry_date LIKE ? OR tags LIKE ? "
                "OR (locked = 0 AND (responses LIKE ? OR deep_prompt LIKE ? OR deep_answer LIKE ? OR freewrite LIKE ?)))"
            )
            params.extend([like, like, like, like, like, like, like])
        sql += " ORDER BY entry_date DESC, id DESC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._serialize_entry(r, reveal_locked=False) for r in rows]

    def list_entry_dates(self, start_date: Optional[str] = None, end_date: Optional[str] = None) -> List[str]:
        sql = "SELECT entry_date FROM entries WHERE 1=1"
        params: List[Any] = []
        if start_date:
            sql += " AND entry_date >= ?"
            params.append(_normalize_date(start_date))
        if end_date:
            sql += " AND entry_date <= ?"
            params.append(_normalize_date(end_date))
        sql += " ORDER BY entry_date DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [r["entry_date"] for r in rows]

    def get_entry(self, entry_id: int, reveal_locked: bool = False) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return None
        return self._serialize_entry(row, reveal_locked=reveal_locked)

    def get_entry_by_date(self, entry_date: str, reveal_locked: bool = False) -> Optional[Dict[str, Any]]:
        norm_date = _normalize_date(entry_date)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM entries WHERE entry_date = ?", (norm_date,)
            ).fetchone()
        if row is None:
            return None
        return self._serialize_entry(row, reveal_locked=reveal_locked)

    def get_random_entry(self, exclude_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        sql = "SELECT * FROM entries WHERE locked = 0"
        params: List[Any] = []
        if exclude_date:
            sql += " AND entry_date != ?"
            params.append(_normalize_date(exclude_date))
        sql += " ORDER BY RANDOM() LIMIT 1"
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        if row is None:
            return None
        return self._serialize_entry(row, reveal_locked=False)

    def _get_raw_entry(self, entry_id: int) -> Optional[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()

    def create_or_upsert_entry(self, data: Dict[str, Any]) -> Dict[str, Any]:
        entry_date = _normalize_date(data.get("entry_date"))
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM entries WHERE entry_date = ?", (entry_date,)
            ).fetchone()
        if existing is not None:
            return self.update_entry(existing["id"], data)

        now = utc_now_iso()
        title = str(data.get("title", "")).strip()[:200]
        mood = data.get("mood", "grounded")
        if mood not in VALID_MOODS:
            mood = "grounded"
        try:
            fulfillment = max(1, min(5, int(data.get("fulfillment", 3))))
        except (ValueError, TypeError):
            fulfillment = 3

        responses = self._sanitize_responses(data.get("responses", {}))
        deep_prompt = str(data.get("deep_prompt", "")).strip()[:280]
        deep_answer = str(data.get("deep_answer", ""))[:10_000]
        freewrite = str(data.get("freewrite", ""))[:30_000]
        tags = self._sanitize_tags(data.get("tags", []))
        word_count = _count_words_from_entry(title, responses, deep_answer, freewrite)

        pin = data.get("pin")
        locked = 0
        pin_hash = None
        if data.get("locked") and isinstance(pin, str) and len(pin.strip()) >= 4:
            locked = 1
            pin_hash = hash_pin(pin.strip())

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO entries (
                    entry_date, title, mood, fulfillment, responses, deep_prompt,
                    deep_answer, freewrite, tags, word_count, locked, pin_hash,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_date,
                    title,
                    mood,
                    fulfillment,
                    json.dumps(responses),
                    deep_prompt,
                    deep_answer,
                    freewrite,
                    json.dumps(tags),
                    word_count,
                    locked,
                    pin_hash,
                    now,
                    now,
                ),
            )
            entry_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return self._serialize_entry(row, reveal_locked=False)

    def update_entry(self, entry_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        row = self._get_raw_entry(entry_id)
        if row is None:
            raise KeyError("Journal entry not found")

        currently_locked = bool(row["locked"])
        provided_pin = str(data.get("current_pin") or data.get("pin") or "").strip()

        if currently_locked:
            if not verify_pin(provided_pin, row["pin_hash"]):
                raise PermissionError("Valid PIN required to edit a locked journal entry")

        entry_date = (
            _normalize_date(data["entry_date"]) if "entry_date" in data else row["entry_date"]
        )
        title = str(data["title"]).strip()[:200] if "title" in data else row["title"]
        mood = data.get("mood", row["mood"])
        if mood not in VALID_MOODS:
            mood = row["mood"]

        if "fulfillment" in data:
            try:
                fulfillment = max(1, min(5, int(data["fulfillment"])))
            except (ValueError, TypeError):
                fulfillment = row["fulfillment"]
        else:
            fulfillment = row["fulfillment"]

        if "responses" in data:
            responses = self._sanitize_responses(data["responses"])
            responses_json = json.dumps(responses)
        else:
            responses_json = row["responses"]
            try:
                responses = json.loads(responses_json)
            except (ValueError, TypeError):
                responses = {}

        deep_prompt = (
            str(data["deep_prompt"]).strip()[:280]
            if "deep_prompt" in data
            else row["deep_prompt"]
        )
        deep_answer = (
            str(data["deep_answer"])[:10_000]
            if "deep_answer" in data
            else row["deep_answer"]
        )
        freewrite = (
            str(data["freewrite"])[:30_000] if "freewrite" in data else row["freewrite"]
        )

        if "tags" in data:
            tags_json = json.dumps(self._sanitize_tags(data["tags"]))
        else:
            tags_json = row["tags"]

        word_count = _count_words_from_entry(title, responses, deep_answer, freewrite)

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
                    raise PermissionError("Valid PIN required to unlock entry")
                locked = 0
                pin_hash = None

        now = utc_now_iso()
        with self._connect() as conn:
            try:
                conn.execute(
                    """
                    UPDATE entries SET
                        entry_date = ?, title = ?, mood = ?, fulfillment = ?,
                        responses = ?, deep_prompt = ?, deep_answer = ?, freewrite = ?,
                        tags = ?, word_count = ?, locked = ?, pin_hash = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        entry_date,
                        title,
                        mood,
                        fulfillment,
                        responses_json,
                        deep_prompt,
                        deep_answer,
                        freewrite,
                        tags_json,
                        word_count,
                        locked,
                        pin_hash,
                        now,
                        entry_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("An entry already exists for that date") from exc
            updated = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return self._serialize_entry(updated, reveal_locked=bool(provided_pin) or not bool(locked))

    def unlock_entry(self, entry_id: int, pin: str) -> Dict[str, Any]:
        row = self._get_raw_entry(entry_id)
        if row is None:
            raise KeyError("Journal entry not found")
        if not row["locked"]:
            return self._serialize_entry(row, reveal_locked=True)
        if not verify_pin(pin.strip(), row["pin_hash"]):
            raise PermissionError("Incorrect PIN")
        return self._serialize_entry(row, reveal_locked=True)

    def delete_entry(self, entry_id: int, pin: Optional[str] = None) -> bool:
        row = self._get_raw_entry(entry_id)
        if row is None:
            return False
        if row["locked"]:
            if not verify_pin((pin or "").strip(), row["pin_hash"]):
                raise PermissionError("Valid PIN required to delete a locked entry")
        with self._connect() as conn:
            conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        return True

    # --- Customizable Deep Daily Questions ---

    def list_questions(self, active_only: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM questions"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY sort_order ASC, id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._serialize_question(r) for r in rows]

    def create_question(self, data: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(data.get("prompt", "")).strip()[:200]
        if not prompt:
            raise ValueError("Question prompt cannot be empty")
        hint = str(data.get("hint", "")).strip()[:240]
        tone = data.get("tone")

        with self._connect() as conn:
            count_row = conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(sort_order), -1) FROM questions"
            ).fetchone()
            count = count_row[0]
            next_order = count_row[1] + 1
            if tone not in VALID_TONES:
                row_idx, col_idx = divmod(count, 2)
                tone = "linen" if (row_idx + col_idx) % 2 == 0 else "sage"
            q_key = f"q_{secrets.token_hex(4)}"
            now = utc_now_iso()
            cursor = conn.execute(
                """
                INSERT INTO questions (q_key, prompt, hint, tone, active, sort_order, created_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (q_key, prompt, hint, tone, next_order, now),
            )
            row = conn.execute(
                "SELECT * FROM questions WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        return self._serialize_question(row)

    def update_question(self, question_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
            if row is None:
                raise KeyError("Question not found")
            prompt = str(data["prompt"]).strip()[:200] if "prompt" in data else row["prompt"]
            if not prompt:
                raise ValueError("Question prompt cannot be empty")
            hint = str(data["hint"]).strip()[:240] if "hint" in data else row["hint"]
            tone = data.get("tone", row["tone"])
            if tone not in VALID_TONES:
                tone = row["tone"]
            active = (1 if data["active"] else 0) if "active" in data else row["active"]
            sort_order = int(data["sort_order"]) if "sort_order" in data else row["sort_order"]
            conn.execute(
                """
                UPDATE questions SET prompt = ?, hint = ?, tone = ?, active = ?, sort_order = ?
                WHERE id = ?
                """,
                (prompt, hint, tone, active, sort_order, question_id),
            )
            updated = conn.execute(
                "SELECT * FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
        return self._serialize_question(updated)

    def delete_question(self, question_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        return cur.rowcount > 0

    # --- Stats & Export ---

    def get_stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            dates = [
                r["entry_date"]
                for r in conn.execute("SELECT entry_date FROM entries ORDER BY entry_date DESC").fetchall()
            ]
            totals = conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(word_count), 0) AS words, "
                "COALESCE(AVG(fulfillment), 0) AS avg_fulfillment FROM entries"
            ).fetchone()
            mood_rows = conn.execute(
                "SELECT mood, COUNT(*) AS cnt FROM entries GROUP BY mood"
            ).fetchall()

        date_set = set(dates)
        today = date.today()
        streak = 0
        cursor_day = today if today.isoformat() in date_set else today - timedelta(days=1)
        while cursor_day.isoformat() in date_set:
            streak += 1
            cursor_day -= timedelta(days=1)

        return {
            "total_entries": totals["cnt"],
            "total_words": totals["words"],
            "avg_fulfillment": round(float(totals["avg_fulfillment"]), 1),
            "current_streak": streak,
            "has_today_entry": today.isoformat() in date_set,
            "mood_counts": {r["mood"]: r["cnt"] for r in mood_rows},
        }

    def export_markdown(self) -> str:
        with self._connect() as conn:
            entries = conn.execute(
                "SELECT * FROM entries ORDER BY entry_date DESC"
            ).fetchall()
            q_rows = conn.execute("SELECT q_key, prompt FROM questions").fetchall()
        prompt_map = {r["q_key"]: r["prompt"] for r in q_rows}

        lines: List[str] = ["# Daily Pi Journal", ""]
        for row in entries:
            heading = row["title"] or row["entry_date"]
            lines.append(f"## {row['entry_date']} — {heading}")
            lines.append(f"*Mood: {row['mood']} · Fulfillment: {row['fulfillment']}/5*")
            lines.append("")
            if row["locked"]:
                lines.append("_Locked private entry (redacted in export)._")
                lines.append("")
                continue
            try:
                responses = json.loads(row["responses"])
            except (ValueError, TypeError):
                responses = {}
            if isinstance(responses, dict):
                for q_key, answer in responses.items():
                    if isinstance(answer, str) and answer.strip():
                        q_label = prompt_map.get(q_key, q_key.replace("_", " ").title())
                        lines.append(f"**{q_label}**")
                        lines.append(answer.strip())
                        lines.append("")
            if row["deep_answer"].strip():
                lines.append(f"**{row['deep_prompt'] or 'Deep Question'}**")
                lines.append(row["deep_answer"].strip())
                lines.append("")
            if row["freewrite"].strip():
                lines.append("**Open Reflection**")
                lines.append(row["freewrite"].strip())
                lines.append("")
        return "\n".join(lines).strip() + "\n"

    # --- Settings ---

    def get_settings(self) -> Dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT key, value FROM settings WHERE key NOT LIKE 'seeded%'"
            ).fetchall()
        result = {r["key"]: r["value"] for r in rows}
        result.setdefault("theme", "banyan")
        result.setdefault("journal_title", "Daily Pi Journal")
        return result

    def update_settings(self, data: Dict[str, Any]) -> Dict[str, str]:
        allowed: Dict[str, str] = {}
        if "theme" in data and data["theme"] in VALID_THEMES:
            allowed["theme"] = data["theme"]
        if "journal_title" in data:
            allowed["journal_title"] = (
                str(data["journal_title"]).strip()[:60] or "Daily Pi Journal"
            )

        if allowed:
            with self._connect() as conn:
                for key, val in allowed.items():
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, val),
                    )
        return self.get_settings()
