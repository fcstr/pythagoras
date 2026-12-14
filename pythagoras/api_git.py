"""HTTP routes for the dockable Git panel (status, diffs, stage/commit, history, branches, PRs)."""

from __future__ import annotations

from typing import Any

from .db import get_session
from .git_service import (
    GitError,
    branch_action,
    commit_changes,
    compare_branch,
    create_pr,
    discard_paths,
    discover_repos,
    fetch_remote,
    get_commit_detail,
    get_diff,
    get_log,
    get_pr_detail,
    get_status,
    init_repo,
    list_branches,
    list_prs,
    operation_action,
    pr_action,
    pull_remote,
    push_remote,
    stage_paths,
    stash_action,
    unstage_paths,
)
from .httpd import App, Response, error_response, json_response


def _err(e: Exception) -> Response:
    if isinstance(e, GitError):
        payload: dict[str, Any] = {"error": str(e), "code": e.code, **e.extra}
        return json_response(payload, e.status)
    return error_response(500, str(e) or e.__class__.__name__)


def _workspace_of(req) -> tuple[str | None, Response | None]:
    sess = get_session(req.params["id"])
    if not sess:
        return None, error_response(404, "Session not found")
    return sess["workspace"], None


def _repo_param(req, body: dict | None = None) -> str | None:
    q = (req.query.get("repo") or "").strip()
    if q:
        return q
    if isinstance(body, dict) and isinstance(body.get("repo"), str) and body["repo"].strip():
        return body["repo"].strip()
    return None


def git_routes(app: App) -> None:
    @app.get("/api/sessions/:id/git/repos")
    def git_repos_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return discover_repos(ws)
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/init")
    def git_init_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return init_repo(ws, _repo_param(req, body))
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/status")
    def git_status_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return get_status(ws, _repo_param(req))
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/diff")
    def git_diff_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return get_diff(
                ws,
                _repo_param(req),
                path=(req.query.get("path") or "").strip() or None,
                staged=req.query.get("staged") in ("1", "true", "yes"),
                commit=(req.query.get("commit") or "").strip() or None,
                base=(req.query.get("base") or "").strip() or None,
                stash_ref=(req.query.get("stash") or "").strip() or None,
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/stage")
    def git_stage_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return stage_paths(
                ws,
                _repo_param(req, body),
                paths=body.get("paths") if isinstance(body.get("paths"), list) else None,
                all_changes=bool(body.get("all")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/unstage")
    def git_unstage_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return unstage_paths(
                ws,
                _repo_param(req, body),
                paths=body.get("paths") if isinstance(body.get("paths"), list) else None,
                all_changes=bool(body.get("all")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/discard")
    def git_discard_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return discard_paths(
                ws,
                _repo_param(req, body),
                paths=body.get("paths") if isinstance(body.get("paths"), list) else None,
                all_changes=bool(body.get("all")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/commit")
    def git_commit_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return commit_changes(
                ws,
                _repo_param(req, body),
                message=str(body.get("message") or ""),
                amend=bool(body.get("amend")),
                stage_all=bool(body.get("stageAll")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/stash")
    def git_stash_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return stash_action(
                ws,
                _repo_param(req, body),
                action=str(body.get("action") or ""),
                ref=body.get("ref") if isinstance(body.get("ref"), str) else None,
                message=body.get("message") if isinstance(body.get("message"), str) else None,
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/operation")
    def git_operation_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return operation_action(ws, _repo_param(req, body), str(body.get("action") or ""))
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/fetch")
    def git_fetch_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return fetch_remote(ws, _repo_param(req, body))
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/pull")
    def git_pull_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return pull_remote(ws, _repo_param(req, body))
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/push")
    def git_push_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return push_remote(ws, _repo_param(req, body))
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/log")
    def git_log_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            limit = int(req.query.get("limit") or 50)
            skip = int(req.query.get("skip") or 0)
            return get_log(ws, _repo_param(req), limit=limit, skip=skip)
        except ValueError:
            return error_response(400, "limit and skip must be integers")
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/commit/:hash")
    def git_commit_detail_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return get_commit_detail(ws, _repo_param(req), req.params["hash"])
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/compare")
    def git_compare_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return compare_branch(ws, _repo_param(req), (req.query.get("base") or "").strip() or None)
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/branches")
    def git_branches_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return list_branches(ws, _repo_param(req))
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/branches")
    def git_branches_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return branch_action(
                ws,
                _repo_param(req, body),
                action=str(body.get("action") or ""),
                name=body.get("name"),
                remote=bool(body.get("remote")),
                force=bool(body.get("force")),
            )
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/prs")
    def git_prs_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            return list_prs(ws, _repo_param(req), state=(req.query.get("state") or "open").strip())
        except Exception as e:
            return _err(e)

    @app.get("/api/sessions/:id/git/prs/:number")
    def git_pr_detail_get(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            num = int(req.params["number"])
        except ValueError:
            return error_response(400, "PR number must be an integer")
        try:
            return get_pr_detail(ws, _repo_param(req), num)
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/prs")
    def git_pr_create_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        body = req.json or {}
        try:
            return create_pr(
                ws,
                _repo_param(req, body),
                title=str(body.get("title") or ""),
                body=str(body.get("body") or ""),
                base=body.get("base") if isinstance(body.get("base"), str) else None,
                draft=bool(body.get("draft")),
            )
        except Exception as e:
            return _err(e)

    @app.post("/api/sessions/:id/git/prs/:number/action")
    def git_pr_action_post(req):
        ws, nf = _workspace_of(req)
        if nf:
            return nf
        try:
            num = int(req.params["number"])
        except ValueError:
            return error_response(400, "PR number must be an integer")
        body = req.json or {}
        try:
            return pr_action(
                ws,
                _repo_param(req, body),
                num,
                action=str(body.get("action") or ""),
                body=str(body.get("body") or ""),
                method=str(body.get("method") or "squash"),
                delete_branch=bool(body.get("deleteBranch")),
            )
        except Exception as e:
            return _err(e)
