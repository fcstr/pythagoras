"""Rewind or splice pi's `.jsonl` session files when editing or deleting turns.

Pi stores each session as newline-delimited JSON entries with tree links
(`id` / `parentId`). User messages appear as `{"type": "message", "message": {"role": "user", ...}}`.

- `scope="tail"` (edit & resend): truncates at the target user turn so the
  target message and everything after it are removed before re-prompting.
- `scope="turn"` (delete a single turn): removes the target user turn and its
  following assistant/tool entries up to the next user turn, and re-links the
  next entry's `parentId` to the entry right before the removed turn so pi's
  session tree remains intact.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any, Optional


def resolve_session_file(session_root: str, session_id: str, recorded_file: Optional[str]) -> Optional[str]:
    """Return the existing `.jsonl` file for a session, or None if not yet created."""
    if recorded_file and os.path.isfile(recorded_file):
        return recorded_file
    folder = os.path.join(session_root, session_id)
    if not os.path.isdir(folder):
        return None
    candidates = [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if name.endswith(".jsonl") and os.path.isfile(os.path.join(folder, name))
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


def _is_user_message_entry(obj: Any) -> bool:
    if not isinstance(obj, dict) or obj.get("type") != "message":
        return False
    msg = obj.get("message")
    return isinstance(msg, dict) and msg.get("role") == "user"


def cut_pi_session_file(
    session_file: Optional[str],
    user_turn_index: int,
    *,
    scope: str = "tail",
) -> bool:
    """Cut a pi `.jsonl` file at 0-based `user_turn_index`.

    Returns True if the file was modified, False if no file existed or index
    was out of range.
    """
    if not session_file or not os.path.isfile(session_file) or user_turn_index < 0:
        return False

    with open(session_file, encoding="utf-8") as f:
        raw_lines = [line.rstrip("\r\n") for line in f if line.strip()]

    entries: list[dict[str, Any]] = []
    for line in raw_lines:
        try:
            parsed = json.loads(line)
        except ValueError:
            return False
        if not isinstance(parsed, dict):
            return False
        entries.append(parsed)

    user_indices = [idx for idx, entry in enumerate(entries) if _is_user_message_entry(entry)]
    if user_turn_index >= len(user_indices):
        return False

    cut_start = user_indices[user_turn_index]
    if scope == "tail":
        kept = entries[:cut_start]
    elif scope == "turn":
        next_user = user_indices[user_turn_index + 1] if user_turn_index + 1 < len(user_indices) else len(entries)
        before = entries[:cut_start]
        after = [dict(e) for e in entries[next_user:]]
        # Re-link the first kept entry after the removed turn to the last entry
        # before the removed turn that carries an `id`.
        anchor_id = None
        for prev in reversed(before):
            if isinstance(prev.get("id"), str) and prev["id"]:
                anchor_id = prev["id"]
                break
        if after and "parentId" in after[0]:
            after[0]["parentId"] = anchor_id
        kept = before + after
    else:
        raise ValueError(f"Unknown cut scope: {scope}")

    parent_dir = os.path.dirname(os.path.abspath(session_file))
    fd, tmp_path = tempfile.mkstemp(prefix=".cut-", suffix=".jsonl", dir=parent_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            for entry in kept:
                out.write(json.dumps(entry, ensure_ascii=False) + "\n")
        os.replace(tmp_path, session_file)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return True
