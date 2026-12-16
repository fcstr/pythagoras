"""Password hashing and validation for DB-backed portal authentication.

Uses Python's stdlib `hashlib.scrypt` (`N=32768, r=8, p=1`, ~32 MiB memory)
formatted as `scrypt:N:r:p:<salt_hex>:<hash_hex>` so parameters can be raised
later without invalidating existing hashes.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Optional

PASSWORD_KEY = "portal_password"
PASSWORD_HELD_KEY = "portal_password_held"
PASSWORD_SHORT_KEY = "portal_password_short"
AUTH_EPOCH_KEY = "portal_auth_epoch"
SESSION_SECRET_KEY = "portal_session_secret"

MIN_PASSWORD_LENGTH = 8
EXAMPLE_PASSWORD = "change-me"

_DEFAULT_N = 32768
_DEFAULT_R = 8
_DEFAULT_P = 1
_KEY_BYTES = 32
_MAX_MEM = 128 * 1024 * 1024  # 128 MiB cap against corrupted DB rows


def validate_new_password(password: object) -> Optional[str]:
    """Return an error message if `password` is unacceptable, or None if valid."""
    if not isinstance(password, str):
        return "Password must be a string."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password.strip().lower() == EXAMPLE_PASSWORD:
        return f'"{EXAMPLE_PASSWORD}" is the public example password — choose your own.'
    return None


def hash_password(password: str, *, n: int = _DEFAULT_N, r: int = _DEFAULT_R, p: int = _DEFAULT_P) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=_MAX_MEM,
        dklen=_KEY_BYTES,
    )
    return f"scrypt:{n}:{r}:{p}:{salt.hex()}:{derived.hex()}"


def verify_password(candidate: object, stored_hash: Optional[str]) -> bool:
    if not isinstance(candidate, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split(":")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    # Guard memory usage: 128 * N * r bytes must stay within _MAX_MEM.
    if n < 1024 or r < 1 or p < 1 or (128 * n * r) > _MAX_MEM:
        return False
    try:
        actual = hashlib.scrypt(
            candidate.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=_MAX_MEM,
            dklen=len(expected),
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)
