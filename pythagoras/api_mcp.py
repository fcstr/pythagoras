"""MCP servers, as configured for `pi-mcp-adapter` — port of api/mcp.ts.

The adapter reads several files in precedence order; the portal edits the
pi-global one at `<agentDir>/mcp.json`, because every session here shares an
agent home and a project-local `.mcp.json` would only reach one workspace.

The shape is the adapter's, not ours — entries are stored as given rather
than filtered through a whitelist, so a field a newer adapter understands
survives a round trip through this API.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from typing import Optional

from .httpd import App, error_response
from .pi_settings import pi_agent_dir
from .tool_lazy import VALID_EXPOSURES, get_lazy_config, set_lazy_config


def mcp_config_path() -> str:
    return os.path.join(pi_agent_dir(), "mcp.json")


ADAPTER = "pi-mcp-adapter"
NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")
mcp_lock = threading.RLock()


def _atomic_write_text(file: str, text: str) -> None:
    parent = os.path.dirname(os.path.abspath(file))
    os.makedirs(parent, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".mcp-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as handle:
            handle.write(text)
            handle.flush()
        os.replace(temp, file)
    except Exception:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _strip_comments(text: str) -> str:
    """The adapter parses its config with strip-json-comments, so a hand-written
    file may carry comments and still be valid to it. Refusing to read one
    would make the panel wrong about a working setup.
    """
    out: list[str] = []
    in_string = False
    quote = ""
    i = 0
    while i < len(text):
        char = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_string:
            out.append(char)
            if char == "\\":
                out.append(nxt)
                i += 1
            elif char == quote:
                in_string = False
            i += 1
            continue
        if char in ("'", '"'):
            in_string = True
            quote = char
            out.append(char)
            i += 1
            continue
        if char == "/" and nxt == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
            i += 1  # past the newline itself
            out.append("\n")
            continue
        if char == "/" and nxt == "*":
            i += 2
            while i < len(text) and not (text[i] == "*" and i + 1 < len(text) and text[i + 1] == "/"):
                i += 1
            i += 2  # past the closing */
            continue
        out.append(char)
        i += 1
    return "".join(out)


def read_mcp_file() -> dict:
    file = mcp_config_path()
    if not os.path.exists(file):
        return {"config": {"mcpServers": {}}, "raw": ""}
    with open(file, encoding="utf8") as handle:
        raw = handle.read()
    try:
        parsed = json.loads(_strip_comments(raw))
        config = parsed if isinstance(parsed, dict) else {"mcpServers": {}}
        if not isinstance(config.get("mcpServers"), dict):
            config["mcpServers"] = {}
        return {"config": config, "raw": raw}
    except ValueError as error:
        # Hand it back unparsed rather than silently starting from scratch —
        # the raw editor is how a broken file gets fixed, and overwriting it
        # would destroy the servers someone already configured.
        return {"config": {"mcpServers": {}}, "raw": raw, "error": str(error)}


def write_mcp_file(config: dict) -> None:
    with mcp_lock:
        file = mcp_config_path()
        _atomic_write_text(file, json.dumps(config, indent=2) + "\n")


def write_mcp_raw(content: str) -> None:
    with mcp_lock:
        file = mcp_config_path()
        _atomic_write_text(file, content if content.endswith("\n") else content + "\n")


def _adapter_installed() -> bool:
    """Is the adapter installed? Without it, none of this configuration does anything."""
    try:
        result = subprocess.run(
            ["pi", "list"], timeout=60, capture_output=True, text=True, check=True
        )
        return ADAPTER in result.stdout
    except Exception:
        return False


def _transport_of(entry: dict) -> str:
    """stdio, http and socket are mutually exclusive in the adapter."""
    if isinstance(entry.get("command"), str) and entry["command"]:
        return "stdio"
    if isinstance(entry.get("url"), str) and entry["url"]:
        return "http"
    if isinstance(entry.get("socket"), str) and entry["socket"]:
        return "socket"
    return "unknown"


def _validate_entry(entry: object) -> Optional[str]:
    if not isinstance(entry, dict):
        return "Server must be an object"
    transports = [
        key for key in ("command", "url", "socket")
        if isinstance(entry.get(key), str) and entry[key].strip()
    ]
    if not transports:
        return "Needs a command, a url or a socket path"
    if len(transports) > 1:
        return f'Only one of command, url or socket — got {", ".join(transports)}'
    if "args" in entry and not isinstance(entry["args"], list):
        return "args must be a list"
    return None


def has_deferred_mcp_servers() -> bool:
    """True when any enabled MCP server in `mcp.json` uses deferred (`tool_search`) exposure."""
    state = read_mcp_file()
    entries = (state.get("config") or {}).get("mcpServers") or {}
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("disabled") is True:
            continue
        if str(entry.get("exposure") or "").strip().lower() == "deferred":
            return True
    return False


def _exposure_of(entry: dict) -> str:
    raw = str(entry.get("exposure") or "").strip().lower()
    if raw == "codemode-deferred":
        return "codemode"
    return raw if raw in VALID_EXPOSURES else "codemode"


def mcp_routes(app: App) -> None:
    @app.get("/api/mcp")
    def mcp_get(req):
        try:
            state = read_mcp_file()
            config = state["config"]
            servers = [
                {
                    "name": name,
                    "entry": entry,
                    "transport": _transport_of(entry),
                    "disabled": entry.get("disabled") is True,
                    "exposure": _exposure_of(entry),
                    "description": entry.get("description") if isinstance(entry.get("description"), str) else "",
                }
                for name, entry in config["mcpServers"].items()
            ]
            lazy = get_lazy_config()
            return {
                "path": mcp_config_path(),
                "exists": os.path.exists(mcp_config_path()),
                "adapterInstalled": _adapter_installed(),
                "adapterSpec": f"npm:{ADAPTER}",
                "servers": servers,
                "settings": config.get("settings") or {},
                "autoEnableCodemode": config.get("autoEnableCodemode") is not False,
                "lazy": lazy,
                "raw": state["raw"],
                "parseError": state.get("error"),
            }
        except Exception as error:
            return error_response(500, str(error))

    @app.put("/api/mcp/servers/:name/exposure")
    def mcp_server_exposure_put(req):
        """Set a single MCP server's exposure (`deferred` | `codemode` | `direct` | `hidden`)."""
        name = req.params["name"]
        body = req.json or {}
        exposure = str(body.get("exposure") or "").strip().lower()
        if exposure not in VALID_EXPOSURES:
            return error_response(400, f"exposure must be one of: {', '.join(VALID_EXPOSURES)}")
        with mcp_lock:
            state = read_mcp_file()
            if state.get("error"):
                return error_response(409, f'Fix the file first: {state["error"]}')
            config = state["config"]
            entry = config["mcpServers"].get(name)
            if not isinstance(entry, dict):
                return error_response(404, f'No MCP server called "{name}"')
            updated = {**entry, "exposure": exposure}
            if isinstance(body.get("description"), str):
                desc = body["description"].strip()
                if desc:
                    updated["description"] = desc
                else:
                    updated.pop("description", None)
            config["mcpServers"][name] = updated
            try:
                write_mcp_file(config)
                return {"ok": True, "name": name, "exposure": exposure}
            except OSError as error:
                return error_response(500, str(error))

    @app.get("/api/mcp/lazy")
    def mcp_lazy_get(req):
        state = read_mcp_file()
        config = state["config"]
        return {
            **get_lazy_config(),
            "autoEnableCodemode": config.get("autoEnableCodemode") is not False,
        }

    @app.put("/api/mcp/lazy")
    def mcp_lazy_put(req):
        body = req.json or {}
        if not isinstance(body, dict):
            return error_response(400, "Expected JSON object")
        cfg = set_lazy_config(
            limits=body.get("limits") if "limits" in body else None,
            marks=body.get("marks") if "marks" in body else None,
        )
        with mcp_lock:
            state = read_mcp_file()
            config = state["config"]
            changed_file = False
            if isinstance(body.get("autoEnableCodemode"), bool):
                config["autoEnableCodemode"] = body["autoEnableCodemode"]
                changed_file = True
            if body.get("applyToServers") is True and not state.get("error"):
                marks = cfg["marks"]
                for srv_name, entry in config["mcpServers"].items():
                    if not isinstance(entry, dict):
                        continue
                    mark = marks.get(srv_name)
                    if mark == "lazy":
                        entry["exposure"] = "deferred"
                        changed_file = True
                    elif mark == "direct":
                        entry["exposure"] = "direct"
                        changed_file = True
            if changed_file:
                try:
                    write_mcp_file(config)
                except OSError as error:
                    return error_response(500, str(error))
            return {
                **cfg,
                "autoEnableCodemode": config.get("autoEnableCodemode") is not False,
            }

    @app.put("/api/mcp/servers/:name")
    def mcp_server_put(req):
        """Create or replace one server. `from` renames an existing entry."""
        name = req.params["name"]
        body = req.json or {}
        from_name = body.get("from") if isinstance(body.get("from"), str) else None
        if not NAME_RE.match(name):
            return error_response(400, "Name must be letters, digits, dot, dash or underscore")
        problem = _validate_entry(body.get("entry"))
        if problem:
            return error_response(400, problem)

        with mcp_lock:
            state = read_mcp_file()
            if state.get("error"):
                return error_response(409, f'Fix the file first: {state["error"]}')
            config = state["config"]
            if from_name and from_name != name:
                config["mcpServers"].pop(from_name, None)
            config["mcpServers"][name] = body["entry"]
            try:
                write_mcp_file(config)
                return {"ok": True}
            except OSError as error:
                return error_response(500, str(error))

    @app.delete("/api/mcp/servers/:name")
    def mcp_server_delete(req):
        with mcp_lock:
            state = read_mcp_file()
            if state.get("error"):
                return error_response(409, f'Fix the file first: {state["error"]}')
            state["config"]["mcpServers"].pop(req.params["name"], None)
            try:
                write_mcp_file(state["config"])
                return {"ok": True}
            except OSError as error:
                return error_response(500, str(error))

    @app.put("/api/mcp/settings")
    def mcp_settings_put(req):
        """Adapter-wide settings — the `settings` object beside `mcpServers`."""
        settings = (req.json or {}).get("settings")
        if not isinstance(settings, dict):
            return error_response(400, "settings must be an object")
        with mcp_lock:
            state = read_mcp_file()
            if state.get("error"):
                return error_response(409, f'Fix the file first: {state["error"]}')
            config = state["config"]
            if not settings:
                config.pop("settings", None)
            else:
                config["settings"] = settings
            try:
                write_mcp_file(config)
                return {"ok": True}
            except OSError as error:
                return error_response(500, str(error))

    @app.post("/api/mcp/import")
    def mcp_import(req):
        """Merge a pasted config. Every MCP server's README hands out the same
        blob, so accepting it directly beats retyping it into a form field by
        field.
        """
        text = (req.json or {}).get("text")
        if not isinstance(text, str) or not text.strip():
            return error_response(400, "Nothing to import")

        try:
            parsed = json.loads(_strip_comments(text))
        except ValueError as error:
            return error_response(400, f"Not valid JSON: {error}")
        if not isinstance(parsed, dict):
            return error_response(400, "Expected a JSON object")

        # Either the whole file, or just the servers map, or a single entry.
        incoming = (
            parsed["mcpServers"] if isinstance(parsed.get("mcpServers"), dict) else parsed
        )

        with mcp_lock:
            state = read_mcp_file()
            if state.get("error"):
                return error_response(409, f'Fix the file first: {state["error"]}')
            config = state["config"]

            added: list[str] = []
            skipped: list[dict] = []
            for name, entry in incoming.items():
                if name in ("settings", "imports"):
                    continue
                if not NAME_RE.match(name):
                    skipped.append({"name": name, "reason": "Unusable name"})
                    continue
                problem = _validate_entry(entry)
                if problem:
                    skipped.append({"name": name, "reason": problem})
                    continue
                config["mcpServers"][name] = entry
                added.append(name)
            if not added and not skipped:
                return error_response(400, "No servers found in that JSON")
            try:
                if added:
                    write_mcp_file(config)
                return {"ok": True, "added": added, "skipped": skipped}
            except OSError as error:
                return error_response(500, str(error))

    @app.put("/api/mcp/raw")
    def mcp_raw_put(req):
        """The escape hatch: the file itself, for anything the forms do not cover."""
        content = (req.json or {}).get("content")
        if not isinstance(content, str):
            return error_response(400, "content required")
        try:
            json.loads(_strip_comments(content))
        except ValueError as error:
            return error_response(400, f"Not valid JSON: {error}")
        try:
            write_mcp_raw(content)
            return {"ok": True}
        except OSError as error:
            return error_response(500, str(error))
