"""Portal authentication — DB-backed scrypt password, first-run setup,
epoch-scoped session cookies, Bearer token support, and CSRF Origin checks.

Modes (`auth_mode()`):
- `"none"`: `PORTAL_ALLOW_NO_PASSWORD` is explicitly enabled (binds 127.0.0.1).
- `"password"`: an scrypt password hash is stored in SQLite `settings`
  (auto-migrating `PORTAL_PASSWORD` env if set on first boot).
- `"setup"`: neither a DB password nor `PORTAL_ALLOW_NO_PASSWORD` is set —
  first-run UI lets the owner choose an initial password.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import ssl
import threading
import time
from typing import Optional

from .db import get_setting, put_setting
from .http_security import allow_no_password
from .password import (
    AUTH_EPOCH_KEY,
    MIN_PASSWORD_LENGTH,
    PASSWORD_HELD_KEY,
    PASSWORD_KEY,
    PASSWORD_SHORT_KEY,
    SESSION_SECRET_KEY,
    hash_password,
    validate_new_password,
    verify_password,
)

PASSWORD = os.environ.get("PORTAL_PASSWORD", "")
COOKIE = (
    "pi_portal_sequential_auth"
    if os.environ.get("VOICE_COMPARISON") == "true" or os.environ.get("VOICE_PIPELINE_MODE") == "sequential"
    else "pi_portal_auth"
)
MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000  # 30 days

_init_lock = threading.Lock()
_migrated = False
_ephemeral_secret = secrets.token_hex(32)


def _signing_secret() -> str:
    env_secret = (os.environ.get("PORTAL_SECRET") or "").strip()
    if env_secret:
        return env_secret
    try:
        stored = get_setting(SESSION_SECRET_KEY)
        if stored and len(stored) >= 32:
            return stored
        fresh = secrets.token_hex(32)
        put_setting(SESSION_SECRET_KEY, fresh)
        return fresh
    except Exception:
        return _ephemeral_secret


# Kept as module attribute for backwards-compatible imports.
SECRET = (os.environ.get("PORTAL_SECRET") or "").strip() or _ephemeral_secret


def _current_epoch() -> str:
    try:
        val = get_setting(AUTH_EPOCH_KEY)
        if val:
            return val
    except Exception:
        pass
    return "0"


def _rotate_epoch() -> str:
    new_epoch = secrets.token_hex(6)
    put_setting(AUTH_EPOCH_KEY, new_epoch)
    return new_epoch


def ensure_password_migrated() -> None:
    """One-time migration of legacy `PORTAL_PASSWORD` env into DB scrypt hash."""
    global _migrated
    if _migrated:
        return
    with _init_lock:
        if _migrated:
            return
        _migrated = True
        try:
            existing = get_setting(PASSWORD_KEY)
            held = get_setting(PASSWORD_HELD_KEY)
            env_pw = os.environ.get("PORTAL_PASSWORD", "")
            if not existing and not held and env_pw:
                put_setting(PASSWORD_KEY, hash_password(env_pw))
                put_setting(PASSWORD_HELD_KEY, "1")
                if len(env_pw) < MIN_PASSWORD_LENGTH:
                    put_setting(PASSWORD_SHORT_KEY, "1")
        except Exception:
            pass


def auth_mode() -> str:
    """Return `"none"`, `"password"`, or `"setup"`."""
    if allow_no_password():
        return "none"
    ensure_password_migrated()
    try:
        if get_setting(PASSWORD_KEY):
            return "password"
    except Exception:
        pass
    # Fallback if DB not yet initialized but PORTAL_PASSWORD env is present.
    if os.environ.get("PORTAL_PASSWORD", ""):
        return "password"
    return "setup"


def auth_required() -> bool:
    return auth_mode() != "none"


def needs_setup() -> bool:
    return auth_mode() == "setup"


def password_is_short() -> bool:
    ensure_password_migrated()
    try:
        return get_setting(PASSWORD_SHORT_KEY) == "1"
    except Exception:
        return False


# Kept for backwards compatibility with callers referencing `AUTH_ENABLED`.
AUTH_ENABLED = not allow_no_password()


def _sign(expiry: int, epoch: Optional[str] = None) -> str:
    ep = _current_epoch() if epoch is None else epoch
    secret = _signing_secret().encode("utf-8")
    payload = f"{expiry}.{ep}"
    mac = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{mac}"


def _verify(token: Optional[str]) -> bool:
    if not token:
        return False
    parts = token.split(".")
    secret = _signing_secret().encode("utf-8")
    # Support both new 3-part (expiry.epoch.mac) and legacy 2-part (expiry.mac) tokens.
    if len(parts) == 3:
        expiry_str, epoch, mac = parts
        if epoch != _current_epoch():
            return False
        payload = f"{expiry_str}.{epoch}"
    elif len(parts) == 2:
        expiry_str, mac = parts
        if _current_epoch() != "0":
            return False
        payload = expiry_str
    else:
        return False
    try:
        expiry = int(expiry_str)
    except ValueError:
        return False
    if expiry < time.time() * 1000:
        return False
    expected = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac.encode("utf-8"), expected.encode("utf-8"))


def issue_cookie_value() -> tuple[str, str, int]:
    """Returns (cookie name, cookie value, max-age seconds)."""
    return COOKIE, _sign(int(time.time() * 1000) + MAX_AGE_MS), MAX_AGE_MS // 1000


def clear_cookie_value() -> tuple[str, str, int]:
    return COOKIE, "", 0


def check_password(candidate) -> bool:
    if not isinstance(candidate, str) or auth_mode() != "password":
        return False
    stored = get_setting(PASSWORD_KEY)
    if stored:
        return verify_password(candidate, stored)
    env_pw = os.environ.get("PORTAL_PASSWORD", "")
    return bool(env_pw) and hmac.compare_digest(candidate.encode("utf-8"), env_pw.encode("utf-8"))


def setup_initial_password(password: object) -> Optional[str]:
    """Set the initial password during first-run setup. Returns error string or None."""
    if not needs_setup():
        return "A password is already configured."
    err = validate_new_password(password)
    if err:
        return err
    assert isinstance(password, str)
    put_setting(PASSWORD_KEY, hash_password(password))
    put_setting(PASSWORD_HELD_KEY, "1")
    put_setting(PASSWORD_SHORT_KEY, "0")
    _rotate_epoch()
    return None


def change_password(current_password: object, new_password: object) -> tuple[int, Optional[str]]:
    """Verify current password, store new scrypt hash, and rotate session epoch.

    Returns `(status_code, error_message_or_None)`.
    """
    if auth_mode() != "password":
        return 400, "Password login is not enabled."
    if not check_password(current_password):
        return 403, "The current password is wrong."
    err = validate_new_password(new_password)
    if err:
        return 400, err
    assert isinstance(new_password, str)
    put_setting(PASSWORD_KEY, hash_password(new_password))
    put_setting(PASSWORD_HELD_KEY, "1")
    put_setting(PASSWORD_SHORT_KEY, "0")
    _rotate_epoch()
    return 200, None


def _has_valid_bearer(req) -> bool:
    env_secret = (os.environ.get("PORTAL_SECRET") or "").strip()
    if not env_secret:
        return False
    auth_hdr = (req.headers.get("Authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        return False
    supplied = auth_hdr[7:].strip()
    return bool(supplied) and hmac.compare_digest(
        supplied.encode("utf-8"), env_secret.encode("utf-8")
    )


def is_authed(req) -> bool:
    if not auth_required():
        return True
    return _has_valid_bearer(req) or _verify(req.cookies.get(COOKIE))


def _trust_proxy() -> bool:
    val = (os.environ.get("PORTAL_TRUST_PROXY") or "").strip().lower()
    return val in ("1", "true", "yes")


def is_https_request(req) -> bool:
    handler = getattr(req, "handler", None)
    conn = getattr(handler, "connection", None)
    if isinstance(conn, ssl.SSLSocket):
        return True
    if _trust_proxy():
        proto = (req.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return proto == "https"
    return False


def _normalize_host(raw: str) -> str:
    host = raw.split(",")[0].strip().lower()
    if host.endswith(":443"):
        return host[:-4]
    if host.endswith(":80"):
        return host[:-3]
    return host


def _allowed_hosts(req) -> set[str]:
    import urllib.parse

    hosts: set[str] = set()
    for header in ("X-Forwarded-Host", "Host"):
        val = req.headers.get(header)
        if val:
            hosts.add(_normalize_host(val))
    for env_key in ("APP_URL", "SHARED_APP_URL"):
        val = os.environ.get(env_key, "").strip()
        if val:
            parsed = urllib.parse.urlsplit(val)
            if parsed.netloc:
                hosts.add(_normalize_host(parsed.netloc))
    return hosts


def _origin_matches_host(req) -> bool:
    """Protect cookie-authenticated state-changing requests against cross-site forgery."""
    import urllib.parse

    sec_fetch_site = (req.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False
    if sec_fetch_site == "same-origin":
        return True

    origin = req.headers.get("Origin")
    if not origin:
        return True

    parsed = urllib.parse.urlsplit(origin)
    origin_host = _normalize_host(parsed.netloc or "")
    if not origin_host:
        return False
    return origin_host in _allowed_hosts(req)


def require_auth(req):
    """Middleware: None to continue, a 401/403 response to short-circuit."""
    from .httpd import error_response

    if not auth_required():
        return None
    if _has_valid_bearer(req):
        return None
    if not _verify(req.cookies.get(COOKIE)):
        return error_response(401, "Unauthorized")
    if req.method in ("POST", "PUT", "PATCH", "DELETE") and not _origin_matches_host(req):
        return error_response(403, "Origin mismatch")
    return None
