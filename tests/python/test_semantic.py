"""Unit, HTTP API, and real Node.js `semantic.mjs` integration tests for the
Experimental Semantic Context Framework:
- AST / nested decorated routes / TS / Markdown structural parsing
- Sensitive file exclusion (.env, *.pem, *.key, auth.json)
- Line-independent stable Node IDs & cross-file edge preservation on incremental reindex
- Vector-space reasoning primitives (`map` + 2D PCA projection, `search`, `near`, `bridge`, `steer`, `graph`)
- Progressive zoom (`signature`, `skeleton`, `full` + `startLine` verbatim disk pagination)
- Remote `/v1/embeddings` mock server + `/api/semantic/test-embed` + `memory_turn` re-embedding on dim change
- Semantic Conversation Compaction & Memory Recall (untruncated anchors + real JS `Set` `fileOps` via `semantic.mjs`)
- Built-in `semantic` Chat Mode + opt-in per-chat Semantic tool switches (`tools_on` / `tools_off`)
- Executor CLI flags & env propagation (`PYTHAGORAS_SEMANTIC_TOOL_LIST`, `PYTHAGORAS_SEMANTIC_COMPACT`)
"""

from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.chat_modes import (  # noqa: E402
    effective_excluded_tools,
    enabled_opt_in_tools,
    get_mode,
    session_tools_view,
)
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
    test_embed_connection,
)

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_SEMANTIC_EXT_PATH = os.path.join(_REPO_ROOT, "pythagoras", "pi_extensions", "semantic.mjs")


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
    with open(os.path.join(ws, "src", "routes.py"), "w", encoding="utf-8") as f:
        f.write(
            '"""HTTP API route registration."""\n\n'
            "def register_routes(app):\n"
            '    """Attach health and checkout endpoints."""\n'
            "    @app.get('/api/health')\n"
            "    def health_check(_req):\n"
            '        """Return service readiness."""\n'
            "        return {'ok': True}\n"
        )
    with open(os.path.join(ws, "docs", "architecture.md"), "w", encoding="utf-8") as f:
        f.write(
            "# Architecture Overview\n\n"
            "## Authentication Flow\n"
            "Users sign in with password verification and receive a signed session cookie.\n\n"
            "## Billing Flow\n"
            "Invoices and recurring subscriptions are processed via authenticated checkout.\n"
        )
    # Sensitive files that MUST be ignored by the semantic indexer
    with open(os.path.join(ws, ".env"), "w", encoding="utf-8") as f:
        f.write("SECRET_API_KEY=super-secret-env-token\n")
    with open(os.path.join(ws, "src", "private.key"), "w", encoding="utf-8") as f:
        f.write("-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n")
    with open(os.path.join(ws, "auth.json"), "w", encoding="utf-8") as f:
        f.write('{"openai": {"key": "sk-secret"}}\n')


