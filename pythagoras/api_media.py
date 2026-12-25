"""HTTP API routes and internal pi-extension callbacks for Media Studio & Tools."""

from __future__ import annotations

import base64
import hmac
import json
import os
import queue
import re
from typing import Any

from .api_agents import INTERNAL_TOKEN
from .db import get_session
from .httpd import App, Response, error_response
from .media import (
    ATTACHMENTS_SUBDIR,
    MAX_UPLOAD_BYTES,
    MediaError,
    call_image_edit,
    call_image_generate,
    call_video_generate,
    media_store,
    public_media_config,
    save_media_config,
    sniff_media,
)
from .projects import is_within


def _check_internal(req) -> bool:
    got = (req.headers.get("x-pythagoras-internal") or "").strip()
    return bool(got) and hmac.compare_digest(got.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8"))


def _media_err(e: Exception) -> Response:
    if isinstance(e, MediaError):
        return error_response(e.status, str(e))
    return error_response(500, str(e) or e.__class__.__name__)


def _read_workspace_media(workspace: str, rel_path: str, expected_kind: str) -> tuple[str, str, str, bytes]:
    clean = (rel_path or "").strip()
    if not clean:
        raise MediaError("path is required.", 400)
    root = os.path.realpath(workspace)
    raw_candidate = os.path.abspath(clean) if os.path.isabs(clean) else os.path.abspath(os.path.join(root, clean))
    candidate = os.path.realpath(raw_candidate)
    if not is_within(root, candidate):
        raise MediaError("Path escapes the chat workspace.", 403)
    if not os.path.isfile(candidate) or os.path.islink(raw_candidate):
        raise MediaError(f"File not found: {rel_path}", 404)
    size = os.path.getsize(candidate)
    if size > MAX_UPLOAD_BYTES:
        raise MediaError("File is too large.", 413)
    with open(candidate, "rb") as f:
        data = f.read()
    info = sniff_media(data)
    if not info or info["kind"] != expected_kind:
        raise MediaError(f"File is not a supported {expected_kind}.", 400)
    rel = os.path.relpath(candidate, root).replace("\\", "/")
    return rel, os.path.basename(candidate), info["mime"], data


def _serve_file_with_range(req, file_path: str, mime: str, filename: str) -> Response:
    size = os.path.getsize(file_path)
    range_hdr = (req.headers.get("Range") or "").strip()
    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
        "Content-Disposition": f'inline; filename="{filename}"',
    }
    m = re.match(r"^bytes=(\d*)-(\d*)$", range_hdr)
    if m and size > 0:
        start_s, end_s = m.group(1), m.group(2)
        if start_s == "" and end_s != "":
            suffix = min(int(end_s), size)
            start, end = size - suffix, size - 1
        else:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else size - 1
        end = min(end, size - 1)
        if start < 0 or start > end:
            return Response(416, b"", headers={"Content-Range": f"bytes */{size}"})
        with open(file_path, "rb") as f:
            f.seek(start)
            chunk = f.read(end - start + 1)
        return Response(
            206,
            chunk,
            headers={**base_headers, "Content-Range": f"bytes {start}-{end}/{size}"},
            content_type=mime,
        )
    with open(file_path, "rb") as f:
        data = f.read()
    return Response(200, data, headers=base_headers, content_type=mime)


