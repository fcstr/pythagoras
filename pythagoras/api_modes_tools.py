"""HTTP routes for Chat Modes, Per-Chat Tool Switches, Interactive User Questions,
and Agent Chat-History Search.
"""

from __future__ import annotations

import hmac
from typing import Any

from .api_agents import INTERNAL_TOKEN
from .chat_history import list_past_chats, read_past_chat, search_past_chats
from .chat_modes import (
    KNOWN_TOOLS,
    OPT_IN_TOOL_NAMES,
    STANDARD,
    ModeError,
    create_mode,
    default_opt_in_tools_for_mode,
    delete_mode,
    format_tool_list,
    get_mode,
    list_modes,
    parse_tool_list,
    session_tools_view,
    update_mode,
)
from .db import get_session, update_session
from .httpd import App, Response, error_response
from .session_manager import sessions
from .user_questions import DEFAULT_WAIT_CHUNK_SEC, _MAX_WAIT_CHUNK_SEC, user_questions


def _failed(e: Exception) -> Response:
    if isinstance(e, ModeError):
        return error_response(e.status, str(e))
    return error_response(400, str(e) or e.__class__.__name__)


def _check_internal(req) -> bool:
    supplied = req.headers.get("X-Pythagoras-Internal") or ""
    return bool(
        supplied and hmac.compare_digest(supplied.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))
    )


