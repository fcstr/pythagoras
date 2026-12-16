"""OpenID Connect (OIDC) Single Sign-On — discovery, PKCE S256 login flow,
token exchange, ID-token claim validation, and DB-backed SSO settings.

Uses only Python's standard library (`urllib.request`, `hashlib`, `base64`,
`json`) and fails closed on every misconfiguration or discovery mismatch.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from .db import _db_lock, get_db, get_setting, put_setting

CALLBACK_PATH = "/api/auth/oidc/callback"
SSO_SETTINGS_KEY = "sso_settings"
SSO_ONLY_KEY = "sso_only"

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
_PENDING_TTL_SEC = 10 * 60.0
_PENDING_MAX = 256


class OidcConfigError(ValueError):
    pass


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(part: str) -> bytes:
    pad = "=" * (-len(part) % 4)
    return base64.urlsafe_b64decode(part + pad)


def _is_loopback(hostname: Optional[str]) -> bool:
    return (hostname or "").lower() in _LOOPBACK_HOSTS


def validate_sso_input(raw: Any, existing: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Validate and normalize SSO settings submitted from Settings → Authentication."""
    if not isinstance(raw, dict):
        raise OidcConfigError("SSO settings must be an object.")
    issuer = str(raw.get("issuer") or "").strip().rstrip("/")
    if not issuer:
        raise OidcConfigError("Issuer URL is required.")
    iss_url = urllib.parse.urlsplit(issuer)
    if iss_url.scheme not in ("https", "http") or not iss_url.hostname:
        raise OidcConfigError("Issuer must be a valid URL.")
    if iss_url.scheme != "https" and not _is_loopback(iss_url.hostname):
        raise OidcConfigError("Issuer URL must use HTTPS (except for localhost).")

    client_id = str(raw.get("clientId") or "").strip()
    if not client_id:
        raise OidcConfigError("Client ID is required.")

    redirect_raw = str(raw.get("redirectUrl") or "").strip()
    if not redirect_raw:
        raise OidcConfigError("Redirect URL is required.")
    red_url = urllib.parse.urlsplit(redirect_raw)
    if red_url.scheme not in ("https", "http") or not red_url.hostname:
        raise OidcConfigError("Redirect URL must be a valid URL.")
    if red_url.scheme != "https" and not _is_loopback(red_url.hostname):
        raise OidcConfigError("Redirect URL must use HTTPS (except for localhost).")
    if red_url.path != CALLBACK_PATH:
        raise OidcConfigError(f"Redirect URL path must be {CALLBACK_PATH}.")

    scopes = str(raw.get("scopes") or "openid profile email").strip() or "openid"
    if "openid" not in scopes.split():
        scopes = f"openid {scopes}"

    name = str(raw.get("name") or "").strip()[:60] or (iss_url.hostname or "SSO")
    end_session = bool(raw.get("endSession"))

    # Secret handling: omitted keeps existing secret; explicit null clears it (public PKCE client).
    if "clientSecret" not in raw:
        secret = (existing or {}).get("clientSecret")
    elif raw["clientSecret"] is None:
        secret = None
    elif isinstance(raw["clientSecret"], str):
        secret = raw["clientSecret"].strip() or None
    else:
        raise OidcConfigError("clientSecret must be a string or null.")

    out: dict[str, Any] = {
        "issuer": issuer,
        "clientId": client_id,
        "redirectUrl": redirect_raw,
        "scopes": scopes,
        "name": name,
        "endSession": end_session,
    }
    if secret:
        out["clientSecret"] = secret
    return out


def get_sso_settings() -> Optional[dict[str, Any]]:
    raw = get_setting(SSO_SETTINGS_KEY)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("issuer") and parsed.get("clientId"):
            return parsed
    except ValueError:
        pass
    return None


def is_sso_only() -> bool:
    return bool(get_sso_settings()) and (get_setting(SSO_ONLY_KEY) or "0") == "1"


def save_sso_settings(settings: dict[str, Any], *, only: bool = False) -> None:
    put_setting(SSO_SETTINGS_KEY, json.dumps(settings))
    put_setting(SSO_ONLY_KEY, "1" if only else "0")


def clear_sso_settings() -> None:
    with _db_lock:
        d = get_db()
        d.execute("DELETE FROM settings WHERE key IN (?, ?)", (SSO_SETTINGS_KEY, SSO_ONLY_KEY))


def public_sso_view() -> dict[str, Any]:
    s = get_sso_settings()
    if not s:
        return {"enabled": False, "only": False, "callbackPath": CALLBACK_PATH, "settings": None}
    redacted = {
        "issuer": s["issuer"],
        "clientId": s["clientId"],
        "hasSecret": bool(s.get("clientSecret")),
        "redirectUrl": s["redirectUrl"],
        "scopes": s.get("scopes", "openid profile email"),
        "name": s.get("name", "SSO"),
        "endSession": bool(s.get("endSession")),
    }
    return {
        "enabled": True,
        "only": is_sso_only(),
        "callbackPath": CALLBACK_PATH,
        "settings": redacted,
    }


