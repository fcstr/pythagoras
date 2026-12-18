"""Unit and HTTP API tests for Model & Provider Configuration (`pythagoras.api_models`)."""

from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
import unittest
from unittest import mock
import urllib.parse

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_models import (  # noqa: E402
    _NO_AUTH_API_KEY_SENTINEL,
    _invalidate_discovery_cache,
    build_models_overview,
    delete_custom_provider,
    delete_provider_credential,
    pi_auth_path,
    save_custom_provider,
    save_provider_credential,
)
from pythagoras.executors import resolve_pi_bin  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.tool_lazy import pi_models_path, set_model_context_window  # noqa: E402


class ModelsConfigUnitAndApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = app_mod.build_app(web_dist=None)
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        body = json.dumps({"password": os.environ.get("PORTAL_PASSWORD", "test-secret-pass")}).encode()
        conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        cls.cookie = (resp.getheader("Set-Cookie") or "").split(";", 1)[0]
        resp.read()
        conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        _invalidate_discovery_cache()
        for path in (pi_auth_path(), pi_models_path()):
            if os.path.exists(path):
                os.remove(path)

    def tearDown(self) -> None:
        _invalidate_discovery_cache()
        for path in (pi_auth_path(), pi_models_path()):
            if os.path.exists(path):
                os.remove(path)

    def _req(self, method: str, path: str, body: object = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {
            "Cookie": self.cookie,
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8", "replace")
        conn.close()
        return resp.status, (json.loads(text) if text else {})

    def test_auth_json_redaction_and_credential_lifecycle(self) -> None:
        os.makedirs(os.path.dirname(pi_auth_path()), exist_ok=True)
        future_ms = int((time.time() + 3600) * 1000)
        secret_access = "ya29.secret-oauth-access-token-xyz"
        secret_refresh = "1//secret-oauth-refresh-token-xyz"
        with open(pi_auth_path(), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "google-ai-ultra": {
                        "type": "oauth",
                        "access": secret_access,
                        "refresh": secret_refresh,
                        "expires": future_ms,
                    }
                },
                f,
            )

        fake_models = [
            {
                "provider": "google-ai-ultra",
                "id": "gemini-4-neon",
                "name": "Gemini 4 Neon",
                "contextWindow": 1048576,
                "reasoning": True,
                "input": ["text", "image"],
            },
            {
                "provider": "llama-server=http://10.0.0.157:8080",
                "id": "qwen4-35b",
                "name": "qwen4-35b",
                "contextWindow": 65536,
                "reasoning": False,
            },
        ]

        with (
            mock.patch("pythagoras.api_models._probe_pi_models", return_value=fake_models),
            mock.patch("pythagoras.api_models.sessions.reload_idle", return_value={"reloaded": 1, "waiting": 0}) as reload_mock,
        ):
            st, overview = self._req("GET", "/api/models?refresh=1")
            self.assertEqual(st, 200)
            serialized = json.dumps(overview)
            self.assertNotIn(secret_access, serialized)
            self.assertNotIn(secret_refresh, serialized)

            by_id = {p["id"]: p for p in overview["providers"]}
            self.assertEqual(by_id["google-ai-ultra"]["authStatus"], "oauth")
            self.assertFalse(by_id["google-ai-ultra"]["oauthExpired"])
            self.assertFalse(by_id["google-ai-ultra"]["canSetApiKey"])
            self.assertEqual(by_id["google-ai-ultra"]["modelCount"], 1)
            self.assertTrue(by_id["google"]["canSetApiKey"])
            self.assertEqual(by_id["llama-server=http://10.0.0.157:8080"]["source"], "extension")
            self.assertEqual(by_id["llama-server=http://10.0.0.157:8080"]["authStatus"], "extension")

            # Save API key for Google Gemini without touching google-ai-ultra OAuth entry
            gemini_secret = "AIzaSySecretKeyNeverEchoed987654321"
            st, put_res = self._req(
                "PUT",
                "/api/models/credentials",
                {"provider": "google", "apiKey": gemini_secret},
            )
            self.assertEqual(st, 200, put_res)
            self.assertTrue(put_res["ok"])
            self.assertNotIn(gemini_secret, json.dumps(put_res))
            self.assertNotIn(secret_access, json.dumps(put_res))
            reload_mock.assert_called()

            with open(pi_auth_path(), encoding="utf-8") as f:
                saved_auth = json.load(f)
            self.assertEqual(saved_auth["google"], {"type": "api_key", "key": gemini_secret})
            self.assertEqual(saved_auth["google-ai-ultra"]["access"], secret_access)

            # Delete stored Google API key
            st, del_res = self._req("DELETE", "/api/models/credentials?provider=google")
            self.assertEqual(st, 200, del_res)
            self.assertTrue(del_res["removed"])
            with open(pi_auth_path(), encoding="utf-8") as f:
                after_del = json.load(f)
            self.assertNotIn("google", after_del)
            self.assertIn("google-ai-ultra", after_del)

    def test_custom_provider_models_json_preserves_overrides_and_redacts_key(self) -> None:
        # Seed a context-window override via tool_lazy first
        set_model_context_window("ollama/qwen3:32b", 262144)
        secret_custom = "sk-custom-literal-secret-12345"

        with (
            mock.patch("pythagoras.api_models._probe_pi_models", return_value=[]),
            mock.patch("pythagoras.api_models.sessions.reload_idle", return_value={"reloaded": 0, "waiting": 0}),
        ):
            st, res = self._req(
                "PUT",
                "/api/models/providers",
                {
                    "provider": "ollama",
                    "name": "Local Ollama",
                    "baseUrl": "http://127.0.0.1:11434/v1",
                    "api": "openai-completions",
                    "apiKey": secret_custom,
                    "authHeader": True,
                    "models": [
                        {
                            "id": "qwen3:32b",
                            "name": "Qwen 3 32B",
                            "contextWindow": 131072,
                            "maxTokens": 16384,
                            "reasoning": True,
                        }
                    ],
                },
            )
            self.assertEqual(st, 200, res)
            self.assertNotIn(secret_custom, json.dumps(res))
            ollama = next(p for p in res["providers"] if p["id"] == "ollama")
            self.assertEqual(ollama["source"], "custom")
            self.assertEqual(ollama["authStatus"], "api_key")
            self.assertTrue(ollama["customConfig"]["hasApiKey"])
            self.assertIsNone(ollama["customConfig"]["apiKeyRef"])

            # Verify models.json preserved existing modelOverrides
            with open(pi_models_path(), encoding="utf-8") as f:
                mjson = json.load(f)
            self.assertEqual(mjson["providers"]["ollama"]["apiKey"], secret_custom)
            self.assertEqual(
                mjson["providers"]["ollama"]["modelOverrides"]["qwen3:32b"]["contextWindow"],
                262144,
            )

            # Updating without sending apiKey preserves existing key; deleting custom endpoint preserves modelOverrides
            save_custom_provider(
                "ollama",
                {
                    "baseUrl": "http://127.0.0.1:11434/v1",
                    "api": "openai-completions",
                    "models": [{"id": "qwen3:32b"}],
                },
            )
            with open(pi_models_path(), encoding="utf-8") as f:
                mjson2 = json.load(f)
            self.assertEqual(mjson2["providers"]["ollama"]["apiKey"], secret_custom)

            st, del_res = self._req("DELETE", "/api/models/providers?provider=ollama")
            self.assertEqual(st, 200, del_res)
            self.assertTrue(del_res["removed"])
            with open(pi_models_path(), encoding="utf-8") as f:
                mjson3 = json.load(f)
            self.assertNotIn("baseUrl", mjson3["providers"]["ollama"])
            self.assertEqual(
                mjson3["providers"]["ollama"]["modelOverrides"]["qwen3:32b"]["contextWindow"],
                262144,
            )

    def test_validation_errors_and_env_key_detection(self) -> None:
        # Validation rejects bad provider IDs, blank API keys, bad URLs, empty models
        st, _ = self._req("PUT", "/api/models/credentials", {"provider": "../bad", "apiKey": "x"})
        self.assertEqual(st, 400)
        st, _ = self._req("PUT", "/api/models/credentials", {"provider": "google", "apiKey": "   "})
        self.assertEqual(st, 400)
        st, _ = self._req(
            "PUT",
            "/api/models/providers",
            {"provider": "bad", "baseUrl": "ftp://localhost", "models": [{"id": "m1"}]},
        )
        self.assertEqual(st, 400)
        st, _ = self._req(
            "PUT",
            "/api/models/providers",
            {"provider": "ok", "baseUrl": "http://127.0.0.1:8080/v1", "models": []},
        )
        self.assertEqual(st, 400)

        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSyEnvKey123456"}, clear=False),
            mock.patch("pythagoras.api_models._probe_pi_models", side_effect=FileNotFoundError("pi missing")),
        ):
            ov = build_models_overview(refresh=True)
            self.assertFalse(ov["liveDiscovered"])
            self.assertIn("pi binary not found", ov["discoveryError"])
            google = next(p for p in ov["providers"] if p["id"] == "google")
            self.assertEqual(google["authStatus"], "env")
            self.assertEqual(google["authDetail"], "Env: GEMINI_API_KEY")
            self.assertNotIn("AIzaSyEnvKey123456", json.dumps(ov))

    def test_session_models_endpoint_surfaces_missing_pi_error(self) -> None:
        ws = os.path.join(os.environ["WORKSPACE_ROOT"], "models-test-ws")
        os.makedirs(ws, exist_ok=True)
        st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Models Test"})
        self.assertEqual(st, 200, sess)
        sid = sess["id"]
        try:
            with mock.patch("pythagoras.app.sessions.client", side_effect=FileNotFoundError("pi missing")):
                st, payload = self._req("GET", f"/api/sessions/{sid}/models")
                self.assertEqual(st, 200)
                self.assertEqual(payload["models"], {"models": []})
                self.assertIn("pi binary not found", payload.get("error", ""))
        finally:
            self._req("DELETE", f"/api/sessions/{sid}")

    def test_no_auth_custom_provider_writes_sentinel_and_clears_on_auth_header(self) -> None:
        with (
            mock.patch("pythagoras.api_models._probe_pi_models", return_value=[]),
            mock.patch("pythagoras.api_models.sessions.reload_idle", return_value={"reloaded": 0, "waiting": 0}),
        ):
            st, res = self._req(
                "PUT",
                "/api/models/providers",
                {
                    "provider": "ollama-uat",
                    "name": "Ollama UAT",
                    "baseUrl": "http://127.0.0.1:11434/v1",
                    "api": "openai-completions",
                    "authHeader": False,
                    "models": [{"id": "qwen3:32b", "name": "Qwen 3 32B", "contextWindow": 131072, "reasoning": True}],
                },
            )
            self.assertEqual(st, 200, res)
            prov = next(p for p in res["providers"] if p["id"] == "ollama-uat")
            self.assertEqual(prov["authStatus"], "no_auth")
            self.assertFalse(prov["customConfig"]["authHeader"])
            self.assertFalse(prov["customConfig"]["hasApiKey"])

            with open(pi_models_path(), encoding="utf-8") as f:
                mjson = json.load(f)
            entry = mjson["providers"]["ollama-uat"]
            self.assertEqual(entry["apiKey"], _NO_AUTH_API_KEY_SENTINEL)
            self.assertFalse(entry.get("authHeader", False))

            # Turning authHeader ON without a key must drop the sentinel instead of sending it as a Bearer token.
            st2, res2 = self._req(
                "PUT",
                "/api/models/providers",
                {
                    "provider": "ollama-uat",
                    "baseUrl": "http://127.0.0.1:11434/v1",
                    "api": "openai-completions",
                    "authHeader": True,
                    "models": [{"id": "qwen3:32b"}],
                },
            )
            self.assertEqual(st2, 200, res2)
            with open(pi_models_path(), encoding="utf-8") as f:
                mjson2 = json.load(f)
            self.assertTrue(mjson2["providers"]["ollama-uat"]["authHeader"])
            self.assertNotIn("apiKey", mjson2["providers"]["ollama-uat"])

    def test_session_endpoints_normalize_unknown_or_null_model_and_missing_context_usage(self) -> None:
        ws = os.path.join(os.environ["WORKSPACE_ROOT"], "models-empty-ws")
        os.makedirs(ws, exist_ok=True)
        st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Empty Models Test"})
        self.assertEqual(st, 200, sess)
        sid = sess["id"]

        class _FakeClient:
            def __init__(self, model_val: object) -> None:
                self._model_val = model_val

            def get_state(self) -> dict:
                return {"model": self._model_val, "thinkingLevel": "off"}

            def get_stats(self) -> dict:
                return {"tokens": {"input": 0, "output": 0, "total": 0}, "cost": 0}

            def get_models(self) -> list:
                return []

            def get_thinking_levels(self) -> list[str]:
                return ["off"]

            def set_thinking_level(self, level: str) -> None:
                pass

        try:
            fake_unknown = _FakeClient({"id": "unknown", "name": "unknown", "provider": "unknown"})
            with (
                mock.patch("pythagoras.app.sessions.client", return_value=fake_unknown),
                mock.patch("pythagoras.app.sessions.is_running", return_value=True),
            ):
                st, models_payload = self._req("GET", f"/api/sessions/{sid}/models")
                self.assertEqual(st, 200, models_payload)
                self.assertEqual(models_payload["state"]["model"]["id"], "default")
                self.assertNotIn("contextUsage", models_payload["stats"])

                st2, cfg_payload = self._req("GET", f"/api/sessions/{sid}/config")
                self.assertEqual(st2, 200, cfg_payload)
                self.assertEqual(cfg_payload["state"]["model"]["id"], "default")

            fake_null = _FakeClient(None)
            with mock.patch("pythagoras.app.sessions.client", return_value=fake_null):
                st3, post_payload = self._req("POST", f"/api/sessions/{sid}/config", {"thinkingLevel": "off"})
                self.assertEqual(st3, 200, post_payload)
                self.assertEqual(post_payload["state"]["model"]["id"], "default")
        finally:
            self._req("DELETE", f"/api/sessions/{sid}")

    def test_scan_provider_models_across_protocols_and_security_guards(self) -> None:
        observed_auth: list[dict[str, str]] = []
        scan_secret = "sk-scan-top-secret-999"

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

            def _send(self, code: int, payload: object) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)
                observed_auth.append({
                    "path": self.path,
                    "auth": self.headers.get("Authorization", ""),
                    "x_api_key": self.headers.get("x-api-key", ""),
                    "x_goog_key": self.headers.get("x-goog-api-key", ""),
                })

                if path == "/openai/v1/models":
                    if self.headers.get("Authorization") != f"Bearer {scan_secret}":
                        self._send(401, {"error": {"message": "Invalid token"}})
                        return
                    self._send(200, {
                        "data": [
                            {
                                "id": "qwen3-coder:30b",
                                "name": "Qwen 3 Coder 30B",
                                "context_length": 131072,
                                "max_tokens": 16384,
                                "supported_parameters": ["reasoning"],
                            },
                            {
                                "id": "llama-local",
                                "meta": {"n_ctx_train": 65536},
                            },
                        ]
                    })
                elif path == "/ollama/api/tags":
                    self._send(200, {
                        "models": [
                            {"name": "deepseek-r1:14b", "model": "deepseek-r1:14b"}
                        ]
                    })
                elif path == "/anthropic/v1/models":
                    if self.headers.get("x-api-key") != "ant-key-123":
                        self._send(403, {"error": "Forbidden"})
                        return
                    if qs.get("after_id") == ["claude-1"]:
                        self._send(200, {
                            "data": [{"id": "claude-2", "display_name": "Claude Two"}],
                            "has_more": False,
                        })
                    else:
                        self._send(200, {
                            "data": [{"id": "claude-1", "display_name": "Claude One"}],
                            "has_more": True,
                            "last_id": "claude-1",
                        })
                elif path == "/gemini/v1beta/models":
                    if self.headers.get("x-goog-api-key") not in ("AIzaScanTest", "AQ.ScanTest"):
                        self._send(401, {"error": {"message": "Bad Gemini key"}})
                        return
                    self._send(200, {
                        "models": [
                            {
                                "name": "models/gemini-2.5-flash",
                                "displayName": "Gemini 2.5 Flash",
                                "inputTokenLimit": 1048576,
                                "outputTokenLimit": 65536,
                                "thinking": True,
                                "supportedGenerationMethods": ["generateContent"],
                            },
                            {
                                "name": "models/text-embedding-004",
                                "supportedGenerationMethods": ["embedContent"],
                            },
                        ]
                    })
                else:
                    self._send(404, {"error": "Not found"})

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            # 1) OpenAI base without /v1 -> falls back from /openai/models (404) to /openai/v1/models (200)
            st, res = self._req(
                "POST",
                "/api/models/providers/scan",
                {
                    "baseUrl": f"{base}/openai",
                    "api": "openai-completions",
                    "apiKey": scan_secret,
                    "authHeader": True,
                },
            )
            self.assertEqual(st, 200, res)
            self.assertEqual(res["count"], 2)
            self.assertEqual(res["endpoint"], f"{base}/openai/v1/models")
            self.assertEqual(res["models"][0]["id"], "qwen3-coder:30b")
            self.assertEqual(res["models"][0]["contextWindow"], 131072)
            self.assertTrue(res["models"][0]["reasoning"])
            self.assertEqual(res["models"][1]["contextWindow"], 65536)
            self.assertNotIn(scan_secret, json.dumps(res))

            # 2) Unauthorized returns HTTP 400 and does NOT leak secrets or fall back past 401
            st_401, err_401 = self._req(
                "POST",
                "/api/models/providers/scan",
                {
                    "baseUrl": f"{base}/openai/v1",
                    "api": "openai-completions",
                    "apiKey": "wrong-key-xyz",
                    "authHeader": True,
                },
            )
            self.assertEqual(st_401, 400)
            self.assertIn("401", err_401["error"])
            self.assertNotIn("wrong-key-xyz", json.dumps(err_401))

            # 3) Saved custom provider reuses stored $ENV_VAR / key without browser resending secret
            with (
                mock.patch("pythagoras.api_models._probe_pi_models", return_value=[]),
                mock.patch("pythagoras.api_models.sessions.reload_idle", return_value={"reloaded": 0, "waiting": 0}),
                mock.patch.dict(os.environ, {"SCAN_TEST_KEY": scan_secret}, clear=False),
            ):
                st_save, _ = self._req(
                    "PUT",
                    "/api/models/providers",
                    {
                        "provider": "openai-saved",
                        "baseUrl": f"{base}/openai/v1",
                        "api": "openai-completions",
                        "apiKey": "$SCAN_TEST_KEY",
                        "authHeader": True,
                        "models": [{"id": "old-model"}],
                    },
                )
                self.assertEqual(st_save, 200)
                st_saved_scan, saved_scan_res = self._req(
                    "POST",
                    "/api/models/providers/scan",
                    {
                        "provider": "openai-saved",
                        "baseUrl": f"{base}/openai/v1",
                        "api": "openai-completions",
                        "authHeader": True,
                    },
                )
                self.assertEqual(st_saved_scan, 200, saved_scan_res)
                self.assertEqual(saved_scan_res["count"], 2)
                self.assertNotIn(scan_secret, json.dumps(saved_scan_res))

            # 4) Ollama /api/tags fallback (both base path and /v1 prefix)
            st_ol, res_ol = self._req(
                "POST",
                "/api/models/providers/scan",
                {"baseUrl": f"{base}/ollama/v1", "api": "openai-completions", "authHeader": False},
            )
            self.assertEqual(st_ol, 200, res_ol)
            self.assertEqual(res_ol["models"][0]["id"], "deepseek-r1:14b")

            # 5) Anthropic pagination + x-api-key header
            st_ant, res_ant = self._req(
                "POST",
                "/api/models/providers/scan",
                {"baseUrl": f"{base}/anthropic", "api": "anthropic-messages", "apiKey": "ant-key-123"},
            )
            self.assertEqual(st_ant, 200, res_ant)
            self.assertEqual([m["id"] for m in res_ant["models"]], ["claude-1", "claude-2"])

            # 6) Gemini /v1beta/models strips models/, keeps thinking/ctx, skips embeddings (AIza... and AQ... keys)
            for gkey in ("AIzaScanTest", "AQ.ScanTest"):
                st_gem, res_gem = self._req(
                    "POST",
                    "/api/models/providers/scan",
                    {
                        "baseUrl": f"{base}/gemini/v1beta",
                        "api": "google-generative-ai",
                        "apiKey": gkey,
                        "authHeader": True,
                    },
                )
                self.assertEqual(st_gem, 200, res_gem)
                self.assertEqual(len(res_gem["models"]), 1)
                self.assertEqual(res_gem["models"][0]["id"], "gemini-2.5-flash")
                self.assertEqual(res_gem["models"][0]["contextWindow"], 1048576)
                self.assertEqual(res_gem["models"][0]["maxTokens"], 65536)
                self.assertTrue(res_gem["models"][0]["reasoning"])

            # 7) Security guards: invalid URL & shell !cmd rejected
            st_bad_url, _ = self._req(
                "POST",
                "/api/models/providers/scan",
                {"baseUrl": "file:///etc/passwd", "api": "openai-completions"},
            )
            self.assertEqual(st_bad_url, 400)
            st_bang, _ = self._req(
                "POST",
                "/api/models/providers/scan",
                {"baseUrl": f"{base}/openai/v1", "api": "openai-completions", "apiKey": "!echo pwned"},
            )
            self.assertEqual(st_bang, 400)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_resolve_pi_bin_finds_node_modules_binary(self) -> None:
        resolved = resolve_pi_bin()
        self.assertTrue(bool(resolved))


if __name__ == "__main__":
    unittest.main()
