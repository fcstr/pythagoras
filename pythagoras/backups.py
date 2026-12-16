"""Safe online SQLite database backups into `<DATA_DIR>/backups/`."""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from .db import _db_lock, get_db

MAX_BACKUPS_KEEP = 20
_BACKUP_NAME_RE = re.compile(r"^portal-[0-9]{8}-[0-9]{6}(?:-[a-z0-9_-]{1,24})?\.db$")


def backups_dir() -> str:
    data_dir = os.path.abspath(os.environ.get("DATA_DIR", "./data"))
    return os.path.join(data_dir, "backups")


def list_backups() -> list[dict[str, Any]]:
    bdir = backups_dir()
    if not os.path.isdir(bdir):
        return []
    out: list[dict[str, Any]] = []
    for name in sorted(os.listdir(bdir), reverse=True):
        if not _BACKUP_NAME_RE.match(name):
            continue
        full = os.path.join(bdir, name)
        if not os.path.isfile(full) or os.path.islink(full):
            continue
        try:
            st = os.stat(full)
        except OSError:
            continue
        out.append({
            "name": name,
            "size": st.st_size,
            "createdAt": datetime.fromtimestamp(st.st_mtime, timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
        })
    return out


def create_backup(label: Optional[str] = None) -> dict[str, Any]:
    """Create a consistent online snapshot via SQLite's native backup API."""
    bdir = backups_dir()
    os.makedirs(bdir, exist_ok=True)
    try:
        os.chmod(bdir, 0o700)
    except OSError:
        pass

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suffix = ""
    if label:
        safe = re.sub(r"[^a-z0-9_-]+", "-", label.strip().lower()).strip("-")[:20]
        if safe:
            suffix = f"-{safe}"
    name = f"portal-{stamp}{suffix}.db"
    dest_path = os.path.join(bdir, name)
    # Disambiguate if two backups land in the same second.
    counter = 1
    while os.path.exists(dest_path):
        name = f"portal-{stamp}-{counter}.db"
        dest_path = os.path.join(bdir, name)
        counter += 1

    tmp_path = f"{dest_path}.tmp"
    try:
        dst = sqlite3.connect(tmp_path)
        try:
            with _db_lock:
                src = get_db()
                src.backup(dst)
        finally:
            dst.close()
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, dest_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    prune_backups()
    st = os.stat(dest_path)
    return {
        "name": name,
        "size": st.st_size,
        "createdAt": datetime.fromtimestamp(st.st_mtime, timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
    }


def prune_backups(keep: int = MAX_BACKUPS_KEEP) -> int:
    items = list_backups()
    removed = 0
    for old in items[keep:]:
        path = backup_file_path(old["name"])
        if path:
            try:
                os.unlink(path)
                removed += 1
            except OSError:
                pass
    return removed


def backup_file_path(name: str) -> Optional[str]:
    if not isinstance(name, str) or not _BACKUP_NAME_RE.match(name):
        return None
    bdir = os.path.abspath(backups_dir())
    full = os.path.abspath(os.path.join(bdir, name))
    if os.path.dirname(full) != bdir or not os.path.isfile(full) or os.path.islink(full):
        return None
    return full


def delete_backup(name: str) -> bool:
    path = backup_file_path(name)
    if not path:
        return False
    try:
        os.unlink(path)
        return True
    except OSError:
        return False
