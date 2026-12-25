"""HTTP wiring — full Python backend for Pythagoras.

Routes for auth, global settings, workspaces, sessions, per-session config,
canvases, skills, channels, people, routines, packages, extensions, MCP,
browser, voice, terminal, the SSE event stream, and the static web UI.
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from typing import Any, Optional

from . import agent_setup
from .agent import agent_home, resolve_channel_session
from .agents import DEFAULT_AGENT, agent_of, default_agent, get_agent
from .api_agents import agents_routes, internal_agent_routes
from .api_browser import browser_routes, pin_connection
from .api_channels import channels_routes
from .api_docs import docs_routes, internal_docs_routes
from .api_extensions import extensions_routes
from .api_files import files_routes
from .api_git import git_routes
from .api_guard import guard_routes, internal_guard_routes
from .api_kanban import internal_kanban_routes, kanban_routes
from .api_mcp import mcp_routes
from .api_media import internal_media_routes, media_routes
from .api_models import models_routes, record_discovered_models
from .api_semantic import internal_semantic_routes, semantic_routes
from .media import media_store
from .api_modes_tools import internal_modes_routes, modes_and_tools_routes
from .api_ops import ops_routes
from .api_packages import packages_routes
from .api_people import people_routes
from .api_projects import projects_routes
from .api_routines import routines_routes
from .api_sandbox import sandbox_routes
from .api_skills import skills_routes
from .api_subagents import internal_subagent_routes, subagent_routes
from .api_terminal import terminal_routes
from .api_updater import updater, updater_routes
from .api_voice import start_maintenance as start_voice_maintenance, voice_routes
from .auth import (
    AUTH_ENABLED,
    auth_mode,
    auth_required,
    change_password,
    check_password,
    clear_cookie_value,
    is_authed,
    is_https_request,
    issue_cookie_value,
    needs_setup,
    password_is_short,
    require_auth,
    setup_initial_password,
)
from .http_security import bind_host, login_throttle
from .logs import install_log_capture
from .oidc import (
    OidcConfigError,
    clear_sso_settings,
    discover_provider,
    get_sso_settings,
    is_sso_only,
    oidc_flows,
    public_sso_view,
    save_sso_settings,
    validate_sso_input,
)
from .browser_frames import watch_browser_frames
from .browser_proxy import mount_browser_proxy
from .channel_supervisor import channel_supervisor
from .canvases import (
    canvas_events,
    create_canvas,
    delete_canvas,
    edit_canvas,
    list_canvases,
    persist_canvas,
)
from .chat_modes import STANDARD, get_mode
from .db import (
    create_session,
    delete_session,
    delete_sessions,
    event_time,
    events_before,
    events_since,
    get_db,
    get_session,
    get_setting_defaults,
    get_settings,
    get_stored_settings,
    list_all_sessions,
    list_sessions,
    replay_start,
    set_settings,
    update_session,
)
from .executors import EXECUTOR_KIND
from .heartbeat import heartbeat
from .httpd import App, Response, error_response, json_response, set_cookie_header
from .live_events import nanoid
from .llama_progress import start_llama_proxy
from .pi_builtins import get_builtin_commands
from .pi_settings import (
    COMPACTION_DEFAULTS,
    pi_settings_path,
    read_compaction_settings,
    write_compaction_settings,
)
from .projects import NEW_CHAT_TITLE, is_within, title_from
from .session_manager import SessionEditError, sessions
from .routine_supervisor import routine_supervisor
from .slug import is_valid_slug, slugify
from .subagents import subagents
from .tool_lazy import (
    build_lean_skills_prompt,
    delete_model_context_window,
    effective_context_window,
    get_context_window_config,
    get_lean_context,
    set_default_context_window,
    set_lean_context,
    set_model_context_window,
)

# WORKSPACE_ROOT is the new name; WORKSPACES_DIR still works for existing deploys.
WORKSPACE_ROOT = os.path.abspath(
    os.environ.get("WORKSPACE_ROOT") or os.environ.get("WORKSPACES_DIR") or "./data/workspaces"
)
PORT = int(os.environ.get("PORT", "3000"))
# How much of a long conversation a fresh page load replays.
#
# Small on purpose. Not a correctness limit — a reconnect with a cursor still
# receives everything it missed, and older events are fetched on demand as you
# scroll back. Replaying twenty thousand meant a refresh rendered the entire
# history and then visibly scrolled through it.
REPLAY_EVENTS = 1200
# Persistent place for CLIs, kept on PATH so pi and its tools can reach them.
BIN_DIR = os.path.abspath(os.environ.get("BIN_DIR", "./data/bin"))


def _err(e: Exception) -> Response:
    import traceback
    traceback.print_exc()
    return error_response(500, "Internal server error")


def _sse_headers() -> dict:
    return {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


def build_app(web_dist: Optional[str] = None) -> App:
    app = App()

    # --- auth ---

    def _cookie_headers(req, *, clear: bool = False) -> dict[str, str]:
        name, value, max_age = clear_cookie_value() if clear else issue_cookie_value()
        https = is_https_request(req)
        return {
            "Set-Cookie": set_cookie_header(
                name,
                value,
                max_age=max_age,
                same_site="None" if https else "Lax",
                secure=https,
                partitioned=https,
            ),
        }

    # Registered before the auth gate below: a browser that cannot reach these
    # can never sign in or complete first-run setup.
    @app.get("/api/auth/status")
    def auth_status(req):
        sso = public_sso_view()
        return {
            "authRequired": auth_required(),
            "authed": is_authed(req),
            "mode": auth_mode(),
            "needsSetup": needs_setup(),
            "passwordShort": password_is_short(),
            "sso": {
                "enabled": sso["enabled"],
                "only": sso["only"],
                "name": (sso["settings"] or {}).get("name") if sso["settings"] else None,
            },
        }

    @app.post("/api/auth/setup")
    def auth_setup(req):
        if not needs_setup():
            return error_response(409, "A password is already configured")
        body = req.json or {}
        err = setup_initial_password(body.get("password"))
        if err:
            return error_response(400, err)
        login_throttle.clear(req.client_ip)
        return json_response({"ok": True}, headers=_cookie_headers(req))

    @app.post("/api/auth/login")
    def auth_login(req):
        if not auth_required():
            return {"ok": True}
        if needs_setup():
            return error_response(409, "Set an initial password first")
        if is_sso_only():
            return error_response(403, "Password login is disabled — sign in with single sign-on")
        retry_after = login_throttle.check(req.client_ip)
        if retry_after is not None:
            return json_response(
                {"error": f"Too many login attempts. Try again in {retry_after}s."},
                status=429,
                headers={"Retry-After": str(retry_after)},
            )
        body = req.json or {}
        if not check_password(body.get("password")):
            return error_response(401, "Wrong password")
        login_throttle.clear(req.client_ip)
        return json_response({"ok": True}, headers=_cookie_headers(req))

    @app.post("/api/auth/logout")
    def auth_logout(req):
        end_url = oidc_flows.end_session_url()
        return json_response(
            {"ok": True, **({"endSessionUrl": end_url} if end_url else {})},
            headers=_cookie_headers(req, clear=True),
        )

    @app.get("/api/auth/oidc/start")
    def auth_oidc_start(req):
        if not auth_required():
            return Response(302, b"", headers={"Location": "/"})
        try:
            redirect_to = oidc_flows.begin()
        except OidcConfigError as e:
            return error_response(400, str(e))
        return Response(302, b"", headers={"Location": redirect_to, "Cache-Control": "no-store"})

    @app.get("/api/auth/oidc/callback")
    def auth_oidc_callback(req):
        import urllib.parse

        err_param = (req.query.get("error") or "").strip()
        if err_param:
            desc = (req.query.get("error_description") or err_param).strip()
            return Response(
                302,
                b"",
                headers={"Location": f"/?sso_error={urllib.parse.quote(desc[:200])}"},
            )
        code = (req.query.get("code") or "").strip()
        state = (req.query.get("state") or "").strip()
        if not code or not state:
            return error_response(400, "Missing OIDC code or state")
        try:
            oidc_flows.finish(code=code, state=state)
        except OidcConfigError as e:
            return Response(
                302,
                b"",
                headers={"Location": f"/?sso_error={urllib.parse.quote(str(e)[:200])}"},
            )
        headers = {**_cookie_headers(req), "Location": "/", "Cache-Control": "no-store"}
        return Response(302, b"", headers=headers)

    internal_agent_routes(app)
    internal_subagent_routes(app)
    internal_modes_routes(app)
    internal_kanban_routes(app)
    internal_docs_routes(app)
    internal_media_routes(app)
    internal_semantic_routes(app)
    internal_guard_routes(app)

    app.use("/api", require_auth)

    # --- authenticated password & SSO management ---

    @app.post("/api/auth/password")
    def auth_password_change(req):
        if not auth_required():
            return error_response(400, "Authentication is disabled")
        retry_after = login_throttle.check(req.client_ip)
        if retry_after is not None:
            return json_response(
                {"error": f"Too many attempts. Try again in {retry_after}s."},
                status=429,
                headers={"Retry-After": str(retry_after)},
            )
        body = req.json or {}
        status_code, err = change_password(body.get("currentPassword"), body.get("newPassword"))
        if err:
            return error_response(status_code, err)
        login_throttle.clear(req.client_ip)
        return json_response({"ok": True}, headers=_cookie_headers(req))

    @app.get("/api/auth/sso")
    def auth_sso_get(_req):
        return {**public_sso_view(), "mode": auth_mode()}

    @app.put("/api/auth/sso")
    def auth_sso_put(req):
        if auth_mode() != "password":
            return error_response(400, "Configure a password before setting up single sign-on")
        body = req.json or {}
        if not check_password(body.get("currentPassword")):
            return error_response(403, "The current password is wrong.")
        try:
            validated = validate_sso_input(body.get("settings"), existing=get_sso_settings())
            if body.get("skipDiscovery") is not True:
                discover_provider(validated["issuer"])
        except OidcConfigError as e:
            return error_response(400, str(e))
        save_sso_settings(validated, only=bool(body.get("only")))
        return {**public_sso_view(), "mode": auth_mode()}

    @app.delete("/api/auth/sso")
    def auth_sso_delete(req):
        body = req.json or {}
        if auth_mode() == "password" and not check_password(body.get("currentPassword")):
            return error_response(403, "The current password is wrong.")
        clear_sso_settings()
        return {**public_sso_view(), "mode": auth_mode()}

    # --- global settings (defaults for every new session) ---

    @app.get("/api/settings")
    def settings_get(req):
        # `stored` and `defaults` are separated so the UI can show an empty
        # field with the inherited value as a placeholder, instead of
        # pre-filling it and turning the next Save into a permanent pin.
        _, lean_stats = build_lean_skills_prompt()
        return {
            "settings": get_settings(),
            "stored": get_stored_settings(),
            "defaults": get_setting_defaults(),
            "piSettingsPath": pi_settings_path(),
            # pi's own, not the portal's — kept separate in the response so
            # the UI can say which file a value lives in.
            "compaction": read_compaction_settings(),
            "compactionDefaults": COMPACTION_DEFAULTS,
            "leanContext": get_lean_context(),
            "leanStats": lean_stats,
            "contextWindows": get_context_window_config(),
            "executor": EXECUTOR_KIND,
            "workspaceRoot": WORKSPACE_ROOT,
        }

    @app.put("/api/settings")
    def settings_put(req):
        body = req.json or {}
        patch = {}
        for key, field in (("provider", "provider"), ("model", "model"), ("thinkingLevel", "thinkingLevel")):
            value = body.get(key)
            if isinstance(value, str):
                patch[field] = value.strip()

        # The two live in different stores — the portal's database and pi's own
        # settings file — and there is no way to write both or neither, so a
        # request is not allowed to ask for both.
        keep = body.get("keepRecentTokens")
        wants_defaults = any(isinstance(body.get(k), str) for k in ("provider", "model", "thinkingLevel"))
        if keep is not None and wants_defaults:
            return error_response(
                400,
                "Save the session defaults and the compaction setting separately — they are stored in different files",
            )

        tokens: Optional[int] = None
        if keep is not None:
            try:
                tokens = int(keep)
            except (TypeError, ValueError):
                return error_response(400, "Keep recent must be between 1,000 and 500,000 tokens")
            if tokens < 1000 or tokens > 500_000:
                return error_response(400, "Keep recent must be between 1,000 and 500,000 tokens")

        if isinstance(body.get("leanContext"), bool):
            set_lean_context(body["leanContext"])

        if "defaultContextWindow" in body:
            try:
                set_default_context_window(body.get("defaultContextWindow"))
            except ValueError as e:
                return error_response(400, str(e))

        settings = set_settings(patch)

        # Compaction lives in pi's file rather than the portal's, because pi is
        # what reads it.
        compaction = (
            write_compaction_settings({"keepRecentTokens": tokens})
            if tokens is not None
            else read_compaction_settings()
        )

        # The provider and model defaults apply to sessions started from here
        # on. Compaction is pushed into open sessions as well — the session you
        # are looking at when you change it is the one you meant it for.
        refreshed = sessions.refresh_settings() if tokens is not None else 0
        _, lean_stats = build_lean_skills_prompt()
        return {
            "settings": settings,
            "compaction": compaction,
            "leanContext": get_lean_context(),
            "leanStats": lean_stats,
            "contextWindows": get_context_window_config(),
            "refreshed": refreshed,
            "note": (
                f"Compaction applied to {refreshed} open session{'s' if refreshed != 1 else ''}. Model and effort apply to newly started sessions."
                if tokens is not None
                else "Applies to newly started sessions"
            ),
        }

    @app.get("/api/context-windows")
    def context_windows_get(req):
        return get_context_window_config()

    @app.put("/api/context-windows")
    def context_windows_put(req):
        body = req.json or {}
        if "defaultContextWindow" in body and "model" not in body:
            try:
                set_default_context_window(body.get("defaultContextWindow"))
                return get_context_window_config()
            except ValueError as e:
                return error_response(400, str(e))
        model = body.get("model")
        if not isinstance(model, str) or not model.strip():
            return error_response(400, "model required")
        try:
            cfg = set_model_context_window(model, body.get("contextWindow"))
            sessions.refresh_settings()
            return cfg
        except ValueError as e:
            return error_response(400, str(e))

    @app.delete("/api/context-windows")
    def context_windows_delete(req):
        raw = req.query.get("model")
        model = (raw[0] if isinstance(raw, list) else (raw or "")).strip()
        if not model:
            return error_response(400, "model query param required")
        cfg = delete_model_context_window(model)
        sessions.refresh_settings()
        return cfg

    # --- workspaces ---

    @app.get("/api/workspaces")
    def workspaces_get(req):
        """Directories pi can be pointed at. Anything directly under WORKSPACE_ROOT."""
        if not os.path.isdir(WORKSPACE_ROOT):
            return {"root": WORKSPACE_ROOT, "workspaces": []}
        workspaces = []
        for name in sorted(os.listdir(WORKSPACE_ROOT)):
            if name.startswith("."):
                continue
            full = os.path.join(WORKSPACE_ROOT, name)
            if not os.path.isdir(full):
                continue
            workspaces.append({
                "name": name,
                "path": full,
                "isGit": os.path.exists(os.path.join(full, ".git")),
            })
        return {"root": WORKSPACE_ROOT, "workspaces": workspaces}

    @app.post("/api/workspaces")
    def workspaces_post(req):
        raw = (req.json or {}).get("name")
        if not isinstance(raw, str) or not raw.strip():
            return error_response(400, "name required")
        if "/" in raw or "\\" in raw or ".." in raw:
            return error_response(400, "Invalid workspace name")
        # "Cool Project" becomes the directory "cool-project", and that same
        # slug becomes the session title — one name drives both.
        name = slugify(raw)
        if not is_valid_slug(name):
            return error_response(400, f'"{raw}" does not produce a usable folder name')

        target = os.path.join(WORKSPACE_ROOT, name)
        if os.path.abspath(target) != target or not target.startswith(WORKSPACE_ROOT + os.sep):
            return error_response(400, "Invalid workspace name")
        if os.path.exists(target):
            return error_response(409, f'Workspace "{name}" already exists')
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as e:
            return _err(e)
        return {"name": name, "path": target, "isGit": False}

    # --- sessions ---

    def to_api(s: dict) -> dict:
        """SQLite stores pinned/listed as 0/1; the API speaks booleans."""
        return {
            **s,
            "pinned": bool(s.get("pinned")),
            "listed": bool(s.get("listed", 1)),
            "live": sessions.is_running(s["id"]),
        }

    @app.get("/api/sessions")
    def sessions_get(req):
        return {"sessions": [to_api(s) for s in list_sessions()], "executor": EXECUTOR_KIND}

    @app.get("/api/agent/sessions")
    def agent_sessions_get(req):
        """Conversations reached through a channel or top-level sidebar chat.
        Each is a real session — same transcript, same replay, same model
        handling — so the Agent tab opens them with the ordinary chat view."""
        channels = get_db().execute("SELECT id, slug, name, kind FROM channels").fetchall()
        by_slug = {c[1]: {"id": c[0], "slug": c[1], "name": c[2], "kind": c[3]} for c in channels}
        out = []
        for s in list_all_sessions():
            kind = s.get("kind")
            if kind not in ("agent", "task") or s.get("parent_id"):
                continue
            if kind == "task" and not s.get("listed", 1):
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
            out.append({**to_api(s), "channel": channel})
        return {"agentHome": agent_home(), "sessions": out}

    @app.post("/api/agent/sessions")
    def agent_sessions_post(req):
        """A new agent conversation started from the browser.

        Not a channel: the portal's own UI is a better client than any channel
        could be — it streams the transcript, shows tool calls and answers
        extension dialogs — so it talks to the agent directly. "browser" is a
        reserved slug so these group together on the Agent tab.
        """
        title = (req.json or {}).get("title")
        title = title.strip() if isinstance(title, str) and title.strip() else ""
        try:
            session, _created = resolve_channel_session(
                channel_slug="browser",
                key=nanoid(8),
                title=title or f"Chat {time.strftime('%Y-%m-%d %H:%M', time.gmtime())}",
                executor=EXECUTOR_KIND,
            )
            return to_api(session)
        except Exception as e:
            return _err(e)

    # --- the agent's home directory ---

    @app.get("/api/agent/setup")
    def agent_setup_get(req):
        return agent_setup.agent_file_status()

    @app.post("/api/agent/setup")
    def agent_setup_post(req):
        """Run the wizard. Refuses to overwrite an existing MEMORY.md."""
        body = req.json or {}
        if not isinstance(body.get("agentName"), str) or not body["agentName"].strip():
            return error_response(400, "The agent needs a name")
        if not isinstance(body.get("userName"), str) or not body["userName"].strip():
            return error_response(400, "Who is it working for?")
        try:
            agent_setup.run_wizard(body)
            return agent_setup.agent_file_status()
        except Exception as e:
            return _err(e)

    @app.put("/api/agent/files/:name")
    def agent_file_put(req):
        content = (req.json or {}).get("content")
        if not isinstance(content, str):
            return error_response(400, "content required")
        try:
            agent_setup.write_agent_file(req.params["name"], content)
            return agent_setup.agent_file_status()
        except ValueError as e:
            return error_response(400, str(e))

    @app.post("/api/sessions")
    def sessions_post(req):
        body = req.json or {}
        workspace = body.get("workspace")
        raw_agent_id = body.get("agentId")
        chosen_agent = None
        if raw_agent_id is not None:
            if not isinstance(raw_agent_id, str) or not raw_agent_id.strip():
                return error_response(400, "agentId must be a string")
            chosen_agent = get_agent(raw_agent_id.strip())
            if not chosen_agent:
                return error_response(400, f'Unknown agent "{raw_agent_id.strip()}"')

        if workspace is not None and (not isinstance(workspace, str) or not workspace.strip()):
            return error_response(400, "workspace must be a path")

        # Without a workspace, a chat starts in the chosen agent's Home (or default Home).
        default_home = chosen_agent["home"] if chosen_agent else agent_home()
        resolved = default_home if workspace is None else os.path.abspath(workspace)

        # Keep pi inside WORKSPACE_ROOT or one of the registered agents' home directories.
        ws_agent = agent_of(resolved)
        if not ws_agent and not is_within(WORKSPACE_ROOT, resolved):
            return error_response(400, "workspace must be inside the workspace root")
        if not os.path.exists(resolved):
            return error_response(400, "workspace does not exist")
        # Verify realpath when inside WORKSPACE_ROOT so symlinks cannot escape.
        if not ws_agent:
            real = os.path.realpath(resolved)
            real_root = os.path.realpath(WORKSPACE_ROOT)
            if not is_within(real_root, real):
                return error_response(400, "workspace must be inside the workspace root")
            if not os.path.isdir(real):
                return error_response(400, "workspace must be a directory")

        session_agent_id = (
            chosen_agent["id"]
            if chosen_agent
            else (ws_agent["id"] if ws_agent else default_agent()["id"])
        )

        raw_mode = body.get("mode")
        mode_entry = None
        if raw_mode is not None and raw_mode != "":
            if not isinstance(raw_mode, str) or not raw_mode.strip():
                return error_response(400, "mode must be a string")
            mode_entry = get_mode(raw_mode.strip())
            if not mode_entry:
                return error_response(400, f'Unknown mode "{raw_mode.strip()}"')

        id_ = nanoid(12)
        title = body.get("title")
        explicit_title = title.strip() if isinstance(title, str) and title.strip() else ""
        create_session({
            "id": id_,
            # Named after its first message once there is one; see the prompt route.
            "title": explicit_title or NEW_CHAT_TITLE,
            "workspace": resolved,
            "executor": EXECUTOR_KIND,
            # Only a chat that was not given a name is named later.
            "auto_title": 0 if explicit_title else 1,
            "agent_id": session_agent_id,
            "mode": None if (not mode_entry or mode_entry["id"] == STANDARD) else mode_entry["id"],
            "provider": mode_entry.get("provider") if mode_entry else None,
            "model": mode_entry.get("model") if mode_entry else None,
            "thinking_level": mode_entry.get("thinkingLevel") if mode_entry else None,
        })
        return to_api(get_session(id_))

    @app.get("/api/sessions/:id")
    def session_get(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        return to_api(session)

    @app.patch("/api/sessions/:id")
    def session_patch(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        title = body.get("title")
        # A name somebody chose stays, whatever it says.
        if isinstance(title, str) and title.strip():
            update_session(session["id"], {"title": title.strip(), "auto_title": 0})
        pinned = body.get("pinned")
        if isinstance(pinned, bool):
            update_session(session["id"], {"pinned": 1 if pinned else 0})
        return to_api(get_session(session["id"]))

    @app.post("/api/sessions/bulk-delete")
    def session_bulk_delete(req):
        body = req.json or {}
        raw_ids = body.get("ids")
        if not isinstance(raw_ids, list) or not all(isinstance(x, str) and x.strip() for x in raw_ids):
            return error_response(400, "ids must be a list of session ids")
        ids = list(dict.fromkeys(x.strip() for x in raw_ids))
        if not ids:
            return {"ok": True, "deleted": []}
        existing = [sid for sid in ids if get_session(sid)]
        for sid in existing:
            subagents.stop_children_of(sid)
            sessions.stop(sid)
        deleted_ids = delete_sessions(existing)
        from .guard import guard as _guard

        for sid in deleted_ids:
            _guard.forget_taint(sid)
            try:
                sessions.remove_files(sid)
            except Exception:
                pass
        return {"ok": True, "deleted": deleted_ids}

    @app.delete("/api/sessions/:id")
    def session_delete(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        subagents.stop_children_of(session["id"])
        sessions.stop(session["id"])
        deleted_ids = delete_session(session["id"])
        from .guard import guard as _guard

        for sid in deleted_ids:
            _guard.forget_taint(sid)
            try:
                sessions.remove_files(sid)
            except Exception:
                pass
        return {"ok": True}

    # --- editing & deleting messages, and editable prompt queue ---

    def _edit_err(e: Exception) -> Response:
        if isinstance(e, SessionEditError):
            status = {"busy": 409, "missing": 404, "empty": 400, "invalid": 400}.get(e.code, 422)
            return error_response(status, str(e))
        return _err(e)

    @app.delete("/api/sessions/:id/messages/:seq")
    def session_message_delete(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        try:
            seq = int(req.params["seq"])
        except ValueError:
            return error_response(400, "Invalid message seq")
        try:
            return sessions.delete_message(req.params["id"], seq)
        except Exception as e:
            return _edit_err(e)

    @app.post("/api/sessions/:id/messages/:seq/edit")
    def session_message_edit(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        try:
            seq = int(req.params["seq"])
        except ValueError:
            return error_response(400, "Invalid message seq")
        body = req.json or {}
        message = body.get("message")
        if not isinstance(message, str):
            return error_response(400, "message required")
        try:
            return sessions.edit_message(req.params["id"], seq, message)
        except Exception as e:
            return _edit_err(e)

    @app.get("/api/sessions/:id/queue")
    def session_queue_get(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        return {"queued": sessions.queued_prompts(req.params["id"])}

    @app.delete("/api/sessions/:id/queued/:seq")
    def session_queue_delete(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        try:
            seq = int(req.params["seq"])
        except ValueError:
            return error_response(400, "Invalid queued seq")
        try:
            return {"ok": True, "queued": sessions.remove_queued(req.params["id"], seq)}
        except Exception as e:
            return _edit_err(e)

    @app.patch("/api/sessions/:id/queued/:seq")
    def session_queue_patch(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        try:
            seq = int(req.params["seq"])
        except ValueError:
            return error_response(400, "Invalid queued seq")
        body = req.json or {}
        message = body.get("message")
        if not isinstance(message, str):
            return error_response(400, "message required")
        deliver = body.get("deliver")
        try:
            return {
                "ok": True,
                "queued": sessions.edit_queued(
                    req.params["id"],
                    seq,
                    message,
                    deliver if isinstance(deliver, str) else None,
                ),
            }
        except Exception as e:
            return _edit_err(e)

    @app.post("/api/sessions/:id/queued/:seq/send")
    def session_queue_send(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        try:
            seq = int(req.params["seq"])
        except ValueError:
            return error_response(400, "Invalid queued seq")
        try:
            return {"ok": True, "status": "running", "queued": sessions.send_queued_now(req.params["id"], seq)}
        except Exception as e:
            return _edit_err(e)

    # --- prompting ---

    @app.post("/api/sessions/:id/prompt")
    def session_prompt(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        raw_message = body.get("message")
        message = raw_message if isinstance(raw_message, str) else ""
        raw_media_ids = body.get("mediaIds")
        media_ids: list[str] = []
        if raw_media_ids is not None:
            if not isinstance(raw_media_ids, list):
                return error_response(400, "mediaIds must be an array")
            for mid in raw_media_ids:
                if isinstance(mid, str) and mid.strip():
                    media_ids.append(mid.strip())
            if len(media_ids) > 8:
                return error_response(400, "At most 8 media attachments per message")

        if not message.strip() and not media_ids:
            return error_response(400, "message or media required")

        attachments: list[dict[str, Any]] = []
        rpc_images: list[dict[str, str]] = []
        for mid in media_ids:
            item = media_store.get_item(mid)
            found = media_store.get_item_file(mid) if item else None
            if not item or not found:
                return error_response(404, f"Media item not found: {mid}")
            item_sid = item.get("sessionId")
            if item_sid and item_sid != session["id"]:
                return error_response(403, f"Media item does not belong to this session: {mid}")
            fpath, mime, fname = found
            attachments.append({
                "id": item["id"],
                "kind": item["kind"],
                "filename": fname,
                "mime": mime,
                "url": item["url"],
                "relPath": item.get("relPath"),
                "title": item.get("title") or fname,
                "sizeBytes": item.get("sizeBytes"),
            })
            if item["kind"] == "image":
                with open(fpath, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")
                rpc_images.append({"type": "image", "data": b64, "mimeType": mime})

        deliver = body.get("deliver")
        prompt_opts: dict[str, Any] = {"voice": body.get("voice") is True}
        if deliver in ("steer", "followUp"):
            prompt_opts["streamingBehavior"] = deliver
        if attachments:
            prompt_opts["attachments"] = attachments
        if rpc_images:
            prompt_opts["images"] = rpc_images
        try:
            # Returns as soon as pi accepts the prompt. The run continues
            # server-side regardless of what this browser does next.
            sessions.prompt(session["id"], message, prompt_opts)
            # A chat with no name yet is named after its first message once pi
            # accepts it. Re-read so a concurrent manual rename is not overwritten.
            title_seed = message.strip()
            if not title_seed and attachments:
                first = attachments[0]
                title_seed = first.get("title") or first.get("filename") or (
                    "Shared video" if first.get("kind") == "video" else "Shared image"
                )
            auto = title_from(title_seed)
            if auto:
                latest = get_session(session["id"])
                if latest and latest.get("auto_title"):
                    update_session(session["id"], {"title": auto, "auto_title": 0})
            return {"ok": True, "status": "running"}
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/ui-response")
    def session_ui_response(req):
        """The browser answering a dialog an extension is waiting on."""
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        id_ = body.get("id")
        if not isinstance(id_, str):
            return error_response(400, "id required")
        ui_payload: dict[str, Any] = {"cancelled": bool(body.get("cancelled"))}
        if "confirmed" in body:
            ui_payload["confirmed"] = bool(body.get("confirmed"))
        if "value" in body:
            ui_payload["value"] = body.get("value")
            if "confirmed" not in ui_payload and isinstance(body.get("value"), bool):
                ui_payload["confirmed"] = body["value"]
        delivered = sessions.respond_ui(session["id"], id_, ui_payload)
        return {"ok": delivered, "note": None if delivered else "Request already resolved or expired"}

    @app.post("/api/sessions/:id/abort")
    def session_abort(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        sessions.abort(session["id"])
        return {"ok": True}

    # --- per-session config (the web equivalent of the TUI's slash commands) ---

    def _offline_config(session: dict) -> dict:
        """Deliberately does not start pi. Opening a session used to boot a
        model runtime just to draw the pills under the composer — around 600ms
        for whichever session got there first. The stored model and effort are
        what those pills need, and they are right here on the row."""
        from .executors import has_real_gemini_key, has_real_openrouter_key

        defaults = get_settings()
        sess_provider = session.get("provider")
        sess_model = session.get("model")
        if sess_provider == "openrouter" and has_real_gemini_key() and not has_real_openrouter_key():
            sess_provider = None
            sess_model = None
        resolved_provider = sess_provider or defaults.get("provider")
        resolved_model = sess_model or defaults.get("model")
        return {
            "live": False,
            "state": {
                "model": {
                    "id": resolved_model or "default",
                    "name": resolved_model or "pi's default",
                    "provider": resolved_provider,
                },
                "thinkingLevel": session.get("thinking_level") or defaults.get("thinkingLevel"),
            },
            # Unknowable without the session open, and a made-up zero reads as
            # "empty context" rather than "not measured yet".
            "stats": None,
            "thinking": {"levels": []},
            "models": {"models": []},
        }

    def _apply_context_window_override(state: Any, stats: Any) -> Any:
        if not isinstance(stats, dict):
            return stats
        usage = stats.get("contextUsage")
        if not isinstance(usage, dict):
            return stats
        model_obj = (state or {}).get("model") if isinstance(state, dict) else None
        prov = model_obj.get("provider") if isinstance(model_obj, dict) else None
        mid = model_obj.get("id") if isinstance(model_obj, dict) else None
        reported = usage.get("contextWindow")
        eff = effective_context_window(prov, mid, reported if isinstance(reported, (int, float)) else None)
        if not eff:
            return stats
        used = usage.get("tokens")
        pct = round((used / eff) * 100, 1) if isinstance(used, (int, float)) and eff > 0 else usage.get("percent")
        return {
            **stats,
            "contextUsage": {
                **usage,
                "contextWindow": eff,
                "percent": pct,
            },
        }

    def _normalize_pi_state(state: Any, session: dict) -> dict:
        normalized = dict(state) if isinstance(state, dict) else {}
        model = normalized.get("model")
        fallback = _offline_config(session)["state"]["model"]
        if not isinstance(model, dict) or not str(model.get("id") or "").strip():
            normalized["model"] = fallback
        elif (
            str(model.get("id") or "").strip() == "unknown"
            and str(model.get("provider") or "").strip() == "unknown"
        ):
            normalized["model"] = fallback
        return normalized

    @app.get("/api/sessions/:id/config")
    def session_config_get(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        if not sessions.is_running(session["id"]):
            return _offline_config(session)
        try:
            client = sessions.client(session["id"])
            state = _normalize_pi_state(client.get_state(), session)
            stats = _apply_context_window_override(state, client.get_stats())
            return {
                "live": True,
                "state": state,
                "thinking": {"levels": client.get_thinking_levels()},
                "models": {"models": client.get_models()},
                "stats": stats,
            }
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/models")
    def session_models_get(req):
        """The model catalogue and effort levels, which do need pi running.

        Split out so the cost lands when the picker is opened rather than on
        every session you glance at.
        """
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        try:
            client = sessions.client(session["id"])
            state = _normalize_pi_state(client.get_state(), session)
            stats = _apply_context_window_override(state, client.get_stats())
            models = client.get_models()
            record_discovered_models(models, f"session:{session['id']}")
            return {
                "live": True,
                "state": state,
                "thinking": {"levels": client.get_thinking_levels()},
                "models": {"models": models},
                "stats": stats,
            }
        except FileNotFoundError:
            offline = _offline_config(session)
            offline["error"] = "pi binary not found — check PI_BIN or install @earendil-works/pi-coding-agent"
            return offline
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/config")
    def session_config_post(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        applied: list[str] = []
        try:
            client = sessions.client(session["id"])
            model_id = body.get("modelId")
            if isinstance(model_id, str) and model_id:
                req_provider = body.get("provider")
                if not isinstance(req_provider, str) or not req_provider.strip():
                    matched = next((m for m in client.get_models() if m.get("id") == model_id), None)
                    req_provider = (matched or {}).get("provider") or get_settings().get("provider")
                client.set_model(req_provider, model_id)
                applied.append("model")
            thinking = body.get("thinkingLevel")
            if isinstance(thinking, str) and thinking:
                client.set_thinking_level(thinking)
                applied.append("thinkingLevel")
            if isinstance(body.get("autoCompaction"), bool):
                client.set_auto_compaction(body["autoCompaction"])
                applied.append("autoCompaction")
            if isinstance(body.get("autoRetry"), bool):
                client.set_auto_retry(body["autoRetry"])
                applied.append("autoRetry")
            state = _normalize_pi_state(client.get_state(), session)
            # Recorded so the choice survives a restart. Taken from the
            # resolved state rather than the request: pi coerces the thinking
            # level on a non-reasoning model, and storing what was asked for
            # would reapply the rejected value on every relaunch.
            #
            # Only the fields actually changed are written. Persisting all of
            # them on any change meant that adjusting the effort while pi was
            # sitting on a fallback model wrote that fallback in as the
            # session's chosen model.
            patch: dict[str, Any] = {}
            if "model" in applied:
                patch["provider"] = state.get("model", {}).get("provider")
                patch["model"] = state.get("model", {}).get("id")
            if "thinkingLevel" in applied:
                patch["thinking_level"] = state.get("thinkingLevel")
            if patch:
                update_session(session["id"], patch)
            return {"ok": True, "applied": applied, "state": state}
        except Exception:
            import traceback
            traceback.print_exc()
            return json_response({"error": "Internal server error", "applied": applied}, status=500)

    @app.post("/api/sessions/:id/compact")
    def session_compact(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        try:
            sessions.compact(session["id"])
            return {"ok": True}
        except Exception as e:
            # The message alone reaches the browser, and "Cannot read
            # properties of undefined" says nothing about where.
            print(f"[portal] compaction failed for {session['id']}: {e}")
            return _err(e)

    @app.get("/api/sessions/:id/commands")
    def session_commands(req):
        """Commands available in this session: built-ins plus anything
        contributed by installed packages."""
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        if not sessions.is_running(session["id"]):
            try:
                client = sessions.client(session["id"])
                return {"commands": [*get_builtin_commands(), *client.get_commands()]}
            except (FileNotFoundError, OSError):
                return {"commands": get_builtin_commands()}
            except Exception as e:
                return _err(e)
        try:
            client = sessions.client(session["id"])
            # Builtins first: they are the ones people reach for most.
            return {"commands": [*get_builtin_commands(), *client.get_commands()]}
        except (FileNotFoundError, OSError):
            return {"commands": get_builtin_commands()}
        except Exception as e:
            return _err(e)

    # --- canvases ---

    def _canvas_session(req) -> Optional[Response]:
        if not get_db().execute("SELECT id FROM sessions WHERE id = ?", (req.params["sessionId"],)).fetchone():
            return error_response(404, "Session not found")
        return None

    @app.get("/api/sessions/:sessionId/canvases")
    def canvases_get(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        return list_canvases(req.params["sessionId"])

    @app.get("/api/sessions/:sessionId/canvases/events")
    def canvases_events(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        session = req.params["sessionId"]
        req.handler.send_response(200)
        for k, v in _sse_headers().items():
            req.handler.send_header(k, v)
        req.handler.end_headers()

        def send(data):
            req.write(f"data: {json.dumps(data)}\n\n".encode())

        canvas_events.on(session, send)
        send({"type": "snapshot", "canvases": list_canvases(session)})
        while not req.client_gone:
            # The SSE keepalive, and the way a dead client is noticed.
            if not req.write(b": keepalive\n\n"):
                break
            time.sleep(15)
        canvas_events.off(session, send)
        return None

    @app.post("/api/sessions/:sessionId/canvases")
    def canvases_post(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        try:
            title = (req.json or {}).get("title")
            if not isinstance(title, str):
                raise ValueError("Title required")
            return create_canvas(req.params["sessionId"], title)
        except (ValueError, KeyError) as e:
            return error_response(400, str(e))

    @app.post("/api/sessions/:sessionId/canvases/:id/persist")
    def canvases_persist(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        try:
            return persist_canvas(req.params["sessionId"], req.params["id"])
        except (ValueError, KeyError) as e:
            return error_response(400, str(e))

    @app.put("/api/sessions/:sessionId/canvases/:id")
    def canvases_put(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        try:
            body = req.json or {}
            revision, title, content = body.get("revision"), body.get("title"), body.get("content")
            if not isinstance(revision, int) or not isinstance(title, str) or not isinstance(content, str):
                raise ValueError("Revision, title and content required")
            return edit_canvas(req.params["sessionId"], req.params["id"], revision, title, content)
        except (ValueError, KeyError) as e:
            return error_response(409, str(e))

    @app.delete("/api/sessions/:sessionId/canvases/:id")
    def canvases_delete(req):
        not_found = _canvas_session(req)
        if not_found:
            return not_found
        try:
            revision = (req.json or {}).get("revision")
            if not isinstance(revision, int):
                raise ValueError("Revision required")
            delete_canvas(req.params["sessionId"], req.params["id"], revision)
            return {"ok": True}
        except (ValueError, KeyError) as e:
            return error_response(409, str(e))

    # --- event stream ---

    @app.get("/api/sessions/:id/events/before")
    def events_before_route(req):
        """What came before a cursor: the transcript scrolling back rather than forward."""
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        try:
            before = int(req.query.get("before") or 0)
        except ValueError:
            return error_response(400, "Invalid 'before' query parameter")
        try:
            raw_limit = int(req.query.get("limit") or 1200)
        except ValueError:
            return error_response(400, "Invalid 'limit' query parameter")
        if before < 0 or raw_limit < 1:
            return error_response(400, "Invalid pagination parameters")
        limit = min(raw_limit, 3000)
        rows = events_before(session["id"], before, limit)
        return {
            "events": [
                {"seq": r["seq"], "type": r["type"], "at": event_time(r.get("created_at")), "payload": json.loads(r["payload"])}
                for r in rows
            ],
            # Whether asking again would return anything, so the UI knows to stop.
            "more": len(rows) == limit,
        }

    @app.get("/api/sessions/:id/events")
    def events_stream(req):
        """Replay-then-tail. The client passes the last seq it saw, so
        reconnecting after minutes or days delivers exactly what was missed
        and then continues live — no gap, no duplicates."""
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        try:
            since = int(req.query.get("since") or 0)
        except ValueError:
            return error_response(400, "Invalid 'since' query parameter")
        if since < 0:
            return error_response(400, "Invalid 'since' query parameter")

        req.handler.send_response(200)
        for k, v in _sse_headers().items():
            req.handler.send_header(k, v)
        req.handler.end_headers()

        def write(row):
            seq = row["seq"]
            data = json.dumps({
                "seq": seq,
                "type": row["type"],
                # What the activity line counts from, so a refresh mid-run
                # still knows how long the agent has been on this.
                "at": event_time(row.get("created_at")),
                "payload": json.loads(row["payload"]),
            })
            req.write((f"id: {seq}\n" if seq > 0 else "").encode() + f"data: {data}\n\n".encode())

        # Replace stale in-memory deltas before durable replay, then restore
        # the current snapshot.
        req.write(b"event: live-reset\ndata: {}\n\n")

        # Subscribe and buffer live events BEFORE replaying persisted events so
        # nothing emitted during the replay window is dropped.
        name = f"session:{session['id']}"
        lock = threading.Lock()
        replaying = True
        buffered: list[dict] = []
        state = {"last": 0}

        def on_event(row):
            with lock:
                if replaying:
                    buffered.append(row)
                    return
                # Live-only events carry a negative seq: deliver them, but never let
                # one move the replay cursor, or a reconnect would skip stored history.
                if row["seq"] < 0:
                    write(row)
                    return
                # Guard against double-sending anything the replay already covered.
                if row["seq"] <= state["last"]:
                    return
                state["last"] = row["seq"]
                write(row)

        sessions.on(name, on_event)
        try:
            # A fresh load gets the end of the conversation, not the beginning.
            # Replaying from zero and stopping at the batch limit is how a long
            # session came back from a refresh showing its first few thousand
            # events and nothing since.
            cursor = replay_start(session["id"], REPLAY_EVENTS) if since == 0 else since

            # Paged to the end rather than one batch: a reconnect after a long run
            # has more to catch up on than a single query returns.
            last_sent = cursor
            while True:
                batch = events_since(session["id"], last_sent)
                if not batch:
                    break
                for row in batch:
                    write(row)
                    last_sent = row["seq"]
                if len(batch) < 5000:
                    break
            for row in sessions.live_snapshot(session["id"]):
                write(row)

            # Flush events buffered during replay, deduplicated by seq > last_sent,
            # before emitting caught-up and switching to direct live delivery.
            with lock:
                state["last"] = last_sent
                for row in buffered:
                    if row["seq"] < 0:
                        write(row)
                    elif row["seq"] > state["last"]:
                        state["last"] = row["seq"]
                        write(row)
                buffered.clear()
                last_sent = state["last"]
                req.write(f"event: caught-up\ndata: {json.dumps({'seq': last_sent})}\n\n".encode())
                replaying = False

            while not req.client_gone:
                # The SSE heartbeat, and the way a dead client is noticed.
                with lock:
                    ok = req.write(b": ping\n\n")
                if not ok:
                    break
                time.sleep(25)
        finally:
            sessions.off(name, on_event)
        return None

    # --- add-on routers ---

    people_routes(app)
    packages_routes(app)
    agents_routes(app)
    projects_routes(app, lambda: WORKSPACE_ROOT)
    subagent_routes(app)
    modes_and_tools_routes(app)
    kanban_routes(app)
    docs_routes(app, lambda: WORKSPACE_ROOT)
    media_routes(app)
    semantic_routes(app)
    files_routes(app)
    git_routes(app)
    guard_routes(app)
    sandbox_routes(app)
    extensions_routes(app)
    channels_routes(app)
    routines_routes(app)
    skills_routes(app)
    mcp_routes(app)
    models_routes(app)
    browser_routes(app)
    voice_routes(app)
    terminal_routes(app)
    updater_routes(app)
    ops_routes(app)
    # Before the SPA fallback, which answers everything that is not /api.
    mount_browser_proxy(app)

    # --- static web UI ---

    if web_dist and os.path.isdir(web_dist):
        import mimetypes
        mimetypes.add_type("text/javascript", ".mjs")
        mimetypes.add_type("application/manifest+json", ".webmanifest")
        mimetypes.add_type("application/wasm", ".wasm")
        mimetypes.add_type("application/octet-stream", ".onnx")
        index_html = os.path.join(web_dist, "index.html")

        def static_or_spa(req):
            # Anything that is not /api gets the SPA; real files are served as-is.
            if req.path == "/api" or req.path.startswith("/api/"):
                return error_response(404, "Not found")
            rel = req.path.lstrip("/")
            candidate = os.path.abspath(os.path.join(web_dist, rel))
            if rel and candidate.startswith(os.path.abspath(web_dist) + os.sep) and os.path.isfile(candidate):
                with open(candidate, "rb") as f:
                    body = f.read()
                ctype = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
                return Response(200, body, content_type=ctype)
            try:
                with open(index_html, "rb") as f:
                    return Response(200, f.read(), content_type="text/html; charset=utf-8")
            except OSError:
                raise RuntimeError("web UI not built")

        app.fallback = static_or_spa

    return app


def web_dist_path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "web", "dist"))


def run() -> None:
    install_log_capture()
    # On PATH via the image, but a volume that predates it has no such
    # directory — docker only seeds a volume that is empty, so an existing
    # deploy would carry a PATH entry pointing at nothing.
    os.makedirs(BIN_DIR, exist_ok=True)
    os.makedirs(WORKSPACE_ROOT, exist_ok=True)

    from .httpd import make_server

    # Connect to (or auto-start) the detached runner daemon so running `pi`
    # sessions survive web portal updates and restarts.
    runner_ok = sessions.ensure_runner()

    app = build_app(web_dist_path())
    listen_host = bind_host(auth_required())
    server = make_server(app, PORT, listen_host)

    # Canvases mid-write when the portal stopped are interrupted, not active.
    get_db().execute(
        "UPDATE canvases SET active_call = NULL, status = 'interrupted', "
        "agent_read_revision = revision WHERE active_call IS NOT NULL"
    )

    print(f"pythagoras (python) listening on {listen_host}:{PORT}")
    print(f"  local bin: {BIN_DIR}")
    print(f"  executor: {EXECUTOR_KIND}")
    print(f"  runner:   {'daemon (sessions survive restarts)' if runner_ok else 'in-process'}")
    print(f"  workspaces: {WORKSPACE_ROOT}")
    print(f"  auth:     {auth_mode()}")

    # Re-apply OS sandbox permissions/sudoers if enabled (skips deep walk when unchanged).
    from .sandbox import apply_on_start as apply_sandbox_on_start

    def _start_sandbox() -> None:
        try:
            rep = apply_sandbox_on_start()
            if rep is not None:
                status = "ok" if rep.get("ok") else "warnings"
                print(f"  sandbox:  on ({status})", flush=True)
        except Exception as e:
            print(f"[portal] sandbox startup failed: {e}", flush=True)

    threading.Thread(target=_start_sandbox, daemon=True).start()

    # Schedules resume with the server; a routine due while it was down does
    # not fire retroactively, it simply waits for its next slot.
    routine_supervisor.start()
    heartbeat.start()

    def _start_channels() -> None:
        try:
            channel_supervisor.sync()
            print(f"  channels: {channel_supervisor.summary()}")
        except Exception as e:
            print(f"[portal] channel startup failed: {e}")

    threading.Thread(target=_start_channels, daemon=True).start()
    # Keeps the agent's browser rendering when nobody has the panel open.
    watch_browser_frames()
    # Reports how far llama.cpp has got through a prompt, which is otherwise
    # a silent minute or two before the first token.
    start_llama_proxy(sessions.report_prefill)
    # Pins any browser MCP connection the portal wrote to a known version.
    pin_connection()
    # The voice lease sweep, and reconciliation of a pending managed setup.
    start_voice_maintenance()

    restart_requested = {"flag": False}

    def _request_live_restart() -> None:
        restart_requested["flag"] = True
        updater.stop()
        heartbeat.stop()
        routine_supervisor.stop()
        channel_supervisor.shutdown()
        sessions.shutdown()
        server.shutdown()

    updater._on_restart = _request_live_restart
    updater.start()

    def shutdown(signum, _frame):
        import signal as _signal
        msg = "disconnecting from runner (sessions stay alive)" if sessions.runner_connected else "stopping running sessions"
        print(f"{_signal.Signals(signum).name} received — {msg}")
        updater.stop()
        heartbeat.stop()
        routine_supervisor.stop()
        channel_supervisor.shutdown()
        sessions.shutdown()
        # Close in a thread: serve_forever is what is running on this one.
        threading.Thread(target=server.shutdown, daemon=True).start()

    import signal
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    try:
        server.serve_forever()
    finally:
        server.server_close()

    if restart_requested["flag"]:
        import sys
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        os.chdir(repo_root)
        os.execv(sys.executable, [sys.executable, "-m", "pythagoras"])
