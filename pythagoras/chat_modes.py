"""Chat modes & per-chat tool switches — Standard, Code, Plan (read-only),
and user-defined custom modes with instructions, tool layers, model/effort,
and temperature.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

from .db import _db_lock, _row, _rows, get_db

STANDARD = "standard"

KNOWN_TOOLS: tuple[dict[str, str], ...] = (
    {"name": "read", "group": "Built-in", "description": "Read files and images"},
    {"name": "write", "group": "Built-in", "description": "Create or overwrite files"},
    {"name": "edit", "group": "Built-in", "description": "Targeted file edits"},
    {"name": "bash", "group": "Built-in", "description": "Run shell commands"},
    {"name": "grep", "group": "Built-in", "description": "Search file contents"},
    {"name": "find", "group": "Built-in", "description": "Find files by pattern"},
    {"name": "ls", "group": "Built-in", "description": "List directory entries"},
    {"name": "subagent", "group": "Swarm", "description": "Delegate, steer, or continue a subagent"},
    {"name": "subagents", "group": "Swarm", "description": "List/stop subagents and discover agents"},
    {"name": "ask_user", "group": "Interaction", "description": "Ask the user a structured question"},
    {"name": "chat_history", "group": "Memory", "description": "List, read, and search past chats"},
    {"name": "kanban_boards", "group": "Kanban", "description": "List kanban boards and card counts"},
    {"name": "kanban_board", "group": "Kanban", "description": "Read a kanban board's columns and cards"},
    {"name": "kanban_create_board", "group": "Kanban", "description": "Create a new kanban board"},
    {"name": "kanban_add_column", "group": "Kanban", "description": "Add a column to a kanban board"},
    {"name": "kanban_add_card", "group": "Kanban", "description": "Add a card to a kanban board"},
    {"name": "kanban_update_card", "group": "Kanban", "description": "Edit a kanban card or add a progress note"},
    {"name": "kanban_move_card", "group": "Kanban", "description": "Move or reorder a kanban card"},
    {"name": "kanban_archive_card", "group": "Kanban", "description": "Archive a completed kanban card"},
    {"name": "doc_list", "group": "Documents", "description": "List Markdown documents in this workspace"},
    {"name": "doc_read", "group": "Documents", "description": "Read a document, its revision, and comment threads"},
    {"name": "doc_create", "group": "Documents", "description": "Create a new Markdown document in documents/"},
    {"name": "doc_edit", "group": "Documents", "description": "Apply quoted edits to a document at a specific revision"},
    {"name": "doc_comment", "group": "Documents", "description": "Comment, reply, or resolve a thread on a document"},
    {"name": "generate_image", "group": "Media", "description": "Generate an image from a prompt and display it in chat"},
    {"name": "edit_image", "group": "Media", "description": "Edit an existing workspace image and display the result"},
    {"name": "generate_video", "group": "Media", "description": "Generate a video clip from a prompt or starting frame"},
    {"name": "show_image", "group": "Media", "description": "Display an existing workspace image inline in chat"},
    {"name": "show_video", "group": "Media", "description": "Display an existing workspace video inline in chat"},
    {"name": "semantic_map", "group": "Semantic", "description": "Clustered vector map of workspace symbols and memory"},
    {"name": "semantic_search", "group": "Semantic", "description": "Hybrid vector + symbol search returning compact Node IDs"},
    {"name": "semantic_navigate", "group": "Semantic", "description": "Navigate by Node ID: near, bridge, steer (toward/away), or AST graph"},
    {"name": "semantic_expand", "group": "Semantic", "description": "Progressive zoom (signature / skeleton / full) on exact Node IDs"},
    {"name": "semantic_recall", "group": "Semantic", "description": "Recall semantically compacted conversation turns and symbol anchors"},
)

KNOWN_TOOL_NAMES = frozenset(t["name"] for t in KNOWN_TOOLS)

# Tools that are only loaded when explicitly enabled by a chat mode (toolsOn),
# per-chat tools_on override, or global semantic compaction.
OPT_IN_TOOL_NAMES = frozenset({
    "semantic_map",
    "semantic_search",
    "semantic_navigate",
    "semantic_expand",
    "semantic_recall",
})

BUILTIN_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "standard",
        "name": "Standard",
        "builtin": True,
        "description": "General-purpose chat with all default tools enabled.",
        "instructions": "",
        "toolsOff": [],
        "toolsOn": [],
        "provider": None,
        "model": None,
        "thinkingLevel": None,
        "temperature": None,
    },
    {
        "id": "code",
        "name": "Code",
        "builtin": True,
        "description": "Focused software engineering mode: inspect, implement cleanly, and verify with tests.",
        "instructions": (
            "# Chat Mode: Code\n\n"
            "You are working in Code mode. Focus on direct, minimal, verifiable engineering changes:\n"
            "- Inspect relevant files before editing; match existing conventions and types.\n"
            "- Keep changes scoped to the request without unrelated refactors.\n"
            "- Run tests, typechecks, or builds to verify changes before reporting completion."
        ),
        "toolsOff": [],
        "toolsOn": [],
        "provider": None,
        "model": None,
        "thinkingLevel": None,
        "temperature": None,
    },
    {
        "id": "plan",
        "name": "Plan (Read-Only)",
        "builtin": True,
        "description": "Read-only architecture, review, and research mode (write, edit, and bash disabled).",
        "instructions": (
            "# Chat Mode: Plan (Read-Only)\n\n"
            "You are in read-only Plan mode. File writes, edits, and shell execution are disabled.\n"
            "- Inspect the codebase thoroughly using read, grep, find, and ls.\n"
            "- Produce clear, concrete plans, architectural analyses, or code reviews referencing exact file paths."
        ),
        "toolsOff": ["write", "edit", "bash"],
        "toolsOn": [],
        "provider": None,
        "model": None,
        "thinkingLevel": None,
        "temperature": None,
    },
    {
        "id": "semantic",
        "name": "Semantic (Experimental)",
        "builtin": True,
        "description": "Vector-space & AST-graph exploration mode: raw read/grep/find/ls replaced by semantic tools + semantic compaction.",
        "instructions": (
            "# Chat Mode: Semantic (Experimental)\n\n"
            "You are working in Semantic mode. Raw file reading and text grepping (`read`, `grep`, `find`, `ls`) are disabled; "
            "explore the codebase and archived conversation memory through the Semantic Context Framework:\n"
            "1. Start broad with `semantic_map` to see conceptual clusters and representative Node IDs (solves unknown-unknowns).\n"
            "2. Enter a topic with `semantic_search` — it returns compact Node IDs, signatures, and graph edge counts.\n"
            "3. Navigate purely by Node ID with `semantic_navigate`:\n"
            "   - `mode='near'` for embedding neighbors,\n"
            "   - `mode='bridge'` to find nodes sitting geometrically between two concepts,\n"
            "   - `mode='steer'` (`toward=[...]`, `away=[...]`) for vector arithmetic without guessing keywords,\n"
            "   - `mode='graph'` for exact structural edges (`imports`, `calls`, `contains`, `touched_in_turn`).\n"
            "4. Zoom in progressively with `semantic_expand` (`signature` → `skeleton` → `full` with line numbers) before calling `edit` or `write`.\n"
            "5. After conversation compaction, use `semantic_recall` or the Semantic Working Set Node IDs to pull back archived turns and symbol anchors on demand."
        ),
        "toolsOff": ["read", "grep", "find", "ls"],
        "toolsOn": [
            "semantic_map",
            "semantic_search",
            "semantic_navigate",
            "semantic_expand",
            "semantic_recall",
        ],
        "provider": None,
        "model": None,
        "thinkingLevel": None,
        "temperature": None,
    },
)

BUILTIN_IDS = frozenset(m["id"] for m in BUILTIN_MODES)


class ModeError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def parse_tool_list(raw: Any) -> list[str]:
    """Parse newline- or comma-separated tool names or a list of strings into deduplicated sorted names."""
    if raw is None:
        return []
    if isinstance(raw, str):
        items = re.split(r"[\n,]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x) for x in raw]
    else:
        raise ModeError("Tool list must be an array of tool names", 400)
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        name = item.strip()
        if not name:
            continue
        if not re.match(r"^[A-Za-z0-9_.:/*-]{1,80}$", name):
            raise ModeError(f'Invalid tool name "{name}"', 400)
        if name not in seen:
            seen.add(name)
            out.append(name)
    out.sort()
    return out


def format_tool_list(names: list[str]) -> str:
    return "\n".join(parse_tool_list(names))


def _row_to_mode(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "builtin": False,
        "description": row.get("description") or "",
        "instructions": row.get("instructions") or "",
        "toolsOff": parse_tool_list(row.get("tools_off")),
        "toolsOn": parse_tool_list(row.get("tools_on")),
        "provider": row.get("provider"),
        "model": row.get("model"),
        "thinkingLevel": row.get("thinking_level"),
        "temperature": row.get("temperature"),
        "createdAt": row.get("created_at"),
        "updatedAt": row.get("updated_at"),
    }


def _slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40]
    return s or "mode"


def list_modes() -> list[dict[str, Any]]:
    with _db_lock:
        rows = _rows(get_db().execute("SELECT * FROM chat_modes ORDER BY created_at ASC, name ASC"))
    return [dict(m) for m in BUILTIN_MODES] + [_row_to_mode(r) for r in rows]


def get_mode(mode_id: Optional[str]) -> Optional[dict[str, Any]]:
    key = (mode_id or "").strip() or STANDARD
    for b in BUILTIN_MODES:
        if b["id"] == key:
            return dict(b)
    with _db_lock:
        row = _row(get_db().execute("SELECT * FROM chat_modes WHERE id = ?", (key,)))
    return _row_to_mode(row) if row else None


def _validate_temperature(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ModeError("Temperature must be a number between 0 and 2", 400)
    val = float(raw)
    if val < 0.0 or val > 2.0:
        raise ModeError("Temperature must be between 0.0 and 2.0", 400)
    return round(val, 3)


def _validate_fields(body: dict[str, Any], *, require_name: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if require_name or "name" in body:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ModeError("Mode name is required", 400)
        cleaned = name.strip()
        if len(cleaned) > 60:
            raise ModeError("Mode name is at most 60 characters", 400)
        out["name"] = cleaned

    if "description" in body:
        desc = body.get("description")
        if desc is None:
            out["description"] = ""
        elif isinstance(desc, str):
            out["description"] = desc.strip()[:300]
        else:
            raise ModeError("description must be text", 400)

    if "instructions" in body:
        instr = body.get("instructions")
        if instr is None:
            out["instructions"] = ""
        elif isinstance(instr, str):
            if len(instr) > 40_000:
                raise ModeError("Mode instructions are limited to 40,000 characters", 400)
            out["instructions"] = instr.strip()
        else:
            raise ModeError("instructions must be text", 400)

    if "toolsOff" in body:
        out["tools_off"] = format_tool_list(parse_tool_list(body.get("toolsOff")))
    if "toolsOn" in body:
        out["tools_on"] = format_tool_list(parse_tool_list(body.get("toolsOn")))

    for api_key, db_key in (("provider", "provider"), ("model", "model"), ("thinkingLevel", "thinking_level")):
        if api_key in body:
            v = body.get(api_key)
            if v is None or v == "":
                out[db_key] = None
            elif isinstance(v, str):
                out[db_key] = v.strip() or None
            else:
                raise ModeError(f"{api_key} must be text", 400)

    if "temperature" in body:
        out["temperature"] = _validate_temperature(body.get("temperature"))

    return out


def create_mode(body: dict[str, Any]) -> dict[str, Any]:
    fields = _validate_fields(body, require_name=True)
    taken = {m["id"] for m in list_modes()}
    base = _slug(fields["name"])
    mode_id = base
    n = 2
    while mode_id in taken or mode_id in BUILTIN_IDS:
        mode_id = f"{base}-{n}"
        n += 1
    with _db_lock:
        get_db().execute(
            "INSERT INTO chat_modes "
            "(id, name, description, instructions, tools_off, tools_on, provider, model, thinking_level, temperature) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                mode_id,
                fields["name"],
                fields.get("description", ""),
                fields.get("instructions", ""),
                fields.get("tools_off", ""),
                fields.get("tools_on", ""),
                fields.get("provider"),
                fields.get("model"),
                fields.get("thinking_level"),
                fields.get("temperature"),
            ),
        )
    created = get_mode(mode_id)
    assert created is not None
    return created


def update_mode(mode_id: str, body: dict[str, Any]) -> dict[str, Any]:
    if mode_id in BUILTIN_IDS:
        raise ModeError("Built-in modes cannot be edited; create a custom mode instead", 400)
    existing = get_mode(mode_id)
    if not existing:
        raise ModeError(f'No such mode "{mode_id}"', 404)
    fields = _validate_fields(body, require_name=False)
    if fields:
        sets = [f"{k} = ?" for k in fields] + ["updated_at = datetime('now')"]
        vals = list(fields.values()) + [mode_id]
        with _db_lock:
            get_db().execute(f"UPDATE chat_modes SET {', '.join(sets)} WHERE id = ?", vals)
    updated = get_mode(mode_id)
    assert updated is not None
    return updated


def delete_mode(mode_id: str) -> None:
    if mode_id in BUILTIN_IDS:
        raise ModeError("Built-in modes cannot be deleted", 400)
    if not get_mode(mode_id):
        raise ModeError(f'No such mode "{mode_id}"', 404)
    with _db_lock:
        d = get_db()
        d.execute("DELETE FROM chat_modes WHERE id = ?", (mode_id,))
        # Chats that were using the deleted mode fall back cleanly to standard.
        d.execute("UPDATE sessions SET mode = NULL WHERE mode = ?", (mode_id,))


def effective_excluded_tools(session: dict[str, Any]) -> list[str]:
    """Compute final sorted list of excluded tool names for `session`."""
    mode = get_mode(session.get("mode")) or BUILTIN_MODES[0]
    mode_off = set(mode.get("toolsOff") or [])
    sess_off = set(parse_tool_list(session.get("tools_off")))
    sess_on = set(parse_tool_list(session.get("tools_on")))
    # Mode disables tools, session can turn extra tools off or explicitly re-enable.
    excluded = (mode_off - sess_on) | sess_off
    return sorted(excluded)


def default_opt_in_tools_for_mode(
    mode: Optional[dict[str, Any]],
    *,
    semantic_compaction_all_modes: bool = False,
) -> set[str]:
    """Return opt-in tools active by default for `mode`."""
    m = mode or BUILTIN_MODES[0]
    mode_on = set(m.get("toolsOn") or []) & OPT_IN_TOOL_NAMES
    mode_off = set(m.get("toolsOff") or [])
    defaults = set(mode_on)
    if m.get("id") == "semantic" or semantic_compaction_all_modes:
        defaults.add("semantic_recall")
    return defaults - mode_off


def enabled_opt_in_tools(
    session: dict[str, Any],
    *,
    semantic_compaction_all_modes: Optional[bool] = None,
) -> list[str]:
    """Compute final sorted list of enabled opt-in tools (e.g. semantic_*) for `session`."""
    if semantic_compaction_all_modes is None:
        from .semantic import get_semantic_config

        semantic_compaction_all_modes = bool(get_semantic_config().get("semanticCompactionAllModes"))
    mode = get_mode(session.get("mode")) or BUILTIN_MODES[0]
    defaults = default_opt_in_tools_for_mode(
        mode,
        semantic_compaction_all_modes=semantic_compaction_all_modes,
    )
    sess_off = set(parse_tool_list(session.get("tools_off")))
    sess_on = set(parse_tool_list(session.get("tools_on"))) & OPT_IN_TOOL_NAMES
    return sorted((defaults | sess_on) - sess_off)


def session_tools_view(session: dict[str, Any]) -> dict[str, Any]:
    from .semantic import get_semantic_config

    compact_all = bool(get_semantic_config().get("semanticCompactionAllModes"))
    mode = get_mode(session.get("mode")) or BUILTIN_MODES[0]
    mode_off = set(mode.get("toolsOff") or [])
    sess_off = set(parse_tool_list(session.get("tools_off")))
    sess_on = set(parse_tool_list(session.get("tools_on")))
    excluded = set(effective_excluded_tools(session))
    default_opt_in = default_opt_in_tools_for_mode(
        mode,
        semantic_compaction_all_modes=compact_all,
    )
    active_opt_in = set(
        enabled_opt_in_tools(session, semantic_compaction_all_modes=compact_all)
    )

    is_child = bool(session.get("parent_id"))
    tools = []
    for t in KNOWN_TOOLS:
        name = t["name"]
        if is_child and name in ("subagent", "subagents"):
            continue
        if name in OPT_IN_TOOL_NAMES:
            is_enabled = name in active_opt_in
            is_default = name in default_opt_in
            tools.append({
                **t,
                "enabled": is_enabled,
                "optIn": True,
                "disabledByMode": (not is_default) and (not is_enabled),
                "overridden": is_enabled != is_default,
            })
        else:
            tools.append({
                **t,
                "enabled": name not in excluded,
                "optIn": False,
                "disabledByMode": name in mode_off and name not in sess_on,
                "overridden": name in sess_off or name in sess_on,
            })
    return {
        "mode": mode["id"],
        "modeName": mode["name"],
        "excluded": sorted(excluded),
        "toolsOff": sorted(sess_off),
        "toolsOn": sorted(sess_on),
        "semanticCompactActive": mode["id"] == "semantic" or compact_all,
        "tools": tools,
    }
