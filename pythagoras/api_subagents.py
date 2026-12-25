"""HTTP routes for Swarm Subagents & Child Chats (browser API + internal pi extension callbacks)."""

from __future__ import annotations

import hmac
from typing import Any

from .agents import list_agents
from .api_agents import INTERNAL_TOKEN
from .child_chats import ChildChatError
from .httpd import App, Response, error_response
from .session_manager import sessions
from .subagents import subagents


def _failed(e: Exception) -> Response:
    if isinstance(e, ChildChatError):
        return error_response(e.status, str(e))
    return error_response(500, str(e) or e.__class__.__name__)


def _check_internal(req) -> bool:
    supplied = req.headers.get("X-Pythagoras-Internal") or ""
    return bool(
        supplied and hmac.compare_digest(supplied.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))
    )


def internal_subagent_routes(app: App) -> None:
    """Loopback routes called by `pythagoras/pi_extensions/subagent.mjs` (mounted before cookie auth)."""

    @app.post("/api/internal/subagents/run")
    def internal_subagent_run(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        parent_id = body.get("parentId")
        if not isinstance(parent_id, str) or not parent_id.strip():
            return error_response(400, "parentId required")
        try:
            return subagents.run_subagent(
                parent_id=parent_id.strip(),
                task=body.get("task") or "",
                title=body.get("title") if isinstance(body.get("title"), str) else None,
                child_id=body.get("id") if isinstance(body.get("id"), str) else None,
                agent_id=body.get("agentId") if isinstance(body.get("agentId"), str) else None,
                mode=body.get("mode") if isinstance(body.get("mode"), str) else None,
                model=body.get("model") if isinstance(body.get("model"), str) else None,
                background=body.get("background") if isinstance(body.get("background"), bool) else None,
                from_tool=True,
            )
        except Exception as e:
            return _failed(e)

    @app.post("/api/internal/subagents/manage")
    def internal_subagent_manage(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        parent_id = body.get("parentId")
        action = body.get("action")
        if not isinstance(parent_id, str) or not parent_id.strip():
            return error_response(400, "parentId required")
        try:
            if action == "list":
                return subagents.list_for_parent(parent_id.strip())
            if action == "stop":
                child_id = body.get("id")
                if not isinstance(child_id, str) or not child_id.strip():
                    return error_response(400, "id required to stop a subagent")
                return subagents.stop_subagent(parent_id.strip(), child_id.strip())
            if action == "agents":
                return {
                    "agents": [
                        {
                            "id": a["id"],
                            "name": a["name"],
                            "first": a["id"] == "home",
                            "home": a["home"],
                        }
                        for a in list_agents()
                    ]
                }
            if action == "models":
                raw_models: list[dict[str, Any]] = []
                try:
                    raw_models = sessions.client(parent_id.strip()).get_models() or []
                except Exception:
                    raw_models = []
                out_models: list[dict[str, Any]] = []
                for m in raw_models:
                    if not isinstance(m, dict):
                        continue
                    prov = str(m.get("provider") or "").strip()
                    mid = str(m.get("id") or "").strip()
                    if not mid:
                        continue
                    spec = f"{prov}/{mid}" if prov else mid
                    out_models.append({
                        "spec": spec,
                        "provider": prov,
                        "id": mid,
                        "name": str(m.get("name") or mid),
                        "reasoning": bool(m.get("reasoning")),
                        "contextWindow": m.get("contextWindow"),
                    })
                return {"models": out_models}
            return error_response(400, 'action must be "list", "stop", "agents", or "models"')
        except Exception as e:
            return _failed(e)


def subagent_routes(app: App) -> None:
    @app.get("/api/subagents/config")
    def subagents_config_get(req):
        return {
            "config": subagents.get_config(),
            "pool": subagents.pool_stats(),
        }

    @app.put("/api/subagents/config")
    def subagents_config_put(req):
        try:
            cfg = subagents.set_config(req.json or {})
            return {"config": cfg, "pool": subagents.pool_stats()}
        except Exception as e:
            return _failed(e)

    @app.get("/api/sessions/:id/subagents")
    def session_subagents_get(req):
        try:
            return subagents.list_for_parent(req.params["id"])
        except Exception as e:
            return _failed(e)

    @app.post("/api/sessions/:id/subagents")
    def session_subagents_post(req):
        body: dict[str, Any] = req.json or {}
        try:
            return subagents.run_subagent(
                parent_id=req.params["id"],
                task=body.get("task") or "",
                title=body.get("title") if isinstance(body.get("title"), str) else None,
                child_id=body.get("id") if isinstance(body.get("id"), str) else None,
                agent_id=body.get("agentId") if isinstance(body.get("agentId"), str) else None,
                mode=body.get("mode") if isinstance(body.get("mode"), str) else None,
                model=body.get("model") if isinstance(body.get("model"), str) else None,
                background=body.get("background") if isinstance(body.get("background"), bool) else None,
                from_tool=False,
            )
        except Exception as e:
            return _failed(e)

    @app.post("/api/sessions/:id/subagents/:childId/message")
    def session_subagent_message(req):
        message = (req.json or {}).get("message")
        if not isinstance(message, str) or not message.strip():
            return error_response(400, "message required")
        try:
            return subagents.message_subagent(req.params["id"], req.params["childId"], message)
        except Exception as e:
            return _failed(e)

    @app.post("/api/sessions/:id/subagents/:childId/stop")
    def session_subagent_stop(req):
        try:
            return subagents.stop_subagent(req.params["id"], req.params["childId"])
        except Exception as e:
            return _failed(e)