def _http_json(url: str, *, data: Optional[bytes] = None, headers: Optional[dict[str, str]] = None, timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise OidcConfigError(f"OIDC provider returned HTTP {e.code}: {err_body or e.reason}") from e
    except OSError as e:
        raise OidcConfigError(f"Could not reach OIDC provider: {e}") from e
    try:
        parsed = json.loads(raw)
    except ValueError as e:
        raise OidcConfigError("OIDC provider returned invalid JSON.") from e
    if not isinstance(parsed, dict):
        raise OidcConfigError("OIDC provider returned unexpected response shape.")
    return parsed


def discover_provider(
    issuer: str,
    *,
    fetcher: Callable[[str], dict[str, Any]] = lambda u: _http_json(u),
) -> dict[str, Any]:
    """Fetch and verify `<issuer>/.well-known/openid-configuration` (fails closed)."""
    url = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    doc = fetcher(url)
    doc_issuer = str(doc.get("issuer") or "").rstrip("/")
    if doc_issuer != issuer.rstrip("/"):
        raise OidcConfigError(
            f'Provider discovery issuer "{doc_issuer}" does not match configured "{issuer}".'
        )
    for field in ("authorization_endpoint", "token_endpoint"):
        val = doc.get(field)
        if not isinstance(val, str) or not val.startswith(("https://", "http://")):
            raise OidcConfigError(f"Provider discovery is missing {field}.")
    return doc


def decode_id_token_claims(id_token: str) -> dict[str, Any]:
    """Decode JWT payload segment (received directly over TLS from token_endpoint)."""
    parts = id_token.split(".")
    if len(parts) != 3:
        raise OidcConfigError("Invalid id_token format.")
    try:
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except Exception as e:
        raise OidcConfigError("Could not decode id_token claims.") from e
    if not isinstance(payload, dict):
        raise OidcConfigError("Invalid id_token claims object.")
    return payload


def validate_id_token_claims(
    claims: dict[str, Any],
    *,
    issuer: str,
    client_id: str,
    nonce: str,
    now: Optional[float] = None,
) -> None:
    t = time.time() if now is None else now
    if str(claims.get("iss") or "").rstrip("/") != issuer.rstrip("/"):
        raise OidcConfigError("id_token issuer mismatch.")
    aud = claims.get("aud")
    aud_list = aud if isinstance(aud, list) else [aud]
    if client_id not in aud_list:
        raise OidcConfigError("id_token audience does not include client_id.")
    if len(aud_list) > 1 and claims.get("azp") != client_id:
        raise OidcConfigError("id_token azp does not match client_id.")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or t > float(exp) + 60:
        raise OidcConfigError("id_token has expired.")
    if claims.get("nonce") != nonce:
        raise OidcConfigError("id_token nonce mismatch.")


class OidcFlowManager:
    """In-memory PKCE state/nonce store for active OIDC login handshakes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, v in self._pending.items() if now > v["expiresAt"]]
        for k in expired:
            del self._pending[k]

    def begin(
        self,
        *,
        discover_fn: Callable[[str], dict[str, Any]] = discover_provider,
    ) -> str:
        settings = get_sso_settings()
        if not settings:
            raise OidcConfigError("Single sign-on is not configured.")
        doc = discover_fn(settings["issuer"])
        state = _b64url(secrets.token_bytes(24))
        nonce = _b64url(secrets.token_bytes(24))
        verifier = _b64url(secrets.token_bytes(32))
        challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())

        now = time.time()
        with self._lock:
            self._prune_locked(now)
            if len(self._pending) >= _PENDING_MAX:
                oldest = min(self._pending.items(), key=lambda kv: kv[1]["expiresAt"])[0]
                del self._pending[oldest]
            self._pending[state] = {
                "nonce": nonce,
                "verifier": verifier,
                "tokenEndpoint": doc["token_endpoint"],
                "endSessionEndpoint": doc.get("end_session_endpoint"),
                "issuer": settings["issuer"],
                "clientId": settings["clientId"],
                "clientSecret": settings.get("clientSecret"),
                "redirectUrl": settings["redirectUrl"],
                "expiresAt": now + _PENDING_TTL_SEC,
            }

        params = urllib.parse.urlencode({
            "response_type": "code",
            "client_id": settings["clientId"],
            "redirect_uri": settings["redirectUrl"],
            "scope": settings.get("scopes", "openid profile email"),
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        sep = "&" if "?" in doc["authorization_endpoint"] else "?"
        return f"{doc['authorization_endpoint']}{sep}{params}"

    def finish(
        self,
        *,
        code: str,
        state: str,
        token_exchanger: Optional[Callable[[str, bytes, dict[str, str]], dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            pending = self._pending.pop(state, None)
        if not pending:
            raise OidcConfigError("Login session expired or state mismatch. Please try signing in again.")

        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirectUrl"],
            "client_id": pending["clientId"],
            "code_verifier": pending["verifier"],
        }
        if pending.get("clientSecret"):
            form["client_secret"] = pending["clientSecret"]

        body = urllib.parse.urlencode(form).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        exchange = token_exchanger or (lambda u, b, h: _http_json(u, data=b, headers=h))
        token_resp = exchange(pending["tokenEndpoint"], body, headers)
        id_token = token_resp.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise OidcConfigError("OIDC provider did not return an id_token.")
        claims = decode_id_token_claims(id_token)
        validate_id_token_claims(
            claims,
            issuer=pending["issuer"],
            client_id=pending["clientId"],
            nonce=pending["nonce"],
        )
        return {
            "sub": claims.get("sub"),
            "email": claims.get("email"),
            "name": claims.get("name") or claims.get("preferred_username"),
        }

    def end_session_url(
        self,
        *,
        discover_fn: Callable[[str], dict[str, Any]] = discover_provider,
    ) -> Optional[str]:
        settings = get_sso_settings()
        if not settings or not settings.get("endSession"):
            return None
        try:
            doc = discover_fn(settings["issuer"])
            end_ep = doc.get("end_session_endpoint")
            if isinstance(end_ep, str) and end_ep.startswith(("https://", "http://")):
                return end_ep
        except Exception:
            pass
        return None


oidc_flows = OidcFlowManager()
