"""Unit and HTTP API tests for DB-backed Auth, First-Run Setup, OIDC/SSO,
Login Throttling, Security Headers, Live Server Logs, and Online SQLite Backups.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import threading
import time
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.auth import (  # noqa: E402
    auth_mode,
    check_password,
    ensure_password_migrated,
)
from pythagoras.db import get_setting, put_setting  # noqa: E402
from pythagoras.http_security import (  # noqa: E402
    LoginThrottle,
    bind_host,
    login_throttle,
    throttle_key,
)
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.logs import LogBuffer, log_buffer  # noqa: E402
from pythagoras.oidc import (  # noqa: E402
    CALLBACK_PATH,
    OidcConfigError,
    OidcFlowManager,
    clear_sso_settings,
    discover_provider,
    save_sso_settings,
    validate_id_token_claims,
    validate_sso_input,
)
from pythagoras.password import (  # noqa: E402
    PASSWORD_HELD_KEY,
    PASSWORD_KEY,
    hash_password,
    validate_new_password,
    verify_password,
)
from pythagoras.reset_password import reset_portal_password  # noqa: E402


def _make_fake_jwt(claims: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{hdr}.{body}.fakesig"


class AuthAndOpsUnitTestCase(unittest.TestCase):
    def test_scrypt_password_hash_verify_and_validation(self) -> None:
        self.assertIsNotNone(validate_new_password("short"))
        self.assertIsNotNone(validate_new_password("change-me"))
        self.assertIsNone(validate_new_password("super-strong-pass-123"))

        h = hash_password("super-strong-pass-123")
        self.assertTrue(h.startswith("scrypt:"))
        self.assertTrue(verify_password("super-strong-pass-123", h))
        self.assertFalse(verify_password("wrong-pass", h))
        self.assertFalse(verify_password("super-strong-pass-123", "not-a-valid-hash"))

    def test_login_throttle_ipv6_grouping_and_bind_host(self) -> None:
        self.assertEqual(throttle_key("::ffff:10.0.0.5"), "10.0.0.5")
        self.assertEqual(
            throttle_key("2001:db8:abcd:12::1"),
            throttle_key("2001:db8:abcd:12::beef"),
        )
        self.assertEqual(bind_host(True, ""), "0.0.0.0")
        self.assertEqual(bind_host(False, ""), "127.0.0.1")
        self.assertEqual(bind_host(False, "1"), "0.0.0.0")

        clock = {"t": 100.0}
        th = LoginThrottle(max_attempts=3, window_sec=60.0, now=lambda: clock["t"])
        self.assertIsNone(th.check("2001:db8:1:2::1"))
        self.assertIsNone(th.check("2001:db8:1:2::2"))
        self.assertIsNone(th.check("2001:db8:1:2::3"))
        retry = th.check("2001:db8:1:2::4")
        self.assertIsNotNone(retry)
        assert retry is not None
        self.assertGreaterEqual(retry, 1)

        th.clear("2001:db8:1:2::1")
        self.assertIsNone(th.check("2001:db8:1:2::9"))

    def test_log_buffer_eviction_and_gap_detection(self) -> None:
        buf = LogBuffer(keep=3, max_chars=1000)
        for i in range(5):
            buf.append(f"line-{i}", "warn" if i == 3 else "info")
        self.assertEqual(buf.last_id, 5)
        self.assertTrue(buf.has_gap(1))
        self.assertFalse(buf.has_gap(3))
        only_warn = buf.read(min_level="warn")
        self.assertEqual([x["text"] for x in only_warn], ["line-3"])

    def test_oidc_validation_discovery_and_pkce_flow(self) -> None:
        with self.assertRaises(OidcConfigError):
            validate_sso_input({"issuer": "http://public.example.com", "clientId": "cid", "redirectUrl": f"https://app.example.com{CALLBACK_PATH}"})
        with self.assertRaises(OidcConfigError):
            validate_sso_input({"issuer": "https://idp.example.com", "clientId": "cid", "redirectUrl": "https://app.example.com/wrong"})

        valid = validate_sso_input({
            "issuer": "https://idp.example.com/",
            "clientId": "pyt-client",
            "clientSecret": "top-secret",
            "redirectUrl": f"https://app.example.com{CALLBACK_PATH}",
            "scopes": "profile email",
            "name": "Authentik",
            "endSession": True,
        })
        self.assertEqual(valid["issuer"], "https://idp.example.com")
        self.assertTrue(valid["scopes"].startswith("openid "))

        # Discovery fails closed on issuer mismatch.
        with self.assertRaises(OidcConfigError):
            discover_provider("https://idp.example.com", fetcher=lambda _u: {"issuer": "https://other.example.com"})

        doc = {
            "issuer": "https://idp.example.com",
            "authorization_endpoint": "https://idp.example.com/authorize",
            "token_endpoint": "https://idp.example.com/token",
            "end_session_endpoint": "https://idp.example.com/logout",
        }
        save_sso_settings(valid, only=False)
        try:
            flow = OidcFlowManager()
            auth_url = flow.begin(discover_fn=lambda _iss: doc)
            self.assertIn("code_challenge_method=S256", auth_url)
            self.assertIn("client_id=pyt-client", auth_url)

            # Extract state & nonce to simulate callback completion.
            import urllib.parse

            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)
            state = qs["state"][0]
            nonce = qs["nonce"][0]

            id_tok = _make_fake_jwt({
                "iss": "https://idp.example.com",
                "aud": "pyt-client",
                "sub": "user-42",
                "nonce": nonce,
                "exp": time.time() + 300,
                "email": "alice@example.com",
            })
            profile = flow.finish(
                code="auth-code-1",
                state=state,
                token_exchanger=lambda _u, _b, _h: {"id_token": id_tok},
            )
            self.assertEqual(profile["sub"], "user-42")
            self.assertEqual(profile["email"], "alice@example.com")

            # Bad nonce fails closed.
            with self.assertRaises(OidcConfigError):
                validate_id_token_claims(
                    {"iss": "https://idp.example.com", "aud": "pyt-client", "nonce": "wrong", "exp": time.time() + 60},
                    issuer="https://idp.example.com",
                    client_id="pyt-client",
                    nonce="expected",
                )
        finally:
            clear_sso_settings()


class AuthAndOpsApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_password_migrated()
        cls.app = app_mod.build_app(web_dist=None)
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _req(
        self,
        method: str,
        path: str,
        body: object = None,
        cookie: str = "",
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs: dict[str, str] = {"Origin": f"http://127.0.0.1:{self.port}"}
        if cookie:
            hdrs["Cookie"] = cookie
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, data

    def _login(self, password: str = "test-secret-pass") -> str:
        login_throttle.clear("127.0.0.1")
        st, hdrs, data = self._req("POST", "/api/auth/login", {"password": password})
        self.assertEqual(st, 200, f"login failed: {data!r}")
        return hdrs.get("set-cookie", "").split(";", 1)[0]

    def test_security_headers_logs_and_online_backups(self) -> None:
        cookie = self._login()
        log_buffer.append("auth-ops-test-log-marker", "warn")

        st, hdrs, raw = self._req("GET", "/api/logs?level=warn", cookie=cookie)
        self.assertEqual(st, 200)
        # Standard defensive headers present on every response.
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "SAMEORIGIN")
        payload = json.loads(raw.decode())
        self.assertTrue(any("auth-ops-test-log-marker" in ln["text"] for ln in payload["lines"]))

        st, dl_hdrs, dl_raw = self._req("GET", "/api/logs/download", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertIn("attachment;", dl_hdrs.get("content-disposition", ""))
        self.assertIn("auth-ops-test-log-marker", dl_raw.decode())

        # Create, list, download, and delete an online SQLite backup.
        st, _, raw = self._req("POST", "/api/backups", {"label": "unit"}, cookie=cookie)
        self.assertEqual(st, 200)
        created = json.loads(raw.decode())["backup"]
        bname = created["name"]
        self.assertGreater(created["size"], 1000)

        st, _, dl_db = self._req("GET", f"/api/backups/{bname}/download", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertTrue(dl_db.startswith(b"SQLite format 3\x00"))

        # Path traversal rejected with 404.
        st, _, _ = self._req("GET", "/api/backups/..%2Fportal.db/download", cookie=cookie)
        self.assertEqual(st, 404)

        st, _, raw = self._req("DELETE", f"/api/backups/{bname}", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertFalse(any(b["name"] == bname for b in json.loads(raw.decode())["backups"]))

    def test_password_change_rotates_epoch_logout_and_sso_crud(self) -> None:
        orig_hash = get_setting(PASSWORD_KEY)
        try:
            cookie1 = self._login("test-secret-pass")
            cookie2 = self._login("test-secret-pass")

            # Change password -> caller gets fresh cookie3, old cookie2 is invalidated immediately!
            st, hdrs, raw = self._req(
                "POST",
                "/api/auth/password",
                {"currentPassword": "test-secret-pass", "newPassword": "new-strong-password-99"},
                cookie=cookie1,
            )
            self.assertEqual(st, 200, raw)
            cookie3 = hdrs.get("set-cookie", "").split(";", 1)[0]

            st_old, _, _ = self._req("GET", "/api/backups", cookie=cookie2)
            self.assertEqual(st_old, 401)
            st_new, _, _ = self._req("GET", "/api/backups", cookie=cookie3)
            self.assertEqual(st_new, 200)

            # Configure SSO (with discovery mocked) and enable SSO-only -> password login rejected!
            fake_doc = {
                "issuer": "https://sso.example.com",
                "authorization_endpoint": "https://sso.example.com/auth",
                "token_endpoint": "https://sso.example.com/token",
            }
            with mock.patch("pythagoras.app.discover_provider", return_value=fake_doc):
                st, _, raw = self._req(
                    "PUT",
                    "/api/auth/sso",
                    {
                        "currentPassword": "new-strong-password-99",
                        "only": True,
                        "settings": {
                            "issuer": "https://sso.example.com",
                            "clientId": "pyt-web",
                            "clientSecret": "secret-xyz",
                            "redirectUrl": f"https://pyt.example.com{CALLBACK_PATH}",
                            "scopes": "openid profile email",
                            "name": "Example SSO",
                            "endSession": False,
                        },
                    },
                    cookie=cookie3,
                )
            self.assertEqual(st, 200, raw)
            sso_state = json.loads(raw.decode())
            self.assertTrue(sso_state["enabled"])
            self.assertTrue(sso_state["only"])
            self.assertTrue(sso_state["settings"]["hasSecret"])
            self.assertNotIn("clientSecret", sso_state["settings"])

            # SSO-only blocks password login with 403.
            st, _, _ = self._req("POST", "/api/auth/login", {"password": "new-strong-password-99"})
            self.assertEqual(st, 403)

            # Logout clears cookie.
            st, lo_hdrs, _ = self._req("POST", "/api/auth/logout", cookie=cookie3)
            self.assertEqual(st, 200)
            self.assertIn("Max-Age=0", lo_hdrs.get("set-cookie", ""))

            # Reset CLI helper clears password + SSO-only and puts portal into setup mode (when PORTAL_PASSWORD absent).
            reset_portal_password()
            with mock.patch.dict(os.environ, {"PORTAL_PASSWORD": ""}):
                self.assertEqual(auth_mode(), "setup")
                st, _, raw = self._req("POST", "/api/auth/setup", {"password": "first-run-pass-42"})
                self.assertEqual(st, 200, raw)
                self.assertTrue(check_password("first-run-pass-42"))
        finally:
            clear_sso_settings()
            if orig_hash:
                put_setting(PASSWORD_KEY, orig_hash)
                put_setting(PASSWORD_HELD_KEY, "1")
            else:
                put_setting(PASSWORD_KEY, hash_password("test-secret-pass"))
                put_setting(PASSWORD_HELD_KEY, "1")
            login_throttle.clear("127.0.0.1")


if __name__ == "__main__":
    unittest.main()
