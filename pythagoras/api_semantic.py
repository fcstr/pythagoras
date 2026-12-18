"""HTTP routes for the Experimental Semantic Context Framework:
- Internal loopback route (`POST /api/internal/semantic`) for `semantic.mjs`
  (tools: `semantic_map`, `semantic_search`, `semantic_navigate`, `semantic_expand`,
  `semantic_recall`, and `compact` for `session_before_compact`).
- Authenticated portal API (`/api/semantic/...`) for Settings → Semantic
  configuration, reindexing, cluster map inspection, live vector queries, and
  semantic compaction history.
"""

from __future__ import annotations

import hmac
import json
import os
from typing import Any

from .api_agents import INTERNAL_TOKEN
from .db import _db_lock, _rows, get_db, get_session
from .httpd import App, error_response
from .semantic import (
    SemanticError,
    get_semantic_config,
    index_workspace,
    save_semantic_config,
    semantic_compact_conversation,
    semantic_expand,
    semantic_map,
    semantic_navigate,
    semantic_recall,
    semantic_search,
    test_embed_connection,
    workspace_stats,
)


def _check_internal(req) -> bool:
    got = (req.headers.get("x-pythagoras-internal") or "").strip()
    return bool(got) and hmac.compare_digest(got, INTERNAL_TOKEN)


def _resolve_workspace(raw: Any) -> str:
    ws = str(raw or "").strip()
    if not ws:
        raise SemanticError("workspace is required", 400)
    real_ws = os.path.realpath(ws)
    root = os.path.abspath(
        os.environ.get("WORKSPACE_ROOT")
        or os.environ.get("WORKSPACE_DIR")
        or "/workspaces"
    )
    real_root = os.path.realpath(root)
    # Allow workspaces inside WORKSPACE_ROOT or any registered session workspace
    if real_ws == real_root or real_ws.startswith(real_root + os.sep):
        if os.path.isdir(real_ws):
            return real_ws
    with _db_lock:
        known = {
            os.path.realpath(r["workspace"])
            for r in _rows(get_db().execute("SELECT DISTINCT workspace FROM sessions"))
            if r.get("workspace")
        }
    if real_ws in known and os.path.isdir(real_ws):
        return real_ws
    raise SemanticError("Workspace outside allowed directories", 403)


