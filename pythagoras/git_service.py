"""Git & GitHub PR operations for the dockable Git panel.

Runs non-interactive `git` (and optional `gh`) commands strictly within a
session's workspace or its discovered sub-repositories, with per-repo write
serialization, bounded timeouts, disabled external diff drivers, and safe
path validation.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from typing import Any, Optional

from .workspace_files import FilesError, _norm_rel, _resolve_target

MAX_REPOS = 50
MAX_REPO_DEPTH = 4
MAX_DIFF_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_PR_DIFF_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_STATUS_FILES = 2000
READ_TIMEOUT = 20.0
WRITE_TIMEOUT = 180.0

SCAN_SKIP_DIRS = frozenset({
    ".git",
    "node_modules",
    "dist",
    "build",
    "out",
    "target",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    ".nuxt",
    ".cache",
})


class GitError(Exception):
    def __init__(
        self,
        message: str,
        status: int = 400,
        code: str = "git_error",
        extra: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra or {}


# Per-repository write serialization so concurrent index mutations never race.
# Re-entrant so high-level helpers (e.g. create_pr -> push_remote) do not deadlock.
_write_locks_guard = threading.Lock()
_write_locks: dict[str, threading.RLock] = {}


def _repo_lock(repo_dir: str) -> threading.RLock:
    key = os.path.realpath(repo_dir)
    with _write_locks_guard:
        lock = _write_locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _write_locks[key] = lock
        return lock


def _git_bin() -> str:
    found = os.environ.get("PYTHAGORAS_GIT_BIN") or shutil.which("git")
    if not found:
        raise GitError("git is not installed on the server", 500, "no_git")
    return found


def _gh_bin() -> Optional[str]:
    override = os.environ.get("PYTHAGORAS_GH_BIN")
    if override and os.path.isfile(override):
        return override
    return shutil.which("gh")


def _base_env(*, read_only: bool) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("GIT_EXTERNAL_DIFF", None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["LC_ALL"] = "C"
    if read_only:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    if not env.get("GIT_SSH_COMMAND"):
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return env


def _run_git(
    cwd: str,
    args: list[str],
    *,
    read_only: bool = True,
    safe_diff: bool = False,
    timeout: Optional[float] = None,
    check: bool = True,
    binary_out: bool = False,
) -> subprocess.CompletedProcess:
    cmd = [_git_bin(), "-c", "core.quotepath=false"]
    if safe_diff:
        cmd.extend(["-c", "diff.mnemonicPrefix=false", "-c", "core.fsmonitor=false"])
    cmd.extend(args)
    try:
        cp = subprocess.run(
            cmd,
            cwd=cwd,
            env=_base_env(read_only=read_only),
            capture_output=True,
            text=not binary_out,
            timeout=timeout or (READ_TIMEOUT if read_only else WRITE_TIMEOUT),
        )
    except subprocess.TimeoutExpired:
        raise GitError("git command timed out", 504, "timeout")
    except OSError as e:
        raise GitError(f"Failed to run git: {e}", 500, "failed")
    if check and cp.returncode != 0:
        err_raw = cp.stderr.decode("utf-8", errors="replace") if binary_out else (cp.stderr or cp.stdout)
        msg = _clean_git_error(err_raw)
        raise GitError(msg or f"git exited with code {cp.returncode}", 400, "git_error")
    return cp


def _clean_git_error(raw: str) -> str:
    lines = [ln for ln in raw.strip().splitlines() if not ln.startswith("hint:")]
    text = "\n".join(lines).strip()
    return text[:2000]


def _resolve_repo_dir(workspace: str, repo_rel: Optional[str] = None) -> tuple[str, str]:
    """Validate `repo_rel` inside `workspace` and return `(rel_path, abs_dir)`."""
    try:
        _, norm, full = _resolve_target(workspace, repo_rel or "", follow_leaf=True)
    except FilesError as e:
        raise GitError(str(e), e.status, e.code)
    if not os.path.isdir(full):
        raise GitError("Repository directory does not exist", 404, "missing")
    return norm or ".", full


def _is_valid_git_dir(folder: str) -> bool:
    cp = _run_git(folder, ["rev-parse", "--is-inside-work-tree"], read_only=True, check=False)
    return cp.returncode == 0 and cp.stdout.strip() == "true"


def _repo_toplevel(folder: str) -> Optional[str]:
    cp = _run_git(folder, ["rev-parse", "--show-toplevel"], read_only=True, check=False)
    if cp.returncode != 0:
        return None
    top = cp.stdout.strip()
    return os.path.realpath(top) if top else None


def _short_branch(folder: str) -> str:
    cp = _run_git(folder, ["symbolic-ref", "--short", "HEAD"], read_only=True, check=False)
    if cp.returncode == 0 and cp.stdout.strip():
        return cp.stdout.strip()
    cp2 = _run_git(folder, ["rev-parse", "--short", "HEAD"], read_only=True, check=False)
    if cp2.returncode == 0 and cp2.stdout.strip():
        return f"detached@{cp2.stdout.strip()}"
    return "(unborn)"


def discover_repos(workspace: str) -> dict[str, Any]:
    """Discover the workspace's own repo (if any) plus nested git repos up to depth 4."""
    _, ws_full = _resolve_repo_dir(workspace, "")
    repos: list[dict[str, Any]] = []
    seen_tops: set[str] = set()

    root_top = _repo_toplevel(ws_full)
    if root_top:
        seen_tops.add(root_top)
        repos.append({
            "path": ".",
            "name": os.path.basename(ws_full) or ".",
            "branch": _short_branch(ws_full),
            "isRoot": True,
        })

    def _walk(cur: str, rel_prefix: str, depth: int) -> None:
        if depth > MAX_REPO_DEPTH or len(repos) >= MAX_REPOS:
            return
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            return
        for entry in entries:
            if len(repos) >= MAX_REPOS:
                return
            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                continue
            name = entry.name
            if name.startswith(".") or name in SCAN_SKIP_DIRS:
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            marker = os.path.join(entry.path, ".git")
            if os.path.exists(marker):
                top = _repo_toplevel(entry.path)
                if top and top not in seen_tops:
                    seen_tops.add(top)
                    repos.append({
                        "path": rel,
                        "name": rel,
                        "branch": _short_branch(entry.path),
                        "isRoot": False,
                    })
                # Do not recurse inside a discovered repository.
                continue
            _walk(entry.path, rel, depth + 1)

    _walk(ws_full, "", 1)

    if not root_top and repos:
        # Keep `.` available as an option so the user can also git-init the workspace root.
        current = repos[0]["path"]
        repos.append({
            "path": ".",
            "name": ". (workspace root — not a repo)",
            "branch": "",
            "isRoot": True,
            "uninitialized": True,
        })
    else:
        current = repos[0]["path"] if repos else "."

    return {"repos": repos, "current": current}