def internal_modes_routes(app: App) -> None:
    """Loopback callbacks for `ask-user.mjs` and `chat-history.mjs` (mounted before cookie auth)."""

    @app.post("/api/internal/questions/ask")
    def internal_question_ask(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        try:
            return user_questions.ask(
                session_id=session_id.strip(),
                question=body.get("question") or "",
                options=body.get("options") if isinstance(body.get("options"), list) else None,
                allow_custom=True if body.get("allowCustom") is None else bool(body.get("allowCustom")),
                multiple=bool(body.get("multiple")),
            )
        except Exception as e:
            return error_response(400, str(e))

    @app.post("/api/internal/questions/start")
    def internal_question_start(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        kwargs: dict[str, Any] = {
            "session_id": session_id.strip(),
            "question": body.get("question") or "",
            "options": body.get("options") if isinstance(body.get("options"), list) else None,
            "allow_custom": True if body.get("allowCustom") is None else bool(body.get("allowCustom")),
            "multiple": bool(body.get("multiple")),
        }
        if isinstance(body.get("timeoutSec"), (int, float)) and body["timeoutSec"] > 0:
            kwargs["timeout_sec"] = float(body["timeoutSec"])
        try:
            return user_questions.start(**kwargs)
        except Exception as e:
            return error_response(400, str(e))

    @app.post("/api/internal/questions/wait")
    def internal_question_wait(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        question_id = body.get("questionId")
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        if not isinstance(question_id, str) or not question_id.strip():
            return error_response(400, "questionId required")
        raw_wait = body.get("waitSec")
        wait_sec = (
            max(0.05, min(float(raw_wait), _MAX_WAIT_CHUNK_SEC))
            if isinstance(raw_wait, (int, float))
            else DEFAULT_WAIT_CHUNK_SEC
        )
        res = user_questions.wait(session_id.strip(), question_id.strip(), wait_sec=wait_sec)
        if res is None:
            return error_response(404, "Question not found or already resolved")
        return res

    @app.post("/api/internal/questions/cancel")
    def internal_question_cancel(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        question_id = body.get("questionId")
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        if not isinstance(question_id, str) or not question_id.strip():
            return error_response(400, "questionId required")
        reason = body.get("reason") if isinstance(body.get("reason"), str) else "Cancelled"
        cancelled = user_questions.cancel(session_id.strip(), question_id.strip(), reason=reason)
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/internal/history")
    def internal_history_post(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        action = body.get("action")
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        try:
            if action == "list":
                return {"chats": list_past_chats(session_id.strip(), limit=body.get("limit") or 20)}
            if action == "read":
                chat_id = body.get("chatId")
                if not isinstance(chat_id, str) or not chat_id.strip():
                    return error_response(400, "chatId required")
                return read_past_chat(
                    session_id.strip(),
                    chat_id.strip(),
                    limit=body.get("limit") or 30,
                    offset=body.get("offset") or 0,
                )
            if action == "search":
                query = body.get("query")
                if not isinstance(query, str) or not query.strip():
                    return error_response(400, "query required")
                return {
                    "hits": search_past_chats(
                        session_id.strip(),
                        query,
                        limit=body.get("limit") or 15,
                    )
                }
            return error_response(400, 'action must be "list", "read", or "search"')
        except Exception as e:
            return error_response(400, str(e))


def modes_and_tools_routes(app: App) -> None:
    @app.get("/api/modes")
    def modes_get(req):
        return {"modes": list_modes(), "tools": list(KNOWN_TOOLS)}

    @app.post("/api/modes")
    def modes_post(req):
        try:
            return create_mode(req.json or {})
        except Exception as e:
            return _failed(e)

    @app.patch("/api/modes/:id")
    def modes_patch(req):
        try:
            return update_mode(req.params["id"], req.json or {})
        except Exception as e:
            return _failed(e)

    @app.delete("/api/modes/:id")
    def modes_delete(req):
        try:
            delete_mode(req.params["id"])
            return {"ok": True}
        except Exception as e:
            return _failed(e)

    @app.put("/api/sessions/:id/mode")
    def session_mode_put(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        raw = (req.json or {}).get("mode")
        if raw is None or raw == "":
            mode_id = STANDARD
        elif isinstance(raw, str):
            mode_id = raw.strip()
        else:
            return error_response(400, "mode must be a string")
        entry = get_mode(mode_id)
        if not entry:
            return error_response(404, f'No such mode "{mode_id}"')

        patch: dict[str, Any] = {"mode": None if entry["id"] == STANDARD else entry["id"]}
        if entry.get("model"):
            patch["model"] = entry["model"]
            if entry.get("provider"):
                patch["provider"] = entry["provider"]
        if entry.get("thinkingLevel"):
            patch["thinking_level"] = entry["thinkingLevel"]
        update_session(session["id"], patch)

        # If pi is idle, drop the process so the next turn launches with the
        # updated mode instructions & tool exclusions cleanly.
        if sessions.is_running(session["id"]) and not sessions.is_busy(session["id"]):
            sessions.shutdown_session(session["id"])

        updated = get_session(session["id"])
        assert updated is not None
        return {
            "mode": entry["id"],
            "modeName": entry["name"],
            "tools": session_tools_view(updated),
        }

    @app.get("/api/sessions/:id/tools")
    def session_tools_get(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        return session_tools_view(session)

    @app.put("/api/sessions/:id/tools")
    def session_tools_put(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        try:
            mode = get_mode(session.get("mode"))
            mode_off = set((mode or {}).get("toolsOff") or [])
            sess_off = set(parse_tool_list(session.get("tools_off")))
            sess_on = set(parse_tool_list(session.get("tools_on")))

            if "tool" in body and isinstance(body.get("enabled"), bool):
                tool_name = parse_tool_list([body["tool"]])
                if not tool_name:
                    return error_response(400, "Invalid tool name")
                t = tool_name[0]
                if t in OPT_IN_TOOL_NAMES:
                    from .semantic import get_semantic_config

                    compact_all = bool(get_semantic_config().get("semanticCompactionAllModes"))
                    default_on = t in default_opt_in_tools_for_mode(
                        mode,
                        semantic_compaction_all_modes=compact_all,
                    )
                    if body["enabled"]:
                        sess_off.discard(t)
                        if not default_on:
                            sess_on.add(t)
                        else:
                            sess_on.discard(t)
                    else:
                        sess_on.discard(t)
                        if default_on:
                            sess_off.add(t)
                        else:
                            sess_off.discard(t)
                elif body["enabled"]:
                    sess_off.discard(t)
                    if t in mode_off:
                        sess_on.add(t)
                    else:
                        sess_on.discard(t)
                else:
                    sess_on.discard(t)
                    if t not in mode_off:
                        sess_off.add(t)
            else:
                if "toolsOff" in body:
                    sess_off = set(parse_tool_list(body.get("toolsOff")))
                if "toolsOn" in body:
                    sess_on = set(parse_tool_list(body.get("toolsOn")))
                # A tool cannot be simultaneously on and off.
                sess_on -= sess_off

            update_session(
                session["id"],
                {
                    "tools_off": format_tool_list(sorted(sess_off)),
                    "tools_on": format_tool_list(sorted(sess_on)),
                },
            )
            if sessions.is_running(session["id"]) and not sessions.is_busy(session["id"]):
                sessions.shutdown_session(session["id"])
            updated = get_session(session["id"])
            assert updated is not None
            return session_tools_view(updated)
        except Exception as e:
            return _failed(e)

    @app.get("/api/sessions/:id/user-questions")
    def session_user_questions_get(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        return {"questions": user_questions.list_for_session(req.params["id"])}

    @app.post("/api/sessions/:id/user-questions/:qid/answer")
    def session_user_question_answer(req):
        if not get_session(req.params["id"]):
            return error_response(404, "Not found")
        body = req.json or {}
        ok = user_questions.resolve(
            req.params["id"],
            req.params["qid"],
            answer=body.get("answer") if isinstance(body.get("answer"), str) else "",
            selected=body.get("selected") if isinstance(body.get("selected"), list) else None,
            cancelled=bool(body.get("cancelled")),
        )
        return {"ok": ok}
