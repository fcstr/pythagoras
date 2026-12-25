"""HTTP API for Settings → Guard, inline trust-flagged actions, and pi guard callbacks."""

from __future__ import annotations

import hmac
import json
import re
from typing import Any

from .api_agents import INTERNAL_TOKEN
from .db import (
    GUARD_RULE_NAMES,
    _db_lock,
    _rows,
    all_trusted_results,
    browser_allowlist,
    get_db,
    get_default_report_to,
    get_session,
    open_grants,
    record_audit,
    revoke_grant,
    routine_exemptions,
    set_browser_allowlist,
    set_routine_exemptions,
    set_trusted_mcp_servers,
    trusted_mcp_servers,
    trusted_results,
)
from .executors import EXECUTOR_KIND
from .guard import GUARD_RULES, configured_mcp_servers, flagged_result, guard
from .httpd import App, error_response
from .people import has_primary
from .sandbox import sandbox_on, sandbox_support
from .session_manager import sessions

_RESULT_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def _check_internal(req) -> bool:
    got = (req.headers.get("x-pythagoras-internal") or "").strip()
    return bool(got) and hmac.compare_digest(got.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))


def _trusted_result_detail(session_id: str, result_id: str) -> dict[str, Any]:
    with _db_lock:
        row = get_db().execute(
            "SELECT payload FROM events WHERE session_id = ? AND type = 'tool_execution_end' "
            "AND payload LIKE ? ORDER BY seq DESC LIMIT 1",
            (session_id, f"%untrusted:{result_id}>>> (suspected prompt injection:%"),
        ).fetchone()
    if not row:
        return {"id": result_id}
    try:
        payload = json.loads(row[0])
        parts = ((payload.get("result") or {}).get("content")) or []
        texts = [
            p["text"]
            for p in parts
            if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
        ]
        flagged = next((f for t in texts if (f := flagged_result(t))), None)
        body_parts = texts[1:-1] if len(texts) >= 3 else texts
        excerpt = re.sub(r"\s+", " ", " ".join(body_parts)).strip()[:160]
        out: dict[str, Any] = {"id": result_id}
        if isinstance(payload.get("toolName"), str):
            out["tool"] = payload["toolName"]
        if flagged:
            out["signals"] = flagged["signals"]
        if excerpt:
            out["excerpt"] = excerpt
        return out
    except Exception:
        return {"id": result_id}


def internal_guard_routes(app: App) -> None:
    """Loopback callbacks used by `pythagoras/pi_extensions/guard.mjs`."""

    @app.post("/api/internal/guard/tool-call")
    def internal_guard_tool_call(req):
        if not _check_internal(req):
            return error_response(403, "Forbidden")
        body = req.json or {}
        session_id = str(body.get("sessionId") or "").strip()
        tool_name = str(body.get("toolName") or "").strip()
        tool_input = body.get("input") if isinstance(body.get("input"), dict) else {}
        parent_tc = body.get("parentToolCallId")
        if not session_id or not tool_name:
            return {"action": "allow"}
        session = get_session(session_id)
        if not session:
            return {"action": "allow"}
        kind = session.get("kind") or "task"
        role = "heartbeat" if kind == "heartbeat" else sessions.speaker_role(session_id)
        person_key = sessions.speaker_key(session_id)
        return guard.evaluate_tool_call(
            session_id,
            tool_name,
            tool_input,
            parent_tool_call_id=str(parent_tc) if isinstance(parent_tc, str) and parent_tc else None,
            role_override=role,
            person_key_override=person_key,
        )

    @app.post("/api/internal/guard/tool-result")
    def internal_guard_tool_result(req):
        if not _check_internal(req):
            return error_response(403, "Forbidden")
        body = req.json or {}
        session_id = str(body.get("sessionId") or "").strip()
        tool_name = str(body.get("toolName") or "").strip()
        tool_input = body.get("input") if isinstance(body.get("input"), dict) else {}
        content = body.get("content")
        is_error = bool(body.get("isError"))
        if not session_id or not tool_name:
            return {"modified": False}
        person_key = sessions.speaker_key(session_id)
        return guard.process_tool_result(
            session_id,
            tool_name,
            tool_input,
            content,
            is_error=is_error,
            person_key=person_key,
        )

    @app.post("/api/internal/guard/confirm-result")
    def internal_guard_confirm_result(req):
        if not _check_internal(req):
            return error_response(403, "Forbidden")
        body = req.json or {}
        session_id = str(body.get("sessionId") or "").strip()
        tool_name = str(body.get("toolName") or "").strip()
        subject = str(body.get("subject") or "")
        rule_name = str(body.get("ruleName") or "")
        rule_why = str(body.get("ruleWhy") or "")
        approved = bool(body.get("approved"))
        if session_id:
            guard.record_confirm_result(session_id, tool_name, subject, rule_name, approved, rule_why)
        return {"ok": True}