def init_repo(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        _run_git(folder, ["init"], read_only=False)
    return get_status(workspace, repo_rel)


def _git_dir_path(folder: str) -> Optional[str]:
    cp = _run_git(folder, ["rev-parse", "--git-dir"], read_only=True, check=False)
    if cp.returncode != 0:
        return None
    raw = cp.stdout.strip()
    return raw if os.path.isabs(raw) else os.path.join(folder, raw)


def _detect_operation_state(git_dir: Optional[str]) -> str:
    if not git_dir:
        return "normal"
    if os.path.isdir(os.path.join(git_dir, "rebase-merge")) or os.path.isdir(
        os.path.join(git_dir, "rebase-apply")
    ):
        return "rebase"
    if os.path.exists(os.path.join(git_dir, "MERGE_HEAD")):
        return "merge"
    if os.path.exists(os.path.join(git_dir, "CHERRY_PICK_HEAD")):
        return "cherry-pick"
    if os.path.exists(os.path.join(git_dir, "REVERT_HEAD")):
        return "revert"
    return "normal"


def _parse_porcelain_v2(text: str) -> tuple[dict[str, Any], list[dict], list[dict], list[dict]]:
    meta: dict[str, Any] = {
        "branch": "",
        "detached": False,
        "headShort": "",
        "upstream": "",
        "ahead": 0,
        "behind": 0,
    }
    conflicts: list[dict[str, Any]] = []
    staged: list[dict[str, Any]] = []
    unstaged: list[dict[str, Any]] = []

    for line in text.splitlines():
        if not line:
            continue
        if line.startswith("# "):
            parts = line.split(" ")
            key = parts[1] if len(parts) > 1 else ""
            if key == "branch.oid" and len(parts) > 2:
                oid = parts[2]
                meta["headShort"] = "" if oid == "(initial)" else oid[:7]
            elif key == "branch.head" and len(parts) > 2:
                head = parts[2]
                if head == "(detached)":
                    meta["detached"] = True
                    meta["branch"] = f"detached at {meta['headShort']}" if meta["headShort"] else "detached"
                else:
                    meta["branch"] = head
            elif key == "branch.upstream" and len(parts) > 2:
                meta["upstream"] = parts[2]
            elif key == "branch.ab" and len(parts) > 3:
                try:
                    meta["ahead"] = int(parts[2].lstrip("+"))
                    meta["behind"] = abs(int(parts[3]))
                except ValueError:
                    pass
            continue

        tag = line[0]
        if tag == "u":
            # Unmerged entry: u <xy> <sub> <m1> <m2> <m3> <mW> <h1> <h2> <h3> <path>
            parts = line.split(" ", 10)
            if len(parts) >= 11:
                conflicts.append({"path": parts[10], "code": parts[1]})
        elif tag == "1":
            # Ordinary changed entry: 1 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <path>
            parts = line.split(" ", 8)
            if len(parts) >= 9:
                xy = parts[1]
                path = parts[8]
                if xy[0] != ".":
                    staged.append({"path": path, "code": xy[0]})
                if xy[1] != ".":
                    unstaged.append({"path": path, "code": xy[1]})
        elif tag == "2":
            # Renamed/copied entry: 2 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <X><score> <path>\t<origPath>
            parts = line.split(" ", 9)
            if len(parts) >= 10:
                xy = parts[1]
                path_pair = parts[9].split("\t", 1)
                new_p = path_pair[0]
                old_p = path_pair[1] if len(path_pair) > 1 else None
                if xy[0] != ".":
                    entry: dict[str, Any] = {"path": new_p, "code": xy[0]}
                    if old_p:
                        entry["origPath"] = old_p
                    staged.append(entry)
                if xy[1] != ".":
                    unstaged.append({"path": new_p, "code": xy[1]})
        elif tag == "?":
            path = line[2:]
            unstaged.append({"path": path, "code": "U", "untracked": True})

    truncated = False
    if len(staged) + len(unstaged) + len(conflicts) > MAX_STATUS_FILES:
        truncated = True
        conflicts = conflicts[:MAX_STATUS_FILES]
        rem = max(0, MAX_STATUS_FILES - len(conflicts))
        staged = staged[:rem]
        rem2 = max(0, rem - len(staged))
        unstaged = unstaged[:rem2]
    meta["truncated"] = truncated
    return meta, conflicts, staged, unstaged


def _list_stashes(folder: str) -> list[dict[str, str]]:
    cp = _run_git(
        folder,
        ["stash", "list", "--format=%gd%x00%gs%x00%ci"],
        read_only=True,
        check=False,
    )
    if cp.returncode != 0 or not cp.stdout.strip():
        return []
    out = []
    for line in cp.stdout.splitlines():
        parts = line.split("\x00")
        if len(parts) >= 2:
            out.append({
                "ref": parts[0],
                "message": parts[1],
                "date": parts[2] if len(parts) > 2 else "",
            })
    return out


def get_status(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    rel, folder = _resolve_repo_dir(workspace, repo_rel)
    if not _is_valid_git_dir(folder):
        return {
            "isRepo": False,
            "repo": rel,
            "branch": "",
            "detached": False,
            "headShort": "",
            "upstream": "",
            "ahead": 0,
            "behind": 0,
            "hasRemote": False,
            "state": "normal",
            "conflicts": [],
            "staged": [],
            "unstaged": [],
            "stashes": [],
            "truncated": False,
        }

    cp = _run_git(folder, ["status", "--porcelain=v2", "--branch", "-uall"], read_only=True)
    meta, conflicts, staged, unstaged = _parse_porcelain_v2(cp.stdout)
    remotes_cp = _run_git(folder, ["remote"], read_only=True, check=False)
    has_remote = bool(remotes_cp.returncode == 0 and remotes_cp.stdout.strip())
    git_dir = _git_dir_path(folder)
    state = _detect_operation_state(git_dir)
    stashes = _list_stashes(folder)

    return {
        "isRepo": True,
        "repo": rel,
        "branch": meta["branch"],
        "detached": meta["detached"],
        "headShort": meta["headShort"],
        "upstream": meta["upstream"],
        "ahead": meta["ahead"],
        "behind": meta["behind"],
        "hasRemote": has_remote,
        "state": state,
        "conflicts": conflicts,
        "staged": staged,
        "unstaged": unstaged,
        "stashes": stashes,
        "truncated": meta["truncated"],
    }


def _validate_git_path(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise GitError("Invalid file path", 400, "invalid")
    return _norm_rel(raw)


def _synthetic_untracked_diff(folder: str, rel_file: str) -> dict[str, Any]:
    full = os.path.join(folder, *rel_file.split("/"))
    if not os.path.isfile(full):
        return {"diff": "", "binary": False, "truncated": False}
    st = os.stat(full)
    if st.st_size > MAX_DIFF_BYTES:
        return {"diff": "", "binary": False, "truncated": True}
    with open(full, "rb") as f:
        raw = f.read()
    if b"\x00" in raw[:8192]:
        return {"diff": "", "binary": True, "truncated": False}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"diff": "", "binary": True, "truncated": False}
    lines = text.splitlines()
    header = [
        f"diff --git a/{rel_file} b/{rel_file}",
        "new file mode 100644",
        "--- /dev/null",
        f"+++ b/{rel_file}",
        f"@@ -0,0 +1,{len(lines)} @@",
    ]
    body = [f"+{ln}" for ln in lines]
    diff_text = "\n".join([*header, *body])
    return {"diff": diff_text, "binary": False, "truncated": False}


def get_diff(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    path: Optional[str] = None,
    staged: bool = False,
    commit: Optional[str] = None,
    base: Optional[str] = None,
    stash_ref: Optional[str] = None,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if not _is_valid_git_dir(folder):
        raise GitError("Not a git repository", 400, "not_repo")

    clean_path = _validate_git_path(path) if path else None
    if stash_ref:
        if not re.match(r"^stash@\{\d+\}$", stash_ref):
            raise GitError("Invalid stash reference", 400, "invalid")
        args = ["stash", "show", "-p", "--no-color", "--no-ext-diff", stash_ref]
        if clean_path:
            args.extend(["--", clean_path])
    elif commit:
        if not re.match(r"^[0-9a-fA-F]{4,40}$", commit):
            raise GitError("Invalid commit hash", 400, "invalid")
        args = ["show", "--format=", "--first-parent", "--no-color", "--no-ext-diff", commit]
        if clean_path:
            args.extend(["--", clean_path])
    elif base:
        if base.startswith("-") or "\x00" in base or ".." in base:
            raise GitError("Invalid base ref", 400, "invalid")
        args = ["diff", "--no-color", "--no-ext-diff", f"{base}...HEAD"]
        if clean_path:
            args.extend(["--", clean_path])
    else:
        # Working tree or staged diff
        if clean_path and not staged:
            # Check if file is untracked
            untracked_cp = _run_git(
                folder,
                ["ls-files", "--others", "--exclude-standard", "--", clean_path],
                read_only=True,
                check=False,
            )
            if untracked_cp.returncode == 0 and untracked_cp.stdout.strip():
                return _synthetic_untracked_diff(folder, clean_path)
        args = ["diff", "--no-color", "--no-ext-diff"]
        if staged:
            args.append("--cached")
        if clean_path:
            args.extend(["--", clean_path])

    cp = _run_git(folder, args, read_only=True, safe_diff=True, binary_out=True)
    raw: bytes = cp.stdout
    truncated = len(raw) > MAX_DIFF_BYTES
    if truncated:
        raw = raw[:MAX_DIFF_BYTES]
    text = raw.decode("utf-8", errors="replace")
    is_binary = "Binary files " in text and " differ" in text and "@@" not in text
    return {"diff": text, "binary": is_binary, "truncated": truncated}


def stage_paths(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    paths: Optional[list[str]] = None,
    all_changes: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        if all_changes:
            _run_git(folder, ["add", "-A"], read_only=False)
        else:
            clean = [_validate_git_path(p) for p in (paths or [])]
            if not clean:
                raise GitError("paths required", 400, "invalid")
            _run_git(folder, ["add", "--", *clean], read_only=False)
    return get_status(workspace, repo_rel)


def unstage_paths(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    paths: Optional[list[str]] = None,
    all_changes: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        has_head = _run_git(folder, ["rev-parse", "--verify", "HEAD"], read_only=True, check=False).returncode == 0
        if all_changes:
            if has_head:
                _run_git(folder, ["reset", "HEAD"], read_only=False)
            else:
                _run_git(folder, ["rm", "--cached", "-r", "-f", "."], read_only=False)
        else:
            clean = [_validate_git_path(p) for p in (paths or [])]
            if not clean:
                raise GitError("paths required", 400, "invalid")
            if has_head:
                _run_git(folder, ["reset", "HEAD", "--", *clean], read_only=False)
            else:
                _run_git(folder, ["rm", "--cached", "-f", "--", *clean], read_only=False)
    return get_status(workspace, repo_rel)


def discard_paths(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    paths: Optional[list[str]] = None,
    all_changes: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        st = get_status(workspace, repo_rel)
        conflict_set = {c["path"] for c in st["conflicts"]}
        untracked_set = {u["path"] for u in st["unstaged"] if u.get("untracked")}

        if all_changes:
            if conflict_set:
                raise GitError("Cannot discard while merge conflicts exist", 409, "conflicts")
            _run_git(folder, ["checkout", "--", "."], read_only=False, check=False)
            _run_git(folder, ["clean", "-fd"], read_only=False)
        else:
            clean = [_validate_git_path(p) for p in (paths or [])]
            if not clean:
                raise GitError("paths required", 400, "invalid")
            for p in clean:
                if p in conflict_set:
                    raise GitError(f'Cannot discard conflicted file "{p}"', 409, "conflicts")
            tracked = [p for p in clean if p not in untracked_set]
            untracked = [p for p in clean if p in untracked_set]
            if tracked:
                _run_git(folder, ["checkout", "--", *tracked], read_only=False)
            for p in untracked:
                full = os.path.join(folder, *p.split("/"))
                if os.path.islink(full) or os.path.isfile(full):
                    os.unlink(full)
                elif os.path.isdir(full):
                    shutil.rmtree(full)
    return get_status(workspace, repo_rel)


def commit_changes(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    message: str = "",
    amend: bool = False,
    stage_all: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        st = get_status(workspace, repo_rel)
        if st["conflicts"]:
            raise GitError("Resolve merge conflicts before committing", 409, "conflicts")
        if stage_all and not amend and not st["staged"]:
            _run_git(folder, ["add", "-A"], read_only=False)
        msg = (message or "").strip()
        if not msg and not amend:
            raise GitError("Commit message is required", 400, "invalid")
        args = ["commit"]
        if amend:
            args.append("--amend")
            if msg:
                args.extend(["-m", msg])
            else:
                args.append("--no-edit")
        else:
            args.extend(["-m", msg])
        cp = _run_git(folder, args, read_only=False)
    return {
        "output": (cp.stdout or "").strip(),
        "status": get_status(workspace, repo_rel),
    }


def stash_action(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    action: str,
    ref: Optional[str] = None,
    message: Optional[str] = None,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if action not in ("push", "apply", "pop", "drop"):
        raise GitError('action must be "push", "apply", "pop", or "drop"', 400, "invalid")
    if ref and not re.match(r"^stash@\{\d+\}$", ref):
        raise GitError("Invalid stash ref", 400, "invalid")
    with _repo_lock(folder):
        if action == "push":
            args = ["stash", "push", "-u"]
            if message and message.strip():
                args.extend(["-m", message.strip()])
        elif action == "apply":
            args = ["stash", "apply", *( [ref] if ref else [] )]
        elif action == "pop":
            args = ["stash", "pop", *( [ref] if ref else [] )]
        else:
            args = ["stash", "drop", *( [ref] if ref else [] )]
        cp = _run_git(folder, args, read_only=False)
    return {"output": (cp.stdout or "").strip(), "status": get_status(workspace, repo_rel)}


def operation_action(workspace: str, repo_rel: Optional[str], action: str) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if action not in ("continue", "abort"):
        raise GitError('action must be "continue" or "abort"', 400, "invalid")
    with _repo_lock(folder):
        state = _detect_operation_state(_git_dir_path(folder))
        if state == "normal":
            raise GitError("No merge, rebase, cherry-pick, or revert is in progress", 400, "invalid")
        flag = "--continue" if action == "continue" else "--abort"
        # Prevent git opening an editor on --continue
        cp = _run_git(folder, ["-c", "core.editor=true", state, flag], read_only=False)
    return {"output": (cp.stdout or "").strip(), "status": get_status(workspace, repo_rel)}


def fetch_remote(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        cp = _run_git(folder, ["fetch", "--prune"], read_only=False)
    return {"output": (cp.stdout or cp.stderr or "Fetched").strip(), "status": get_status(workspace, repo_rel)}


def pull_remote(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        cp = _run_git(folder, ["pull", "--ff-only"], read_only=False)
    return {"output": (cp.stdout or cp.stderr or "Up to date").strip(), "status": get_status(workspace, repo_rel)}


def push_remote(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        st = get_status(workspace, repo_rel)
        if st["detached"] or not st["branch"]:
            raise GitError("Cannot push from a detached HEAD", 400, "detached")
        if st["upstream"]:
            cp = _run_git(folder, ["push"], read_only=False)
        else:
            remotes = _run_git(folder, ["remote"], read_only=True).stdout.splitlines()
            remote = "origin" if "origin" in remotes else (remotes[0] if remotes else "")
            if not remote:
                raise GitError("No remote configured", 400, "no_remote")
            cp = _run_git(folder, ["push", "-u", remote, st["branch"]], read_only=False)
    return {"output": (cp.stdout or cp.stderr or "Pushed").strip(), "status": get_status(workspace, repo_rel)}


def get_log(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    limit: int = 50,
    skip: int = 0,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if not _is_valid_git_dir(folder):
        return {"commits": [], "more": False}
    lim = max(1, min(int(limit), 200))
    sk = max(0, int(skip))
    fmt = "%H%x1f%h%x1f%s%x1f%an%x1f%aI%x1f%P%x1e"
    cp = _run_git(
        folder,
        ["log", f"--max-count={lim + 1}", f"--skip={sk}", f"--format={fmt}"],
        read_only=True,
        check=False,
    )
    if cp.returncode != 0:
        return {"commits": [], "more": False}
    commits = []
    for rec in cp.stdout.split("\x1e"):
        rec = rec.strip("\r\n")
        if not rec:
            continue
        parts = rec.split("\x1f")
        if len(parts) < 6:
            continue
        parents = [p for p in parts[5].split(" ") if p]
        commits.append({
            "hash": parts[0],
            "short": parts[1],
            "subject": parts[2],
            "author": parts[3],
            "date": parts[4],
            "isMerge": len(parents) > 1,
        })
    more = len(commits) > lim
    return {"commits": commits[:lim], "more": more}


def _parse_name_status(text: str) -> list[dict[str, Any]]:
    files = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        code = parts[0][0]
        if code in ("R", "C") and len(parts) >= 3:
            files.append({"code": code, "origPath": parts[1], "path": parts[2]})
        elif len(parts) >= 2:
            files.append({"code": code, "path": parts[1]})
    return files


def get_commit_detail(workspace: str, repo_rel: Optional[str], rev: str) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if not re.match(r"^[0-9a-fA-F]{4,40}$", rev):
        raise GitError("Invalid commit hash", 400, "invalid")
    fmt = "%H%x1f%h%x1f%s%x1f%b%x1f%an%x1f%ae%x1f%aI%x1f%P"
    cp = _run_git(folder, ["show", "-s", f"--format={fmt}", rev], read_only=True)
    parts = cp.stdout.split("\x1f")
    files_cp = _run_git(
        folder,
        ["diff-tree", "--no-commit-id", "--name-status", "-r", "-M", "--first-parent", "--root", rev],
        read_only=True,
    )
    parents = [p for p in (parts[7].strip().split(" ") if len(parts) > 7 else []) if p]
    return {
        "hash": parts[0],
        "short": parts[1],
        "subject": parts[2],
        "body": parts[3].strip(),
        "author": parts[4],
        "email": parts[5],
        "date": parts[6],
        "isMerge": len(parents) > 1,
        "files": _parse_name_status(files_cp.stdout),
    }


def compare_branch(workspace: str, repo_rel: Optional[str], base: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    target_base = (base or "").strip()
    if not target_base:
        for cand in ("main", "master", "origin/main", "origin/master"):
            if _run_git(folder, ["rev-parse", "--verify", cand], read_only=True, check=False).returncode == 0:
                target_base = cand
                break
    if not target_base:
        raise GitError("Could not find a default base branch (main/master)", 404, "no_base")
    if target_base.startswith("-") or ".." in target_base:
        raise GitError("Invalid base branch", 400, "invalid")

    fmt = "%H%x1f%h%x1f%s%x1f%an%x1f%aI%x1e"
    log_cp = _run_git(folder, ["log", f"{target_base}..HEAD", f"--format={fmt}"], read_only=True)
    commits = []
    for rec in log_cp.stdout.split("\x1e"):
        rec = rec.strip("\r\n")
        if not rec:
            continue
        p = rec.split("\x1f")
        if len(p) >= 5:
            commits.append({"hash": p[0], "short": p[1], "subject": p[2], "author": p[3], "date": p[4]})
    files_cp = _run_git(folder, ["diff", "--name-status", "-M", f"{target_base}...HEAD"], read_only=True)
    return {"base": target_base, "commits": commits, "files": _parse_name_status(files_cp.stdout)}


def list_branches(workspace: str, repo_rel: Optional[str] = None) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if not _is_valid_git_dir(folder):
        return {"local": [], "remote": []}
    fmt = "%(HEAD)%00%(refname:short)%00%(upstream:short)%00%(upstream:track)%00%(objectname:short)"
    local_cp = _run_git(
        folder,
        ["for-each-ref", "--sort=-committerdate", f"--format={fmt}", "refs/heads"],
        read_only=True,
    )
    local = []
    for line in local_cp.stdout.splitlines():
        if not line:
            continue
        p = line.split("\x00")
        if len(p) < 5:
            continue
        track = p[3]
        local.append({
            "name": p[1],
            "current": p[0] == "*",
            "upstream": p[2],
            "gone": "gone" in track,
            "track": track,
            "short": p[4],
        })
    rem_cp = _run_git(
        folder,
        ["for-each-ref", "--sort=-committerdate", "--format=%(refname:short)%00%(objectname:short)", "refs/remotes"],
        read_only=True,
    )
    remote = []
    for line in rem_cp.stdout.splitlines():
        if not line:
            continue
        p = line.split("\x00")
        if len(p) >= 2 and not p[0].endswith("/HEAD"):
            remote.append({"name": p[0], "short": p[1]})
    return {"local": local, "remote": remote}


def _validate_branch_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise GitError("Branch name is required", 400, "invalid")
    b = name.strip()
    if b.startswith("-") or ".." in b or " " in b or "\x00" in b:
        raise GitError(f'Invalid branch name "{b}"', 400, "invalid")
    return b


def branch_action(
    workspace: str,
    repo_rel: Optional[str] = None,
    *,
    action: str,
    name: Any,
    remote: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    bname = _validate_branch_name(name)
    with _repo_lock(folder):
        if action == "checkout":
            if remote:
                _run_git(folder, ["checkout", "--track", bname], read_only=False)
            else:
                _run_git(folder, ["checkout", bname], read_only=False)
        elif action == "create":
            _run_git(folder, ["checkout", "-b", bname], read_only=False)
        elif action == "delete":
            flag = "-D" if force else "-d"
            cp = _run_git(folder, ["branch", flag, bname], read_only=False, check=False)
            if cp.returncode != 0:
                msg = _clean_git_error(cp.stderr or cp.stdout)
                if not force and "not fully merged" in msg.lower():
                    raise GitError(msg, 409, "unmerged")
                raise GitError(msg or "Failed to delete branch", 400, "git_error")
        else:
            raise GitError('action must be "checkout", "create", or "delete"', 400, "invalid")
    return {"branches": list_branches(workspace, repo_rel), "status": get_status(workspace, repo_rel)}


# --- GitHub Pull Requests via `gh` CLI (gracefully optional) ---

def _run_gh(folder: str, args: list[str], *, timeout: float = 25.0) -> tuple[bool, str, str]:
    gh = _gh_bin()
    if not gh:
        return False, "", "GitHub CLI (`gh`) is not installed."
    env = _base_env(read_only=False)
    try:
        cp = subprocess.run([gh, *args], cwd=folder, env=env, capture_output=True, text=True, timeout=timeout)
        return cp.returncode == 0, cp.stdout, cp.stderr
    except subprocess.TimeoutExpired:
        return False, "", "GitHub CLI timed out."
    except OSError as e:
        return False, "", str(e)


def list_prs(workspace: str, repo_rel: Optional[str] = None, *, state: str = "open") -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    if state not in ("open", "closed", "merged", "all"):
        state = "open"
    if not _gh_bin():
        return {"available": False, "reason": "GitHub CLI (`gh`) is not installed on the server.", "prs": []}
    ok, out, err = _run_gh(
        folder,
        [
            "pr", "list",
            "--state", state,
            "--limit", "30",
            "--json", "number,title,state,isDraft,author,headRefName,baseRefName,updatedAt,url,reviewDecision",
        ],
    )
    if not ok:
        return {"available": False, "reason": _clean_git_error(err) or "Unable to query GitHub PRs.", "prs": []}
    try:
        prs = json.loads(out or "[]")
    except json.JSONDecodeError:
        prs = []
    # Also fetch PR for current branch (best-effort)
    cur_ok, cur_out, _ = _run_gh(
        folder,
        [
            "pr", "view",
            "--json", "number,title,state,isDraft,headRefName,baseRefName,url,reviewDecision",
        ],
    )
    current_pr = None
    if cur_ok and cur_out.strip():
        try:
            current_pr = json.loads(cur_out)
        except json.JSONDecodeError:
            pass
    return {"available": True, "prs": prs, "currentPr": current_pr}


def get_pr_detail(workspace: str, repo_rel: Optional[str], number: int) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    ok, out, err = _run_gh(
        folder,
        [
            "pr", "view", str(number),
            "--json",
            "number,title,body,state,isDraft,mergeable,author,headRefName,baseRefName,url,reviewDecision,comments,reviews,statusCheckRollup,files",
        ],
    )
    if not ok:
        raise GitError(_clean_git_error(err) or f"Failed to load PR #{number}", 400, "gh_error")
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise GitError("Malformed response from gh", 500, "gh_error")
    return {"pr": data}


def create_pr(
    workspace: str,
    repo_rel: Optional[str],
    *,
    title: str,
    body: str = "",
    base: Optional[str] = None,
    draft: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    clean_title = (title or "").strip()
    if not clean_title:
        raise GitError("Pull request title is required", 400, "invalid")
    with _repo_lock(folder):
        st = get_status(workspace, repo_rel)
        if not st["upstream"]:
            push_remote(workspace, repo_rel)
        args = ["pr", "create", "--title", clean_title, "--body", body or ""]
        if base and base.strip():
            args.extend(["--base", base.strip()])
        if draft:
            args.append("--draft")
        ok, out, err = _run_gh(folder, args, timeout=60.0)
        if not ok:
            raise GitError(_clean_git_error(err) or "Failed to create PR", 400, "gh_error")
    return {"url": out.strip()}


def pr_action(
    workspace: str,
    repo_rel: Optional[str],
    number: int,
    *,
    action: str,
    body: str = "",
    method: str = "squash",
    delete_branch: bool = False,
) -> dict[str, Any]:
    _, folder = _resolve_repo_dir(workspace, repo_rel)
    with _repo_lock(folder):
        if action == "checkout":
            ok, out, err = _run_gh(folder, ["pr", "checkout", str(number)], timeout=60.0)
        elif action == "comment":
            if not body.strip():
                raise GitError("Comment text is required", 400, "invalid")
            ok, out, err = _run_gh(folder, ["pr", "comment", str(number), "--body", body.strip()])
        elif action == "approve":
            args = ["pr", "review", str(number), "--approve"]
            if body.strip():
                args.extend(["--body", body.strip()])
            ok, out, err = _run_gh(folder, args)
        elif action == "request-changes":
            if not body.strip():
                raise GitError("Review feedback is required when requesting changes", 400, "invalid")
            ok, out, err = _run_gh(folder, ["pr", "review", str(number), "--request-changes", "--body", body.strip()])
        elif action == "merge":
            flag = {"squash": "--squash", "merge": "--merge", "rebase": "--rebase"}.get(method, "--squash")
            args = ["pr", "merge", str(number), flag]
            if delete_branch:
                args.append("--delete-branch")
            ok, out, err = _run_gh(folder, args, timeout=60.0)
        else:
            raise GitError("Unsupported PR action", 400, "invalid")
        if not ok:
            raise GitError(_clean_git_error(err) or f"PR {action} failed", 400, "gh_error")
    return {"output": out.strip(), "status": get_status(workspace, repo_rel)}
