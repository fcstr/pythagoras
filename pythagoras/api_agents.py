"""HTTP routes for Multi-Agent management, Heartbeat, and Activity notes."""

from __future__ import annotations

import hmac
import os
import secrets
import time
from typing import Any, Optional

from . import agent_setup
from .activity import (
    add_note,
    delete_note,
    delete_notes_of,
    list_notes,
    mark_note_read,
    mark_notes_read,
    unread_notes,
)
from .agent import resolve_channel_session
from .agents import (
    DEFAULT_AGENT,
    AgentError,
    agent_of,
    channels_of,
    create_agent,
    deletable,
    delete_agent,
    get_agent,
    list_agents,
    rename_agent,
    resolve_session_agent,
    routines_of,
    set_voice,
)
from .db import DATA_DIR, _db_lock, delete_sessions, get_db, list_all_sessions
from .executors import EXECUTOR_KIND
from .heartbeat import heartbeat, set_heartbeat, watch_list
from .httpd import App, Response, error_response
from .live_events import nanoid
from .session_manager import sessions
from .subagents import subagents


def _load_or_create_internal_token() -> str:
    """Persist the loopback secret under DATA_DIR/run/internal.token (0600) so
    `pi` processes kept alive by `pythagoras-runner` continue authorizing
    `/api/internal/*` extension callbacks across portal restarts and live updates.
    """
    env_tok = (os.environ.get("PYTHAGORAS_INTERNAL_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    token_path = os.path.join(DATA_DIR, "run", "internal.token")
    try:
        os.makedirs(os.path.dirname(token_path), exist_ok=True)
        if os.path.isfile(token_path):
            with open(token_path, "r", encoding="utf-8") as f:
                existing = f.read().strip()
            if len(existing) >= 32:
                return existing
        tok = secrets.token_hex(32)
        try:
            fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(tok)
            return tok
        except FileExistsError:
            with open(token_path, "r", encoding="utf-8") as f:
                existing = f.read().strip()
            if len(existing) >= 32:
                return existing
            fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(tok)
            return tok
    except OSError:
        return secrets.token_hex(32)


# Shared loopback secret allowing portal-launched pi extensions (e.g. heartbeat
# `note_activity`, `ask_user`, `chat_history`, `subagent`, `kanban_*`) to call
# `/api/internal/*` endpoints without cookies, persisting across portal restarts.
INTERNAL_TOKEN = _load_or_create_internal_token()


def _failed(e: Exception) -> Response:
    if isinstance(e, AgentError):
        return error_response(e.status, str(e))
    return error_response(400, str(e) or e.__class__.__name__)


def agent_to_api(a: dict[str, Any], chats: int = 0) -> dict[str, Any]:
    return {
        "id": a["id"],
        "name": a["name"],
        "home": a["home"],
        "first": a["id"] == DEFAULT_AGENT,
        "initialised": agent_setup.is_initialised(a["home"]),
        "chats": chats,
        "channels": channels_of(a["id"]),
        "routines": routines_of(a["id"]),
        "voice": a.get("voice") or "",
        "unreadNotes": unread_notes(a["id"]),
        "heartbeat": {
            "minutes": a.get("heartbeat_minutes"),
            "quietStart": a.get("quiet_start") or "",
            "quietEnd": a.get("quiet_end") or "",
            "lastAt": a.get("last_heartbeat"),
            "status": a.get("heartbeat_status") or "",
            "running": heartbeat.is_running(a["id"]),
            "hasWatch": bool(watch_list(a)),
        },
        "createdAt": a.get("created_at"),
    }


def _sessions_for_agent(agent: dict[str, Any], all_sessions: Optional[list[dict]] = None) -> list[dict]:
    rows = all_sessions if all_sessions is not None else list_all_sessions()
    out: list[dict] = []
    for s in rows:
        explicit = s.get("agent_id")
        if explicit:
            if explicit == agent["id"]:
                out.append(s)
        else:
            owner = agent_of(s.get("workspace"))
            if owner and owner["id"] == agent["id"]:
                out.append(s)
    return out


def internal_agent_routes(app: App) -> None:
    """Loopback routes called by portal-managed pi extensions (mounted before cookie auth)."""

    @app.post("/api/internal/activity")
    def internal_activity_post(req):
        supplied = req.headers.get("X-Pythagoras-Internal") or ""
        if not supplied or not hmac.compare_digest(
            supplied.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8")
        ):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        agent_id = body.get("agentId")
        title = body.get("title")
        detail = body.get("detail") or ""
        session_id = body.get("sessionId")
        if not isinstance(agent_id, str) or not get_agent(agent_id):
            return error_response(404, "No such agent")
        if not isinstance(title, str) or not title.strip():
            return error_response(400, "title required")
        if not isinstance(detail, str):
            return error_response(400, "detail must be text")
        note = add_note(
            agent_id,
            session_id if isinstance(session_id, str) and session_id else None,
            title,
            detail,
        )
        return note


def _is_agent_conversation(s: dict[str, Any]) -> bool:
    """Top-level conversations belonging to an agent (direct/channel + listed sidebar chats)."""
    kind = s.get("kind")
    if kind not in ("agent", "task"):
        return False
    if s.get("parent_id"):
        return False
    if kind == "task" and not s.get("listed", 1):
        return False
    return True


def agents_routes(app: App) -> None:
    def _to_session_api(s: dict) -> dict:
        return {**s, "pinned": bool(s.get("pinned")), "live": sessions.is_running(s["id"])}

    @app.get("/api/agents")
    def agents_get(req):
        all_rows = list_all_sessions()
        counts: dict[str, int] = {}
        for s in all_rows:
            if not _is_agent_conversation(s):
                continue
            owner = resolve_session_agent(s)
            counts[owner["id"]] = counts.get(owner["id"], 0) + 1
        return {
            "agents": [agent_to_api(a, counts.get(a["id"], 0)) for a in list_agents()],
        }

    @app.post("/api/agents")
    def agents_post(req):
        body = req.json or {}
        try:
            agent = create_agent(body.get("name"))
            wizard = body.get("setup")
            if isinstance(wizard, dict):
                agent_setup.run_wizard(
                    {**wizard, "agentName": wizard.get("agentName") or agent["name"]},
                    agent["home"],
                )
            return agent_to_api(agent)
        except Exception as e:
            return _failed(e)

    @app.patch("/api/agents/:id")
    def agent_patch(req):
        try:
            agent = rename_agent(req.params["id"], (req.json or {}).get("name"))
            return agent_to_api(agent)
        except Exception as e:
            return _failed(e)

    @app.delete("/api/agents/:id")
    def agent_delete(req):
        agent_id = req.params["id"]
        delete_folder = req.query.get("deleteFolder") in ("1", "true") or bool(
            (req.json or {}).get("deleteFolder")
        )
        try:
            agent = deletable(agent_id)
            chats = _sessions_for_agent(agent)
            if heartbeat.is_running(agent_id) or any(sessions.is_busy(c["id"]) for c in chats):
                return error_response(409, "A chat for this agent is still working. Stop it first.")
            for chat in chats:
                subagents.stop_children_of(chat["id"])
                sessions.stop(chat["id"])
            delete_agent(agent_id, delete_folder=delete_folder)
            delete_notes_of(agent_id)
            deleted_ids = delete_sessions([chat["id"] for chat in chats])
            for sid in deleted_ids:
                try:
                    sessions.remove_files(sid)
                except Exception:
                    pass
            return {"ok": True, "sessionsDeleted": len(chats)}
        except Exception as e:
            return _failed(e)

    @app.put("/api/agents/:id/voice")
    def agent_voice_put(req):
        try:
            agent = set_voice(req.params["id"], (req.json or {}).get("voice"))
            return agent_to_api(agent)
        except Exception as e:
            return _failed(e)

    @app.get("/api/agents/:id/setup")
    def agent_id_setup_get(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        return agent_setup.agent_file_status(agent["home"])

    @app.post("/api/agents/:id/setup")
    def agent_id_setup_post(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        body = req.json or {}
        if not isinstance(body.get("agentName"), str) or not body["agentName"].strip():
            return error_response(400, "The agent needs a name")
        if not isinstance(body.get("userName"), str) or not body["userName"].strip():
            return error_response(400, "Who is it working for?")
        try:
            agent_setup.run_wizard(body, agent["home"])
            return agent_setup.agent_file_status(agent["home"])
        except Exception as e:
            return error_response(500, str(e))

    @app.put("/api/agents/:id/files/:name")
    def agent_id_file_put(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        content = (req.json or {}).get("content")
        if not isinstance(content, str):
            return error_response(400, "content required")
        try:
            agent_setup.write_agent_file(req.params["name"], content, agent["home"])
            return agent_setup.agent_file_status(agent["home"])
        except ValueError as e:
            return error_response(400, str(e))

    @app.get("/api/agents/:id/sessions")
    def agent_id_sessions_get(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        with _db_lock:
            channels = get_db().execute("SELECT id, slug, name, kind FROM channels").fetchall()
        by_slug = {c[1]: {"id": c[0], "slug": c[1], "name": c[2], "kind": c[3]} for c in channels}
        out = []
        for s in list_all_sessions():
            if not _is_agent_conversation(s):
                continue
            owner = resolve_session_agent(s)
            if owner["id"] != agent["id"]:
                continue
            slug = s.get("channel_slug")
            channel = None
            if slug:
                c = by_slug.get(slug)
                channel = {
                    "slug": slug,
                    "name": (c or {}).get("name") or slug,
                    "kind": (c or {}).get("kind"),
                    "present": c is not None,
                }
            out.append({**_to_session_api(s), "channel": channel})
        return {"agent": agent_to_api(agent, len(out)), "agentHome": agent["home"], "sessions": out}

    @app.post("/api/agents/:id/sessions")
    def agent_id_sessions_post(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        title = (req.json or {}).get("title")
        title = title.strip() if isinstance(title, str) and title.strip() else ""
        try:
            session, _created = resolve_channel_session(
                channel_slug="browser",
                key=nanoid(8),
                title=title or f"Chat {time.strftime('%Y-%m-%d %H:%M', time.gmtime())}",
                executor=EXECUTOR_KIND,
                home=agent["home"],
                agent_id=agent["id"],
            )
            return _to_session_api(session)
        except Exception as e:
            return error_response(500, str(e))

    # --- heartbeat & activity ---

    @app.put("/api/agents/:id/heartbeat")
    def agent_heartbeat_put(req):
        body = req.json or {}
        try:
            agent = set_heartbeat(
                req.params["id"],
                minutes=body.get("minutes"),
                quiet_start=body.get("quietStart"),
                quiet_end=body.get("quietEnd"),
            )
            return agent_to_api(agent)
        except Exception as e:
            return _failed(e)

    @app.post("/api/agents/:id/heartbeat/run")
    def agent_heartbeat_run(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        try:
            updated = heartbeat.run(agent, "manual")
            return {"ok": True, "agent": agent_to_api(updated)}
        except Exception as e:
            return _failed(e)

    @app.get("/api/agents/:id/activity")
    def agent_activity_get(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        notes = list_notes(agent["id"])
        return {
            "notes": notes,
            "unread": unread_notes(agent["id"]),
        }

    @app.post("/api/agents/:id/activity/read")
    def agent_activity_read_all(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        mark_notes_read(agent["id"])
        return {"ok": True, "unread": 0}

    @app.post("/api/agents/:id/activity/:noteId/read")
    def agent_activity_read_one(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        if not mark_note_read(agent["id"], req.params["noteId"]):
            return error_response(404, "Note not found")
        return {"ok": True, "unread": unread_notes(agent["id"])}

    @app.delete("/api/agents/:id/activity/:noteId")
    def agent_activity_delete(req):
        agent = get_agent(req.params["id"])
        if not agent:
            return error_response(404, "No such agent")
        if not delete_note(agent["id"], req.params["noteId"]):
            return error_response(404, "Note not found")
        return {"ok": True, "unread": unread_notes(agent["id"])}
