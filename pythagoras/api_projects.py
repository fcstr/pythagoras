"""HTTP routes for Projects — port of the /api/projects routes in server/src/index.ts."""

from __future__ import annotations

import os
from typing import Callable, Union

from .agent import agent_home
from .agents import DEFAULT_AGENT, list_agents
from .db import delete_sessions, list_sessions
from .httpd import App, Response, error_response
from .projects import (
    ProjectError,
    create_project,
    delete_project_folder,
    describe_project,
    get_project,
    is_within,
    list_projects,
    read_instructions,
    write_instructions,
)
from .session_manager import sessions
from .subagents import subagents

_PROJECT_STATUS = {"invalid": 400, "missing": 404, "exists": 409}


def _project_failure(e: Exception) -> Response:
    if isinstance(e, ProjectError):
        return error_response(_PROJECT_STATUS.get(e.code, 400), str(e))
    return error_response(500, str(e) or e.__class__.__name__)


def _chats_in(directory: str, all_sessions: list[dict]) -> list[dict]:
    """Chats working in this folder or in any subfolder below it."""
    try:
        real_dir = os.path.realpath(directory)
    except OSError:
        real_dir = directory
    out: list[dict] = []
    for s in all_sessions:
        ws = s.get("workspace") or ""
        if is_within(directory, ws) or (real_dir != directory and is_within(real_dir, ws)):
            out.append(s)
    return out


def projects_routes(app: App, workspace_root: Union[str, Callable[[], str]]) -> None:
    def _root() -> str:
        return workspace_root() if callable(workspace_root) else workspace_root

    @app.get("/api/projects")
    def projects_get(req):
        """The projects, each with how many chats it has and when one last moved —
        plus where Home is so the UI can group chats by folder.

        `?bare=1` omits session counts for lightweight folder-tree polling.
        """
        root = _root()
        home = agent_home()
        agents = [
            {
                "id": a["id"],
                "name": a["name"],
                "home": a["home"],
                "first": a["id"] == DEFAULT_AGENT,
            }
            for a in list_agents()
        ]
        try:
            if not os.path.isdir(root):
                return {"root": root, "home": home, "agents": agents, "projects": []}
            if req.query.get("bare") == "1":
                return {
                    "root": root,
                    "home": home,
                    "agents": agents,
                    "projects": [
                        {"name": p["name"], "path": p["path"]}
                        for p in list_projects(root)
                    ],
                }
            # Read once, not once per project.
            all_sessions = list_sessions()
            projects = []
            for p in list_projects(root):
                chats = _chats_in(p["path"], all_sessions)
                last_active = max((c.get("updated_at") or "" for c in chats), default="") or None
                projects.append({
                    **p,
                    "sessions": len(chats),
                    "lastActive": last_active,
                })
            return {"root": root, "home": home, "agents": agents, "projects": projects}
        except Exception as e:
            return _project_failure(e)

    @app.post("/api/projects")
    def projects_post(req):
        body = req.json or {}
        name = body.get("name")
        instructions = body.get("instructions")
        if not isinstance(name, str) or not name.strip():
            return error_response(400, "name required")
        if instructions is not None and not isinstance(instructions, str):
            return error_response(400, "instructions must be text")
        try:
            return create_project(_root(), name, instructions)
        except Exception as e:
            return _project_failure(e)

    @app.get("/api/projects/:name")
    def project_get(req):
        """What deleting a project would take with it, for the confirmation dialog."""
        root = _root()
        try:
            project = get_project(root, req.params["name"])
            chats = _chats_in(project["path"], list_sessions())
            return {
                **project,
                "sessions": len(chats),
                **describe_project(root, project["name"]),
            }
        except Exception as e:
            return _project_failure(e)

    @app.get("/api/projects/:name/instructions")
    def project_instructions_get(req):
        try:
            return {"text": read_instructions(_root(), req.params["name"])}
        except Exception as e:
            return _project_failure(e)

    @app.put("/api/projects/:name/instructions")
    def project_instructions_put(req):
        text = (req.json or {}).get("text")
        if not isinstance(text, str):
            return error_response(400, "text required")
        try:
            write_instructions(_root(), req.params["name"], text)
            return {"ok": True}
        except Exception as e:
            return _project_failure(e)

    @app.delete("/api/projects/:name")
    def project_delete(req):
        """Remove a project, its chats, and its folder. Refused while any chat in it is running."""
        root = _root()
        try:
            project = get_project(root, req.params["name"])
            chats = _chats_in(project["path"], list_sessions())
            if any(sessions.is_busy(c["id"]) for c in chats):
                return error_response(409, "A chat in this project is still working. Stop it first.")
            # Stop running processes first (non-destructive), then remove the folder
            # (most likely to fail on permissions/busy mounts), then delete DB rows
            # atomically together, and finally remove pi's conversation files.
            for chat in chats:
                subagents.stop_children_of(chat["id"])
                sessions.stop(chat["id"])
            delete_project_folder(root, project["name"])
            deleted_ids = delete_sessions([chat["id"] for chat in chats])
            for sid in deleted_ids:
                try:
                    sessions.remove_files(sid)
                except Exception:
                    pass
            return {"ok": True, "sessionsDeleted": len(chats)}
        except Exception as e:
            return _project_failure(e)
