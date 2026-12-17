"""Unit and HTTP API tests for the Experimental Semantic Context Framework:
- AST / TS / Markdown structural parsing & incremental re-indexing
- Vector-space reasoning primitives (`map`, `search`, `near`, `bridge`, `steer`, `graph`)
- Progressive zoom (`signature`, `skeleton`, `full`)
- Semantic Conversation Compaction & Memory Recall (`compact` + `recall`)
- Built-in `semantic` Chat Mode (`toolsOff` raw file tools, `toolsOn` semantic tools)
- Executor CLI flags & env propagation (`PYTHAGORAS_SEMANTIC_TOOLS`, `PYTHAGORAS_SEMANTIC_COMPACT`)
"""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.chat_modes import effective_excluded_tools, get_mode  # noqa: E402
from pythagoras.executors import _pi_args, _pi_env  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.semantic import (  # noqa: E402
    index_workspace,
    save_semantic_config,
    semantic_compact_conversation,
    semantic_expand,
    semantic_map,
    semantic_navigate,
    semantic_recall,
    semantic_search,
)


def _seed_sample_workspace(ws: str) -> None:
    os.makedirs(os.path.join(ws, "src"), exist_ok=True)
    os.makedirs(os.path.join(ws, "docs"), exist_ok=True)
    with open(os.path.join(ws, "src", "auth.py"), "w", encoding="utf-8") as f:
        f.write(
            '"""Authentication, password scrypt hashing, and session cookie tokens."""\n\n'
            "def verify_password(password: str, stored_hash: str) -> bool:\n"
            '    """Verify a user login password against a stored scrypt digest."""\n'
            "    return password == stored_hash\n\n"
            "def issue_session_cookie(user_id: str) -> str:\n"
            '    """Create an HMAC-signed browser session token for authentication."""\n'
            "    return f'tok-{user_id}'\n"
        )
    with open(os.path.join(ws, "src", "billing.py"), "w", encoding="utf-8") as f:
        f.write(
            '"""Stripe invoice checkout, subscriptions, and payment receipts."""\n\n'
            "def charge_subscription(customer_id: str, cents: int) -> dict:\n"
            '    """Charge a recurring invoice payment for a subscription plan."""\n'
            "    return {'customer': customer_id, 'cents': cents}\n"
        )
    with open(os.path.join(ws, "src", "checkout_guard.py"), "w", encoding="utf-8") as f:
        f.write(
            '"""Authorized billing checkout bridge: verifies session cookie before charging invoice."""\n'
            "from src.auth import issue_session_cookie, verify_password\n"
            "from src.billing import charge_subscription\n\n"
            "def authenticated_checkout(user_id: str, password: str, cents: int) -> dict:\n"
            '    """Bridge authentication session verification with subscription invoice payment."""\n'
            "    verify_password(password, 'ok')\n"
            "    issue_session_cookie(user_id)\n"
            "    return charge_subscription(user_id, cents)\n"
        )
    with open(os.path.join(ws, "docs", "architecture.md"), "w", encoding="utf-8") as f:
        f.write(
            "# Architecture Overview\n\n"
            "## Authentication Flow\n"
            "Users sign in with password verification and receive a signed session cookie.\n\n"
            "## Billing Flow\n"
            "Invoices and recurring subscriptions are processed via authenticated checkout.\n"
        )


