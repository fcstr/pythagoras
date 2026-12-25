"""HTTP routes for the dockable Workspace Files panel."""

from __future__ import annotations

import base64
import urllib.parse
from typing import Any

from .db import get_session
from .httpd import App, Response, error_response, json_response
from .workspace_files import (
    FilesError,
    MAX_IMAGE_BYTES,
    build_archive_bytes,
    check_unsaved_git_work,
    create_folder,
    delete_entry,
    list_dir,
    read_file,
    read_file_bytes,
    rename_entry,
    upload_files,
    write_file,
)


def _err(e: Exception) -> Response:
    if isinstance(e, FilesError):
        payload: dict[str, Any] = {"error": str(e), "code": e.code, **e.extra}
        return json_response(payload, e.status)
    import traceback
    traceback.print_exc()
    return error_response(500, "Internal server error")


def _workspace_of(req) -> tuple[str | None, Response | None]:
    sess = get_session(req.params["id"])
    if not sess:
        return None, error_response(404, "Session not found")
    return sess["workspace"], None


def _safe_disposition_name(name: str) -> str:
    clean = name.replace('"', "").replace("\r", "").replace("\n", "")
    quoted = urllib.parse.quote(clean)
    return f'attachment; filename="{clean}"; filename*=UTF-8\'\'{quoted}'


def files_routes(app: App) -> None:
    @app.get("/api/sessions/:id/files")
    def files_list_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return list_dir(ws, req.query.get("path", ""))
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/file")
    def file_get_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        path = req.query.get("path", "")
        download = req.query.get("download") in ("1", "true", "yes")
        raw = req.query.get("raw") in ("1", "true", "yes")
        try:
            if download or raw:
                data, filename, ctype = read_file_bytes(
                    ws,
                    path,
                    max_bytes=None if download else MAX_IMAGE_BYTES,
                )
                headers = {"Cache-Control": "no-store"}
                if download:
                    headers["Content-Disposition"] = _safe_disposition_name(filename)
                else:
                    headers["X-Content-Type-Options"] = "nosniff"
                return Response(200, data, headers=headers, content_type=ctype)
            return read_file(ws, path)
        except Exception as e:
            return _err(e)

    @app.put("/api/sessions/:id/file")
    def file_put_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        path = req.query.get("path") or body.get("path") or ""
        expected_mtime = body.get("mtime")
        if expected_mtime is not None and not isinstance(expected_mtime, (int, float)):
            return json_response({"error": "mtime must be a number", "code": "invalid"}, 400)
        try:
            return write_file(
                ws,
                path,
                body.get("content"),
                expected_mtime=int(expected_mtime) if expected_mtime is not None else None,
                create=bool(body.get("create")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/folder")
    def folder_post_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        parent = req.query.get("path") if "path" in req.query else body.get("path", "")
        try:
            return create_folder(ws, parent, body.get("name"))
        except Exception as e:
            return _err(e)

    @app.patch("/api/sessions/:id/file")
    def file_patch_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        path = req.query.get("path") or body.get("path") or ""
        try:
            return rename_entry(ws, path, body.get("name"))
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/unsaved")
    def file_unsaved_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return {"unsaved": check_unsaved_git_work(ws, req.query.get("path", ""))}
        except Exception as e:
            return _err(e)

    @app.delete("/api/sessions/:id/file")
    def file_delete_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        discard = req.query.get("discard") in ("1", "true", "yes")
        try:
            return delete_entry(ws, req.query.get("path", ""), discard=discard)
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/archive")
    def archive_get_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            data, filename = build_archive_bytes(ws, req.query.get("path", ""))
            return Response(
                200,
                data,
                headers={
                    "Content-Disposition": _safe_disposition_name(filename),
                    "Cache-Control": "no-store",
                },
                content_type="application/gzip",
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/upload")
    def upload_post_route(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        dir_rel = req.query.get("path", "")
        ctype = (req.headers.get("Content-Type") or "").lower()
        try:
            if "application/json" in ctype:
                body = req.json
                if not isinstance(body, dict):
                    raise FilesError("Invalid or empty JSON upload payload", 400, "invalid")
                raw_files = body.get("files") or []
                if not isinstance(raw_files, list):
                    raise FilesError("files must be a list", 400, "invalid")
                items: list[tuple[str, bytes]] = []
                for entry in raw_files:
                    if not isinstance(entry, dict):
                        continue
                    rel = entry.get("relPath") or entry.get("name") or ""
                    b64 = entry.get("contentBase64") or ""
                    try:
                        raw_bytes = base64.b64decode(b64, validate=False)
                    except Exception:
                        raise FilesError(f'Invalid base64 payload for "{rel}"', 400, "invalid")
                    items.append((str(rel), raw_bytes))
                empty_dirs = body.get("emptyDirs") if isinstance(body.get("emptyDirs"), list) else None
                if not items and not empty_dirs:
                    raise FilesError("No files or directories provided", 400, "invalid")
                return upload_files(ws, dir_rel, items, empty_dirs=empty_dirs)

            # Raw binary upload with `?name=<relPath>`
            rel_name = req.query.get("name") or ""
            if not rel_name:
                raise FilesError("name query parameter required for raw upload", 400, "invalid")
            cl_raw = req.headers.get("Content-Length")
            if cl_raw is None:
                raise FilesError("Upload payload required", 400, "invalid")
            try:
                declared_len = int(cl_raw)
            except ValueError:
                raise FilesError("Invalid Content-Length", 400, "invalid")
            if declared_len > 0 and len(req.body) < declared_len:
                raise FilesError("Upload payload truncated", 400, "invalid")
            return upload_files(ws, dir_rel, [(rel_name, req.body)])
        except Exception as e:
            return _err(e)