def internal_media_routes(app: App) -> None:
    """Loopback callbacks for `pythagoras/pi_extensions/media.mjs`."""

    @app.post("/api/internal/media")
    def internal_media_action(req):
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
            if action == "generate_image":
                prompt = str(body.get("prompt") or "")
                refs = body.get("references")
                if isinstance(refs, list) and refs:
                    sources = []
                    for rp in refs:
                        _, fname, mime, blob = _read_workspace_media(workspace, str(rp), "image")
                        sources.append((fname, mime, blob))
                    blobs, meta = call_image_edit(
                        prompt,
                        sources,
                        size=body.get("size"),
                        model=body.get("model"),
                        seed=body.get("seed"),
                        steps=body.get("steps"),
                        negative_prompt=body.get("negativePrompt"),
                    )
                else:
                    blobs, meta = call_image_generate(
                        prompt,
                        size=body.get("size"),
                        model=body.get("model"),
                        seed=body.get("seed"),
                        steps=body.get("steps"),
                        negative_prompt=body.get("negativePrompt"),
                    )
                item = media_store.save_blob(
                    blobs[0],
                    expected_kind="image",
                    prompt=prompt,
                    title=str(body.get("title") or ""),
                    model=str(meta.get("model") or ""),
                    params=meta,
                    session_id=sid,
                    workspace=workspace,
                )
                return {"item": item, "media": item}

            if action == "edit_image":
                prompt = str(body.get("prompt") or "")
                paths = body.get("paths")
                if not isinstance(paths, list) or not paths:
                    single = body.get("path")
                    paths = [single] if isinstance(single, str) and single.strip() else []
                sources = []
                for rp in paths:
                    _, fname, mime, blob = _read_workspace_media(workspace, str(rp), "image")
                    sources.append((fname, mime, blob))
                blobs, meta = call_image_edit(
                    prompt,
                    sources,
                    size=body.get("size"),
                    model=body.get("model"),
                    strength=body.get("strength"),
                    seed=body.get("seed"),
                    steps=body.get("steps"),
                    negative_prompt=body.get("negativePrompt"),
                )
                item = media_store.save_blob(
                    blobs[0],
                    expected_kind="image",
                    prompt=prompt,
                    title=str(body.get("title") or ""),
                    model=str(meta.get("model") or ""),
                    params=meta,
                    session_id=sid,
                    workspace=workspace,
                )
                return {"item": item, "media": item}

            if action == "generate_video":
                prompt = str(body.get("prompt") or "")
                src = None
                img_path = body.get("imagePath")
                if isinstance(img_path, str) and img_path.strip():
                    _, fname, mime, blob = _read_workspace_media(workspace, img_path, "image")
                    src = (fname, mime, blob)
                clip, meta = call_video_generate(
                    prompt,
                    size=body.get("size"),
                    model=body.get("model"),
                    frames=body.get("frames"),
                    fps=body.get("fps"),
                    seed=body.get("seed"),
                    steps=body.get("steps"),
                    negative_prompt=body.get("negativePrompt"),
                    source_image=src,
                    strength=body.get("strength"),
                )
                item = media_store.save_blob(
                    clip,
                    expected_kind="video",
                    prompt=prompt,
                    title=str(body.get("title") or ""),
                    model=str(meta.get("model") or ""),
                    params=meta,
                    session_id=sid,
                    workspace=workspace,
                )
                return {"item": item, "media": item}

            if action in ("show_image", "show_video"):
                expected = "image" if action == "show_image" else "video"
                rel, fname, mime, _ = _read_workspace_media(workspace, str(body.get("path") or ""), expected)
                import urllib.parse

                return {
                    "media": {
                        "kind": expected,
                        "filename": fname,
                        "mime": mime,
                        "relPath": rel,
                        "title": str(body.get("title") or fname),
                        "url": f"/api/sessions/{urllib.parse.quote(sid)}/media?path={urllib.parse.quote(rel)}",
                    }
                }

            return error_response(400, f"Unknown media action: {action}")
        except Exception as e:
            return _media_err(e)