class SemanticUnitTestCase(unittest.TestCase):
    def test_structural_indexing_vector_geometry_and_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            _seed_sample_workspace(ws)
            stats = index_workspace(ws, force=True)
            self.assertEqual(stats["files"], 4)
            self.assertGreaterEqual(stats["nodes"], 10)
            self.assertGreater(stats["edges"], 0)

            # Incremental reindex should skip unchanged files
            stats2 = index_workspace(ws, force=False)
            self.assertEqual(stats2["reindexedFiles"], 0)

            # Conceptual map returns clusters with representative IDs
            m = semantic_map(ws, clusters=3)
            self.assertGreaterEqual(len(m["clusters"]), 2)

            # Hybrid search finds auth function & billing function
            auth_res = semantic_search(ws, "verify login password scrypt", kind="function", limit=5)
            self.assertEqual(auth_res["hits"][0]["name"], "verify_password")
            auth_id = auth_res["hits"][0]["id"]

            bill_res = semantic_search(ws, "charge recurring invoice subscription", kind="function", limit=5)
            self.assertEqual(bill_res["hits"][0]["name"], "charge_subscription")
            bill_id = bill_res["hits"][0]["id"]

            # Geometric bridge(auth, billing) surfaces authenticated_checkout!
            bridged = semantic_navigate(ws, "bridge", node_id=auth_id, target_id=bill_id, limit=5)
            bridge_names = [h["name"] for h in bridged["hits"]]
            self.assertIn("authenticated_checkout", bridge_names)

            # Graph traversal finds incoming caller of charge_subscription
            graph = semantic_navigate(ws, "graph", node_id=bill_id)
            caller_names = [h["name"] for h in graph["incoming"]]
            self.assertIn("authenticated_checkout", caller_names)

            # Rocchio vector steering: toward auth, away from billing
            steered = semantic_navigate(ws, "steer", toward=[auth_id], away=[bill_id], limit=5)
            self.assertTrue(len(steered["hits"]) > 0)
            self.assertNotIn(bill_id, [h["id"] for h in steered["hits"]])

            # Progressive zoom: signature -> skeleton -> full with line numbers
            exp_sig = semantic_expand(ws, [auth_id], level="signature")
            self.assertIn("def verify_password", exp_sig["nodes"][0]["text"])
            exp_full = semantic_expand(ws, [auth_id], level="full")
            self.assertIn("L3:", exp_full["nodes"][0]["text"])

            # Semantic compaction archives turns linked to exact symbol IDs + builds Working Set
            comp = semantic_compact_conversation(
                "sess-sem-1",
                ws,
                [
                    {"role": "user", "content": f"Inspect {auth_id} and src/auth.py for cookie signing"},
                    {"role": "assistant", "content": f"Checked {auth_id} (verify_password) and {bill_id}."},
                ],
                tokens_before=42000,
            )
            self.assertEqual(comp["seq"], 1)
            self.assertEqual(comp["archivedTurns"], 1)
            self.assertIn(auth_id, comp["summary"])
            self.assertIn("Semantic Working Set", comp["summary"])

            # Recall returns archived turn with linked code symbol anchors
            rec = semantic_recall("sess-sem-1", ws, query="cookie signing password")
            self.assertEqual(len(rec["turns"]), 1)
            linked_ids = {s["id"] for s in rec["turns"][0]["linkedSymbols"]}
            self.assertIn(auth_id, linked_ids)

    def test_semantic_mode_and_executor_flags(self) -> None:
        mode = get_mode("semantic")
        self.assertIsNotNone(mode)
        assert mode is not None
        self.assertEqual(set(mode["toolsOff"]), {"read", "grep", "find", "ls"})
        excluded = effective_excluded_tools({"mode": "semantic"})
        self.assertEqual(set(excluded), {"read", "grep", "find", "ls"})

        opts = {
            "semanticToolsEnabled": True,
            "semanticCompactEnabled": True,
            "excludeTools": excluded,
        }
        args = _pi_args(opts, "/tmp/s-sem", host=True)
        self.assertTrue(any(a.endswith("semantic.mjs") for a in args))
        mods = set(args[args.index("--tools") + 1].split(","))
        self.assertTrue({"+semantic_map", "+semantic_search", "+semantic_navigate", "+semantic_expand", "+semantic_recall"} <= mods)
        self.assertNotIn("+read", mods)
        env = _pi_env(opts)
        self.assertEqual(env.get("PYTHAGORAS_SEMANTIC_TOOLS"), "1")
        self.assertEqual(env.get("PYTHAGORAS_SEMANTIC_COMPACT"), "1")


class SemanticApiTestCase(unittest.TestCase):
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

    def _req(self, method: str, path: str, body: object = None, headers: dict[str, str] | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if "X-Pythagoras-Internal" not in hdrs:
            hdrs["Cookie"] = self.cookie
            hdrs.setdefault("Origin", f"http://127.0.0.1:{self.port}")
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_config_routes_and_internal_agent_flow(self) -> None:
        try:
            st, cfg = self._req(
                "PUT",
                "/api/semantic/config",
                {"embedBaseUrl": "", "localDim": 256, "semanticCompactionAllModes": True},
            )
            self.assertEqual(st, 200)
            self.assertTrue(cfg["semanticCompactionAllModes"])

            ws = os.path.join(app_mod.WORKSPACE_ROOT, "semantic-test-ws")
            _seed_sample_workspace(ws)
            st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Semantic Lab", "mode": "semantic"})
            self.assertEqual(st, 200)
            sid = sess["id"]

            ih = {"X-Pythagoras-Internal": INTERNAL_TOKEN}
            st, m = self._req("POST", "/api/internal/semantic", {"sessionId": sid, "action": "map", "clusters": 3}, headers=ih)
            self.assertEqual(st, 200)
            self.assertGreater(len(m["clusters"]), 0)

            st, sr = self._req(
                "POST",
                "/api/internal/semantic",
                {"sessionId": sid, "action": "search", "query": "authenticated checkout bridge"},
                headers=ih,
            )
            self.assertEqual(st, 200)
            top_id = sr["hits"][0]["id"]

            st, exp = self._req(
                "POST",
                "/api/internal/semantic",
                {"sessionId": sid, "action": "expand", "nodeIds": [top_id], "level": "skeleton"},
                headers=ih,
            )
            self.assertEqual(st, 200)
            self.assertEqual(exp["nodes"][0]["id"], top_id)

            st, comp = self._req(
                "POST",
                "/api/internal/semantic",
                {
                    "sessionId": sid,
                    "action": "compact",
                    "messages": [{"role": "user", "content": f"Review {top_id}"}],
                    "tokensBefore": 12000,
                },
                headers=ih,
            )
            self.assertEqual(st, 200)
            self.assertEqual(comp["archivedTurns"], 1)

            st, comps = self._req("GET", f"/api/semantic/compactions?sessionId={sid}")
            self.assertEqual(st, 200)
            self.assertEqual(len(comps["compactions"]), 1)

            self._req("DELETE", f"/api/sessions/{sid}")
        finally:
            save_semantic_config({"embedBaseUrl": "", "embedApiKey": "", "semanticCompactionAllModes": False})


if __name__ == "__main__":
    unittest.main()
