"""HTTP security primitives: passwordless opt-in, bind host, login rate limiter,
and standard defensive response headers.
"""

from __future__ import annotations

import ipaddress
import os
import re
import threading
import time
from typing import Callable, Optional

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "SAMEORIGIN",
    "Permissions-Policy": "camera=(), geolocation=()",
}


def allow_no_password() -> bool:
    """Running without a login must be explicitly opted into."""
    val = (os.environ.get("PORTAL_ALLOW_NO_PASSWORD") or "").strip()
    return bool(re.match(r"^(1|true|yes)$", val, re.IGNORECASE))


def bind_host(auth_required: bool, allow_open: Optional[str] = None) -> str:
    """Bind to 0.0.0.0 when protected by login (or ALLOW_OPEN=1), else 127.0.0.1."""
    flag = allow_open if allow_open is not None else os.environ.get("ALLOW_OPEN", "")
    return "0.0.0.0" if (auth_required or flag.strip() == "1") else "127.0.0.1"


def throttle_key(address: Optional[str]) -> str:
    """Normalize client IP address for rate limiting (IPv6 grouped by /64)."""
    if not address:
        return "unknown"
    raw = address.split("%", 1)[0].strip()
    mapped = re.match(r"^::ffff:(\d+\.\d+\.\d+\.\d+)$", raw, re.IGNORECASE)
    if mapped:
        return mapped.group(1)
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        net = ipaddress.IPv6Network(f"{ip}/64", strict=False)
        return str(net)
    return str(ip)


class LoginThrottle:
    """Sliding-window brute-force limiter bounded in memory and global budget."""

    def __init__(
        self,
        *,
        max_attempts: int = 10,
        window_sec: float = 15 * 60.0,
        max_keys: int = 4096,
        now: Callable[[], float] = time.monotonic,
    ):
        self._max_attempts = max_attempts
        self._window_sec = window_sec
        self._max_keys = max_keys
        self._window_budget = max_keys * max_attempts
        self._now = now
        self._lock = threading.Lock()
        self._attempts: dict[str, tuple[int, float]] = {}  # key -> (count, expires_at)
        self._spent = 0
        self._window_ends = 0.0

    def check(self, address: Optional[str]) -> Optional[int]:
        """Record an attempt. Returns Retry-After seconds if blocked, else None."""
        key = throttle_key(address)
        t = self._now()
        with self._lock:
            if t >= self._window_ends:
                self._spent = 0
                self._window_ends = t + self._window_sec
                self._attempts.clear()

            # Prune expired entry for this key.
            existing = self._attempts.get(key)
            if existing and t >= existing[1]:
                del self._attempts[key]
                existing = None

            if existing:
                count, until = existing
                if count >= self._max_attempts:
                    return max(1, int(until - t) + 1)
                self._attempts[key] = (count + 1, until)
                self._spent += 1
                return None

            if self._spent >= self._window_budget:
                return max(1, int(self._window_ends - t) + 1)

            if len(self._attempts) >= self._max_keys:
                # Evict oldest expiry to keep memory strictly bounded.
                oldest = min(self._attempts.items(), key=lambda kv: kv[1][1])[0]
                del self._attempts[oldest]

            self._attempts[key] = (1, t + self._window_sec)
            self._spent += 1
            return None

    def clear(self, address: Optional[str]) -> None:
        """Reset failure count after a successful authentication."""
        key = throttle_key(address)
        with self._lock:
            self._attempts.pop(key, None)


login_throttle = LoginThrottle()
