"""HTTP API and internal pi-extension callbacks for Workspace Documents."""

from __future__ import annotations

import hmac
import json
import os
import queue
from typing import Any, Callable

from .agents import list_agents
from .api_agents import INTERNAL_TOKEN
from .db import get_session
from .docs_store import READ_PAGE_CHARS, DocError, docs_store
from .httpd import App, Response, error_response
from .projects import list_projects


def _check_internal(req) -> bool:
    got = (req.headers.get("x-pythagoras-internal") or "").strip()
    return bool(got) and hmac.compare_digest(got.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))


def _known_folders(workspace_root_fn: Callable[[], str]) -> list[dict[str, str]]:
    """Every workspace folder eligible for Docs: agent homes + projects."""
    seen: set[str] = set()
    folders: list[dict[str, str]] = []
    for a in list_agents():
        p = os.path.abspath(a["home"])
        if os.path.isdir(p) and p not in seen:
            seen.add(p)
            folders.append({"path": p, "name": f"{a['name']} (Home)", "kind": "agent"})
    ws_root = workspace_root_fn()
    if os.path.isdir(ws_root):
        for proj in list_projects(ws_root):
            p = os.path.abspath(proj["path"])
            if os.path.isdir(p) and p not in seen:
                seen.add(p)
                folders.append({"path": p, "name": proj["name"], "kind": "project"})
    return folders


def _doc_err(e: Exception) -> Response:
    if isinstance(e, DocError):
        return error_response(e.status, f"{e.code}: {e}")
    return error_response(500, str(e) or e.__class__.__name__)


def internal_docs_routes(app: App) -> None:
    """Loopback callbacks for `pythagoras/pi_extensions/docs.mjs`."""

    @app.post("/api/internal/docs")
    def internal_docs_action(req):
        if not _check_internal(req):
            return error_response(403, "Forbidden")
        body = req.json or {}
        sid = str(body.get("sessionId") or "").strip()
        action = str(body.get("action") or "").strip()
        session = get_session(sid)
        if not session:
            return error_response(404, "Unknown session")
        workspace = os.path.abspath(session["workspace"])

        try:
            if action == "list":
                q = str(body.get("query") or "")
                return {"documents": docs_store.list_folder_documents(workspace, query=q)}

            if action == "read":
                doc_id = str(body.get("docId") or "").strip()
                doc = docs_store.get_document(doc_id)
                if os.path.abspath(doc["folder"]) != workspace:
                    return error_response(404, "not_found: Document is not in this chat's workspace")
                md = doc["markdown"]
                start_line = max(1, int(body.get("fromLine") or 1))
                lines = md.splitlines()
                sliced = "\n".join(lines[start_line - 1:])
                truncated = len(sliced) > READ_PAGE_CHARS
                excerpt = sliced[:READ_PAGE_CHARS]
                return {
                    **doc,
                    "markdown": excerpt,
                    "fromLine": start_line,
                    "totalLines": len(lines),
                    "truncated": truncated,
                }

            if action == "create":
                return docs_store.create_document(
                    workspace,
                    str(body.get("title") or ""),
                    body.get("markdown") if isinstance(body.get("markdown"), str) else None,
                    filename=body.get("filename") if isinstance(body.get("filename"), str) else None,
                    author="agent",
                    check_secrets=True,
                )

            if action == "edit":
                doc_id = str(body.get("docId") or "").strip()
                doc = docs_store.get_document(doc_id)
                if os.path.abspath(doc["folder"]) != workspace:
                    return error_response(404, "not_found: Document is not in this chat's workspace")
                base_rev = body.get("baseRevision")
                if not isinstance(base_rev, int):
                    return error_response(400, "invalid: baseRevision integer is required")
                return docs_store.edit_document_quoted(
                    doc_id,
                    base_rev,
                    body.get("edits") or [],
                    author="agent",
                    note=str(body.get("note") or ""),
                )

            if action == "comment":
                doc_id = str(body.get("docId") or "").strip()
                doc = docs_store.get_document(doc_id)
                if os.path.abspath(doc["folder"]) != workspace:
                    return error_response(404, "not_found: Document is not in this chat's workspace")
                sub = str(body.get("op") or "create").strip()
                if sub == "create":
                    return docs_store.add_thread(
                        doc_id,
                        str(body.get("body") or ""),
                        quote=str(body.get("quote") or ""),
                        author="agent",
                    )
                tid = str(body.get("threadId") or "").strip()
                if sub == "reply":
                    return docs_store.reply_thread(doc_id, tid, str(body.get("body") or ""), author="agent")
                if sub == "resolve":
                    return docs_store.set_thread_resolved(
                        doc_id,
                        tid,
                        True,
                        body=body.get("body") if isinstance(body.get("body"), str) else None,
                        author="agent",
                    )
                return error_response(400, 'invalid: op must be "create", "reply", or "resolve"')

            return error_response(400, f"Unknown docs action: {action}")
        except Exception as e:
            return _doc_err(e)


