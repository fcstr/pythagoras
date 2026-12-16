"""In-memory ring buffer capturing server stdout/stderr for Settings → Logs.

Transparently tees `sys.stdout` and `sys.stderr` so normal host/Docker logs keep
working untouched while the browser UI can tail, filter, and download recent
server logs without SSH access.
"""

from __future__ import annotations

import os
import secrets
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional, TextIO

VALID_LEVELS = ("debug", "info", "warn", "error")
_LEVEL_RANK = {"debug": 0, "info": 1, "warn": 2, "error": 3}

LOG_BOOT = secrets.token_hex(4)


def _clamp_int(env_name: str, default: int, lo: int, hi: int) -> int:
    raw = (os.environ.get(env_name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(lo, min(hi, val))


LOG_KEEP = _clamp_int("PYTHAGORAS_LOG_LINES", 2000, 100, 50_000)
LOG_CHARS_MAX = _clamp_int("PYTHAGORAS_LOG_CHARS", 2_000_000, 200_000, 20_000_000)


def log_level() -> str:
    raw = (os.environ.get("PYTHAGORAS_LOG_LEVEL") or "info").strip().lower()
    return "debug" if raw == "debug" else "info"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _classify_line(text: str, stream_level: str) -> str:
    lower = text.lower()
    if stream_level == "error" or "traceback (most recent" in lower or " error:" in lower or lower.startswith("error:"):
        return "error"
    if "warn" in lower or "[warn" in lower:
        return "warn"
    if "[debug]" in lower:
        return "debug"
    return stream_level


class LogBuffer:
    def __init__(self, keep: int = LOG_KEEP, max_chars: int = LOG_CHARS_MAX):
        self._keep = keep
        self._max_chars = max_chars
        self._lock = threading.Lock()
        self._lines: deque[dict[str, Any]] = deque()
        self._chars = 0
        self._next_id = 1
        self._first_id = 0

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._next_id - 1

    def append(self, text: str, level: str = "info") -> Optional[dict[str, Any]]:
        clean = text.rstrip("\r\n")
        if not clean:
            return None
        if level == "debug" and log_level() != "debug":
            return None
        with self._lock:
            entry = {
                "id": self._next_id,
                "at": _now_iso(),
                "level": level if level in _LEVEL_RANK else "info",
                "text": clean[:8192],
            }
            self._next_id += 1
            self._lines.append(entry)
            self._chars += len(entry["text"])
            while len(self._lines) > self._keep or (len(self._lines) > 1 and self._chars > self._max_chars):
                dropped = self._lines.popleft()
                self._chars -= len(dropped["text"])
            self._first_id = self._lines[0]["id"] if self._lines else self._next_id
            return entry

    def has_gap(self, since: int) -> bool:
        with self._lock:
            if not self._lines:
                return False
            return since > 0 and since + 1 < self._first_id

    def read(
        self,
        *,
        since: Optional[int] = None,
        min_level: str = "debug",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        min_rank = _LEVEL_RANK.get(min_level, 0)
        with self._lock:
            out = [
                entry
                for entry in self._lines
                if (since is None or entry["id"] > since)
                and _LEVEL_RANK.get(entry["level"], 1) >= min_rank
            ]
        if limit > 0 and len(out) > limit:
            out = out[-limit:]
        return out


class _TeeStream:
    def __init__(self, target: TextIO, buf: LogBuffer, default_level: str):
        self._target = target
        self._buf = buf
        self._default_level = default_level
        self._pending = ""
        self._lock = threading.Lock()

    def write(self, data: str) -> int:
        written = self._target.write(data)
        if not isinstance(data, str) or not data:
            return written
        with self._lock:
            self._pending += data
            while "\n" in self._pending:
                line, self._pending = self._pending.split("\n", 1)
                if line.strip():
                    self._buf.append(line, _classify_line(line, self._default_level))
        return written

    def flush(self) -> None:
        self._target.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)


log_buffer = LogBuffer()
_installed = False


def install_log_capture() -> None:
    """Wrap sys.stdout & sys.stderr once so server prints appear in Settings → Logs."""
    global _installed
    if _installed:
        return
    _installed = True
    if not isinstance(sys.stdout, _TeeStream):
        sys.stdout = _TeeStream(sys.stdout, log_buffer, "info")  # type: ignore[assignment]
    if not isinstance(sys.stderr, _TeeStream):
        sys.stderr = _TeeStream(sys.stderr, log_buffer, "error")  # type: ignore[assignment]


def format_log_file_line(entry: dict[str, Any]) -> str:
    return f"{entry['at']} [{entry['level'].upper()}] {entry['text']}"
