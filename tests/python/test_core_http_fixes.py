"""Focused unit and HTTP tests for core-http fixes (#62, #67, #69, #71, #80, #81, #82, #83, #90, #92)."""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import threading
import time
import types
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.auth import (  # noqa: E402
    _has_valid_bearer,
    _verify,
    ensure_password_migrated,
    is_https_request,
)
from pythagoras.db import append_event, create_session  # noqa: E402
from pythagoras.httpd import App, HTTPError, MAX_BODY, Response, make_server  # noqa: E402
from pythagoras.session_manager import sessions  # noqa: E402


def _raw_exchange(port: int, payload: bytes, timeout: float = 5.0) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            try:
                data = sock.recv(65536)
            except socket.timeout:
                break
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks)


class CoreHttpUnitTestCase(unittest.TestCase):
    # --- #90: is_https_request ---

    def test_is_https_request_ignores_spoofable_headers_by_default(self) -> None:
        req = types.SimpleNamespace(
            headers={
                "X-Forwarded-Proto": "https",
                "Origin": "https://evil.example",
                "Referer": "https://evil.example/login",
            },
            handler=types.SimpleNamespace(connection=object()),
        )
        with mock.patch.dict(os.environ, {"PORTAL_TRUST_PROXY": ""}):
            self.assertFalse(is_https_request(req))

    def test_is_https_request_trusts_forwarded_proto_only_when_configured(self) -> None:
        req_proto = types.SimpleNamespace(
            headers={"X-Forwarded-Proto": "https, http"},
            handler=types.SimpleNamespace(connection=object()),
        )
        req_origin_only = types.SimpleNamespace(
            headers={"Origin": "https://evil.example", "Referer": "https://evil.example/"},
            handler=types.SimpleNamespace(connection=object()),
        )
        with mock.patch.dict(os.environ, {"PORTAL_TRUST_PROXY": "1"}):
            self.assertTrue(is_https_request(req_proto))
            self.assertFalse(is_https_request(req_origin_only))

    def test_is_https_request_true_for_tls_socket(self) -> None:
        tls_sock = mock.MagicMock(spec=ssl.SSLSocket)
        req = types.SimpleNamespace(
            headers={},
            handler=types.SimpleNamespace(connection=tls_sock),
        )
        with mock.patch.dict(os.environ, {"PORTAL_TRUST_PROXY": ""}):
            self.assertTrue(is_https_request(req))

    # --- #92 (auth.py): non-ASCII bearer / cookie MAC ---

    def test_bearer_and_verify_handle_non_ascii_without_typeerror(self) -> None:
        secret = os.environ["PORTAL_SECRET"]
        non_ascii_req = types.SimpleNamespace(headers={"Authorization": "Bearer caf\xe9-secret"})
        valid_req = types.SimpleNamespace(headers={"Authorization": f"Bearer {secret}"})
        self.assertFalse(_has_valid_bearer(non_ascii_req))
        self.assertTrue(_has_valid_bearer(valid_req))
        self.assertFalse(_verify(f"{int(time.time() * 1000) + 60000}.0.caf\xe9"))

    # --- #83: app._err hides internal details ---

    def test_app_err_returns_generic_message(self) -> None:
        with mock.patch("traceback.print_exc"):
            resp = app_mod._err(RuntimeError("secret sqlite path /var/lib/db"))
        self.assertEqual(resp.status, 500)
        body = json.loads(resp.body.decode())
        self.assertEqual(body["error"], "Internal server error")
        self.assertNotIn("sqlite", body["error"])


class CoreHttpServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = App()

        @cls.app.get("/hello")
        def hello(_req):
            return {"msg": "world"}

        @cls.app.post("/echo")
        def echo(req):
            return {"len": len(req.body), "body": req.body.decode("utf-8", errors="replace")}

        @cls.app.get("/boom")
        def boom(_req):
            raise RuntimeError("sensitive internal trace token=xyz")

        @cls.app.get("/http-err")
        def http_err(_req):
            raise HTTPError(422, "Explicit validation message")

        @cls.app.get("/stream-boom")
        def stream_boom(req):
            req.handler.send_response(200)
            req.handler.send_header("Content-Type", "text/event-stream")
            req.handler.end_headers()
            req.write(b"data: partial\n\n")
            raise RuntimeError("mid-stream failure")

        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    # --- #81: HEAD matches GET routes ---

    def test_head_matches_get_route_with_empty_body(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/hello")
            g = conn.getresponse()
            g_body = g.read()
            self.assertEqual(g.status, 200)

            conn.request("HEAD", "/hello")
            h = conn.getresponse()
            h_body = h.read()
            self.assertEqual(h.status, 200)
            self.assertEqual(h_body, b"")
            self.assertEqual(int(h.getheader("Content-Length") or "0"), len(g_body))
        finally:
            conn.close()

    # --- #83: 500 hides raw exception, HTTPError preserved ---

    def test_unhandled_exception_returns_generic_500_while_http_error_keeps_message(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            with mock.patch("traceback.print_exc"):
                conn.request("GET", "/boom")
                r = conn.getresponse()
                data = json.loads(r.read().decode())
            self.assertEqual(r.status, 500)
            self.assertEqual(data["error"], "Internal server error")

            conn.request("GET", "/http-err")
            r2 = conn.getresponse()
            data2 = json.loads(r2.read().decode())
            self.assertEqual(r2.status, 422)
            self.assertEqual(data2["error"], "Explicit validation message")
        finally:
            conn.close()

    # --- #80: no second HTTP response after headers/bytes sent ---

    def test_exception_after_headers_sent_does_not_write_second_response(self) -> None:
        with mock.patch("traceback.print_exc"):
            raw = _raw_exchange(
                self.port,
                b"GET /stream-boom HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
            )
        self.assertTrue(raw.startswith(b"HTTP/1.1 200 "))
        self.assertIn(b"data: partial\n\n", raw)
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)
        self.assertNotIn(b"500", raw)

    # --- #69 & #71: invalid/oversized Content-Length and OPTIONS ---

    def test_invalid_content_length_returns_400_and_closes(self) -> None:
        raw = _raw_exchange(
            self.port,
            b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: nope\r\n\r\n",
        )
        self.assertTrue(raw.startswith(b"HTTP/1.1 400 "), raw)
        self.assertIn(b"Connection: close", raw)

        raw_neg = _raw_exchange(
            self.port,
            b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -5\r\n\r\n",
        )
        self.assertTrue(raw_neg.startswith(b"HTTP/1.1 400 "), raw_neg)
        self.assertIn(b"Connection: close", raw_neg)

    def test_oversized_content_length_returns_413_and_closes(self) -> None:
        raw = _raw_exchange(
            self.port,
            f"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {MAX_BODY + 1}\r\n\r\n".encode(),
        )
        self.assertTrue(raw.startswith(b"HTTP/1.1 413 "), raw)
        self.assertIn(b"Connection: close", raw)

    def test_options_drains_valid_body_and_rejects_invalid_body(self) -> None:
        # Valid body on OPTIONS is drained so a pipelined/keep-alive GET succeeds cleanly.
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.settimeout(5)
            sock.sendall(
                b"OPTIONS /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\nabcd"
                b"GET /hello HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
            )
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
            combined = b"".join(chunks)
        self.assertIn(b"HTTP/1.1 204 ", combined)
        self.assertIn(b"HTTP/1.1 200 ", combined)
        self.assertIn(b'{"msg": "world"}', combined)

        # Invalid Content-Length on OPTIONS returns 400 and closes.
        raw_bad = _raw_exchange(
            self.port,
            b"OPTIONS /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: bad\r\n\r\n",
        )
        self.assertTrue(raw_bad.startswith(b"HTTP/1.1 400 "), raw_bad)
        self.assertIn(b"Connection: close", raw_bad)


class FullAppFixesTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_password_migrated()
        os.makedirs(app_mod.WORKSPACE_ROOT, exist_ok=True)
        cls.app = app_mod.build_app(web_dist=None)
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = cls._login()

    @classmethod
    def _login(cls) -> str:
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=5)
        try:
            body = json.dumps({"password": os.environ["PORTAL_PASSWORD"]}).encode()
            conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            cookie = (resp.getheader("Set-Cookie") or "").split(";", 1)[0]
            resp.read()
            return cookie
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _create_session(self, sid: str) -> str:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, f"ws-{sid}")
        os.makedirs(ws, exist_ok=True)
        create_session({"id": sid, "title": sid, "workspace": ws, "executor": "pi"})
        return ws

    # --- #62: /browser-ui HTTP & WS upgrade require portal auth ---

    def test_browser_ui_http_and_ws_upgrade_require_auth(self) -> None:
        # Unauthenticated HTTP request must return 401 without touching upstream.
        with mock.patch("http.client.HTTPSConnection") as https_cls:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request("GET", "/browser-ui/")
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 401)
            finally:
                conn.close()
            https_cls.assert_not_called()

        # Unauthenticated WS upgrade must return 401 without touching upstream.
        with mock.patch("http.client.HTTPSConnection") as https_cls:
            raw = _raw_exchange(
                self.port,
                (
                    "GET /browser-ui/websockify HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    "Connection: Upgrade\r\n"
                    "Upgrade: websocket\r\n\r\n"
                ).encode(),
            )
            self.assertTrue(raw.startswith(b"HTTP/1.1 401 "), raw)
            https_cls.assert_not_called()

        # Cookie-authenticated WS upgrade with cross-site Origin must return 403.
        with mock.patch("http.client.HTTPSConnection") as https_cls:
            raw = _raw_exchange(
                self.port,
                (
                    "GET /browser-ui/websockify HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    f"Cookie: {self.cookie}\r\n"
                    "Origin: https://evil.example\r\n"
                    "Connection: Upgrade\r\n"
                    "Upgrade: websocket\r\n\r\n"
                ).encode(),
            )
            self.assertTrue(raw.startswith(b"HTTP/1.1 403 "), raw)
            https_cls.assert_not_called()

    # --- #82: invalid query params on events endpoints return 400 ---

    def test_events_invalid_query_params_return_400(self) -> None:
        sid = "core-http-qparam"
        self._create_session(sid)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            for path in (
                f"/api/sessions/{sid}/events/before?before=abc",
                f"/api/sessions/{sid}/events/before?limit=xyz",
                f"/api/sessions/{sid}/events/before?limit=0",
                f"/api/sessions/{sid}/events?since=notanint",
                f"/api/sessions/{sid}/events?since=-1",
            ):
                conn.request("GET", path, headers={"Cookie": self.cookie})
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 400, f"Expected 400 for {path}, got {r.status}")
        finally:
            conn.close()

    # --- #67: events_stream subscribes before replay and buffers gap events ---

    def test_events_stream_buffers_live_events_emitted_during_replay(self) -> None:
        sid = "core-http-sse-gap"
        self._create_session(sid)
        ev1 = append_event(sid, "user", {"text": "first"})
        seq1 = ev1["seq"]

        real_events_since = app_mod.events_since
        injected = {"done": False}

        def events_since_with_gap_emission(session_id: str, after_seq: int):
            rows = real_events_since(session_id, after_seq)
            if session_id == sid and not injected["done"]:
                injected["done"] = True
                # Emit a duplicate (seq == seq1) AND a new gap event (seq == seq1 + 1)
                # while replay is still in progress.
                sessions._emit(
                    f"session:{sid}",
                    {"seq": seq1, "type": "user", "payload": json.dumps({"text": "dup"})},
                )
                sessions._emit(
                    f"session:{sid}",
                    {"seq": seq1 + 1, "type": "assistant", "payload": json.dumps({"text": "gap-event"})},
                )
            return rows

        received = b""
        with mock.patch.object(app_mod, "events_since", side_effect=events_since_with_gap_emission):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                sock.settimeout(2.0)
                sock.sendall(
                    (
                        f"GET /api/sessions/{sid}/events?since=0 HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{self.port}\r\n"
                        f"Cookie: {self.cookie}\r\n\r\n"
                    ).encode()
                )
                chunks: list[bytes] = []
                while True:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                    joined = b"".join(chunks)
                    if b"event: caught-up" in joined:
                        break
                received = b"".join(chunks)

        text = received.decode("utf-8", errors="replace")
        # Both persisted event and gap event arrived, duplicate was suppressed.
        self.assertIn('"text": "first"', text)
        self.assertIn('"text": "gap-event"', text)
        self.assertNotIn('"text": "dup"', text)
        self.assertIn(f'"seq": {seq1 + 1}', text)

    # --- #71: api_files upload rejects oversized (413) and empty/missing (400) ---

    def test_upload_rejects_oversized_and_empty_payloads(self) -> None:
        sid = "core-http-upload"
        ws = self._create_session(sid)

        # Oversized raw upload -> 413, no 0-byte file created.
        raw_413 = _raw_exchange(
            self.port,
            (
                f"POST /api/sessions/{sid}/upload?name=huge.bin HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Cookie: {self.cookie}\r\n"
                f"Content-Length: {MAX_BODY + 10}\r\n\r\n"
            ).encode(),
        )
        self.assertTrue(raw_413.startswith(b"HTTP/1.1 413 "), raw_413)
        self.assertFalse(os.path.exists(os.path.join(ws, "huge.bin")))

        # Empty JSON upload payload -> 400.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                f"/api/sessions/{sid}/upload",
                body=b"",
                headers={"Cookie": self.cookie, "Content-Type": "application/json"},
            )
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.status, 400)

            conn.request(
                "POST",
                f"/api/sessions/{sid}/upload",
                body=b"{}",
                headers={"Cookie": self.cookie, "Content-Type": "application/json"},
            )
            r2 = conn.getresponse()
            r2.read()
            self.assertEqual(r2.status, 400)
        finally:
            conn.close()

        # Raw upload missing Content-Length -> 400, no 0-byte file created.
        raw_missing = _raw_exchange(
            self.port,
            (
                f"POST /api/sessions/{sid}/upload?name=missing.bin HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Cookie: {self.cookie}\r\n"
                "Connection: close\r\n\r\n"
            ).encode(),
        )
        self.assertTrue(raw_missing.startswith(b"HTTP/1.1 400 "), raw_missing)
        self.assertFalse(os.path.exists(os.path.join(ws, "missing.bin")))


if __name__ == "__main__":
    unittest.main()
