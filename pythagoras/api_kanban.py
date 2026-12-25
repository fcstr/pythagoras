"""HTTP routes for Kanban task boards (browser API, live SSE stream, and internal pi tools)."""

from __future__ import annotations

import hmac
import json
import os
import queue
from typing import Any, Optional

from .agents import DEFAULT_AGENT, agent_of, default_agent, get_agent
from .api_agents import INTERNAL_TOKEN
from .chat_modes import STANDARD, get_mode
from .db import create_session, get_session
from .executors import EXECUTOR_KIND
from .httpd import App, Response, error_response
from .kanban import (
    KanbanError,
    add_card,
    add_card_note,
    add_column,
    create_board,
    delete_board,
    delete_card,
    delete_column,
    get_board,
    get_card,
    list_boards,
    move_card,
    run_kanban_tool,
    subscribe_kanban,
    touch_session_board,
    unsubscribe_kanban,
    update_board,
    update_card,
    update_column,
)
from .live_events import nanoid
from .session_manager import sessions
from .subagents import subagents


def _failed(e: Exception) -> Response:
    if isinstance(e, KanbanError):
        return error_response(e.status, str(e))
    return error_response(500, str(e) or e.__class__.__name__)


def _check_internal(req) -> bool:
    supplied = req.headers.get("X-Pythagoras-Internal") or ""
    return bool(
        supplied and hmac.compare_digest(supplied.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))
    )


def _emit_session_kanban(session_id: str, payload: dict[str, Any]) -> None:
    try:
        sessions._record(session_id, "kanban_update", payload)
        sess = get_session(session_id)
        if sess and sess.get("parent_id"):
            sessions._record(sess["parent_id"], "kanban_update", payload)
    except Exception:
        pass


def _build_card_task_prompt(board: dict[str, Any], card: dict[str, Any]) -> str:
    col_name = next((c["name"] for c in board["columns"] if c["id"] == card["column"]), card["column"])
    cols_list = ", ".join(c["name"] for c in board["columns"])
    lines = [
        f'Work on Kanban card {card["id"]}: "{card["title"]}"',
        f'Board: "{board["name"]}" ({board["id"]}) · Current column: {col_name} · Columns: {cols_list}',
    ]
    if card.get("priority"):
        lines.append(f'Priority: {card["priority"]}')
    if card.get("labels"):
        lines.append(f'Labels: {", ".join(card["labels"])}')
    if card.get("due"):
        lines.append(f'Due: {card["due"]}')
    if card.get("description"):
        lines.append("")
        lines.append("Description:")
        lines.append(card["description"])
    notes = [a for a in (card.get("activity") or []) if a.get("note")][-3:]
    if notes:
        lines.append("")
        lines.append("Recent notes:")
        for n in notes:
            lines.append(f'- {n["note"]}')
    lines.append("")
    lines.append(
        f'Keep card {card["id"]} updated with your kanban tools (`kanban_move_card` / `kanban_update_card`) '
        f"as you make progress and move it to the completion column with a brief summary note when finished."
    )
    return "\n".join(lines)


def _find_in_progress_column(board: dict[str, Any]) -> Optional[dict[str, Any]]:
    for col in board["columns"]:
        name = col["name"].strip().lower()
        if any(tok in name for tok in ("in progress", "in-progress", "doing", "active", "working")):
            return col
    return None


def internal_kanban_routes(app: App) -> None:
    """Loopback route called by `pythagoras/pi_extensions/kanban.mjs` (mounted before cookie auth)."""

    @app.post("/api/internal/kanban")
    def internal_kanban_exec(req):
        if not _check_internal(req):
            return error_response(401, "Unauthorized")
        body = req.json or {}
        session_id = body.get("sessionId")
        tool = body.get("tool")
        params = body.get("params") or {}
        if not isinstance(session_id, str) or not session_id.strip():
            return error_response(400, "sessionId required")
        if not isinstance(tool, str) or not tool.strip():
            return error_response(400, "tool required")
        try:
            result = run_kanban_tool(tool.strip(), params if isinstance(params, dict) else {}, session_id.strip())
            if result.get("boardId"):
                _emit_session_kanban(
                    session_id.strip(),
                    {
                        "boardId": result["boardId"],
                        "tool": tool.strip(),
                        "details": result.get("details"),
                    },
                )
            return result
        except Exception as e:
            return _failed(e)


