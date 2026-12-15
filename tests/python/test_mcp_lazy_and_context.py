"""Unit and HTTP API tests for Lazy MCP tool_search, Lean Startup Context,
and Per-Model / Default Context Window Overrides.
"""

from __future__ import annotations

import http.client
import json
import os
import threading
import unittest

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_mcp import has_deferred_mcp_servers, write_mcp_file  # noqa: E402
from pythagoras.api_skills import skills_root  # noqa: E402
from pythagoras.executors import _pi_args  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.tool_lazy import (  # noqa: E402
    build_lean_skills_prompt,
    delete_model_context_window,
    effective_context_window,
    is_lazy,
    pi_models_path,
    resolve_threshold,
    set_default_context_window,
    set_lean_context,
    set_model_context_window,
    tool_entry,
)


class ToolLazyAndContextUnitTestCase(unittest.TestCase):
    def test_resolve_threshold_evicts_largest_and_applies_hysteresis(self) -> None:
        tools = [
            {"name": "read", "set": "built in", "tokens": 200, "allowed": False, "auto": False, "counted": True},
            {"name": "jira_a", "set": "jira", "tokens": 900, "allowed": True, "auto": True, "counted": True},
            {"name": "jira_b", "set": "jira", "tokens": 900, "allowed": True, "auto": True, "counted": True},
            {"name": "gh_a", "set": "github", "tokens": 600, "allowed": True, "auto": True, "counted": True},
        ]
        # Total = 2600 > 2000 -> evicts largest set ("jira", 1800), leaving 800 <= 2000.
        r1 = resolve_threshold(tools, {}, {"tokens": 2000, "tools": 20})
        self.assertEqual(r1["lazy"], ["jira"])
        self.assertFalse(r1["over"])
        self.assertTrue(is_lazy(tools[1], {}, r1["lazy"]))
        self.assertFalse(is_lazy(tools[0], {}, r1["lazy"]))

        # Hysteresis: even if budget rises to 2800 (where 2600 > 2800*0.8 = 2240), jira stays lazy.
        r2 = resolve_threshold(tools, {}, {"tokens": 2800, "tools": 20}, before=r1["lazy"])
        self.assertEqual(r2["lazy"], ["jira"])

        # Once budget rises to 3500 (2600 <= 2800 = 80%), jira releases back to direct.
        r3 = resolve_threshold(tools, {}, {"tokens": 3500, "tools": 20}, before=r1["lazy"])
        self.assertEqual(r3["lazy"], [])

        # Explicit marks override auto budget.
        marks = {"jira": "direct", tool_entry("gh_a"): "lazy"}
        self.assertFalse(is_lazy(tools[1], marks, ["jira"]))
        self.assertTrue(is_lazy(tools[3], marks, []))

    def test_lean_skills_prompt_and_executor_flags(self) -> None:
        sdir = os.path.join(skills_root(), "lean-demo-skill")
        os.makedirs(sdir, exist_ok=True)
        md_file = os.path.join(sdir, "SKILL.md")
        with open(md_file, "w", encoding="utf-8") as f:
            f.write("---\nname: lean-demo\ndescription: Concise demo skill for lean startup test\n---\n" + ("Detailed body text. " * 200))

        prompt, stats = build_lean_skills_prompt()
        self.assertIn("lean-demo", prompt)
        self.assertIn("Concise demo skill", prompt)
        self.assertGreaterEqual(stats["skillsCount"], 1)
        self.assertGreater(stats["savedTokens"], 100)

        args = _pi_args(
            {"leanContext": True, "leanSkillsPrompt": prompt, "toolSearchEnabled": True},
            "/tmp/s-lean",
            host=True,
        )
        self.assertIn("--no-skills", args)
        self.assertIn(prompt, args)
        tools_arg = args[args.index("--tools") + 1]
        self.assertIn("+tool_search", tools_arg.split(","))

    def test_context_window_precedence_and_models_json_sync(self) -> None:
        set_default_context_window(131072)
        try:
            # Reported >0 wins over default when no per-model override exists.
            self.assertEqual(effective_context_window("google", "gemini-x", 1_000_000), 1_000_000)
            # Reported 0/None falls back to portal default.
            self.assertEqual(effective_context_window("llama.cpp", "qwen-local", 0), 131072)

            # Per-model override beats both reported and default, and syncs models.json.
            set_model_context_window("llama.cpp/qwen-local", 262144)
            self.assertEqual(effective_context_window("llama.cpp", "qwen-local", 32768), 262144)

            with open(pi_models_path(), encoding="utf-8") as f:
                mdata = json.load(f)
            self.assertEqual(
                mdata["providers"]["llama.cpp"]["modelOverrides"]["qwen-local"]["contextWindow"],
                262144,
            )

            delete_model_context_window("llama.cpp/qwen-local")
            self.assertEqual(effective_context_window("llama.cpp", "qwen-local", 32768), 32768)
        finally:
            set_default_context_window(None)
            delete_model_context_window("llama.cpp/qwen-local")


class McpLazyAndContextApiTestCase(unittest.TestCase):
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

    def test_mcp_exposure_and_lazy_budget_routes(self) -> None:
        write_mcp_file({
            "mcpServers": {
                "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
                "docs": {"url": "https://docs.example/mcp", "exposure": "direct"},
            }
        })
        self.assertFalse(has_deferred_mcp_servers())

        st, res = self._req(
            "PUT",
            "/api/mcp/servers/github/exposure",
            {"exposure": "deferred", "description": "GitHub PRs & issues"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(res["exposure"], "deferred")
        self.assertTrue(has_deferred_mcp_servers())

        st, _ = self._req("PUT", "/api/mcp/servers/github/exposure", {"exposure": "bogus"})
        self.assertEqual(st, 400)

        st, lazy = self._req(
            "PUT",
            "/api/mcp/lazy",
            {
                "limits": {"tokens": 4000, "tools": 15},
                "marks": {"docs": "lazy"},
                "autoEnableCodemode": False,
                "applyToServers": True,
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(lazy["limits"], {"tokens": 4000, "tools": 15})
        self.assertFalse(lazy["autoEnableCodemode"])

        st, view = self._req("GET", "/api/mcp")
        self.assertEqual(st, 200)
        by_name = {s["name"]: s for s in view["servers"]}
        self.assertEqual(by_name["github"]["exposure"], "deferred")
        self.assertEqual(by_name["docs"]["exposure"], "deferred")

    def test_settings_lean_context_and_context_window_routes(self) -> None:
        try:
            st, res = self._req(
                "PUT",
                "/api/settings",
                {"leanContext": True, "defaultContextWindow": 65536},
            )
            self.assertEqual(st, 200)
            self.assertTrue(res["leanContext"])
            self.assertEqual(res["contextWindows"]["defaultContextWindow"], 65536)

            st, cw = self._req(
                "PUT",
                "/api/context-windows",
                {"model": "google/gemini-4-neon", "contextWindow": 500000},
            )
            self.assertEqual(st, 200)
            self.assertEqual(cw["overrides"]["google/gemini-4-neon"], 500000)

            st, _ = self._req("PUT", "/api/context-windows", {"model": "google/gemini-4-neon", "contextWindow": 100})
            self.assertEqual(st, 400)

            st, cw2 = self._req("DELETE", "/api/context-windows?model=google%2Fgemini-4-neon")
            self.assertEqual(st, 200)
            self.assertNotIn("google/gemini-4-neon", cw2["overrides"])
        finally:
            set_lean_context(False)
            set_default_context_window(None)


if __name__ == "__main__":
    unittest.main()
