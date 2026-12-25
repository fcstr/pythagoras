"""Safe workspace file operations scoped strictly to a session's folder.

Provides directory listing, text/binary/image inspection, atomic saves with
mtime conflict detection, folder creation, renaming, file/folder uploads with
automatic collision numbering, `.tar.gz` archive download, and a git
unsaved-work guard before deleting directories.
"""

from __future__ import annotations

import io
import mimetypes
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
from typing import Any, Optional

MAX_ENTRIES = 2000
MAX_TEXT_BYTES = 1 * 1024 * 1024  # 1 MiB
MAX_IMAGE_BYTES = 25 * 1024 * 1024  # 25 MiB
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024  # 64 MiB uncompressed safety ceiling

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"})
ARCHIVE_SKIP_DIRS = frozenset({
    ".git",
    "node_modules",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    ".mypy_cache",
    ".cache",
})
UNSAVED_SKIP_DIRS = frozenset({
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    ".mypy_cache",
    ".cache",
})


class FilesError(Exception):
    def __init__(
        self,
        message: str,
        status: int = 400,
        code: str = "invalid",
        extra: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra or {}


def _norm_rel(raw: Optional[str]) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise FilesError("path must be a string", 400, "invalid")
    if "\x00" in raw:
        raise FilesError("Invalid path", 400, "invalid")
    cleaned = raw.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    if not cleaned or cleaned == ".":
        return ""
    parts = cleaned.split("/")
    for part in parts:
        if not part or part in (".", ".."):
            raise FilesError("Path escapes the workspace folder", 400, "invalid")
    return "/".join(parts)


def _validate_single_name(raw: Any, label: str = "name") -> str:
    if not isinstance(raw, str):
        raise FilesError(f"{label} is required", 400, "invalid")
    name = raw.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise FilesError(f'Invalid {label} "{name}"', 400, "invalid")
    if len(name) > 255:
        raise FilesError(f"{label} is too long", 400, "invalid")
    return name


def _root_real(root: str) -> str:
    real = os.path.realpath(root)
    if not os.path.isdir(real):
        raise FilesError("Workspace folder does not exist", 404, "missing")
    return real


def _is_within(real_root: str, real_target: str) -> bool:
    return real_target == real_root or real_target.startswith(real_root + os.sep)


def _resolve_target(root: str, rel: Optional[str], *, follow_leaf: bool = True) -> tuple[str, str, str]:
    """Return `(real_root, norm_rel, full_path)` verified inside `real_root`.

    When `follow_leaf` is True, the resolved realpath of the target itself must
    stay within `real_root`. When False (rename/delete symlink), its parent
    directory must stay within `real_root`.
    """
    real_root = _root_real(root)
    norm = _norm_rel(rel)
    if not norm:
        return real_root, "", real_root
    parts = norm.split("/")
    candidate = os.path.join(real_root, *parts)
    parent = os.path.dirname(candidate)
    real_parent = os.path.realpath(parent)
    if not _is_within(real_root, real_parent):
        raise FilesError("Path leads outside the workspace folder", 400, "invalid")
    if follow_leaf:
        real_full = os.path.realpath(candidate)
        if not _is_within(real_root, real_full):
            raise FilesError("Path leads outside the workspace folder", 400, "invalid")
        return real_root, norm, real_full
    return real_root, norm, os.path.join(real_parent, parts[-1])


def _mtime_ms(st: os.stat_result) -> int:
    return int(round(st.st_mtime * 1000))


def _looks_binary(data: bytes) -> bool:
    if not data:
        return False
    if b"\x00" in data[:8192]:
        return True
    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def list_dir(root: str, rel_path: Optional[str] = "") -> dict[str, Any]:
    real_root, norm, full = _resolve_target(root, rel_path, follow_leaf=True)
    if not os.path.isdir(full):
        raise FilesError("Directory not found", 404, "missing")

    entries: list[dict[str, Any]] = []
    truncated = False
    try:
        with os.scandir(full) as it:
            raw_items = list(it)
    except OSError as e:
        raise FilesError(f"Cannot read folder: {e}", 500, "failed")

    for item in raw_items:
        name = item.name
        if name == ".git":
            continue
        try:
            lst = os.lstat(item.path)
        except OSError:
            continue
        is_link = stat.S_ISLNK(lst.st_mode)
        if is_link:
            try:
                target_real = os.path.realpath(item.path)
                if not _is_within(real_root, target_real) or not os.path.exists(target_real):
                    entries.append({
                        "name": name,
                        "type": "link",
                        "link": True,
                        "size": 0,
                        "mtime": _mtime_ms(lst),
                    })
                    continue
                st = os.stat(target_real)
            except OSError:
                entries.append({
                    "name": name,
                    "type": "link",
                    "link": True,
                    "size": 0,
                    "mtime": _mtime_ms(lst),
                })
                continue
        else:
            st = lst

        is_dir = stat.S_ISDIR(st.st_mode)
        entry: dict[str, Any] = {
            "name": name,
            "type": "dir" if is_dir else "file",
            "size": 0 if is_dir else int(st.st_size),
            "mtime": _mtime_ms(st),
        }
        if is_link:
            entry["link"] = True
        entries.append(entry)

    # Folders first, then files/links, alphabetical case-insensitive.
    entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower(), e["name"]))
    if len(entries) > MAX_ENTRIES:
        entries = entries[:MAX_ENTRIES]
        truncated = True

    return {
        "path": norm,
        "root": real_root,
        "entries": entries,
        "truncated": truncated,
    }


