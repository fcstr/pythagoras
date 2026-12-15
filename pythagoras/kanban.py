"""Shared Kanban task boards for humans, orchestrators, and subagent swarms.

Persisted in SQLite (`portal.db`) with short readable IDs (`b-xxxx`, `col-xxxx`,
`c-xxxx`), per-card activity trails (capped at 50 entries), session-to-board
tracking, and thread-safe live change notifications for SSE subscribers.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

from .db import _db_lock, _row, _rows, get_db, get_session

DEFAULT_COLUMNS = ("To do", "In progress", "Done")
VALID_PRIORITIES = ("", "low", "medium", "high", "urgent")
ACTIVITY_KEPT = 50
_ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

KANBAN_TOOL_NAMES = (
    "kanban_boards",
    "kanban_board",
    "kanban_create_board",
    "kanban_add_column",
    "kanban_add_card",
    "kanban_update_card",
    "kanban_move_card",
    "kanban_archive_card",
)


class KanbanError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- live pub-sub for SSE subscribers ---

_listeners_lock = threading.Lock()
_listeners: set[Callable[[dict[str, Any]], None]] = set()


def subscribe_kanban(cb: Callable[[dict[str, Any]], None]) -> None:
    with _listeners_lock:
        _listeners.add(cb)


def unsubscribe_kanban(cb: Callable[[dict[str, Any]], None]) -> None:
    with _listeners_lock:
        _listeners.discard(cb)


def _notify(payload: dict[str, Any]) -> None:
    with _listeners_lock:
        cbs = list(_listeners)
    for cb in cbs:
        try:
            cb(payload)
        except Exception:
            pass


# --- helpers & validation ---

def _now_ms() -> int:
    return int(time.time() * 1000)


def _short_id(prefix: str, existing: set[str]) -> str:
    for length in (4, 5, 6):
        for _ in range(32):
            candidate = f"{prefix}-{''.join(secrets.choice(_ID_ALPHABET) for _ in range(length))}"
            if candidate not in existing:
                return candidate
    return f"{prefix}-{secrets.token_hex(4)}"


def _clean_text(value: Any, field: str, *, max_len: int, required: bool = False) -> str:
    if value is None:
        if required:
            raise KanbanError(f"{field} is required", 400)
        return ""
    if not isinstance(value, str):
        raise KanbanError(f"{field} must be text", 400)
    cleaned = value.strip()
    if required and not cleaned:
        raise KanbanError(f"{field} cannot be empty", 400)
    if len(cleaned) > max_len:
        raise KanbanError(f"{field} is too long (max {max_len} characters)", 400)
    return cleaned


def _clean_description(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise KanbanError("description must be text", 400)
    if len(value) > 20_000:
        raise KanbanError("description is too long (max 20000 characters)", 400)
    return value


def _clean_labels(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple)):
        raw = []
        for item in value:
            if not isinstance(item, str):
                raise KanbanError("labels must be an array of strings", 400)
            raw.append(item.strip())
    else:
        raise KanbanError("labels must be an array of strings", 400)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not item:
            continue
        if len(item) > 40:
            raise KanbanError(f'label "{item[:20]}..." is too long (max 40 characters)', 400)
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    if len(out) > 20:
        raise KanbanError("too many labels (max 20)", 400)
    return out


def _clean_priority(value: Any) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise KanbanError("priority must be low, medium, high, urgent, or empty", 400)
    norm = value.strip().lower()
    if norm not in VALID_PRIORITIES:
        raise KanbanError(
            f'Invalid priority "{value}". Use low, medium, high, urgent, or empty.',
            400,
        )
    return norm


def _clean_due(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise KanbanError("due must be YYYY-MM-DD", 400)
    s = value.strip()
    if not s:
        return None
    try:
        parsed = datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise KanbanError(f'Invalid due date "{s}" — expected YYYY-MM-DD', 400)
    return parsed.strftime("%Y-%m-%d")


def _clean_position(value: Any, *, one_based: bool = False) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise KanbanError("position must be an integer", 400)
    if one_based:
        if value < 1:
            raise KanbanError("position must be a whole number starting from 1", 400)
        return value - 1
    if value < 0:
        raise KanbanError("position cannot be negative", 400)
    return value


def _actor_person() -> dict[str, Any]:
    return {"kind": "person"}


def _actor_agent(session_id: str) -> dict[str, Any]:
    sess = get_session(session_id)
    title = (sess or {}).get("title") or session_id
    chat: dict[str, Any] = {"id": session_id, "title": title}
    if sess and sess.get("agent_id"):
        chat["agentId"] = sess["agent_id"]
    return {"kind": "agent", "chat": chat}


def _append_activity(entries: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    updated = [*entries, entry]
    if len(updated) > ACTIVITY_KEPT:
        updated = updated[-ACTIVITY_KEPT:]
    return updated


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _card_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "boardId": row["board_id"],
        "title": row["title"],
        "description": row["description"] or "",
        "labels": _parse_json_list(row.get("labels")),
        "assignee": row["assignee"] or "",
        "priority": row["priority"] or "",
        "due": row.get("due") or None,
        "column": row["column_id"],
        "position": int(row["position"]),
        "archived": bool(row.get("archived")),
        "sessionId": row.get("session_id") or None,
        "created": int(row["created_at"]),
        "updated": int(row["updated_at"]),
        "activity": _parse_json_list(row.get("activity")),
    }


def _bump_board(d, board_id: str, now: int) -> int:
    d.execute(
        "UPDATE kanban_boards SET version = version + 1, updated_at = ? WHERE id = ?",
        (now, board_id),
    )
    row = d.execute("SELECT version FROM kanban_boards WHERE id = ?", (board_id,)).fetchone()
    return int(row[0]) if row else 1


def _resolve_board_row(d, ref: Any) -> dict[str, Any]:
    if not isinstance(ref, str) or not ref.strip():
        raise KanbanError("board id or name is required", 400)
    key = ref.strip()
    row = _row(d.execute("SELECT * FROM kanban_boards WHERE id = ?", (key,)))
    if row:
        return row
    row = _row(d.execute("SELECT * FROM kanban_boards WHERE lower(name) = lower(?)", (key,)))
    if row:
        return row
    names = [r["name"] + f" ({r['id']})" for r in _rows(d.execute("SELECT id, name FROM kanban_boards ORDER BY position ASC, created_at ASC"))]
    if names:
        raise KanbanError(f'No board "{key}". Available boards: {", ".join(names)}.', 404)
    raise KanbanError(f'No board "{key}". There are no boards yet — create one with kanban_create_board.', 404)


def _resolve_column_row(d, board: dict[str, Any], ref: Any) -> dict[str, Any]:
    cols = _rows(d.execute(
        "SELECT * FROM kanban_columns WHERE board_id = ? ORDER BY position ASC",
        (board["id"],),
    ))
    if not cols:
        raise KanbanError(f'Board "{board["name"]}" has no columns.', 400)
    if ref is None or (isinstance(ref, str) and not ref.strip()):
        return cols[0]
    if not isinstance(ref, str):
        raise KanbanError("column must be a column id or name", 400)
    key = ref.strip()
    for c in cols:
        if c["id"] == key:
            return c
    for c in cols:
        if c["name"].lower() == key.lower():
            return c
    listing = ", ".join(f'{c["name"]} ({c["id"]})' for c in cols)
    raise KanbanError(f'The board "{board["name"]}" has no column "{key}". Its columns: {listing}.', 404)


def _reindex_column(d, board_id: str, column_id: str, ordered_card_ids: list[str]) -> None:
    for idx, cid in enumerate(ordered_card_ids):
        d.execute(
            "UPDATE kanban_cards SET column_id = ?, position = ? WHERE id = ? AND board_id = ?",
            (column_id, idx, cid, board_id),
        )


def _active_card_ids(d, board_id: str, column_id: str) -> list[str]:
    rows = d.execute(
        "SELECT id FROM kanban_cards WHERE board_id = ? AND column_id = ? AND archived = 0 ORDER BY position ASC, created_at ASC",
        (board_id, column_id),
    ).fetchall()
    return [r[0] for r in rows]


def _load_board_unlocked(d, board_row: dict[str, Any]) -> dict[str, Any]:
    cols = _rows(d.execute(
        "SELECT id, name, position FROM kanban_columns WHERE board_id = ? ORDER BY position ASC",
        (board_row["id"],),
    ))
    cards = _rows(d.execute(
        "SELECT * FROM kanban_cards WHERE board_id = ? ORDER BY archived ASC, position ASC, created_at ASC",
        (board_row["id"],),
    ))
    return {
        "id": board_row["id"],
        "name": board_row["name"],
        "description": board_row["description"] or "",
        "workspace": board_row["workspace"] or "",
        "version": int(board_row["version"]),
        "created": int(board_row["created_at"]),
        "updated": int(board_row["updated_at"]),
        "columns": [{"id": c["id"], "name": c["name"]} for c in cols],
        "cards": [_card_to_dict(c) for c in cards],
    }


# --- public CRUD ---

def list_boards(session_id: Optional[str] = None) -> dict[str, Any]:
    with _db_lock:
        d = get_db()
        boards = _rows(d.execute(
            "SELECT * FROM kanban_boards ORDER BY position ASC, created_at ASC"
        ))
        cols = _rows(d.execute(
            "SELECT id, board_id, name, position FROM kanban_columns ORDER BY position ASC"
        ))
        counts = _rows(d.execute(
            "SELECT board_id, column_id, archived, COUNT(*) AS n FROM kanban_cards GROUP BY board_id, column_id, archived"
        ))
        cols_by_board: dict[str, list[dict[str, Any]]] = {}
        for c in cols:
            cols_by_board.setdefault(c["board_id"], []).append(c)

        active_counts: dict[tuple[str, str], int] = {}
        archived_counts: dict[str, int] = {}
        for r in counts:
            if r["archived"]:
                archived_counts[r["board_id"]] = archived_counts.get(r["board_id"], 0) + int(r["n"])
            else:
                active_counts[(r["board_id"], r["column_id"])] = int(r["n"])

        summaries = []
        version_parts = []
        for b in boards:
            bid = b["id"]
            bcols = [
                {
                    "id": c["id"],
                    "name": c["name"],
                    "cards": active_counts.get((bid, c["id"]), 0),
                }
                for c in cols_by_board.get(bid, [])
            ]
            summaries.append({
                "id": bid,
                "name": b["name"],
                "description": b["description"] or "",
                "workspace": b["workspace"] or "",
                "version": int(b["version"]),
                "updated": int(b["updated_at"]),
                "columns": bcols,
                "archived": archived_counts.get(bid, 0),
            })
            version_parts.append(f"{bid}:{b['version']}")

        chat_board_id = _board_for_session_unlocked(d, session_id) if session_id else None

    out: dict[str, Any] = {
        "version": "|".join(version_parts),
        "boards": summaries,
    }
    if session_id is not None:
        out["chatBoardId"] = chat_board_id
    return out


def _board_for_session_unlocked(d, session_id: str) -> Optional[str]:
    row = d.execute(
        "SELECT b.id FROM kanban_session_boards s JOIN kanban_boards b ON b.id = s.board_id WHERE s.session_id = ?",
        (session_id,),
    ).fetchone()
    if row:
        return row[0]
    sess = _row(d.execute("SELECT workspace, parent_id FROM sessions WHERE id = ?", (session_id,)))
    if not sess:
        return None
    if sess.get("parent_id"):
        prow = d.execute(
            "SELECT b.id FROM kanban_session_boards s JOIN kanban_boards b ON b.id = s.board_id WHERE s.session_id = ?",
            (sess["parent_id"],),
        ).fetchone()
        if prow:
            return prow[0]
    ws = (sess.get("workspace") or "").strip()
    if ws:
        wrow = d.execute(
            "SELECT id FROM kanban_boards WHERE workspace = ? ORDER BY updated_at DESC LIMIT 1",
            (ws,),
        ).fetchone()
        if wrow:
            return wrow[0]
    return None


def touch_session_board(session_id: str, board_id: str) -> None:
    if not session_id or not board_id:
        return
    now = _now_ms()
    with _db_lock:
        d = get_db()
        d.execute(
            "INSERT INTO kanban_session_boards (session_id, board_id, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET board_id = excluded.board_id, updated_at = excluded.updated_at",
            (session_id, board_id, now),
        )
        # If a child subagent touches a board, also mark it on the parent chat so
        # the orchestrator's open Board panel follows swarm progress live.
        row = d.execute("SELECT parent_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row and row[0]:
            d.execute(
                "INSERT INTO kanban_session_boards (session_id, board_id, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET board_id = excluded.board_id, updated_at = excluded.updated_at",
                (row[0], board_id, now),
            )


def get_board(ref: str, *, if_version: Optional[int] = None) -> dict[str, Any]:
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, ref)
        if if_version is not None and int(board_row["version"]) == if_version:
            return {"unchanged": True, "id": board_row["id"], "version": int(board_row["version"])}
        return _load_board_unlocked(d, board_row)


def create_board(
    name: Any,
    *,
    description: Any = "",
    columns: Any = None,
    workspace: Any = "",
    session_id: Optional[str] = None,
) -> dict[str, Any]:
    clean_name = _clean_text(name, "name", max_len=120, required=True)
    clean_desc = _clean_text(description, "description", max_len=1000, required=False)
    clean_ws = _clean_text(workspace, "workspace", max_len=500, required=False)

    if columns is None:
        col_names = list(DEFAULT_COLUMNS)
    else:
        if not isinstance(columns, (list, tuple)) or not columns:
            raise KanbanError("columns must be a non-empty list of column names", 400)
        col_names = []
        seen_cols: set[str] = set()
        for raw_c in columns:
            cname = _clean_text(raw_c, "column name", max_len=80, required=True)
            if cname.lower() in seen_cols:
                raise KanbanError(f'Duplicate column name "{cname}"', 400)
            seen_cols.add(cname.lower())
            col_names.append(cname)
        if len(col_names) > 20:
            raise KanbanError("too many columns (max 20)", 400)

    now = _now_ms()
    with _db_lock:
        d = get_db()
        dup = d.execute("SELECT id FROM kanban_boards WHERE lower(name) = lower(?)", (clean_name,)).fetchone()
        if dup:
            raise KanbanError(f'A board named "{clean_name}" already exists ({dup[0]})', 409)

        existing_bids = {r[0] for r in d.execute("SELECT id FROM kanban_boards").fetchall()}
        existing_cids = {r[0] for r in d.execute("SELECT id FROM kanban_columns").fetchall()}
        board_id = _short_id("b", existing_bids)
        pos_row = d.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM kanban_boards").fetchone()
        board_pos = int(pos_row[0]) if pos_row else 0

        d.execute("BEGIN IMMEDIATE")
        try:
            d.execute(
                "INSERT INTO kanban_boards (id, name, description, workspace, version, position, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                (board_id, clean_name, clean_desc, clean_ws, board_pos, now, now),
            )
            for idx, cname in enumerate(col_names):
                cid = _short_id("col", existing_cids)
                existing_cids.add(cid)
                d.execute(
                    "INSERT INTO kanban_columns (id, board_id, name, position) VALUES (?, ?, ?, ?)",
                    (cid, board_id, cname, idx),
                )
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise

        board = _load_board_unlocked(d, _resolve_board_row(d, board_id))

    if session_id:
        touch_session_board(session_id, board["id"])
    _notify({"kind": "board_created", "boardId": board["id"], "version": board["version"], "sessionId": session_id})
    return board


def update_board(
    board_ref: str,
    *,
    name: Any = None,
    description: Any = None,
    workspace: Any = None,
) -> dict[str, Any]:
    now = _now_ms()
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        updates: dict[str, Any] = {}
        if name is not None:
            clean_name = _clean_text(name, "name", max_len=120, required=True)
            dup = d.execute(
                "SELECT id FROM kanban_boards WHERE lower(name) = lower(?) AND id != ?",
                (clean_name, bid),
            ).fetchone()
            if dup:
                raise KanbanError(f'A board named "{clean_name}" already exists', 409)
            updates["name"] = clean_name
        if description is not None:
            updates["description"] = _clean_text(description, "description", max_len=1000, required=False)
        if workspace is not None:
            updates["workspace"] = _clean_text(workspace, "workspace", max_len=500, required=False)

        if not updates:
            return _load_board_unlocked(d, board_row)

        sets = [f"{k} = ?" for k in updates]
        vals = list(updates.values())
        sets.extend(["version = version + 1", "updated_at = ?"])
        vals.extend([now, bid])
        d.execute(f"UPDATE kanban_boards SET {', '.join(sets)} WHERE id = ?", vals)
        board = _load_board_unlocked(d, _resolve_board_row(d, bid))

    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"]})
    return board


def delete_board(board_ref: str) -> dict[str, Any]:
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        d.execute("BEGIN IMMEDIATE")
        try:
            d.execute("DELETE FROM kanban_cards WHERE board_id = ?", (bid,))
            d.execute("DELETE FROM kanban_columns WHERE board_id = ?", (bid,))
            d.execute("DELETE FROM kanban_session_boards WHERE board_id = ?", (bid,))
            d.execute("DELETE FROM kanban_boards WHERE id = ?", (bid,))
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise
    _notify({"kind": "board_deleted", "boardId": bid})
    return {"ok": True, "id": bid}


def add_column(
    board_ref: str,
    name: Any,
    *,
    position: Any = None,
    one_based: bool = False,
    session_id: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    clean_name = _clean_text(name, "name", max_len=80, required=True)
    idx = _clean_position(position, one_based=one_based)
    now = _now_ms()
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        cols = _rows(d.execute(
            "SELECT * FROM kanban_columns WHERE board_id = ? ORDER BY position ASC",
            (bid,),
        ))
        if len(cols) >= 20:
            raise KanbanError("A board can have at most 20 columns", 400)
        if any(c["name"].lower() == clean_name.lower() for c in cols):
            raise KanbanError(f'Column "{clean_name}" already exists on "{board_row["name"]}"', 409)

        existing_cids = {r[0] for r in d.execute("SELECT id FROM kanban_columns").fetchall()}
        col_id = _short_id("col", existing_cids)
        insert_at = len(cols) if idx is None else min(idx, len(cols))

        ordered = [c["id"] for c in cols]
        ordered.insert(insert_at, col_id)

        d.execute("BEGIN IMMEDIATE")
        try:
            d.execute(
                "INSERT INTO kanban_columns (id, board_id, name, position) VALUES (?, ?, ?, ?)",
                (col_id, bid, clean_name, insert_at),
            )
            for pos, cid in enumerate(ordered):
                d.execute("UPDATE kanban_columns SET position = ? WHERE id = ?", (pos, cid))
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise

        board = _load_board_unlocked(d, _resolve_board_row(d, bid))
        column = {"id": col_id, "name": clean_name}

    if session_id:
        touch_session_board(session_id, board["id"])
    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"], "sessionId": session_id})
    return board, column


def update_column(
    board_ref: str,
    col_ref: str,
    *,
    name: Any = None,
    position: Any = None,
) -> dict[str, Any]:
    idx = _clean_position(position, one_based=False)
    now = _now_ms()
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        col = _resolve_column_row(d, board_row, col_ref)
        cols = _rows(d.execute(
            "SELECT * FROM kanban_columns WHERE board_id = ? ORDER BY position ASC",
            (bid,),
        ))

        d.execute("BEGIN IMMEDIATE")
        try:
            if name is not None:
                clean_name = _clean_text(name, "name", max_len=80, required=True)
                if any(c["id"] != col["id"] and c["name"].lower() == clean_name.lower() for c in cols):
                    raise KanbanError(f'Column "{clean_name}" already exists on "{board_row["name"]}"', 409)
                d.execute("UPDATE kanban_columns SET name = ? WHERE id = ?", (clean_name, col["id"]))
            if idx is not None:
                ordered = [c["id"] for c in cols if c["id"] != col["id"]]
                ordered.insert(min(idx, len(ordered)), col["id"])
                for pos, cid in enumerate(ordered):
                    d.execute("UPDATE kanban_columns SET position = ? WHERE id = ?", (pos, cid))
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise
        board = _load_board_unlocked(d, _resolve_board_row(d, bid))

    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"]})
    return board


def delete_column(board_ref: str, col_ref: str, *, move_to: Optional[str] = None) -> dict[str, Any]:
    now = _now_ms()
    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        cols = _rows(d.execute(
            "SELECT * FROM kanban_columns WHERE board_id = ? ORDER BY position ASC",
            (bid,),
        ))
        col = _resolve_column_row(d, board_row, col_ref)
        if len(cols) <= 1:
            raise KanbanError("Cannot delete the last remaining column on a board", 400)

        cards_in_col = _rows(d.execute(
            "SELECT id, archived FROM kanban_cards WHERE board_id = ? AND column_id = ? ORDER BY position ASC, created_at ASC",
            (bid, col["id"]),
        ))
        target_col = None
        if cards_in_col:
            if not move_to:
                raise KanbanError(
                    f'Column "{col["name"]}" has {len(cards_in_col)} card(s); provide moveTo column id to move them before deleting.',
                    409,
                )
            target_col = _resolve_column_row(d, board_row, move_to)
            if target_col["id"] == col["id"]:
                raise KanbanError("moveTo must be a different column", 400)

        d.execute("BEGIN IMMEDIATE")
        try:
            if cards_in_col and target_col:
                target_active = _active_card_ids(d, bid, target_col["id"])
                moved_active = [c["id"] for c in cards_in_col if not c["archived"]]
                _reindex_column(d, bid, target_col["id"], [*target_active, *moved_active])
                for c in cards_in_col:
                    if c["archived"]:
                        d.execute(
                            "UPDATE kanban_cards SET column_id = ? WHERE id = ?",
                            (target_col["id"], c["id"]),
                        )
            d.execute("DELETE FROM kanban_columns WHERE id = ?", (col["id"],))
            remaining = [c["id"] for c in cols if c["id"] != col["id"]]
            for pos, cid in enumerate(remaining):
                d.execute("UPDATE kanban_columns SET position = ? WHERE id = ?", (pos, cid))
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise
        board = _load_board_unlocked(d, _resolve_board_row(d, bid))

    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"]})
    return board


def add_card(
    board_ref: str,
    title: Any,
    *,
    column: Any = None,
    position: Any = None,
    one_based: bool = False,
    description: Any = "",
    labels: Any = None,
    assignee: Any = "",
    priority: Any = "",
    due: Any = None,
    session_id: Optional[str] = None,
    actor: Optional[dict[str, Any]] = None,
    actor_session_id: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    clean_title = _clean_text(title, "title", max_len=200, required=True)
    clean_desc = _clean_description(description)
    clean_labels = _clean_labels(labels)
    clean_assignee = _clean_text(assignee, "assignee", max_len=80, required=False)
    clean_priority = _clean_priority(priority)
    clean_due = _clean_due(due)
    idx = _clean_position(position, one_based=one_based)
    by = actor or (_actor_agent(actor_session_id) if actor_session_id else _actor_person())
    now = _now_ms()

    with _db_lock:
        d = get_db()
        board_row = _resolve_board_row(d, board_ref)
        bid = board_row["id"]
        col = _resolve_column_row(d, board_row, column)

        existing_ids = {r[0] for r in d.execute("SELECT id FROM kanban_cards").fetchall()}
        card_id = _short_id("c", existing_ids)
        ordered = _active_card_ids(d, bid, col["id"])
        insert_at = len(ordered) if idx is None else min(idx, len(ordered))
        ordered.insert(insert_at, card_id)

        act = [{
            "at": now,
            "by": by,
            "did": "created",
            "column": col["name"],
        }]
        clean_sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None

        d.execute("BEGIN IMMEDIATE")
        try:
            d.execute(
                "INSERT INTO kanban_cards "
                "(id, board_id, column_id, position, title, description, labels, assignee, priority, due, archived, session_id, created_at, updated_at, activity) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                (
                    card_id, bid, col["id"], insert_at, clean_title, clean_desc,
                    json.dumps(clean_labels), clean_assignee, clean_priority, clean_due,
                    clean_sid, now, now, json.dumps(act),
                ),
            )
            _reindex_column(d, bid, col["id"], ordered)
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise

        board = _load_board_unlocked(d, _resolve_board_row(d, bid))
        card = _card_to_dict(_row(d.execute("SELECT * FROM kanban_cards WHERE id = ?", (card_id,))))

    if actor_session_id:
        touch_session_board(actor_session_id, board["id"])
    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"], "cardId": card["id"], "sessionId": actor_session_id})
    return board, card


def _find_card_and_board(d, card_id: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(card_id, str) or not card_id.strip():
        raise KanbanError("card id is required", 400)
    cid = card_id.strip()
    card_row = _row(d.execute("SELECT * FROM kanban_cards WHERE id = ?", (cid,)))
    if not card_row:
        raise KanbanError(f'No card "{cid}" found on any board.', 404)
    board_row = _row(d.execute("SELECT * FROM kanban_boards WHERE id = ?", (card_row["board_id"],)))
    if not board_row:
        raise KanbanError(f'Board for card "{cid}" no longer exists.', 404)
    return board_row, card_row


def get_card(card_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with _db_lock:
        d = get_db()
        board_row, card_row = _find_card_and_board(d, card_id)
        return _load_board_unlocked(d, board_row), _card_to_dict(card_row)


def update_card(
    card_id: str,
    *,
    title: Any = ...,
    description: Any = ...,
    labels: Any = ...,
    assignee: Any = ...,
    priority: Any = ...,
    due: Any = ...,
    archived: Any = ...,
    session_id: Any = ...,
    note: Any = ...,
    actor: Optional[dict[str, Any]] = None,
    actor_session_id: Optional[str] = None,
    require_change: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    by = actor or (_actor_agent(actor_session_id) if actor_session_id else _actor_person())
    now = _now_ms()

    with _db_lock:
        d = get_db()
        board_row, card_row = _find_card_and_board(d, card_id)
        bid = board_row["id"]
        cid = card_row["id"]
        cols_by_id = {
            c["id"]: c["name"]
            for c in _rows(d.execute("SELECT id, name FROM kanban_columns WHERE board_id = ?", (bid,)))
        }
        act = _parse_json_list(card_row.get("activity"))

        changed_fields: list[str] = []
        updates: dict[str, Any] = {}

        was_archived = bool(card_row.get("archived"))
        new_archived = was_archived
        if archived is not ... and archived is not None:
            if not isinstance(archived, bool):
                raise KanbanError("archived must be true or false", 400)
            new_archived = archived

        # Restoring happens before edits in activity log so order reads naturally.
        restored = was_archived and not new_archived
        archived_now = (not was_archived) and new_archived

        if title is not ... and title is not None:
            v = _clean_text(title, "title", max_len=200, required=True)
            if v != card_row["title"]:
                updates["title"] = v
                changed_fields.append("title")
        if description is not ... and description is not None:
            v = _clean_description(description)
            if v != (card_row["description"] or ""):
                updates["description"] = v
                changed_fields.append("description")
        if labels is not ... and labels is not None:
            v = _clean_labels(labels)
            if v != _parse_json_list(card_row.get("labels")):
                updates["labels"] = json.dumps(v)
                changed_fields.append("labels")
        if assignee is not ... and assignee is not None:
            v = _clean_text(assignee, "assignee", max_len=80, required=False)
            if v != (card_row["assignee"] or ""):
                updates["assignee"] = v
                changed_fields.append("assignee")
        if priority is not ... and priority is not None:
            v = _clean_priority(priority)
            if v != (card_row["priority"] or ""):
                updates["priority"] = v
                changed_fields.append("priority")
        if due is not ...:
            v = _clean_due(due)
            if v != (card_row.get("due") or None):
                updates["due"] = v
                changed_fields.append("due")
        if session_id is not ...:
            v = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None
            if v != (card_row.get("session_id") or None):
                updates["session_id"] = v
                changed_fields.append("session")

        clean_note = ""
        if note is not ... and note is not None:
            clean_note = _clean_text(note, "note", max_len=2000, required=False)

        if not changed_fields and not restored and not archived_now and not clean_note:
            if require_change:
                raise KanbanError(f"Nothing to change: card {cid} is already as given", 400)
            return _load_board_unlocked(d, board_row), _card_to_dict(card_row), []

        col_name = cols_by_id.get(card_row["column_id"], card_row["column_id"])
        summary_changes = list(changed_fields)

        if restored:
            act = _append_activity(act, {"at": now, "by": by, "did": "restored", "column": col_name})
            updates["archived"] = 0
            summary_changes.append("restored")

        if changed_fields:
            entry: dict[str, Any] = {"at": now, "by": by, "did": "edited", "fields": changed_fields}
            if clean_note:
                entry["note"] = clean_note
            act = _append_activity(act, entry)
        elif clean_note and not archived_now:
            act = _append_activity(act, {"at": now, "by": by, "did": "noted", "note": clean_note})
            summary_changes.append("note")

        if archived_now:
            entry = {"at": now, "by": by, "did": "archived"}
            if clean_note and not changed_fields:
                entry["note"] = clean_note
            act = _append_activity(act, entry)
            updates["archived"] = 1
            summary_changes.append("archived")
        elif clean_note and changed_fields:
            summary_changes.append("note")

        updates["updated_at"] = now
        updates["activity"] = json.dumps(act)

        d.execute("BEGIN IMMEDIATE")
        try:
            sets = [f"{k} = ?" for k in updates]
            vals = [*updates.values(), cid]
            d.execute(f"UPDATE kanban_cards SET {', '.join(sets)} WHERE id = ?", vals)
            if restored:
                ordered = [x for x in _active_card_ids(d, bid, card_row["column_id"]) if x != cid]
                ordered.append(cid)
                _reindex_column(d, bid, card_row["column_id"], ordered)
            elif archived_now:
                ordered = [x for x in _active_card_ids(d, bid, card_row["column_id"]) if x != cid]
                _reindex_column(d, bid, card_row["column_id"], ordered)
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise

        board = _load_board_unlocked(d, _resolve_board_row(d, bid))
        card = _card_to_dict(_row(d.execute("SELECT * FROM kanban_cards WHERE id = ?", (cid,))))

    if actor_session_id:
        touch_session_board(actor_session_id, board["id"])
    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"], "cardId": card["id"], "sessionId": actor_session_id})
    return board, card, summary_changes


def move_card(
    card_id: str,
    column_ref: Any,
    *,
    position: Any = None,
    one_based: bool = False,
    note: Any = None,
    actor: Optional[dict[str, Any]] = None,
    actor_session_id: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    idx = _clean_position(position, one_based=one_based)
    clean_note = _clean_text(note, "note", max_len=2000, required=False) if note is not None else ""
    by = actor or (_actor_agent(actor_session_id) if actor_session_id else _actor_person())
    now = _now_ms()

    with _db_lock:
        d = get_db()
        board_row, card_row = _find_card_and_board(d, card_id)
        bid = board_row["id"]
        cid = card_row["id"]
        if card_row.get("archived"):
            raise KanbanError(f'Card "{cid}" is archived — restore it before moving.', 409)
        from_col = _resolve_column_row(d, board_row, card_row["column_id"])
        to_col = _resolve_column_row(d, board_row, column_ref)

        act = _parse_json_list(card_row.get("activity"))
        entry: dict[str, Any] = {
            "at": now,
            "by": by,
            "did": "moved",
            "from": from_col["name"],
            "to": to_col["name"],
        }
        if clean_note:
            entry["note"] = clean_note
        act = _append_activity(act, entry)

        d.execute("BEGIN IMMEDIATE")
        try:
            if from_col["id"] == to_col["id"]:
                ordered = [x for x in _active_card_ids(d, bid, to_col["id"]) if x != cid]
                insert_at = len(ordered) if idx is None else min(idx, len(ordered))
                ordered.insert(insert_at, cid)
                _reindex_column(d, bid, to_col["id"], ordered)
            else:
                from_ordered = [x for x in _active_card_ids(d, bid, from_col["id"]) if x != cid]
                _reindex_column(d, bid, from_col["id"], from_ordered)
                to_ordered = [x for x in _active_card_ids(d, bid, to_col["id"]) if x != cid]
                insert_at = len(to_ordered) if idx is None else min(idx, len(to_ordered))
                to_ordered.insert(insert_at, cid)
                _reindex_column(d, bid, to_col["id"], to_ordered)

            d.execute(
                "UPDATE kanban_cards SET updated_at = ?, activity = ? WHERE id = ?",
                (now, json.dumps(act), cid),
            )
            _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise

        board = _load_board_unlocked(d, _resolve_board_row(d, bid))
        card = _card_to_dict(_row(d.execute("SELECT * FROM kanban_cards WHERE id = ?", (cid,))))

    if actor_session_id:
        touch_session_board(actor_session_id, board["id"])
    _notify({"kind": "board_updated", "boardId": board["id"], "version": board["version"], "cardId": card["id"], "sessionId": actor_session_id})
    return board, card, {"id": from_col["id"], "name": from_col["name"]}, {"id": to_col["id"], "name": to_col["name"]}


def add_card_note(
    card_id: str,
    note: Any,
    *,
    actor: Optional[dict[str, Any]] = None,
    actor_session_id: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    clean_note = _clean_text(note, "note", max_len=2000, required=True)
    board, card, _ = update_card(
        card_id,
        note=clean_note,
        actor=actor,
        actor_session_id=actor_session_id,
    )
    return board, card


def delete_card(card_id: str) -> dict[str, Any]:
    now = _now_ms()
    with _db_lock:
        d = get_db()
        board_row, card_row = _find_card_and_board(d, card_id)
        bid = board_row["id"]
        cid = card_row["id"]
        col_id = card_row["column_id"]
        d.execute("BEGIN IMMEDIATE")
        try:
            d.execute("DELETE FROM kanban_cards WHERE id = ?", (cid,))
            ordered = _active_card_ids(d, bid, col_id)
            _reindex_column(d, bid, col_id, ordered)
            version = _bump_board(d, bid, now)
            d.execute("COMMIT")
        except Exception:
            d.execute("ROLLBACK")
            raise
    _notify({"kind": "board_updated", "boardId": bid, "version": version, "cardId": cid})
    return {"ok": True, "id": cid, "boardId": bid, "version": version}


# --- agent text formatters & tool dispatch ---

def format_board_list(listing: dict[str, Any]) -> str:
    boards = listing.get("boards") or []
    if not boards:
        return "No kanban boards yet. Create one with kanban_create_board."
    lines = []
    for b in boards:
        cols = ", ".join(f'{c["name"]} ({c["cards"]})' for c in b["columns"])
        arch = f", {b['archived']} archived" if b.get("archived") else ""
        ws = f" [{b['workspace']}]" if b.get("workspace") else ""
        desc = f" — {b['description']}" if b.get("description") else ""
        lines.append(f'- {b["id"]} "{b["name"]}"{ws}{desc}\n    Columns: {cols}{arch}')
    return "\n".join(lines)


def format_board(
    board: dict[str, Any],
    *,
    column: Optional[str] = None,
    label: Optional[str] = None,
    assignee: Optional[str] = None,
    priority: Optional[str] = None,
    archived: bool = False,
) -> str:
    cols = board["columns"]
    target_col_id: Optional[str] = None
    if column:
        q = column.strip().lower()
        match = next((c for c in cols if c["id"] == column.strip() or c["name"].lower() == q), None)
        if not match:
            listing = ", ".join(f'{c["name"]} ({c["id"]})' for c in cols)
            raise KanbanError(f'The board "{board["name"]}" has no column "{column}". Its columns: {listing}.', 404)
        target_col_id = match["id"]

    label_q = label.strip().lower() if isinstance(label, str) and label.strip() else None
    assignee_q = assignee.strip().lower() if isinstance(assignee, str) and assignee.strip() else None
    priority_q = _clean_priority(priority) if isinstance(priority, str) and priority.strip() else None

    def matches(card: dict[str, Any]) -> bool:
        if label_q and not any(lb.lower() == label_q for lb in card.get("labels") or []):
            return False
        if assignee_q and (card.get("assignee") or "").lower() != assignee_q:
            return False
        if priority_q and (card.get("priority") or "").lower() != priority_q:
            return False
        return True

    def fmt_card(card: dict[str, Any]) -> str:
        meta = []
        if card.get("priority"):
            meta.append(f"priority:{card['priority']}")
        if card.get("assignee"):
            meta.append(f"@{card['assignee']}")
        if card.get("labels"):
            meta.append("[" + ", ".join(card["labels"]) + "]")
        if card.get("due"):
            meta.append(f"due {card['due']}")
        if card.get("sessionId"):
            meta.append(f"chat:{card['sessionId']}")
        head = f'  - {card["id"]} "{card["title"]}"' + (f" ({' · '.join(meta)})" if meta else "")
        extra = []
        if card.get("description"):
            desc = card["description"].strip().replace("\n", "\n      ")
            extra.append(f"      {desc[:400]}" + ("..." if len(desc) > 400 else ""))
        notes = [a for a in (card.get("activity") or []) if a.get("note")]
        if notes:
            latest = notes[-1]
            who = "You" if (latest.get("by") or {}).get("kind") == "person" else ((latest.get("by") or {}).get("chat") or {}).get("title") or "Agent"
            extra.append(f"      Latest note ({who}): {latest['note']}")
        return "\n".join([head, *extra])

    header = f'Board {board["id"]} "{board["name"]}"'
    if board.get("workspace"):
        header += f' [{board["workspace"]}]'
    if board.get("description"):
        header += f'\n{board["description"]}'

    sections = [header]
    active_cards = [c for c in board["cards"] if not c["archived"] and matches(c)]
    for col in cols:
        if target_col_id and col["id"] != target_col_id:
            continue
        col_cards = [c for c in active_cards if c["column"] == col["id"]]
        sections.append(f'\n## {col["name"]} ({col["id"]}) [{len(col_cards)}]')
        if col_cards:
            sections.extend(fmt_card(c) for c in col_cards)
        else:
            sections.append("  (empty)")

    if archived:
        arch_cards = [
            c for c in board["cards"]
            if c["archived"] and (not target_col_id or c["column"] == target_col_id) and matches(c)
        ]
        sections.append(f"\n## Archived [{len(arch_cards)}]")
        if arch_cards:
            sections.extend(fmt_card(c) for c in arch_cards)
        else:
            sections.append("  (none)")

    return "\n".join(sections)


def _column_name(board: dict[str, Any], col_id: str) -> str:
    for c in board["columns"]:
        if c["id"] == col_id:
            return c["name"]
    return col_id


def run_kanban_tool(tool: str, params: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Execute one of the 8 agent kanban_* tools and return `{text, details, boardId}`."""
    p = params if isinstance(params, dict) else {}

    if tool == "kanban_boards":
        listing = list_boards(session_id=session_id)
        return {
            "text": format_board_list(listing),
            "details": {"did": "listed", "boards": len(listing["boards"])},
            "boardId": listing.get("chatBoardId"),
        }

    if tool == "kanban_board":
        board = get_board(p.get("board") or "")
        touch_session_board(session_id, board["id"])
        text = format_board(
            board,
            column=p.get("column") if isinstance(p.get("column"), str) else None,
            label=p.get("label") if isinstance(p.get("label"), str) else None,
            assignee=p.get("assignee") if isinstance(p.get("assignee"), str) else None,
            priority=p.get("priority") if isinstance(p.get("priority"), str) else None,
            archived=p.get("archived") is True,
        )
        return {
            "text": text,
            "details": {"did": "read", "board": {"id": board["id"], "name": board["name"]}},
            "boardId": board["id"],
        }

    if tool == "kanban_create_board":
        ws = p.get("workspace")
        if ws is None:
            sess = get_session(session_id)
            ws = (sess or {}).get("workspace") or ""
        board = create_board(
            p.get("name"),
            description=p.get("description") or "",
            columns=p.get("columns"),
            workspace=ws,
            session_id=session_id,
        )
        cols_desc = ", ".join(f'{c["name"]} ({c["id"]})' for c in board["columns"])
        return {
            "text": f'Made board {board["id"]} "{board["name"]}" with columns {cols_desc}.',
            "details": {"did": "created-board", "board": {"id": board["id"], "name": board["name"]}},
            "boardId": board["id"],
        }

    if tool == "kanban_add_column":
        board, col = add_column(
            p.get("board") or "",
            p.get("name"),
            position=p.get("position"),
            one_based=True,
            session_id=session_id,
        )
        cols_names = ", ".join(c["name"] for c in board["columns"])
        return {
            "text": f'Added column {col["id"]} "{col["name"]}" to board {board["id"]} "{board["name"]}". Columns now: {cols_names}.',
            "details": {
                "did": "added-column",
                "board": {"id": board["id"], "name": board["name"]},
                "column": col["name"],
            },
            "boardId": board["id"],
        }

    if tool == "kanban_add_card":
        link_sid = session_id if p.get("linkSession") is True else None
        board, card = add_card(
            p.get("board") or "",
            p.get("title"),
            column=p.get("column"),
            position=p.get("position"),
            one_based=True,
            description=p.get("description") or "",
            labels=p.get("labels"),
            assignee=p.get("assignee") or "",
            priority=p.get("priority") or "",
            due=p.get("due"),
            session_id=link_sid,
            actor_session_id=session_id,
        )
        cname = _column_name(board, card["column"])
        return {
            "text": f'Added card {card["id"]} "{card["title"]}" to {cname}, position {card["position"] + 1}, on board {board["id"]} "{board["name"]}".',
            "details": {
                "did": "added-card",
                "board": {"id": board["id"], "name": board["name"]},
                "card": {"id": card["id"], "title": card["title"], "column": cname},
            },
            "boardId": board["id"],
        }

    if tool == "kanban_update_card":
        link_arg: Any = ...
        if "linkSession" in p:
            link_arg = session_id if p.get("linkSession") else None
        board, card, changed = update_card(
            p.get("card") or "",
            title=p["title"] if "title" in p else ...,
            description=p["description"] if "description" in p else ...,
            labels=p["labels"] if "labels" in p else ...,
            assignee=p["assignee"] if "assignee" in p else ...,
            priority=p["priority"] if "priority" in p else ...,
            due=p["due"] if "due" in p else ...,
            archived=p["archived"] if "archived" in p else ...,
            session_id=link_arg,
            note=p["note"] if "note" in p else ...,
            actor_session_id=session_id,
            require_change=True,
        )
        cname = _column_name(board, card["column"])
        return {
            "text": f'Updated card {card["id"]} "{card["title"]}" on board {board["id"]} "{board["name"]}": {", ".join(changed)}.',
            "details": {
                "did": "updated-card",
                "board": {"id": board["id"], "name": board["name"]},
                "card": {"id": card["id"], "title": card["title"], "column": cname},
                "fields": changed,
            },
            "boardId": board["id"],
        }

    if tool == "kanban_move_card":
        board, card, from_col, to_col = move_card(
            p.get("card") or "",
            p.get("column"),
            position=p.get("position"),
            one_based=True,
            note=p.get("note"),
            actor_session_id=session_id,
        )
        where = f'within {to_col["name"]}' if from_col["id"] == to_col["id"] else f'from {from_col["name"]} to {to_col["name"]}'
        return {
            "text": f'Moved card {card["id"]} "{card["title"]}" {where}, position {card["position"] + 1}, on board {board["id"]} "{board["name"]}".',
            "details": {
                "did": "moved-card",
                "board": {"id": board["id"], "name": board["name"]},
                "card": {"id": card["id"], "title": card["title"], "column": to_col["name"]},
                "from": from_col["name"],
                "column": to_col["name"],
            },
            "boardId": board["id"],
        }

    if tool == "kanban_archive_card":
        board, card, _ = update_card(
            p.get("card") or "",
            archived=True,
            note=p.get("note") if "note" in p else ...,
            actor_session_id=session_id,
        )
        cname = _column_name(board, card["column"])
        return {
            "text": f'Archived card {card["id"]} "{card["title"]}" on board {board["id"]} "{board["name"]}". Use kanban_update_card with archived=false to restore it.',
            "details": {
                "did": "archived-card",
                "board": {"id": board["id"], "name": board["name"]},
                "card": {"id": card["id"], "title": card["title"], "column": cname},
            },
            "boardId": board["id"],
        }

    raise KanbanError(f'Unknown kanban tool "{tool}"', 400)
