"""What an agent noticed on its own — notes posted by its autonomous heartbeat."""

from __future__ import annotations

from typing import Any, Optional

from .db import _db_lock, _row, _rows, get_db
from .live_events import nanoid

MAX_TITLE = 200
MAX_DETAIL = 4000


def add_note(agent_id: str, session_id: Optional[str], title: str, detail: str = "") -> dict[str, Any]:
    note_id = nanoid(12)
    clean_title = (title or "").strip()[:MAX_TITLE]
    clean_detail = (detail or "").strip()[:MAX_DETAIL]
    with _db_lock:
        d = get_db()
        d.execute(
            "INSERT INTO activity (id, agent_id, session_id, title, detail) VALUES (?, ?, ?, ?, ?)",
            (note_id, agent_id, session_id, clean_title, clean_detail),
        )
        row = _row(d.execute("SELECT * FROM activity WHERE id = ?", (note_id,)))
    assert row is not None
    return row


def list_notes(agent_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with _db_lock:
        return _rows(
            get_db().execute(
                "SELECT * FROM activity WHERE agent_id = ? ORDER BY at DESC, rowid DESC LIMIT ?",
                (agent_id, limit),
            )
        )


def unread_notes(agent_id: str) -> int:
    with _db_lock:
        row = get_db().execute(
            "SELECT count(*) FROM activity WHERE agent_id = ? AND read_at IS NULL",
            (agent_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def count_notes(agent_id: str) -> int:
    with _db_lock:
        row = get_db().execute(
            "SELECT count(*) FROM activity WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def mark_notes_read(agent_id: str) -> None:
    with _db_lock:
        get_db().execute(
            "UPDATE activity SET read_at = datetime('now') WHERE agent_id = ? AND read_at IS NULL",
            (agent_id,),
        )


def mark_note_read(agent_id: str, note_id: str) -> bool:
    with _db_lock:
        d = get_db()
        exists = d.execute(
            "SELECT 1 FROM activity WHERE agent_id = ? AND id = ?",
            (agent_id, note_id),
        ).fetchone()
        if not exists:
            return False
        d.execute(
            "UPDATE activity SET read_at = datetime('now') WHERE agent_id = ? AND id = ? AND read_at IS NULL",
            (agent_id, note_id),
        )
        return True


def delete_note(agent_id: str, note_id: str) -> bool:
    with _db_lock:
        cur = get_db().execute(
            "DELETE FROM activity WHERE agent_id = ? AND id = ?",
            (agent_id, note_id),
        )
        return cur.rowcount > 0


def delete_notes_of(agent_id: str) -> None:
    with _db_lock:
        get_db().execute("DELETE FROM activity WHERE agent_id = ?", (agent_id,))