def internal_semantic_routes(app: App) -> None:
    """Loopback-only endpoint called by `pythagoras/pi_extensions/semantic.mjs`."""

    @app.post("/api/internal/semantic")
    def internal_semantic(req):
        if not _check_internal(req):
            return error_response(401, "Internal endpoint")
        body = req.json if isinstance(req.json, dict) else {}
        session_id = str(body.get("sessionId") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if not session_id:
            return error_response(400, "sessionId required")
        session = get_session(session_id)
        if not session:
            return error_response(404, f"Unknown session {session_id}")
        workspace = session.get("workspace") or ""
        if not workspace or not os.path.isdir(workspace):
            return error_response(400, "Session workspace does not exist")

        try:
            if action == "map":
                return semantic_map(
                    workspace,
                    session_id=session_id,
                    clusters=int(body.get("clusters") or 8),
                    include_memory=bool(body.get("includeMemory", True)),
                    include_projection=False,
                )
            if action == "search":
                return semantic_search(
                    workspace,
                    str(body.get("query") or ""),
                    session_id=session_id,
                    kind=(str(body["kind"]).strip() if body.get("kind") else None),
                    limit=int(body.get("limit") or 10),
                    include_memory=bool(body.get("includeMemory", True)),
                )
            if action == "navigate":
                return semantic_navigate(
                    workspace,
                    str(body.get("mode") or ""),
                    session_id=session_id,
                    node_id=(str(body["nodeId"]).strip() if body.get("nodeId") else None),
                    target_id=(str(body["targetId"]).strip() if body.get("targetId") else None),
                    toward=(body.get("toward") if isinstance(body.get("toward"), list) else None),
                    away=(body.get("away") if isinstance(body.get("away"), list) else None),
                    relation=(str(body["relation"]).strip() if body.get("relation") else None),
                    beta=float(body["beta"]) if body.get("beta") is not None else 0.65,
                    limit=int(body.get("limit") or 10),
                )
            if action == "expand":
                raw_ids = body.get("nodeIds")
                if isinstance(raw_ids, str):
                    node_ids = [raw_ids]
                elif isinstance(raw_ids, list):
                    node_ids = [str(x) for x in raw_ids]
                else:
                    node_ids = []
                return semantic_expand(
                    workspace,
                    node_ids,
                    session_id=session_id,
                    level=str(body.get("level") or "full"),
                    max_lines=int(body.get("maxLines") or 160),
                    start_line=(int(body["startLine"]) if body.get("startLine") is not None else None),
                )
            if action == "recall":
                return semantic_recall(
                    session_id,
                    workspace,
                    query=str(body.get("query") or ""),
                    limit=int(body.get("limit") or 8),
                )
            if action == "compact":
                msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
                return semantic_compact_conversation(
                    session_id,
                    workspace,
                    msgs,
                    previous_summary=str(body.get("previousSummary") or ""),
                    file_ops=(body.get("fileOps") if isinstance(body.get("fileOps"), dict) else None),
                    tokens_before=int(body.get("tokensBefore") or 0),
                    custom_instructions=str(body.get("customInstructions") or ""),
                )
            if action == "reindex":
                return index_workspace(workspace, force=bool(body.get("force")))
            return error_response(400, f'Unknown semantic action "{action}"')
        except SemanticError as e:
            return error_response(e.status, str(e))


def semantic_routes(app: App) -> None:
    """Authenticated portal routes for Settings → Semantic and live inspection."""

    @app.get("/api/semantic/config")
    def semantic_config_get(_req):
        return get_semantic_config()

    @app.put("/api/semantic/config")
    def semantic_config_put(req):
        try:
            return save_semantic_config(req.json if isinstance(req.json, dict) else {})
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/test-embed")
    def semantic_test_embed_post(req):
        try:
            return test_embed_connection(req.json if isinstance(req.json, dict) else None)
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.get("/api/semantic/stats")
    def semantic_stats_get(req):
        try:
            ws = _resolve_workspace(req.query.get("workspace"))
            sid = (req.query.get("sessionId") or "").strip() or None
            return workspace_stats(ws, session_id=sid)
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/index")
    def semantic_index_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            return index_workspace(ws, force=bool(body.get("force")))
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/map")
    def semantic_map_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            return semantic_map(
                ws,
                session_id=(str(body.get("sessionId") or "").strip() or None),
                clusters=int(body.get("clusters") or 8),
                include_memory=bool(body.get("includeMemory", True)),
                max_points=int(body.get("maxPoints") or 360),
            )
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/search")
    def semantic_search_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            return semantic_search(
                ws,
                str(body.get("query") or ""),
                session_id=(str(body.get("sessionId") or "").strip() or None),
                kind=(str(body["kind"]).strip() if body.get("kind") else None),
                limit=int(body.get("limit") or 10),
                include_memory=bool(body.get("includeMemory", True)),
            )
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/navigate")
    def semantic_navigate_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            return semantic_navigate(
                ws,
                str(body.get("mode") or ""),
                session_id=(str(body.get("sessionId") or "").strip() or None),
                node_id=(str(body["nodeId"]).strip() if body.get("nodeId") else None),
                target_id=(str(body["targetId"]).strip() if body.get("targetId") else None),
                toward=(body.get("toward") if isinstance(body.get("toward"), list) else None),
                away=(body.get("away") if isinstance(body.get("away"), list) else None),
                relation=(str(body["relation"]).strip() if body.get("relation") else None),
                beta=float(body["beta"]) if body.get("beta") is not None else 0.65,
                limit=int(body.get("limit") or 10),
            )
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/expand")
    def semantic_expand_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            raw_ids = body.get("nodeIds")
            node_ids = [raw_ids] if isinstance(raw_ids, str) else (
                [str(x) for x in raw_ids] if isinstance(raw_ids, list) else []
            )
            return semantic_expand(
                ws,
                node_ids,
                session_id=(str(body.get("sessionId") or "").strip() or None),
                level=str(body.get("level") or "full"),
                max_lines=int(body.get("maxLines") or 160),
                start_line=(int(body["startLine"]) if body.get("startLine") is not None else None),
            )
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.post("/api/semantic/recall")
    def semantic_recall_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            ws = _resolve_workspace(body.get("workspace"))
            sid = str(body.get("sessionId") or "").strip()
            if not sid:
                raise SemanticError("sessionId is required", 400)
            return semantic_recall(
                sid,
                ws,
                query=str(body.get("query") or ""),
                limit=int(body.get("limit") or 12),
            )
        except SemanticError as e:
            return error_response(e.status, str(e))

    @app.get("/api/semantic/compactions")
    def semantic_compactions_get(req):
        sid = (req.query.get("sessionId") or "").strip()
        with _db_lock:
            db = get_db()
            if sid:
                rows = _rows(db.execute(
                    "SELECT id, session_id, workspace, seq, summary_md, working_set_json, turn_node_ids_json, tokens_before, created_at "
                    "FROM semantic_compactions WHERE session_id = ? ORDER BY seq DESC LIMIT 20",
                    (sid,),
                ))
            else:
                rows = _rows(db.execute(
                    "SELECT id, session_id, workspace, seq, summary_md, working_set_json, turn_node_ids_json, tokens_before, created_at "
                    "FROM semantic_compactions ORDER BY created_at DESC LIMIT 20"
                ))
        enriched = []
        for r in rows:
            item = dict(r)
            try:
                item["workingSet"] = json.loads(r.get("working_set_json") or "[]")
            except ValueError:
                item["workingSet"] = []
            try:
                item["turnNodeIds"] = json.loads(r.get("turn_node_ids_json") or "[]")
            except ValueError:
                item["turnNodeIds"] = []
            enriched.append(item)
        return {"compactions": enriched}
