"""HTTP API routes for Settings → Logs and Online SQLite Backups."""

from __future__ import annotations

from datetime import datetime, timezone

from .backups import backup_file_path, backups_dir, create_backup, delete_backup, list_backups
from .httpd import App, Response, error_response
from .logs import (
    LOG_BOOT,
    LOG_CHARS_MAX,
    LOG_KEEP,
    VALID_LEVELS,
    format_log_file_line,
    log_buffer,
    log_level,
)


def ops_routes(app: App) -> None:
    @app.get("/api/logs")
    def logs_get(req):
        raw_since = req.query.get("since")
        since = None
        if raw_since is not None and raw_since != "":
            try:
                since = int(raw_since)
                if since < 0:
                    raise ValueError
            except ValueError:
                return error_response(400, "since must be a non-negative integer")

        level = (req.query.get("level") or "debug").strip().lower()
        if level not in VALID_LEVELS:
            return error_response(400, f"level must be one of {', '.join(VALID_LEVELS)}")

        raw_limit = req.query.get("limit")
        limit = 500
        if raw_limit:
            try:
                n = int(raw_limit)
                if n > 0:
                    limit = min(n, LOG_KEEP)
            except ValueError:
                pass

        return {
            "boot": LOG_BOOT,
            "level": log_level(),
            "keep": LOG_KEEP,
            "chars": LOG_CHARS_MAX,
            "last": log_buffer.last_id,
            "gap": since is not None and log_buffer.has_gap(since),
            "lines": log_buffer.read(since=since, min_level=level, limit=limit),
        }

    @app.get("/api/logs/download")
    def logs_download(_req):
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        text = "\n".join(format_log_file_line(e) for e in log_buffer.read(limit=LOG_KEEP)) + "\n"
        return Response(
            200,
            text.encode("utf-8"),
            headers={
                "Content-Disposition": f'attachment; filename="pythagoras-logs-{day}.log"',
                "Cache-Control": "no-store",
            },
            content_type="text/plain; charset=utf-8",
        )

    @app.get("/api/backups")
    def backups_get(_req):
        return {"dir": backups_dir(), "backups": list_backups()}

    @app.post("/api/backups")
    def backups_post(req):
        body = req.json if isinstance(req.json, dict) else {}
        label = body.get("label") if isinstance(body.get("label"), str) else None
        try:
            created = create_backup(label=label)
            return {"backup": created, "backups": list_backups()}
        except Exception as e:
            return error_response(500, str(e))

    @app.get("/api/backups/:name/download")
    def backups_download(req):
        path = backup_file_path(req.params["name"])
        if not path:
            return error_response(404, "Backup not found")
        with open(path, "rb") as f:
            data = f.read()
        return Response(
            200,
            data,
            headers={
                "Content-Disposition": f'attachment; filename="{req.params["name"]}"',
                "Cache-Control": "no-store",
            },
            content_type="application/octet-stream",
        )

    @app.delete("/api/backups/:name")
    def backups_delete(req):
        if not delete_backup(req.params["name"]):
            return error_response(404, "Backup not found")
        return {"ok": True, "backups": list_backups()}
