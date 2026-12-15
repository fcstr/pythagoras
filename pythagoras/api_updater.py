"""HTTP routes for the Pythagoras git-tag auto-updater."""

from __future__ import annotations

from typing import Optional

from .httpd import App, error_response
from .session_manager import sessions
from .updater import Updater

updater = Updater(session_manager=sessions)


def updater_routes(app: App, service: Optional[Updater] = None) -> None:
    svc = service or updater

    @app.get("/api/updater/status")
    def updater_status(_req):
        return svc.status()

    @app.post("/api/updater/check")
    def updater_check(_req):
        return svc.check()

    @app.patch("/api/updater/config")
    def updater_config(req):
        body = req.json or {}
        if not isinstance(body, dict):
            return error_response(400, "Expected JSON object")
        try:
            cfg = svc.update_config(body)
            return {"ok": True, "config": cfg, "status": svc.status()}
        except (TypeError, ValueError) as e:
            return error_response(400, str(e))

    @app.post("/api/updater/apply")
    def updater_apply(req):
        body = req.json or {}
        tag = body.get("tag") if isinstance(body, dict) else None
        if tag is not None and not isinstance(tag, str):
            return error_response(400, "tag must be a string")
        try:
            return svc.start_update(tag)
        except RuntimeError as e:
            return error_response(409, str(e))
        except Exception as e:
            return error_response(500, str(e))

    @app.post("/api/updater/restart-runner")
    def updater_restart_runner(req):
        body = req.json or {}
        force = bool(body.get("force")) if isinstance(body, dict) else False
        mgr = svc._sessions
        if not mgr or not hasattr(mgr, "restart_runner"):
            return error_response(400, "Runner restart is not supported")
        try:
            res = mgr.restart_runner(force=force)
            return {**res, "status": svc.status()}
        except RuntimeError as e:
            return error_response(409, str(e))
        except Exception as e:
            return error_response(500, str(e))