def guard_routes(app: App) -> None:
    """User-facing Guard configuration and session trust routes."""

    @app.get("/api/guard")
    def guard_get(req):
        trusted_srvs = trusted_mcp_servers()
        servers, browsers = configured_mcp_servers()
        support = sandbox_support()
        with _db_lock:
            routines = _rows(
                get_db().execute("SELECT id, slug, name FROM routines ORDER BY name COLLATE NOCASE")
            )
        all_servers = sorted(set(servers) | set(browsers))
        return {
            "running": EXECUTOR_KIND == "host",
            "sandbox": "on" if sandbox_on() else ("off" if support.get("available") else "unavailable"),
            "primary": has_primary(),
            "approvalsTo": get_default_report_to() is not None,
            "rules": GUARD_RULES,
            "servers": [
                {
                    "name": name,
                    "trusted": (name not in browsers) and (name in trusted_srvs),
                    "browser": name in browsers,
                }
                for name in all_servers
            ],
            "routines": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "exempt": sorted(routine_exemptions(r["slug"])),
                }
                for r in routines
            ],
            "allowlist": "\n".join(browser_allowlist()),
            "approvals": [
                {
                    "id": g["id"],
                    "sessionId": g["session_id"],
                    "chat": (get_session(g["session_id"]) or {}).get("title"),
                    "tool": g["tool"],
                    "subject": g["subject"],
                    "expiresAt": g["expires_at"],
                }
                for g in open_grants()
            ],
            "trusted": [
                {
                    "sessionId": group["sessionId"],
                    "chat": (get_session(group["sessionId"]) or {}).get("title"),
                    "results": [
                        _trusted_result_detail(group["sessionId"], rid)
                        for rid in group["ids"]
                    ],
                }
                for group in all_trusted_results()
            ],
        }

    @app.put("/api/guard/servers/:name")
    def guard_server_put(req):
        name = req.params["name"]
        body = req.json or {}
        on = body.get("trusted")
        if not isinstance(on, bool):
            return error_response(400, "trusted must be true or false")
        servers, browsers = configured_mcp_servers()
        if name in browsers:
            return error_response(400, "The browser's pages are anybody's words; its server cannot be trusted")
        if on and name not in servers:
            return error_response(404, f'There is no MCP server called "{name}"')
        trusted = trusted_mcp_servers()
        if on:
            trusted.add(name)
        else:
            trusted.discard(name)
        set_trusted_mcp_servers(sorted(trusted))
        return {"name": name, "trusted": on}

    @app.put("/api/guard/routines/:id")
    def guard_routine_put(req):
        body = req.json or {}
        exempt = body.get("exempt")
        if not isinstance(exempt, list) or not all(isinstance(x, str) for x in exempt):
            return error_response(400, "exempt must be a list of rule names")
        unknown = [x for x in exempt if x not in GUARD_RULE_NAMES]
        if unknown:
            return error_response(400, f"No such rule: {', '.join(unknown)}")
        with _db_lock:
            row = get_db().execute(
                "SELECT id, slug FROM routines WHERE id = ?", (req.params["id"],)
            ).fetchone()
        if not row:
            return error_response(404, "Not found")
        saved = set_routine_exemptions(row[0], exempt)
        return {"id": row[0], "exempt": saved}

    @app.put("/api/guard/allowlist")
    def guard_allowlist_put(req):
        body = req.json or {}
        domains = body.get("domains")
        if not isinstance(domains, str):
            return error_response(400, "domains required")
        set_browser_allowlist(domains)
        return {"allowlist": "\n".join(browser_allowlist())}

    @app.delete("/api/guard/approvals/:id")
    def guard_approval_delete(req):
        grant = revoke_grant(req.params["id"])
        if not grant:
            return error_response(404, "That approval was spent, expired, or already revoked")
        record_audit({
            "kind": "revoked",
            "tool": grant["tool"],
            "subject": grant["subject"],
            "reason": "One-off approval revoked before it was spent",
            "sessionId": grant["session_id"],
        })
        return {"ok": True}

    @app.delete("/api/guard/trusted/:session/:result")
    def guard_trusted_delete(req):
        sid = req.params["session"]
        rid = req.params["result"]
        if not _RESULT_ID_RE.match(rid):
            return error_response(400, "Invalid result id")
        if not guard.untrust_flagged(sid, rid):
            return error_response(404, "That result is not trusted")
        record_audit({
            "kind": "untrusted",
            "reason": f"Flagged result {rid} is no longer trusted",
            "sessionId": sid,
        })
        return {"ok": True}

    @app.get("/api/sessions/:id/guard")
    def session_guard_get(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        sid = session["id"]
        return {
            "tainted": guard.session_tainted(sid),
            "trustedIds": sorted(trusted_results(sid)),
        }

    @app.post("/api/sessions/:id/trust-flagged")
    def session_trust_flagged(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        rid = str(body.get("resultId") or "").strip()
        if not _RESULT_ID_RE.match(rid):
            return error_response(400, "resultId must be a 16-character hex id")
        sid = session["id"]
        guard.trust_flagged(sid, rid)
        record_audit({
            "kind": "trusted",
            "reason": f"You trusted flagged result {rid}",
            "sessionId": sid,
        })
        return {
            "ok": True,
            "tainted": guard.session_tainted(sid),
            "trustedIds": sorted(trusted_results(sid)),
        }
