"""Projects: the folders a chat can work in — port of server/src/projects.ts.

Every chat works in a folder. Most do not need one of their own, so "New"
starts chats in Home, which is the agent's own home directory and lives
outside the workspace root — so it is not here, and none of this can touch it.
A project is an extra folder you make on purpose, with instructions of its
own. Nothing here is tied to a session: deleting a chat never touches a
folder, and a folder is only ever created or removed by one of the functions
below.

The instructions are the folder's AGENTS.md, which pi reads on its own when a
chat starts in it — there is nothing to hand over, and the file can be edited
anywhere.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import stat
from typing import Any, Literal, Optional

from .slug import is_valid_slug, slugify

# Not a project name: "home" is what chats start in, and would read as it.
RESERVED = frozenset({"home"})
# What pi reads as a project's instructions.
INSTRUCTIONS_FILE = "AGENTS.md"
MAX_INSTRUCTIONS = 100_000
# What is read back: characters can be up to four bytes, and this is a ceiling, not a target.
MAX_READ_BYTES = MAX_INSTRUCTIONS * 4
# A walk that has counted this many entries stops: the number is a warning, not an inventory.
COUNT_LIMIT = 20_000
# The name a chat has until its first message names it.
NEW_CHAT_TITLE = "New chat"

# What a session id looks like: the letters, digits, `_` and `-` of a nanoid.
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

ProjectErrorCode = Literal["invalid", "exists", "missing"]


class ProjectError(Exception):
    def __init__(self, code: ProjectErrorCode, message: str):
        super().__init__(message)
        self.code: ProjectErrorCode = code


def is_within(parent: str, child: str) -> bool:
    """True when `child` is `parent` itself or inside it (by normalized path)."""
    p = os.path.normpath(parent)
    c = os.path.normpath(child)
    if c == p:
        return True
    prefix = p if p.endswith(os.sep) else p + os.sep
    return c.startswith(prefix)


def resolve_project(root: str, name: str) -> str:
    """The real folder a project name stands for, checked to be directly under root.

    Names arrive from a URL, so every one is treated as hostile: no separators,
    no dot-names, nothing that resolves — through a symlink or otherwise — to a
    place outside the root. The check is on the resolved path, not the string.
    """
    if not name or "/" in name or "\\" in name or "\0" in name or name.startswith("."):
        raise ProjectError("invalid", f'"{name}" is not a project name')
    target = os.path.join(root, name)
    try:
        st = os.lstat(target)
    except OSError:
        raise ProjectError("missing", f'There is no project "{name}"')
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ProjectError("invalid", f'"{name}" is not a project folder')
    real = os.path.realpath(target)
    real_root = os.path.realpath(root)
    if os.path.dirname(real) != real_root:
        raise ProjectError("invalid", f'"{name}" is not directly under the workspace root')
    return real


def _info_for(root: str, name: str) -> dict[str, Any]:
    directory = os.path.join(root, name)
    return {
        "name": name,
        "path": directory,
        "isGit": os.path.exists(os.path.join(directory, ".git")),
        "hasInstructions": os.path.exists(os.path.join(directory, INSTRUCTIONS_FILE)),
    }


def list_projects(root: str) -> list[dict[str, Any]]:
    """Every folder directly under the root, by name."""
    if not os.path.isdir(root):
        return []
    names: list[str] = []
    for name in os.listdir(root):
        if name.startswith("."):
            continue
        # lstat, like resolve_project: a link is not listed as a project, because
        # every operation on one would refuse it.
        try:
            st = os.lstat(os.path.join(root, name))
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            names.append(name)
    names.sort()
    return [_info_for(root, name) for name in names]


def get_project(root: str, name: str) -> dict[str, Any]:
    resolve_project(root, name)
    return _info_for(root, name)


def _check_instructions(text: str) -> None:
    if len(text) > MAX_INSTRUCTIONS:
        raise ProjectError("invalid", f"Instructions are limited to {MAX_INSTRUCTIONS:,} characters")


def create_project(root: str, raw_name: str, instructions: Optional[str] = None) -> dict[str, Any]:
    """Make a project. "Cool Project" becomes the folder "cool-project"."""
    name = slugify(raw_name)
    if not is_valid_slug(name):
        raise ProjectError("invalid", f'"{raw_name}" does not produce a usable folder name')
    if name in RESERVED:
        raise ProjectError("invalid", f'"{name}" is taken: it is where chats start by default')
    abs_root = os.path.abspath(root)
    target = os.path.join(abs_root, name)
    if os.path.abspath(target) != target or os.path.dirname(target) != abs_root:
        raise ProjectError("invalid", "Invalid project name")
    # Before the folder exists: a refusal after it would leave the name taken.
    if instructions is not None:
        _check_instructions(instructions)
    if os.path.lexists(target):
        raise ProjectError("exists", f'There is already a project "{name}"')
    os.makedirs(target, exist_ok=True)
    if instructions and instructions.strip():
        write_instructions(abs_root, name, instructions)
    return _info_for(abs_root, name)


def _open_instructions(file_path: str, flags: int) -> Optional[int]:
    """Open the instructions file without following a link or waiting on a FIFO.

    Whatever works in a project can replace AGENTS.md with a link to something
    the portal would happily read or overwrite as itself — a key, a cron entry,
    the agent's own SOUL.md — and the folder is where that agent works. So the
    file is opened with O_NOFOLLOW and O_NONBLOCK, and only a regular file is
    ever used.
    """
    open_flags = flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(file_path, open_flags, 0o644)
    except OSError as e:
        if e.errno == errno.ENOENT:
            return None
        if e.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise ProjectError(
                "invalid",
                f"{INSTRUCTIONS_FILE} is a link or not a plain file, so it is left alone",
            )
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise ProjectError(
                "invalid",
                f"{INSTRUCTIONS_FILE} is not a plain file, so it is left alone",
            )
    except ProjectError:
        raise
    except Exception:
        os.close(fd)
        raise
    return fd


def read_instructions(root: str, name: str) -> str:
    directory = resolve_project(root, name)
    fd = _open_instructions(os.path.join(directory, INSTRUCTIONS_FILE), os.O_RDONLY)
    if fd is None:
        return ""
    try:
        # Writes are capped, but the agent can leave a file of any size here, and
        # reading one into a JSON response would be the server's problem.
        if os.fstat(fd).st_size > MAX_READ_BYTES:
            raise ProjectError(
                "invalid",
                f"{INSTRUCTIONS_FILE} is too large to edit here; edit it in the folder",
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_READ_BYTES:
                raise ProjectError(
                    "invalid",
                    f"{INSTRUCTIONS_FILE} is too large to edit here; edit it in the folder",
                )
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def write_instructions(root: str, name: str, text: str) -> None:
    """Save the project's instructions; blank removes the file."""
    directory = resolve_project(root, name)
    _check_instructions(text)
    file_path = os.path.join(directory, INSTRUCTIONS_FILE)
    if not text.strip():
        try:
            st = os.lstat(file_path)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise ProjectError(
                "invalid",
                f"{INSTRUCTIONS_FILE} is a link or not a plain file, so it is left alone",
            )
        os.unlink(file_path)
        return
    # Not created with O_TRUNC: the file is looked at before anything is cut off.
    fd = _open_instructions(file_path, os.O_WRONLY | os.O_CREAT)
    if fd is None:
        raise ProjectError("missing", f"{INSTRUCTIONS_FILE} could not be created")
    try:
        if os.fstat(fd).st_nlink > 1:
            raise ProjectError(
                "invalid",
                f"{INSTRUCTIONS_FILE} is shared with another file, so it is left alone",
            )
        os.ftruncate(fd, 0)
        data = (text.rstrip() + "\n").encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(data):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("short write while saving project instructions")
            written += n
    finally:
        os.close(fd)