def media_routes(app: App) -> None:
    @app.get("/api/media/config")
    def media_config_get(_req):
        return public_media_config()

    @app.put("/api/media/config")
    def media_config_put(req):
        try:
            return save_media_config(req.json)
        except Exception as e:
            return _media_err(e)

    @app.get("/api/media")
    def media_list(req):
        kind = (req.query.get("kind") or "").strip() or None
        q = (req.query.get("q") or "").strip()
        sid = (req.query.get("sessionId") or "").strip() or None
        return {
            "config": public_media_config(),
            "items": media_store.list_items(kind=kind, query=q, session_id=sid),
            "jobs": media_store.active_jobs(),
        }

    @app.get("/api/media/events")
    def media_events(req):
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

        media_store.subscribe(on_ev)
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
            media_store.unsubscribe(on_ev)
        return None

    @app.post("/api/media/images/upload")
    def media_image_upload(req):
        body = req.json or {}
        raw_b64 = str(body.get("dataUrl") or body.get("base64") or "").strip()
        if not raw_b64:
            return error_response(400, "dataUrl or base64 required")
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw_b64)
        except Exception:
            return error_response(400, "Invalid base64 image data")
        if len(blob) > MAX_UPLOAD_BYTES:
            return error_response(413, "Image exceeds size limit")
        try:
            item = media_store.save_blob(
                blob,
                expected_kind="image",
                title=str(body.get("title") or body.get("filename") or "Uploaded image"),
                filename=body.get("filename") if isinstance(body.get("filename"), str) else None,
            )
            return {"item": item}
        except Exception as e:
            return _media_err(e)

    @app.post("/api/media/images/generate")
    def media_image_generate(req):
        body = req.json or {}
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return error_response(400, "prompt required")
        if not public_media_config()["imageReady"]:
            return error_response(409, "Image generation endpoint is not configured (Settings → Media)")
        sync = body.get("sync") is True

        def work() -> list[dict[str, Any]]:
            blobs, meta = call_image_generate(
                prompt,
                size=body.get("size"),
                model=body.get("model"),
                output_format=body.get("outputFormat"),
                count=int(body.get("count") or 1),
                seed=body.get("seed"),
                steps=body.get("steps"),
                negative_prompt=body.get("negativePrompt"),
            )
            return [
                media_store.save_blob(
                    b,
                    expected_kind="image",
                    prompt=prompt,
                    title=str(body.get("title") or ""),
                    model=str(meta.get("model") or ""),
                    params=meta,
                )
                for b in blobs
            ]

        if sync:
            try:
                items = work()
                return {"items": items}
            except Exception as e:
                return _media_err(e)
        job = media_store.start_job("image", prompt, work)
        return {"job": job}

    @app.post("/api/media/images/edit")
    def media_image_edit(req):
        body = req.json or {}
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return error_response(400, "prompt required")
        if not public_media_config()["editReady"]:
            return error_response(409, "Image editing endpoint is not configured (Settings → Media)")
        source_ids = body.get("sourceIds")
        if not isinstance(source_ids, list) or not source_ids:
            return error_response(400, "sourceIds required")
        sources: list[tuple[str, str, bytes]] = []
        for sid in source_ids:
            found = media_store.get_item_file(str(sid))
            if not found:
                return error_response(404, f"Source image {sid} not found")
            fpath, mime, fname = found
            with open(fpath, "rb") as f:
                sources.append((fname, mime, f.read()))

        sync = body.get("sync") is True

        def work() -> list[dict[str, Any]]:
            blobs, meta = call_image_edit(
                prompt,
                sources,
                size=body.get("size"),
                model=body.get("model"),
                strength=body.get("strength"),
                seed=body.get("seed"),
                steps=body.get("steps"),
                negative_prompt=body.get("negativePrompt"),
            )
            return [
                media_store.save_blob(
                    b,
                    expected_kind="image",
                    prompt=prompt,
                    title=str(body.get("title") or ""),
                    model=str(meta.get("model") or ""),
                    params={**meta, "sourceIds": source_ids},
                )
                for b in blobs
            ]

        if sync:
            try:
                items = work()
                return {"items": items}
            except Exception as e:
                return _media_err(e)
        job = media_store.start_job("image", prompt, work)
        return {"job": job}

    @app.post("/api/media/videos/generate")
    def media_video_generate(req):
        body = req.json or {}
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return error_response(400, "prompt required")
        if not public_media_config()["videoReady"]:
            return error_response(409, "Video generation endpoint is not configured (Settings → Media)")
        src_img = None
        source_id = body.get("sourceId")
        if isinstance(source_id, str) and source_id.strip():
            found = media_store.get_item_file(source_id.strip())
            if not found:
                return error_response(404, f"Source image {source_id} not found")
            fpath, mime, fname = found
            with open(fpath, "rb") as f:
                src_img = (fname, mime, f.read())

        sync = body.get("sync") is True

        def work() -> list[dict[str, Any]]:
            clip, meta = call_video_generate(
                prompt,
                size=body.get("size"),
                model=body.get("model"),
                frames=body.get("frames"),
                fps=body.get("fps"),
                seed=body.get("seed"),
                steps=body.get("steps"),
                negative_prompt=body.get("negativePrompt"),
                source_image=src_img,
                strength=body.get("strength"),
            )
            item = media_store.save_blob(
                clip,
                expected_kind="video",
                prompt=prompt,
                title=str(body.get("title") or ""),
                model=str(meta.get("model") or ""),
                params={**meta, **({"sourceId": source_id} if source_id else {})},
            )
            return [item]

        if sync:
            try:
                items = work()
                return {"items": items}
            except Exception as e:
                return _media_err(e)
        job = media_store.start_job("video", prompt, work)
        return {"job": job}

    @app.get("/api/media/:id/file")
    def media_item_file(req):
        found = media_store.get_item_file(req.params["id"])
        if not found:
            return error_response(404, "Not found")
        fpath, mime, fname = found
        return _serve_file_with_range(req, fpath, mime, fname)

    @app.delete("/api/media/:id")
    def media_item_delete(req):
        if not media_store.delete_item(req.params["id"]):
            return error_response(404, "Not found")
        return {"ok": True}

    @app.post("/api/sessions/:id/media/upload")
    def session_media_upload(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        body = req.json or {}
        raw_b64 = str(body.get("dataUrl") or body.get("base64") or "").strip()
        if not raw_b64:
            return error_response(400, "dataUrl or base64 required")
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw_b64)
        except Exception:
            return error_response(400, "Invalid base64 media data")
        if len(blob) > MAX_UPLOAD_BYTES:
            return error_response(413, "Media file exceeds size limit")
        try:
            filename = body.get("filename") if isinstance(body.get("filename"), str) else None
            title = str(body.get("title") or filename or "Attached media")
            item = media_store.save_blob(
                blob,
                expected_kind=None,
                title=title,
                filename=filename,
                session_id=session["id"],
                workspace=session["workspace"],
                subdir=ATTACHMENTS_SUBDIR,
            )
            return {"item": item}
        except Exception as e:
            return _media_err(e)

    @app.get("/api/sessions/:id/media")
    def session_workspace_media(req):
        session = get_session(req.params["id"])
        if not session:
            return error_response(404, "Not found")
        rel = (req.query.get("path") or "").strip()
        if not rel:
            return error_response(400, "path required")
        root = os.path.realpath(session["workspace"])
        raw_candidate = os.path.abspath(os.path.join(root, rel))
        candidate = os.path.realpath(raw_candidate)
        if not is_within(root, candidate) or not os.path.isfile(candidate) or os.path.islink(raw_candidate):
            return error_response(404, "Not found")
        with open(candidate, "rb") as f:
            head = f.read(64)
        info = sniff_media(head)
        if not info:
            return error_response(415, "Not a supported image or video file")
        return _serve_file_with_range(req, candidate, info["mime"], os.path.basename(candidate))
