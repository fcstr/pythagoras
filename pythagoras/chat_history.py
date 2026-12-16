"""Agent chat-history tools: list, read, and search an agent's own past chats.

Scoped strictly to sessions owned by the requesting agent (or in the same
workspace) so separate agents keep distinct conversation histories.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from .agents import resolve_session_agent
from .db import _db_lock, _rows, get_db, get_session, list_all_sessions

MAX_LIST = 50
MAX_READ_MESSAGES = 60
MAX_MSG_CHARS = 2500
MAX_SEARCH_HITS = 25


def _visible_sessions(caller_session_id: str) -> list[dict[str, Any]]:
    caller = get_session(caller_session_id)
    if not caller:
        return []
    caller_agent = resolve_session_agent(caller)["id"]
    caller_ws = caller.get("workspace") or ""
    out: list[dict[str, Any]] = []
    for s in list_all_sessions():
        if s["id"] == caller_session_id:
            continue
        owner_id = resolve_session_agent(s)["id"]
        if owner_id == caller_agent or (caller_ws and s.get("workspace") == caller_ws):
            out.append(s)
    return out


def _extract_messages(session_id: str) -> list[dict[str, Any]]:
    with _db_lock:
        rows = _rows(
            get_db().execute(
                "SELECT seq, type, payload, created_at FROM events "
                "WHERE session_id = ? AND type IN ('portal_prompt', 'message_end') "
                "ORDER BY seq ASC",
                (session_id,),
            )
        )
    msgs: list[dict[str, Any]] = []
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except ValueError:
            continue
        if r["type"] == "portal_prompt":
            text = (payload.get("message") or "").strip()
            atts = payload.get("attachments")
            if isinstance(atts, list) and atts:
                att_notes = " ".join(
                    f"[Attached {a.get('kind') or 'media'}: {a.get('relPath') or a.get('filename') or a.get('id')}]"
                    for a in atts
                    if isinstance(a, dict)
                ).strip()
                text = f"{text}\n{att_notes}".strip() if text else att_notes
            if text:
                msgs.append({
                    "seq": r["seq"],
                    "role": "user",
                    "at": r["created_at"],
                    "text": text[:MAX_MSG_CHARS],
                })
        elif r["type"] == "message_end":
            msg = payload.get("message") if isinstance(payload, dict) else None
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                text = content.strip()
            elif isinstance(content, list):
                text = "".join(
                    c.get("text", "")
                    for c in content
                    if isinstance(c, dict) and c.get("type") == "text"
                ).strip()
            else:
                text = ""
            if text:
                msgs.append({
                    "seq": r["seq"],
                    "role": "assistant",
                    "at": r["created_at"],
                    "text": text[:MAX_MSG_CHARS],
                })
    return msgs


def list_past_chats(caller_session_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    cap = max(1, min(MAX_LIST, int(limit or 20)))
    visible = _visible_sessions(caller_session_id)[:cap]
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "workspace": s["workspace"],
            "kind": s.get("kind") or "task",
            "status": s.get("status") or "idle",
            "parentId": s.get("parent_id"),
            "updatedAt": s.get("updated_at"),
        }
        for s in visible
    ]


def read_past_chat(
    caller_session_id: str,
    target_session_id: str,
    *,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    visible_ids = {s["id"]: s for s in _visible_sessions(caller_session_id)}
    target = visible_ids.get(target_session_id)
    if not target:
        raise ValueError(f'Chat "{target_session_id}" was not found or is not accessible')
    msgs = _extract_messages(target_session_id)
    cap = max(1, min(MAX_READ_MESSAGES, int(limit or 30)))
    start = max(0, int(offset or 0))
    page = msgs[start : start + cap]
    return {
        "id": target["id"],
        "title": target["title"],
        "workspace": target["workspace"],
        "totalMessages": len(msgs),
        "offset": start,
        "messages": page,
    }


def search_past_chats(
    caller_session_id: str,
    query: str,
    *,
    limit: int = 15,
) -> list[dict[str, Any]]:
    needle = (query or "").strip().lower()
    if not needle:
        raise ValueError("query is required")
    cap = max(1, min(MAX_SEARCH_HITS, int(limit or 15)))
    hits: list[dict[str, Any]] = []
    for s in _visible_sessions(caller_session_id):
        if len(hits) >= cap:
            break
        title_match = needle in (s.get("title") or "").lower()
        msgs = _extract_messages(s["id"])
        matched_msgs = [m for m in msgs if needle in m["text"].lower()]
        if not title_match and not matched_msgs:
            continue
        snippets = []
        for m in matched_msgs[:3]:
            idx = m["text"].lower().find(needle)
            lo = max(0, idx - 80)
            hi = min(len(m["text"]), idx + len(needle) + 140)
            excerpt = ("…" if lo > 0 else "") + m["text"][lo:hi] + ("…" if hi < len(m["text"]) else "")
            snippets.append({"role": m["role"], "at": m["at"], "excerpt": excerpt})
        hits.append({
            "id": s["id"],
            "title": s["title"],
            "workspace": s["workspace"],
            "updatedAt": s.get("updated_at"),
            "matches": len(matched_msgs),
            "snippets": snippets,
        })
    return hits