class _MockEmbedHandler(BaseHTTPRequestHandler):
    dim = 16

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.endswith("/embeddings"):
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        inputs = body.get("input") or []
        data = []
        for idx, text in enumerate(inputs):
            vec = [0.0] * self.dim
            for ch in str(text).lower():
                vec[ord(ch) % self.dim] += 1.0
            vec[0] += 0.1
            data.append({"object": "embedding", "index": idx, "embedding": vec})
        out = json.dumps({"object": "list", "data": data, "model": body.get("model", "mock-embed")}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class SemanticUnitTestCase(unittest.TestCase):
    def tearDown(self) -> None:
        save_semantic_config({"embedBaseUrl": "", "embedApiKey": "", "localDim": 256, "semanticCompactionAllModes": False})

    def test_structural_indexing_vector_geometry_and_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            _seed_sample_workspace(ws)
            stats = index_workspace(ws, force=True)
            # 5 valid source/doc files (.env, private.key, auth.json must be skipped!)
            self.assertEqual(stats["files"], 5)
            self.assertGreaterEqual(stats["nodes"], 12)
            self.assertGreater(stats["edges"], 0)

            # Sensitive files must not appear in search results
            sec_res = semantic_search(ws, "super-secret-env-token", limit=5)
            self.assertFalse(any(h["filePath"] in (".env", "src/private.key", "auth.json") for h in sec_res["hits"]))

            # Nested decorated Python route handler must be indexed as a symbol
            route_res = semantic_search(ws, "health_check service readiness", kind="function", limit=5)
            self.assertTrue(any("health_check" in h["name"] for h in route_res["hits"]))

            # Incremental reindex should skip unchanged files
            stats2 = index_workspace(ws, force=False)
            self.assertEqual(stats2["reindexedFiles"], 0)

            # Conceptual map returns clusters + 2D PCA points + graph edges
            m = semantic_map(ws, clusters=3)
            self.assertGreaterEqual(len(m["clusters"]), 2)
            self.assertGreater(len(m["points"]), 0)
            for pt in m["points"]:
                self.assertGreaterEqual(pt["x"], -1.0)
                self.assertLessEqual(pt["x"], 1.0)
                self.assertGreaterEqual(pt["y"], -1.0)
                self.assertLessEqual(pt["y"], 1.0)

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

            # Semantic compaction archives turns linked to exact symbol IDs even past 2000 chars
            long_padding = "x " * 1200
            comp = semantic_compact_conversation(
                "sess-sem-1",
                ws,
                [
                    {"role": "user", "content": f"Inspect src/auth.py for cookie signing. {long_padding} {auth_id}"},
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "toolCall", "name": "semantic_expand", "arguments": {"nodeIds": [bill_id]}},
                            {"type": "text", "text": f"Checked {auth_id} (verify_password) and {bill_id}."},
                        ],
                    },
                ],
                file_ops={"read": ["src/billing.py"]},
                tokens_before=42000,
            )
            self.assertEqual(comp["seq"], 1)
            self.assertEqual(comp["archivedTurns"], 1)
            self.assertIn(auth_id, comp["summary"])
            self.assertIn(bill_id, comp["summary"])
            self.assertIn("Semantic Working Set", comp["summary"])

            # Recall returns archived turn with linked code symbol anchors
            rec = semantic_recall("sess-sem-1", ws, query="cookie signing password")
            self.assertEqual(len(rec["turns"]), 1)
            linked_ids = {s["id"] for s in rec["turns"][0]["linkedSymbols"]}
            self.assertIn(auth_id, linked_ids)
            self.assertIn(bill_id, linked_ids)

    def test_stable_node_ids_and_cross_file_edges_survive_edits(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            _seed_sample_workspace(ws)
            index_workspace(ws, force=True)

            auth_id_before = semantic_search(ws, "verify_password", kind="function", limit=3)["hits"][0]["id"]
            graph_before = semantic_navigate(ws, "graph", node_id=auth_id_before)
            self.assertIn("authenticated_checkout", [h["name"] for h in graph_before["incoming"]])

            # Create a compaction referencing auth_id_before
            semantic_compact_conversation(
                "sess-stable",
                ws,
                [{"role": "user", "content": f"Working on {auth_id_before}"}],
            )

            # Edit src/auth.py by prepending 8 comment lines (shifts every line number!)
            auth_path = os.path.join(ws, "src", "auth.py")
            with open(auth_path, "r", encoding="utf-8") as fh:
                orig = fh.read()
            with open(auth_path, "w", encoding="utf-8") as fh:
                fh.write("# shifted line\n" * 8 + orig)

            # Incremental reindex (only src/auth.py changed — checkout_guard.py untouched!)
            st = index_workspace(ws, force=False)
            self.assertEqual(st["reindexedFiles"], 1)

            # Node ID MUST stay identical despite line shift
            auth_id_after = semantic_search(ws, "verify_password", kind="function", limit=3)["hits"][0]["id"]
            self.assertEqual(auth_id_before, auth_id_after)

            # Cross-file incoming edge from untouched checkout_guard.py MUST still exist!
            graph_after = semantic_navigate(ws, "graph", node_id=auth_id_after)
            self.assertIn("authenticated_checkout", [h["name"] for h in graph_after["incoming"]])

            # Compaction touched_in_turn edge MUST also survive!
            rec = semantic_recall("sess-stable", ws)
            self.assertIn(auth_id_after, {s["id"] for s in rec["turns"][0]["linkedSymbols"]})

    def test_expand_pagination_reads_verbatim_large_file(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            big_path = os.path.join(ws, "big.py")
            with open(big_path, "w", encoding="utf-8") as fh:
                for i in range(1, 321):
                    fh.write(f"VAL_{i} = {i}\n")
            index_workspace(ws, force=True)
            mod = semantic_search(ws, "big.py", kind="module", limit=3)["hits"][0]

            page1 = semantic_expand(ws, [mod["id"]], level="full", max_lines=100)["nodes"][0]
            self.assertEqual(page1["shownRange"], [1, 100])
            self.assertTrue(page1["hasMore"])
            self.assertEqual(page1["nextStartLine"], 101)
            self.assertIn("L1: VAL_1 = 1", page1["text"])

            # Page beyond line 200 (would have been truncated in stored content!)
            page3 = semantic_expand(ws, [mod["id"]], level="full", start_line=250, max_lines=100)["nodes"][0]
            self.assertEqual(page3["shownRange"], [250, 320])
            self.assertFalse(page3["hasMore"])
            self.assertIn("L320: VAL_320 = 320", page3["text"])

    def test_remote_embeddings_test_and_dimension_change_reembeds_memory(self) -> None:
        srv = HTTPServer(("127.0.0.1", 0), _MockEmbedHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # Local test-embed probe
            local_probe = test_embed_connection({"embedBaseUrl": "", "localDim": 128})
            self.assertTrue(local_probe["ok"])
            self.assertEqual(local_probe["mode"], "local")
            self.assertEqual(local_probe["dim"], 128)

            # Remote mock test-embed probe
            remote_probe = test_embed_connection({
                "embedBaseUrl": f"http://127.0.0.1:{port}",
                "embedModel": "mock-embed",
            })
            self.assertTrue(remote_probe["ok"])
            self.assertEqual(remote_probe["mode"], "remote")
            self.assertEqual(remote_probe["dim"], 16)

            with tempfile.TemporaryDirectory() as ws:
                _seed_sample_workspace(ws)
                # 1. Index with local 256d and create a memory_turn node (also 256d)
                index_workspace(ws, force=True)
                semantic_compact_conversation(
                    "sess-dim-shift",
                    ws,
                    [{"role": "user", "content": "Review authentication cookies and billing"}],
                )
                # 2. Switch to remote 16d embeddings and reindex — memory_turn MUST re-embed to 16d too!
                save_semantic_config({
                    "embedBaseUrl": f"http://127.0.0.1:{port}",
                    "embedModel": "mock-embed",
                })
                st = index_workspace(ws, force=False)
                self.assertEqual(st["embedDim"], 16)
                self.assertEqual(st["embedProvider"], "remote:mock-embed")

                # Map + search + recall including memory must all succeed without IndexError
                m = semantic_map(ws, session_id="sess-dim-shift", clusters=3, include_memory=True)
                self.assertTrue(any(p["kind"] == "memory_turn" for p in m["points"]))
                sr = semantic_search(ws, "authentication cookies", session_id="sess-dim-shift", include_memory=True)
                self.assertGreater(len(sr["hits"]), 0)
                rec = semantic_recall("sess-dim-shift", ws, query="authentication cookies")
                self.assertEqual(len(rec["turns"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_semantic_mode_opt_in_tools_and_executor_flags(self) -> None:
        mode = get_mode("semantic")
        self.assertIsNotNone(mode)
        assert mode is not None
        self.assertEqual(set(mode["toolsOff"]), {"read", "grep", "find", "ls"})
        excluded = effective_excluded_tools({"mode": "semantic"})
        self.assertEqual(set(excluded), {"read", "grep", "find", "ls"})

        # In standard mode, opt-in semantic tools are OFF by default
        std_view = session_tools_view({"mode": "standard"})
        std_sem = {t["name"]: t["enabled"] for t in std_view["tools"] if t["group"] == "Semantic"}
        self.assertTrue(all(v is False for v in std_sem.values()))
        self.assertEqual(enabled_opt_in_tools({"mode": "standard"}, semantic_compaction_all_modes=False), [])

        # Explicitly turning on semantic_search in standard mode enables ONLY semantic_search
        one_on = enabled_opt_in_tools(
            {"mode": "standard", "tools_on": "semantic_search"},
            semantic_compaction_all_modes=False,
        )
        self.assertEqual(one_on, ["semantic_search"])

        opts_one = {
            "semanticTools": one_on,
            "semanticToolsEnabled": True,
            "semanticCompactEnabled": False,
            "excludeTools": [],
        }
        args_one = _pi_args(opts_one, "/tmp/s-one", host=True)
        mods_one = set(args_one[args_one.index("--tools") + 1].split(","))
        self.assertIn("+semantic_search", mods_one)
        self.assertNotIn("+semantic_map", mods_one)
        env_one = _pi_env(opts_one)
        self.assertEqual(env_one.get("PYTHAGORAS_SEMANTIC_TOOL_LIST"), "semantic_search")

        # Full semantic mode enables all 5 semantic tools and excludes raw file readers
        opts = {
            "semanticTools": enabled_opt_in_tools({"mode": "semantic"}, semantic_compaction_all_modes=False),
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

    def test_config_routes_opt_in_toggles_and_internal_agent_flow(self) -> None:
        try:
            st, probe = self._req("POST", "/api/semantic/test-embed", {"embedBaseUrl": "", "localDim": 256})
            self.assertEqual(st, 200)
            self.assertTrue(probe["ok"])
            self.assertEqual(probe["dim"], 256)

            st, cfg = self._req(
                "PUT",
                "/api/semantic/config",
                {"embedBaseUrl": "", "localDim": 256, "semanticCompactionAllModes": False},
            )
            self.assertEqual(st, 200)
            self.assertFalse(cfg["semanticCompactionAllModes"])

            ws = os.path.join(app_mod.WORKSPACE_ROOT, "semantic-test-ws")
            _seed_sample_workspace(ws)

            # Standard mode session: toggle semantic_search ON, verify tools_on persists
            st, std_sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Std + Semantic", "mode": "standard"})
            self.assertEqual(st, 200)
            std_sid = std_sess["id"]
            st, tv0 = self._req("GET", f"/api/sessions/{std_sid}/tools")
            self.assertEqual(st, 200)
            sem0 = {t["name"]: t["enabled"] for t in tv0["tools"] if t["group"] == "Semantic"}
            self.assertFalse(sem0["semantic_search"])

            st, tv1 = self._req("PUT", f"/api/sessions/{std_sid}/tools", {"tool": "semantic_search", "enabled": True})
            self.assertEqual(st, 200)
            sem1 = {t["name"]: t["enabled"] for t in tv1["tools"] if t["group"] == "Semantic"}
            self.assertTrue(sem1["semantic_search"])
            self.assertFalse(sem1["semantic_map"])
            self.assertIn("semantic_search", tv1["toolsOn"])

            st, tv2 = self._req("PUT", f"/api/sessions/{std_sid}/tools", {"tool": "semantic_search", "enabled": False})
            self.assertEqual(st, 200)
            sem2 = {t["name"]: t["enabled"] for t in tv2["tools"] if t["group"] == "Semantic"}
            self.assertFalse(sem2["semantic_search"])
            self._req("DELETE", f"/api/sessions/{std_sid}")

            # Semantic mode session + full internal + portal API flow
            st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Semantic Lab", "mode": "semantic"})
            self.assertEqual(st, 200)
            sid = sess["id"]

            ih = {"X-Pythagoras-Internal": INTERNAL_TOKEN}
            st, m = self._req("POST", "/api/internal/semantic", {"sessionId": sid, "action": "map", "clusters": 3}, headers=ih)
            self.assertEqual(st, 200)
            self.assertGreater(len(m["clusters"]), 0)
            # Internal agent map omits 2D plot points to save context/JSONL size
            self.assertEqual(m.get("points"), [])

            # Portal map includes 2D PCA points
            st, pm = self._req("POST", "/api/semantic/map", {"workspace": ws, "sessionId": sid, "clusters": 3})
            self.assertEqual(st, 200)
            self.assertGreater(len(pm.get("points") or []), 0)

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
            self.assertIsInstance(comps["compactions"][0]["workingSet"], list)

            st, rec = self._req("POST", "/api/semantic/recall", {"workspace": ws, "sessionId": sid, "query": "Review"})
            self.assertEqual(st, 200)
            self.assertEqual(len(rec["turns"]), 1)

            self._req("DELETE", f"/api/sessions/{sid}")
        finally:
            save_semantic_config({"embedBaseUrl": "", "embedApiKey": "", "semanticCompactionAllModes": False})

    def test_real_node_semantic_extension_tools_and_set_fileops_compaction(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not installed")

        ws = os.path.join(app_mod.WORKSPACE_ROOT, "semantic-ext-e2e-ws")
        _seed_sample_workspace(ws)
        st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Ext E2E", "mode": "semantic"})
        self.assertEqual(st, 200)
        sid = sess["id"]

        driver = r"""
import { pathToFileURL } from "node:url";
const extPath = process.env.TEST_EXT_PATH;
const mod = await import(pathToFileURL(extPath).href);
const tools = new Map();
const hooks = new Map();
const pi = {
  registerTool(t) { tools.set(t.name, t); },
  on(ev, fn) { hooks.set(ev, fn); },
};
mod.default(pi);
const registered = Array.from(tools.keys()).sort();
const mapRes = await tools.get("semantic_map").execute("c1", { clusters: 3 });
const searchRes = await tools.get("semantic_search").execute("c2", { query: "verify_password", kind: "function" });
const authId = searchRes.details.hits[0].id;
const expRes = await tools.get("semantic_expand").execute("c3", { nodeIds: [authId], level: "full", startLine: 3, maxLines: 20 });
const compactHook = hooks.get("session_before_compact");
const compactRes = await compactHook({
  preparation: {
    messagesToSummarize: [
      { role: "user", content: `Investigate ${authId} and src/billing.py` },
      { role: "assistant", content: [{ type: "text", text: `Checked ${authId} carefully.` }] },
    ],
    turnPrefixMessages: [],
    previousSummary: "",
    fileOps: {
      read: new Set(["src/auth.py"]),
      written: new Set(),
      edited: new Set(["src/checkout_guard.py"]),
    },
    tokensBefore: 18500,
    firstKeptEntryId: "entry-9",
  },
  customInstructions: "Keep auth anchors",
});
const recallRes = await tools.get("semantic_recall").execute("c4", { query: "billing" });
process.stdout.write(JSON.stringify({
  registered,
  mapHasClusters: (mapRes.details.clusters || []).length > 0,
  authId,
  expandHasLine: expRes.content[0].text.includes("L3:"),
  compactSummary: compactRes?.compaction?.summary || "",
  workingSetPaths: (compactRes?.compaction?.details?.workingSet || []).map((w) => w.filePath),
  recallTurns: (recallRes.details.turns || []).length,
}));
"""
        env = dict(os.environ)
        env.update({
            "TEST_EXT_PATH": _SEMANTIC_EXT_PATH,
            "PYTHAGORAS_INTERNAL_URL": f"http://127.0.0.1:{self.port}",
            "PYTHAGORAS_INTERNAL_TOKEN": INTERNAL_TOKEN,
            "PYTHAGORAS_SESSION_ID": sid,
            "PYTHAGORAS_SEMANTIC_TOOLS": "1",
            "PYTHAGORAS_SEMANTIC_COMPACT": "1",
            "PYTHAGORAS_SEMANTIC_TOOL_LIST": "semantic_map,semantic_search,semantic_navigate,semantic_expand,semantic_recall",
        })
        try:
            proc = subprocess.run(
                [node_bin, "--input-type=module", "-e", driver],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}")
            out = json.loads(proc.stdout)
            self.assertEqual(
                out["registered"],
                ["semantic_expand", "semantic_map", "semantic_navigate", "semantic_recall", "semantic_search"],
            )
            self.assertTrue(out["mapHasClusters"])
            self.assertTrue(out["expandHasLine"])
            self.assertIn(out["authId"], out["compactSummary"])
            # Proves JS Set fileOps ("src/checkout_guard.py") was serialized and resolved to its module node!
            self.assertIn("src/checkout_guard.py", out["workingSetPaths"])
            self.assertIn("src/auth.py", out["workingSetPaths"])
            self.assertEqual(out["recallTurns"], 1)
        finally:
            self._req("DELETE", f"/api/sessions/{sid}")


if __name__ == "__main__":
    unittest.main()