def read_file(root: str, rel_path: str) -> dict[str, Any]:
    _, norm, full = _resolve_target(root, rel_path, follow_leaf=True)
    if not norm:
        raise FilesError("File path is required", 400, "invalid")
    if not os.path.isfile(full):
        raise FilesError("File not found", 404, "missing")
    try:
        st = os.stat(full)
    except OSError as e:
        raise FilesError(f"Cannot read file: {e}", 500, "failed")

    size = int(st.st_size)
    mtime = _mtime_ms(st)
    ext = os.path.splitext(full)[1].lower()
    is_image = ext in IMAGE_EXTS and size <= MAX_IMAGE_BYTES

    if size > MAX_TEXT_BYTES:
        return {
            "path": norm,
            "binary": True,
            "tooLarge": True,
            "image": is_image,
            "size": size,
            "mtime": mtime,
        }

    try:
        with open(full, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise FilesError(f"Cannot read file: {e}", 500, "failed")

    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico") or _looks_binary(raw):
        return {
            "path": norm,
            "binary": True,
            "tooLarge": False,
            "image": is_image,
            "size": size,
            "mtime": mtime,
        }

    return {
        "path": norm,
        "binary": False,
        "tooLarge": False,
        "image": ext == ".svg",
        "size": size,
        "mtime": mtime,
        "content": raw.decode("utf-8"),
    }


def read_file_bytes(root: str, rel_path: str, *, max_bytes: Optional[int] = None) -> tuple[bytes, str, str]:
    _, norm, full = _resolve_target(root, rel_path, follow_leaf=True)
    if not norm:
        raise FilesError("File path is required", 400, "invalid")
    if not os.path.isfile(full):
        raise FilesError("File not found", 404, "missing")
    st = os.stat(full)
    if max_bytes is not None and st.st_size > max_bytes:
        raise FilesError("File is too large", 413, "too_large")
    with open(full, "rb") as f:
        data = f.read()
    filename = os.path.basename(full)
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return data, filename, ctype


def write_file(
    root: str,
    rel_path: str,
    content: Any,
    *,
    expected_mtime: Optional[int] = None,
    create: bool = False,
) -> dict[str, Any]:
    if not isinstance(content, str):
        raise FilesError("content must be a string", 400, "invalid")
    data = content.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise FilesError("File exceeds 1 MB text edit limit", 413, "too_large")

    real_root, norm, full = _resolve_target(root, rel_path, follow_leaf=True)
    if not norm:
        raise FilesError("File path is required", 400, "invalid")
    parent = os.path.dirname(full)
    if not os.path.isdir(parent):
        raise FilesError("Parent folder does not exist", 404, "missing")

    exists = os.path.lexists(full)
    if create and exists:
        raise FilesError(f'"{os.path.basename(full)}" already exists', 409, "exists")
    if exists and os.path.isdir(full):
        raise FilesError("Target is a directory", 400, "invalid")

    prev_mode: Optional[int] = None
    if exists:
        st = os.stat(full)
        cur_mtime = _mtime_ms(st)
        prev_mode = stat.S_IMODE(st.st_mode)
        if expected_mtime is not None and abs(cur_mtime - int(expected_mtime)) > 2:
            raise FilesError(
                "The file changed on disk since you opened it",
                409,
                "conflict",
                {"mtime": cur_mtime},
            )

    fd, tmp_path = tempfile.mkstemp(prefix=".pyt-save-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
        if prev_mode is not None:
            try:
                os.chmod(tmp_path, prev_mode)
            except OSError:
                pass
        os.replace(tmp_path, full)
    except Exception as e:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise FilesError(f"Failed to save file: {e}", 500, "failed")

    st_after = os.stat(full)
    return {
        "path": norm,
        "size": int(st_after.st_size),
        "mtime": _mtime_ms(st_after),
    }


def create_folder(root: str, parent_rel: Optional[str], name: Any) -> dict[str, Any]:
    clean_name = _validate_single_name(name, "folder name")
    _, norm_parent, parent_full = _resolve_target(root, parent_rel, follow_leaf=True)
    if not os.path.isdir(parent_full):
        raise FilesError("Parent folder does not exist", 404, "missing")
    target = os.path.join(parent_full, clean_name)
    if os.path.lexists(target):
        raise FilesError(f'"{clean_name}" already exists', 409, "exists")
    try:
        os.mkdir(target)
    except OSError as e:
        raise FilesError(f"Cannot create folder: {e}", 500, "failed")
    rel_out = f"{norm_parent}/{clean_name}" if norm_parent else clean_name
    return {"path": rel_out}


def rename_entry(root: str, rel_path: str, new_name: Any) -> dict[str, Any]:
    clean_name = _validate_single_name(new_name, "new name")
    _, norm, full = _resolve_target(root, rel_path, follow_leaf=False)
    if not norm:
        raise FilesError("Cannot rename the workspace root", 400, "invalid")
    if not os.path.lexists(full):
        raise FilesError("Item not found", 404, "missing")
    parent = os.path.dirname(full)
    dest = os.path.join(parent, clean_name)
    if dest == full:
        return {"path": norm}
    if os.path.lexists(dest):
        raise FilesError(f'"{clean_name}" already exists', 409, "exists")
    try:
        os.rename(full, dest)
    except OSError as e:
        raise FilesError(f"Cannot rename: {e}", 500, "failed")
    parent_rel = os.path.dirname(norm).replace("\\", "/")
    new_rel = f"{parent_rel}/{clean_name}" if parent_rel else clean_name
    return {"path": new_rel}


def _unique_name(parent_dir: str, name: str, *, is_dir: bool = False) -> str:
    if not os.path.lexists(os.path.join(parent_dir, name)):
        return name
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    for n in range(2, 10_000):
        candidate = f"{stem} ({n}){ext}"
        if not os.path.lexists(os.path.join(parent_dir, candidate)):
            return candidate
    raise FilesError("Too many duplicate filenames", 409, "exists")


def upload_files(
    root: str,
    dir_rel: Optional[str],
    items: list[tuple[str, bytes]],
    *,
    empty_dirs: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Atomically write uploaded files (and optional empty folders) into `dir_rel`.

    Colliding top-level files or folders receive numbered suffixes (`notes (2).md`,
    `photos (2)`) so existing files are never overwritten and folders are never merged.
    """
    real_root, norm_dir, target_dir = _resolve_target(root, dir_rel, follow_leaf=True)
    if not os.path.isdir(target_dir):
        raise FilesError("Target folder does not exist", 404, "missing")

    top_dir_map: dict[str, str] = {}
    written: list[str] = []
    errors: list[dict[str, str]] = []

    def _remap_top_folder(first_seg: str) -> str:
        if first_seg not in top_dir_map:
            top_dir_map[first_seg] = _unique_name(target_dir, first_seg, is_dir=True)
        return top_dir_map[first_seg]

    # Create explicit empty folders first (preserving folder structure).
    for raw_dir in empty_dirs or []:
        try:
            rel_d = _norm_rel(raw_dir)
            if not rel_d:
                continue
            parts = rel_d.split("/")
            parts[0] = _remap_top_folder(parts[0])
            dest_dir = os.path.join(target_dir, *parts)
            if not _is_within(real_root, os.path.realpath(dest_dir)):
                raise FilesError("Path escapes workspace", 400, "invalid")
            os.makedirs(dest_dir, exist_ok=True)
            if not _is_within(real_root, os.path.realpath(dest_dir)):
                raise FilesError("Path escapes workspace", 400, "invalid")
        except Exception as e:
            errors.append({"path": str(raw_dir), "error": str(e)})

    for raw_rel, data in items:
        try:
            rel_f = _norm_rel(raw_rel)
            if not rel_f:
                raise FilesError("Filename is required", 400, "invalid")
            parts = rel_f.split("/")
            if len(parts) == 1:
                final_name = _unique_name(target_dir, parts[0], is_dir=False)
                dest_parent = target_dir
                dest_path = os.path.join(target_dir, final_name)
                rel_saved = f"{norm_dir}/{final_name}" if norm_dir else final_name
            else:
                parts[0] = _remap_top_folder(parts[0])
                dest_parent = os.path.join(target_dir, *parts[:-1])
                # Verify parent does not escape via symlink before creating directories
                if not _is_within(real_root, os.path.realpath(dest_parent)):
                    raise FilesError("Path escapes workspace", 400, "invalid")
                os.makedirs(dest_parent, exist_ok=True)
                if not _is_within(real_root, os.path.realpath(dest_parent)):
                    raise FilesError("Path escapes workspace", 400, "invalid")
                final_name = _unique_name(dest_parent, parts[-1], is_dir=False)
                dest_path = os.path.join(dest_parent, final_name)
                rel_inner = "/".join([*parts[:-1], final_name])
                rel_saved = f"{norm_dir}/{rel_inner}" if norm_dir else rel_inner

            fd, tmp = tempfile.mkstemp(prefix=".pyt-up-", dir=dest_parent)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                os.replace(tmp, dest_path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            written.append(rel_saved)
        except Exception as e:
            errors.append({"path": str(raw_rel), "error": str(e)})

    return {"uploaded": written, "errors": errors}


# --- git unsaved-work guard ---

def _run_git_ro(cwd: str, args: list[str], timeout: float = 8.0) -> Optional[str]:
    git_bin = os.environ.get("PYTHAGORAS_GIT_BIN") or shutil.which("git")
    if not git_bin:
        return None
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_PAGER"] = "cat"
    try:
        cp = subprocess.run(
            [git_bin, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if cp.returncode != 0:
            return None
        return cp.stdout
    except Exception:
        return None


def _inspect_repo_unsaved(repo_dir: str, subpath: Optional[str] = None) -> dict[str, int]:
    status_args = ["status", "--porcelain=v1", "-uall"]
    if subpath:
        status_args.extend(["--", subpath])
    st_out = _run_git_ro(repo_dir, status_args)
    changed = len([ln for ln in (st_out or "").splitlines() if ln.strip()])

    unpushed = 0
    stashes = 0
    if not subpath:
        # Check commits not on any remote tracking branch (or upstream)
        up = _run_git_ro(repo_dir, ["rev-list", "--count", "@{u}..HEAD"])
        if up is not None and up.strip().isdigit():
            unpushed = int(up.strip())
        else:
            # No upstream: count commits not reachable from any remote ref
            rem = _run_git_ro(repo_dir, ["rev-list", "--count", "HEAD", "--not", "--remotes"])
            if rem is not None and rem.strip().isdigit():
                unpushed = int(rem.strip())
        st_list = _run_git_ro(repo_dir, ["stash", "list"])
        stashes = len([ln for ln in (st_list or "").splitlines() if ln.strip()])

    return {"changed": changed, "unpushed": unpushed, "stashes": stashes}


def check_unsaved_git_work(root: str, rel_path: str) -> Optional[dict[str, Any]]:
    """Inspect a directory for uncommitted, unpushed, or stashed git work."""
    _, norm, full = _resolve_target(root, rel_path, follow_leaf=False)
    if not norm or not os.path.isdir(full) or os.path.islink(full):
        return None

    total_changed = 0
    total_unpushed = 0
    total_stashes = 0
    checked_repos: set[str] = set()

    # 1. Is `full` itself a git repo or inside an enclosing repo?
    top = _run_git_ro(full, ["rev-parse", "--show-toplevel"])
    if top:
        top_real = os.path.realpath(top.strip())
        full_real = os.path.realpath(full)
        if top_real == full_real:
            checked_repos.add(top_real)
            info = _inspect_repo_unsaved(top_real)
            total_changed += info["changed"]
            total_unpushed += info["unpushed"]
            total_stashes += info["stashes"]
        elif full_real.startswith(top_real + os.sep):
            rel_in_repo = os.path.relpath(full_real, top_real)
            info = _inspect_repo_unsaved(top_real, subpath=rel_in_repo)
            total_changed += info["changed"]

    # 2. Scan nested clones inside `full` (up to depth 4)
    def _walk(cur: str, depth: int) -> None:
        nonlocal total_changed, total_unpushed, total_stashes
        if depth > 4:
            return
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                continue
            git_marker = os.path.join(entry.path, ".git")
            if os.path.exists(git_marker):
                rp = os.path.realpath(entry.path)
                if rp not in checked_repos:
                    checked_repos.add(rp)
                    info = _inspect_repo_unsaved(rp)
                    total_changed += info["changed"]
                    total_unpushed += info["unpushed"]
                    total_stashes += info["stashes"]
                continue
            if entry.name in UNSAVED_SKIP_DIRS or entry.name == ".git":
                continue
            _walk(entry.path, depth + 1)

    _walk(full, 1)

    if total_changed == 0 and total_unpushed == 0 and total_stashes == 0:
        return None
    return {
        "changed": total_changed,
        "unpushed": total_unpushed,
        "stashes": total_stashes,
    }


def delete_entry(root: str, rel_path: str, *, discard: bool = False) -> dict[str, Any]:
    _, norm, full = _resolve_target(root, rel_path, follow_leaf=False)
    if not norm:
        raise FilesError("Cannot delete the workspace root", 400, "invalid")
    if not os.path.lexists(full):
        raise FilesError("Item not found", 404, "missing")

    # Symlink: delete only the link itself, never what it points to.
    if os.path.islink(full):
        os.unlink(full)
        return {"ok": True, "path": norm}

    if os.path.isdir(full):
        if not discard:
            unsaved = check_unsaved_git_work(root, norm)
            if unsaved:
                raise FilesError(
                    "Folder contains unsaved git work (uncommitted changes, unpushed commits, or stashes)",
                    409,
                    "unsaved-work",
                    {"unsaved": unsaved},
                )
        try:
            shutil.rmtree(full)
        except OSError as e:
            raise FilesError(f"Cannot delete folder: {e}", 500, "failed")
        return {"ok": True, "path": norm}

    try:
        os.unlink(full)
    except OSError as e:
        raise FilesError(f"Cannot delete file: {e}", 500, "failed")
    return {"ok": True, "path": norm}


def build_archive_bytes(root: str, rel_path: Optional[str] = "") -> tuple[bytes, str]:
    real_root, norm, full = _resolve_target(root, rel_path, follow_leaf=True)
    if not os.path.isdir(full):
        raise FilesError("Folder not found", 404, "missing")
    archive_name = (os.path.basename(full) or "workspace") + ".tar.gz"
    buf = io.BytesIO()
    total_bytes = 0

    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for dirpath, dirnames, filenames in os.walk(full, followlinks=False):
            # Prune skipped dirs and symlinked dirs escaping workspace
            kept_dirs = []
            for d in sorted(dirnames):
                if d in ARCHIVE_SKIP_DIRS:
                    continue
                d_full = os.path.join(dirpath, d)
                if os.path.islink(d_full):
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                f_full = os.path.join(dirpath, fn)
                if os.path.islink(f_full):
                    continue
                try:
                    st = os.stat(f_full)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                total_bytes += int(st.st_size)
                if total_bytes > MAX_ARCHIVE_BYTES:
                    raise FilesError(
                        "Folder archive exceeds 64 MB limit",
                        413,
                        "too_large",
                    )
                arcname = os.path.relpath(f_full, full).replace("\\", "/")
                tf.add(f_full, arcname=arcname, recursive=False)

    return buf.getvalue(), archive_name