def docs_routes(app: App, workspace_root_fn: Callable[[], str]) -> None:
    @app.get("/api/docs")
    def docs_list(req):
        q = (req.query.get("q") or "").strip()
        folders = _known_folders(workspace_root_fn)
        result_folders: list[dict[str, Any]] = []
        for f in folders:
            docs = docs_store.list_folder_documents(f["path"], query=q)
            result_folders.append({**f, "documents": docs})
        return {"folders": result_folders}

    @app.get("/api/docs/events")
    def docs_events(req):
        req.handler.send_response(200)
        for k, v in {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }.items():
            req.handler.send_header(k, v)
        req.handler.end_headers()

        inbox: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)

        def on_ev(ev: dict[str, Any]) -> None:
            try:
                inbox.put_nowait(ev)
            except queue.Full:
                pass

        docs_store.subscribe(on_ev)
        try:
            req.write(b": connected\n\n")
            while not req.client_gone:
                try:
                    ev = inbox.get(timeout=25)
                    if not req.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8")):
                        break
                except queue.Empty:
                    if not req.write(b": ping\n\n"):
                        break
        finally:
            docs_store.unsubscribe(on_ev)
        return None

    @app.post("/api/docs")
    def docs_create(req):
        body = req.json or {}
        folder = str(body.get("folder") or "").strip()
        allowed = {f["path"] for f in _known_folders(workspace_root_fn)}
        if not folder or os.path.abspath(folder) not in allowed:
            return error_response(400, "Choose a valid project or agent Home folder")
        try:
            return docs_store.create_document(
                folder,
                str(body.get("title") or ""),
                body.get("markdown") if isinstance(body.get("markdown"), str) else None,
                filename=body.get("filename") if isinstance(body.get("filename"), str) else None,
                author="user",
            )
        except Exception as e:
            return _doc_err(e)

    @app.get("/api/docs/:id")
    def docs_get(req):
        try:
            return docs_store.get_document(req.params["id"])
        except Exception as e:
            return _doc_err(e)

    @app.put("/api/docs/:id")
    def docs_save(req):
        body = req.json or {}
        try:
            return docs_store.save_document(
                req.params["id"],
                body.get("markdown"),
                base_revision=body.get("base") if isinstance(body.get("base"), int) else None,
                title=body.get("title") if isinstance(body.get("title"), str) else None,
                author="user",
                note=str(body.get("note") or ""),
                force=bool(body.get("force")),
            )
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/rename")
    def docs_rename(req):
        body = req.json or {}
        try:
            return docs_store.rename_document(
                req.params["id"],
                str(body.get("title") or ""),
                body.get("filename") if isinstance(body.get("filename"), str) else None,
            )
        except Exception as e:
            return _doc_err(e)

    @app.delete("/api/docs/:id")
    def docs_delete(req):
        if not docs_store.delete_document(req.params["id"]):
            return error_response(404, "Not found")
        return {"ok": True}

    @app.get("/api/docs/:id/download")
    def docs_download(req):
        try:
            doc = docs_store.get_document(req.params["id"])
        except Exception as e:
            return _doc_err(e)
        return Response(
            200,
            doc["markdown"].encode("utf-8"),
            headers={
                "Content-Disposition": f'attachment; filename="{doc["filename"]}"',
                "Cache-Control": "no-store",
            },
            content_type="text/markdown; charset=utf-8",
        )

    @app.get("/api/docs/:id/revisions/:rev")
    def docs_revision_get(req):
        try:
            rev = int(req.params["rev"])
        except ValueError:
            return error_response(400, "Invalid revision")
        try:
            return docs_store.get_revision(req.params["id"], rev)
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/restore")
    def docs_restore(req):
        body = req.json or {}
        rev = body.get("revision")
        if not isinstance(rev, int) or rev < 1:
            return error_response(400, "revision integer required")
        try:
            return docs_store.restore_revision(req.params["id"], rev)
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/threads")
    def docs_thread_create(req):
        body = req.json or {}
        try:
            return docs_store.add_thread(
                req.params["id"],
                str(body.get("body") or ""),
                quote=str(body.get("quote") or ""),
                author="user",
            )
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/threads/:tid/comments")
    def docs_thread_reply(req):
        body = req.json or {}
        try:
            return docs_store.reply_thread(
                req.params["id"],
                req.params["tid"],
                str(body.get("body") or ""),
                author="user",
            )
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/threads/:tid/resolve")
    def docs_thread_resolve(req):
        body = req.json or {}
        try:
            return docs_store.set_thread_resolved(
                req.params["id"],
                req.params["tid"],
                True,
                body=body.get("body") if isinstance(body.get("body"), str) else None,
                author="user",
            )
        except Exception as e:
            return _doc_err(e)

    @app.post("/api/docs/:id/threads/:tid/reopen")
    def docs_thread_reopen(req):
        try:
            return docs_store.set_thread_resolved(req.params["id"], req.params["tid"], False, author="user")
        except Exception as e:
            return _doc_err(e)

    @app.delete("/api/docs/:id/threads/:tid")
    def docs_thread_delete(req):
        try:
            return docs_store.delete_thread(req.params["id"], req.params["tid"])
        except Exception as e:
            return _doc_err(e)
