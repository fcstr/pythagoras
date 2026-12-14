"""Multiple named agents — each with its own home directory, identity, memory,
heartbeat, and voice.

The first agent is always `home`, mapped to AGENT_HOME so existing installs
keep working unchanged. Additional agents live under `<dirname(AGENT_HOME)>/agents/<id>`.
"""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from typing import Any, Optional

from .agent import agent_home
from .db import _db_lock, _row, _rows, get_db
from .projects import is_within
from .voice_presets import read_voice

DEFAULT_AGENT = "home"


class AgentError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def agents_root() -> str:
    """Directory holding homes for non-default agents (sibling to AGENT_HOME)."""
    return os.path.join(os.path.dirname(agent_home()), "agents")


def _placed(row: dict[str, Any]) -> dict[str, Any]:
    """Ensure the default agent always points to the current AGENT_HOME."""
    if row["id"] == DEFAULT_AGENT:
        return {**row, "home": agent_home()}
    return row


def list_agents() -> list[dict[str, Any]]:
    with _db_lock:
        rows = _rows(
            get_db().execute(
                "SELECT * FROM agents ORDER BY (id = 'home') DESC, created_at ASC, name ASC"
            )
        )
    return [_placed(r) for r in rows]


def get_agent(agent_id: str) -> Optional[dict[str, Any]]:
    if not agent_id:
        return None
    with _db_lock:
        row = _row(get_db().execute("SELECT * FROM agents WHERE id = ?", (agent_id,)))
    return _placed(row) if row else None


def default_agent() -> dict[str, Any]:
    found = get_agent(DEFAULT_AGENT)
    if found:
        return found
    all_agents = list_agents()
    if all_agents:
        return all_agents[0]
    home = agent_home()
    with _db_lock:
        get_db().execute(
            "INSERT OR IGNORE INTO agents (id, name, home) VALUES ('home', 'Home', ?)",
            (home,),
        )
    return get_agent(DEFAULT_AGENT) or {"id": DEFAULT_AGENT, "name": "Home", "home": home}


def agent_at(home: str) -> Optional[dict[str, Any]]:
    target = os.path.abspath(home)
    return next((a for a in list_agents() if os.path.abspath(a["home"]) == target), None)


def agent_of(workspace: Optional[str]) -> Optional[dict[str, Any]]:
    """The agent whose home holds `workspace` (deepest match wins)."""
    if not workspace:
        return None
    resolved = os.path.abspath(workspace)
    candidates = sorted(list_agents(), key=lambda a: len(os.path.abspath(a["home"])), reverse=True)
    for agent in candidates:
        if is_within(os.path.abspath(agent["home"]), resolved):
            return agent
    return None


def resolve_session_agent(session: dict[str, Any]) -> dict[str, Any]:
    """Resolve the agent owning a session: explicit `agent_id` first, then workspace home, then default."""
    explicit = session.get("agent_id")
    if explicit:
        found = get_agent(explicit)
        if found:
            return found
    by_ws = agent_of(session.get("workspace"))
    if by_ws:
        return by_ws
    return default_agent()


def slug_of(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40]
    return s or "agent"


def _check_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise AgentError("An agent needs a name", 400)
    cleaned = name.strip()
    if len(cleaned) > 60:
        raise AgentError("An agent's name is at most 60 characters", 400)
    return cleaned


def create_agent(name: Any) -> dict[str, Any]:
    """Create a new agent with its own home directory under `agents_root()`."""
    cleaned = _check_name(name)
    taken = {a["id"] for a in list_agents()}
    base = slug_of(cleaned)
    agent_id = base
    n = 2
    while agent_id in taken or agent_id == DEFAULT_AGENT:
        agent_id = f"{base}-{n}"
        n += 1
    home = os.path.abspath(os.path.join(agents_root(), agent_id))
    os.makedirs(home, exist_ok=True)
    with _db_lock:
        get_db().execute(
            "INSERT INTO agents (id, name, home) VALUES (?, ?, ?)",
            (agent_id, cleaned, home),
        )
    created = get_agent(agent_id)
    assert created is not None
    return created


def rename_agent(agent_id: str, name: Any) -> dict[str, Any]:
    if not get_agent(agent_id):
        raise AgentError("No such agent", 404)
    cleaned = _check_name(name)
    with _db_lock:
        get_db().execute("UPDATE agents SET name = ? WHERE id = ?", (cleaned, agent_id))
    updated = get_agent(agent_id)
    assert updated is not None
    return updated


def set_voice(agent_id: str, voice: Any) -> dict[str, Any]:
    if not get_agent(agent_id):
        raise AgentError("No such agent", 404)
    if not isinstance(voice, str):
        raise AgentError("Choose a voice", 400)
    cleaned = voice.strip()
    if cleaned and cleaned != "design":
        try:
            read_voice(cleaned)
        except Exception:
            raise AgentError("That voice is not in the voice library", 400)
    with _db_lock:
        get_db().execute("UPDATE agents SET voice = ? WHERE id = ?", (cleaned or None, agent_id))
    updated = get_agent(agent_id)
    assert updated is not None
    return updated


def channels_of(agent_id: str) -> list[dict[str, Any]]:
    with _db_lock:
        return _rows(
            get_db().execute(
                "SELECT slug, name FROM channels WHERE agent_id = ? OR (agent_id = '' AND ? = 'home')",
                (agent_id, agent_id),
            )
        )


def routines_of(agent_id: str) -> list[dict[str, Any]]:
    with _db_lock:
        return _rows(
            get_db().execute(
                "SELECT slug, name FROM routines WHERE agent_id = ? OR (agent_id = '' AND ? = 'home')",
                (agent_id, agent_id),
            )
        )


def deletable(agent_id: str) -> dict[str, Any]:
    agent = get_agent(agent_id)
    if not agent:
        raise AgentError("No such agent", 404)
    if agent_id == DEFAULT_AGENT:
        raise AgentError("The first agent cannot be deleted. It can be renamed.", 409)
    chans = channels_of(agent_id)
    if chans:
        names = ", ".join(c["name"] for c in chans)
        verb = "talks" if len(chans) == 1 else "talk"
        pronoun = "it" if len(chans) == 1 else "them"
        raise AgentError(f"{names} {verb} as this agent. Give {pronoun} another agent first.", 409)
    routs = routines_of(agent_id)
    if routs:
        names = ", ".join(r["name"] for r in routs)
        verb = "runs" if len(routs) == 1 else "run"
        pronoun = "it" if len(routs) == 1 else "them"
        raise AgentError(f"{names} {verb} as this agent. Give {pronoun} another agent first.", 409)
    return agent


def delete_agent(agent_id: str, *, delete_folder: bool = False) -> dict[str, Any]:
    """Remove an agent row (and optionally its home folder under `agents_root()`)."""
    agent = deletable(agent_id)
    with _db_lock:
        get_db().execute("DELETE FROM agents WHERE id = ?", (agent_id,))
    root = os.path.abspath(agents_root())
    home = os.path.abspath(agent["home"])
    if delete_folder and is_within(root, home) and home != root and os.path.exists(home):
        shutil.rmtree(home)
    return agent


def channel_agent_home(agent_id: Optional[str]) -> str:
    agent = get_agent(agent_id) if agent_id else None
    return (agent or default_agent())["home"]