def describe_project(root: str, name: str) -> dict[str, Any]:
    """What is in a project, for the confirmation dialog."""
    directory = resolve_project(root, name)
    files = 0
    total_bytes = 0
    seen = 0
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > COUNT_LIMIT:
                return {"files": files, "bytes": total_bytes, "complete": False}
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    files += 1
                    try:
                        total_bytes += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
            except OSError:
                continue
    return {"files": files, "bytes": total_bytes, "complete": True}


def delete_project_folder(root: str, name: str) -> None:
    """Remove the project folder and everything inside it."""
    shutil.rmtree(resolve_project(root, name))


def remove_session_files(session_root: str, session_id: str) -> bool:
    """Remove what pi wrote for a session under `session_root/<session_id>`.

    Validates that `session_id` is a plain nanoid and sits directly under
    `session_root`. A symlink in that place is unlinked rather than followed.
    Returns True if anything was removed, False if already absent.
    """
    if not isinstance(session_id, str) or not _SESSION_ID_RE.match(session_id):
        raise ValueError(f'"{session_id}" is not a session id')
    abs_root = os.path.abspath(session_root)
    target = os.path.join(abs_root, session_id)
    if os.path.dirname(target) != abs_root:
        raise ValueError(f'"{session_id}" is not a session id')
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        os.unlink(target)
    else:
        shutil.rmtree(target)
    return True


def title_from(message: str) -> Optional[str]:
    """A chat's name from its first message: first non-blank line, short, on one line.

    Returns None for blank messages or slash commands (e.g. /model, /reload).
    """
    line = ""
    for part in message.splitlines():
        cleaned = re.sub(r"\s+", " ", part).strip()
        if cleaned:
            line = cleaned
            break
    if not line or line.startswith("/"):
        return None
    if len(line) > 48:
        return line[:47].rstrip() + "…"
    return line
