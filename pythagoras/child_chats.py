"""Child chats: first-class persisted sessions owned by a parent chat.

A child chat is an ordinary session under `/s/<id>` with its own transcript,
event stream, and pi process, linked via `parent_id` to the parent chat that
spawned it.

Invariants:
- One level deep only: a child chat cannot spawn children of its own.
- Heartbeat chats cannot spawn child chats (heartbeats are strictly read-only).
- Deleting a parent chat stops and deletes all of its children together.
- A child inherits its parent's workspace, executor, role, and model by default,
  and may optionally target a different named agent (from `agents.py`) or model
  for specialist swarm roles.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .agents import get_agent, resolve_session_agent
from .chat_modes import STANDARD, get_mode
from .db import create_session, get_session
from .live_events import nanoid


class ChildChatError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def parse_model_spec(choice: Any) -> Optional[tuple[str, str]]:
    """Parse 'provider/modelId' into (provider, model_id), or None for 'auto'/blank."""
    if not isinstance(choice, str):
        return None
    s = choice.strip()
    if not s or s.lower() == "auto":
        return None
    at = s.find("/")
    if at <= 0 or at >= len(s) - 1:
        raise ChildChatError('Model must be "auto" or "provider/modelId"', 400)
    return s[:at].strip(), s[at + 1 :].strip()


def clean_title(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return re.sub(r"\s+", " ", raw).strip()[:120]


def create_child_chat(
    *,
    parent_id: str,
    title: str,
    creator: str = "subagent",
    agent_id: Optional[str] = None,
    mode: Optional[str] = None,
    model: Optional[str] = None,
    thinking_level: Optional[str] = None,
    listed: bool = True,
) -> dict[str, Any]:
    if not isinstance(parent_id, str) or not parent_id.strip():
        raise ChildChatError("A child chat needs the id of its parent chat", 400)
    parent = get_session(parent_id.strip())
    if not parent:
        raise ChildChatError(f"There is no chat {parent_id}", 404)
    if parent.get("parent_id"):
        raise ChildChatError(
            "A child chat cannot have children of its own: spawn subagents from the parent chat instead",
            400,
        )
    if parent.get("kind") == "heartbeat":
        raise ChildChatError(
            "A heartbeat cannot have child chats: heartbeats are restricted to read-only checks",
            400,
        )

    cleaned_title = clean_title(title)
    if not cleaned_title:
        raise ChildChatError("A child chat needs a title", 400)

    if agent_id is not None and agent_id != "":
        if not isinstance(agent_id, str) or not get_agent(agent_id.strip()):
            raise ChildChatError(f'Unknown agent "{agent_id}"', 400)
        resolved_agent_id = agent_id.strip()
    else:
        resolved_agent_id = resolve_session_agent(parent)["id"]

    resolved_mode: Optional[str] = parent.get("mode")
    mode_entry = None
    if mode is not None and mode != "":
        if not isinstance(mode, str):
            raise ChildChatError("mode must be a string", 400)
        entry = get_mode(mode.strip())
        if not entry:
            raise ChildChatError(f'Unknown mode "{mode}"', 400)
        resolved_mode = None if entry["id"] == STANDARD else entry["id"]
        mode_entry = entry

    parsed_model = parse_model_spec(model) if model is not None else None
    if parsed_model:
        provider, model_id = parsed_model
    elif mode_entry and mode_entry.get("model"):
        provider = mode_entry.get("provider")
        model_id = mode_entry.get("model")
    else:
        provider = parent.get("provider")
        model_id = parent.get("model")

    resolved_thinking = (
        thinking_level
        or (mode_entry.get("thinkingLevel") if mode_entry else None)
        or parent.get("thinking_level")
    )

    child_id = nanoid(12)
    create_session({
        "id": child_id,
        "title": cleaned_title,
        "workspace": parent["workspace"],
        "executor": parent["executor"],
        "kind": "task",
        "parent_id": parent["id"],
        "listed": 1 if listed else 0,
        "creator": creator,
        "agent_id": resolved_agent_id,
        "provider": provider,
        "model": model_id,
        "thinking_level": resolved_thinking,
        "role": parent.get("role") or "primary",
        "last_person_key": parent.get("last_person_key"),
        "mode": resolved_mode,
        "tools_off": parent.get("tools_off") or "",
        "tools_on": parent.get("tools_on") or "",
    })
    row = get_session(child_id)
    assert row is not None
    return row
