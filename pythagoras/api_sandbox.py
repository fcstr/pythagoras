"""HTTP API for Settings → Sandbox."""

from __future__ import annotations

import threading
from typing import Any, Optional

from .httpd import App, error_response, json_response
from .sandbox import (
    _bin_dir,
    apply_sandbox,
    default_policy,
    parse_policy,
    sandbox_policy,
    sandbox_support,
    save_sandbox_policy,
    secrets_dir,
    trusted_dir,
)
from .session_manager import sessions

_report_lock = threading.Lock()
_last_report: Optional[dict[str, Any]] = None


def sandbox_routes(app: App) -> None:
    @app.get("/api/sandbox")
    def sandbox_get(req):
        support = sandbox_support()
        with _report_lock:
            report = _last_report
        return {
            "policy": sandbox_policy(),
            "defaults": default_policy(),
            "available": bool(support.get("available")),
            "reason": support.get("reason"),
            "trustedDir": trusted_dir(),
            "secretsDir": secrets_dir(),
            "binDir": _bin_dir(),
            "lastReport": report,
        }

    @app.put("/api/sandbox")
    def sandbox_put(req):
        global _last_report
        try:
            policy = parse_policy(req.json)
        except ValueError as e:
            return error_response(400, str(e))

        support = sandbox_support()
        if policy["enabled"] and not support.get("available"):
            return error_response(409, str(support.get("reason") or "Sandbox is not available here"))

        # Apply first, save after: a sandbox saved as enabled whose permissions
        # failed to apply would look protected while protecting nothing.
        report = apply_sandbox(policy, support, deep=True)
        with _report_lock:
            _last_report = report

        if policy["enabled"] and not report.get("ok"):
            disabled = {**policy, "enabled": False}
            save_sandbox_policy(disabled)
            apply_sandbox(disabled, support, deep=False)
            warnings = "; ".join(report.get("warnings") or [])
            return json_response(
                {
                    "error": f"The sandbox was not switched on: {warnings or 'apply failed'}",
                    "report": report,
                },
                status=500,
            )

        save_sandbox_policy(policy)
        chats = sessions.reload_idle()
        return {
            "policy": sandbox_policy(),
            "report": report,
            "chats": chats,
        }
