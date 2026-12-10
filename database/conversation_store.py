"""Conversation state persistence store (SQLite locally, PostgreSQL-ready interface)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from schemas.issue_schema import ConversationState


class ConversationStore:
    """Stores and retrieves isolated ConversationState records keyed by (user_id, conversation_id)."""

    def __init__(self, database_url: str = "sqlite:///./data/conversations.db") -> None:
        self.database_url = database_url
        if database_url.startswith("sqlite:///"):
            db_path = Path(database_url.removeprefix("sqlite:///"))
        else:
            db_path = Path("./data/conversations.db")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def ping(self) -> bool:
        """Verify database readiness."""
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def cleanup_expired(self, ttl_hours: int = 72) -> int:
        """Delete stale conversation records older than ttl_hours."""
        if ttl_hours <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=ttl_hours)).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations WHERE updated_at < ?", (cutoff,))
            conn.commit()
            return cur.rowcount or 0

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    user_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, conversation_id)
                )
                """
            )
            conn.commit()

    def load(self, user_id: str, conversation_id: str) -> ConversationState | None:
        """Load conversation state strictly scoped to (user_id, conversation_id)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM conversations WHERE user_id = ? AND conversation_id = ?",
                (user_id, conversation_id),
            ).fetchone()
        if not row:
            return None
        return ConversationState.model_validate_json(row[0])

    def save(self, state: ConversationState) -> None:
        """Persist conversation state (bounding retained history to last 40 turns)."""
        if len(state.history) > 40:
            state.history = state.history[-40:]
        payload = state.model_dump_json()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (user_id, conversation_id, state_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, conversation_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (
                    state.user_id,
                    state.conversation_id,
                    payload,  
                    state.updated_at.isoformat(),
                ),
            )
            conn.commit()

    def delete(self, user_id: str, conversation_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM conversations WHERE user_id = ? AND conversation_id = ?",
                (user_id, conversation_id),
            )
            conn.commit()