def kanban_routes(app: App) -> None:
    @app.get("/api/kanban/boards")
    def kanban_boards_get(req):
        session_id = (req.query.get("sessionId") or "").strip() or None
        try:
            return list_boards(session_id=session_id)
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/boards")
    def kanban_boards_post(req):
        body = req.json or {}
        try:
            board = create_board(
                body.get("name"),
                description=body.get("description") or "",
                columns=body.get("columns"),
                workspace=body.get("workspace") or "",
                session_id=body.get("sessionId") if isinstance(body.get("sessionId"), str) else None,
            )
            return {"board": board}
        except Exception as e:
            return _failed(e)

    @app.get("/api/kanban/boards/:id")
    def kanban_board_get(req):
        if_ver_raw = (req.query.get("version") or "").strip()
        if_ver: Optional[int] = None
        if if_ver_raw:
            try:
                if_ver = int(if_ver_raw)
            except ValueError:
                return error_response(400, "version must be an integer")
        try:
            res = get_board(req.params["id"], if_version=if_ver)
            if res.get("unchanged"):
                return res
            return {"board": res}
        except Exception as e:
            return _failed(e)

    @app.patch("/api/kanban/boards/:id")
    def kanban_board_patch(req):
        body = req.json or {}
        try:
            board = update_board(
                req.params["id"],
                name=body.get("name") if "name" in body else None,
                description=body.get("description") if "description" in body else None,
                workspace=body.get("workspace") if "workspace" in body else None,
            )
            return {"board": board}
        except Exception as e:
            return _failed(e)

    @app.delete("/api/kanban/boards/:id")
    def kanban_board_delete(req):
        try:
            return delete_board(req.params["id"])
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/boards/:id/columns")
    def kanban_column_post(req):
        body = req.json or {}
        try:
            board, column = add_column(
                req.params["id"],
                body.get("name"),
                position=body.get("position"),
                one_based=False,
            )
            return {"board": board, "column": column}
        except Exception as e:
            return _failed(e)

    @app.patch("/api/kanban/boards/:id/columns/:colId")
    def kanban_column_patch(req):
        body = req.json or {}
        try:
            board = update_column(
                req.params["id"],
                req.params["colId"],
                name=body.get("name") if "name" in body else None,
                position=body.get("position") if "position" in body else None,
            )
            return {"board": board}
        except Exception as e:
            return _failed(e)

    @app.delete("/api/kanban/boards/:id/columns/:colId")
    def kanban_column_delete(req):
        body = req.json if isinstance(req.json, dict) else {}
        move_to = body.get("moveTo") or req.query.get("moveTo") or None
        try:
            board = delete_column(req.params["id"], req.params["colId"], move_to=move_to)
            return {"board": board}
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/boards/:id/cards")
    def kanban_card_post(req):
        body = req.json or {}
        try:
            board, card = add_card(
                req.params["id"],
                body.get("title"),
                column=body.get("column"),
                position=body.get("position"),
                one_based=False,
                description=body.get("description") or "",
                labels=body.get("labels"),
                assignee=body.get("assignee") or "",
                priority=body.get("priority") or "",
                due=body.get("due"),
                session_id=body.get("sessionId") if isinstance(body.get("sessionId"), str) else None,
            )
            return {"board": board, "card": card}
        except Exception as e:
            return _failed(e)

    @app.patch("/api/kanban/cards/:cardId")
    def kanban_card_patch(req):
        body = req.json or {}
        try:
            board, card, changed = update_card(
                req.params["cardId"],
                title=body["title"] if "title" in body else ...,
                description=body["description"] if "description" in body else ...,
                labels=body["labels"] if "labels" in body else ...,
                assignee=body["assignee"] if "assignee" in body else ...,
                priority=body["priority"] if "priority" in body else ...,
                due=body["due"] if "due" in body else ...,
                archived=body["archived"] if "archived" in body else ...,
                session_id=body["sessionId"] if "sessionId" in body else ...,
                note=body["note"] if "note" in body else ...,
            )
            return {"board": board, "card": card, "changed": changed}
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/cards/:cardId/move")
    def kanban_card_move(req):
        body = req.json or {}
        try:
            board, card, from_col, to_col = move_card(
                req.params["cardId"],
                body.get("column"),
                position=body.get("position"),
                one_based=False,
                note=body.get("note"),
            )
            return {"board": board, "card": card, "from": from_col, "to": to_col}
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/cards/:cardId/notes")
    def kanban_card_note(req):
        body = req.json or {}
        try:
            board, card = add_card_note(req.params["cardId"], body.get("note"))
            return {"board": board, "card": card}
        except Exception as e:
            return _failed(e)

    @app.delete("/api/kanban/cards/:cardId")
    def kanban_card_delete(req):
        try:
            return delete_card(req.params["cardId"])
        except Exception as e:
            return _failed(e)

    @app.post("/api/kanban/cards/:cardId/spawn")
    def kanban_card_spawn(req):
        """Launch a subagent (when parent `sessionId` is supplied) or a fresh chat to work on a card."""
        body = req.json or {}
        parent_session_id = (body.get("sessionId") or "").strip() if isinstance(body.get("sessionId"), str) else ""
        agent_id = (body.get("agentId") or "").strip() if isinstance(body.get("agentId"), str) else ""
        mode = (body.get("mode") or "").strip() if isinstance(body.get("mode"), str) else ""
        model = (body.get("model") or "").strip() if isinstance(body.get("model"), str) else ""
        start_prompt = body.get("start", True) is not False

        try:
            board, card = get_card(req.params["cardId"])
            if card["archived"]:
                return error_response(409, "Restore the card before launching an agent on it")
            prompt_text = _build_card_task_prompt(board, card)

            in_prog = _find_in_progress_column(board)
            first_col_id = board["columns"][0]["id"] if board["columns"] else None

            if parent_session_id:
                parent = get_session(parent_session_id)
                if not parent:
                    return error_response(404, "Parent session not found")
                # If called from a child chat, spawn under its parent (1-level hierarchy invariant).
                effective_parent = parent.get("parent_id") or parent["id"]
                res = subagents.run_subagent(
                    parent_id=effective_parent,
                    task=prompt_text,
                    title=card["title"][:60],
                    agent_id=agent_id or None,
                    mode=mode or None,
                    model=model or None,
                    background=True,
                    from_tool=False,
                )
                child_id = res["id"]
                touch_session_board(child_id, board["id"])
                assignee_name = card["assignee"]
                if not assignee_name and agent_id:
                    a = get_agent(agent_id)
                    if a:
                        assignee_name = a["name"]
                if in_prog and first_col_id and card["column"] == first_col_id and in_prog["id"] != card["column"]:
                    board, card, _, _ = move_card(
                        card["id"],
                        in_prog["id"],
                        note=f"Spawned subagent ({child_id})",
                    )
                    board, card, _ = update_card(
                        card["id"],
                        session_id=child_id,
                        assignee=assignee_name if assignee_name != card["assignee"] else ...,
                    )
                else:
                    board, card, _ = update_card(
                        card["id"],
                        session_id=child_id,
                        assignee=assignee_name if assignee_name != card["assignee"] else ...,
                        note=f"Spawned subagent ({child_id})",
                    )
                return {"kind": "subagent", "sessionId": child_id, "subagent": res, "board": board, "card": card}

            # Standalone Boards page: create a new task session in the board's workspace (or agent Home).
            target_agent = get_agent(agent_id) if agent_id else default_agent()
            if not target_agent:
                return error_response(404, f'Unknown agent "{agent_id}"')
            ws = (board.get("workspace") or "").strip()
            if not ws or not os.path.isdir(ws):
                ws = target_agent["home"]
            chosen_mode = STANDARD
            if mode:
                m = get_mode(mode)
                if not m:
                    return error_response(404, f'Unknown mode "{mode}"')
                chosen_mode = m["id"]
            sid = nanoid(12)
            create_session({
                "id": sid,
                "title": card["title"][:80],
                "workspace": ws,
                "executor": EXECUTOR_KIND,
                "agent_id": target_agent["id"] if target_agent["id"] != DEFAULT_AGENT else agent_of(None),
                "mode": chosen_mode if chosen_mode != STANDARD else None,
            })
            sess = get_session(sid)
            touch_session_board(sid, board["id"])
            assignee_name = card["assignee"] or target_agent["name"]
            if in_prog and first_col_id and card["column"] == first_col_id and in_prog["id"] != card["column"]:
                board, card, _, _ = move_card(
                    card["id"],
                    in_prog["id"],
                    note=f"Started chat ({sid})",
                )
                board, card, _ = update_card(
                    card["id"],
                    session_id=sid,
                    assignee=assignee_name if assignee_name != card["assignee"] else ...,
                )
            else:
                board, card, _ = update_card(
                    card["id"],
                    session_id=sid,
                    assignee=assignee_name if assignee_name != card["assignee"] else ...,
                    note=f"Started chat ({sid})",
                )
            if start_prompt:
                sessions.prompt(sid, prompt_text)
            return {"kind": "session", "sessionId": sid, "session": sess, "board": board, "card": card}
        except Exception as e:
            return _failed(e)

    @app.get("/api/kanban/events")
    def kanban_events_stream(req):
        """Live SSE stream emitting `event: kanban` whenever any board changes."""
        req.handler.send_response(200)
        for k, v in {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }.items():
            req.handler.send_header(k, v)
        req.handler.end_headers()
        req.write(b"event: connected\ndata: {}\n\n")

        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)

        def on_change(ev: dict[str, Any]) -> None:
            try:
                q.put_nowait(ev)
            except queue.Full:
                pass

        subscribe_kanban(on_change)
        try:
            while not req.client_gone:
                try:
                    ev = q.get(timeout=25)
                    payload = f"event: kanban\ndata: {json.dumps(ev)}\n\n".encode()
                    if not req.write(payload):
                        break
                except queue.Empty:
                    if not req.write(b": ping\n\n"):
                        break
        finally:
            unsubscribe_kanban(on_change)
        return None
