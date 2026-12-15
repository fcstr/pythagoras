"""Unit and HTTP API tests for Child Chats & Swarm Subagents."""

from __future__ import annotations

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
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.child_chats import ChildChatError, create_child_chat, parse_model_spec  # noqa: E402
from pythagoras.db import create_session, get_session, list_child_sessions  # noqa: E402
from pythagoras.executors import _pi_args  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.session_manager import SESSION_ROOT, sessions  # noqa: E402
from pythagoras.subagents import subagents  # noqa: E402


class SubagentsUnitTestCase(unittest.TestCase):
    def test_parse_model_spec_and_executor_args(self) -> None:
        self.assertIsNone(parse_model_spec("auto"))
        self.assertIsNone(parse_model_spec(""))
        self.assertEqual(parse_model_spec("google/gemini-2.5-flash"), ("google", "gemini-2.5-flash"))
        with self.assertRaises(ChildChatError):
            parse_model_spec("no-slash-model")

        top_args = _pi_args({"subagentEnabled": True}, "/tmp/s-top", host=True)
        self.assertIn("-e", top_args)
        self.assertTrue(any(a.endswith("subagent.mjs") for a in top_args))

        child_args = _pi_args({"subagentEnabled": False}, "/tmp/s-child", host=True)
        self.assertFalse(any(a.endswith("subagent.mjs") for a in child_args))

    def test_child_chat_invariants(self) -> None:
        hb_id = "hb-parent-01"
        create_session({
            "id": hb_id,
            "title": "Heartbeat",
            "workspace": os.environ["AGENT_HOME"],
            "executor": "host",
            "kind": "heartbeat",
        })
        with self.assertRaises(ChildChatError):
            create_child_chat(parent_id=hb_id, title="Illegal heartbeat child")


class SubagentsApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.makedirs(app_mod.WORKSPACE_ROOT, exist_ok=True)
        cls.app = app_mod.build_app()
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        subagents.set_config({
            "enabled": True,
            "mode": "background",
            "maxParallel": 3,
            "keepChats": True,
            "model": "auto",
        })

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", errors="replace")
        conn.close()
        try:
            return resp.status, json.loads(data) if data else {}
        except ValueError:
            return resp.status, data

    def _auth(self) -> dict[str, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps({"password": os.environ.get("PORTAL_PASSWORD", "test-secret-pass")}).encode()
        conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        cookie = (resp.getheader("Set-Cookie") or "").split(";", 1)[0]
        resp.read()
        conn.close()
        return {"Cookie": cookie} if cookie else {}

    def test_config_validation_and_persistence(self) -> None:
        auth = self._auth()
        status, data = self._request("GET", "/api/subagents/config", headers=auth)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["config"]["maxParallel"], 3)

        status, _ = self._request("PUT", "/api/subagents/config", {"maxParallel": 0}, headers=auth)
        self.assertEqual(status, 400)
        status, _ = self._request("PUT", "/api/subagents/config", {"maxParallel": True}, headers=auth)
        self.assertEqual(status, 400)
        status, _ = self._request("PUT", "/api/subagents/config", {"mode": "turbo"}, headers=auth)
        self.assertEqual(status, 400)
        status, _ = self._request("PUT", "/api/subagents/config", {"model": "invalid"}, headers=auth)
        self.assertEqual(status, 400)

        status, updated = self._request(
            "PUT",
            "/api/subagents/config",
            {"mode": "interrupt", "maxParallel": 5, "model": "google/gemini-2.5-flash"},
            headers=auth,
        )
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["config"]["mode"], "interrupt")
        self.assertEqual(updated["config"]["maxParallel"], 5)
        self.assertEqual(updated["config"]["model"], "google/gemini-2.5-flash")

    def test_blocking_subagent_specialist_delegation_continue_and_no_grandchildren(self) -> None:
        auth = self._auth()
        internal = {"X-Pythagoras-Internal": INTERNAL_TOKEN}

        # Create specialist agent & project + parent session.
        status, reviewer = self._request("POST", "/api/agents", {"name": "CodeReviewer"}, headers=auth)
        self.assertEqual(status, 200, reviewer)
        status, proj = self._request("POST", "/api/projects", {"name": "SwarmApp"}, headers=auth)
        self.assertEqual(status, 200, proj)
        status, parent = self._request(
            "POST", "/api/sessions", {"workspace": proj["path"], "title": "Orchestrator"}, headers=auth
        )
        self.assertEqual(status, 200, parent)
        pid = parent["id"]

        # Reject unauthorized internal callback.
        status, _ = self._request("POST", "/api/internal/subagents/run", {"parentId": pid, "task": "hi"})
        self.assertEqual(status, 401)

        # Agent discovery via internal manage endpoint.
        status, discovered = self._request(
            "POST",
            "/api/internal/subagents/manage",
            {"parentId": pid, "action": "agents"},
            headers=internal,
        )
        self.assertEqual(status, 200, discovered)
        self.assertTrue(any(a["id"] == reviewer["id"] for a in discovered["agents"]))

        # Run blocking subagent delegated to specialist agent inside parent's project workspace.
        calls: list[tuple[str, str]] = []

        def fake_ask(sid: str, msg: str, timeout_ms: int = 0) -> str:
            calls.append((sid, msg))
            return f"Reviewed: {msg}"

        with mock.patch.object(sessions, "ask", side_effect=fake_ask):
            status, run1 = self._request(
                "POST",
                "/api/internal/subagents/run",
                {
                    "parentId": pid,
                    "title": "Security audit",
                    "agentId": reviewer["id"],
                    "task": "Audit auth.py",
                    "background": False,
                },
                headers=internal,
            )
            self.assertEqual(status, 200, run1)
            self.assertEqual(run1["status"], "done")
            self.assertEqual(run1["answer"], "Reviewed: Audit auth.py")
            cid = run1["id"]

            child_row = get_session(cid)
            self.assertIsNotNone(child_row)
            assert child_row is not None
            self.assertEqual(child_row["parent_id"], pid)
            self.assertEqual(child_row["workspace"], proj["path"])
            self.assertEqual(child_row["agent_id"], reviewer["id"])

            # Continue the same child chat by passing its ID!
            status, run2 = self._request(
                "POST",
                "/api/internal/subagents/run",
                {
                    "parentId": pid,
                    "id": cid,
                    "task": "Check CSRF too",
                    "background": False,
                },
                headers=internal,
            )
            self.assertEqual(status, 200, run2)
            self.assertEqual(run2["id"], cid)
            self.assertEqual(run2["answer"], "Reviewed: Check CSRF too")
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][0], cid)
            self.assertEqual(calls[1][0], cid)

            # Grandchildren are strictly forbidden!
            status, err = self._request(
                "POST",
                "/api/internal/subagents/run",
                {"parentId": cid, "task": "Nested child", "background": False},
                headers=internal,
            )
            self.assertEqual(status, 400, err)

        # Cascade delete removes child DB row and session directory.
        cdir = os.path.join(SESSION_ROOT, cid)
        os.makedirs(cdir, exist_ok=True)
        with open(os.path.join(cdir, "conv.jsonl"), "w", encoding="utf-8") as f:
            f.write("{}\n")

        status, _ = self._request("DELETE", f"/api/sessions/{pid}", headers=auth)
        self.assertEqual(status, 200)
        self.assertIsNone(get_session(pid))
        self.assertIsNone(get_session(cid))
        self.assertEqual(list_child_sessions(pid), [])
        self.assertFalse(os.path.exists(cdir))

        self._request("DELETE", "/api/projects/swarmapp", headers=auth)
        self._request("DELETE", f"/api/agents/{reviewer['id']}?deleteFolder=1", headers=auth)

    def test_parallel_swarm_queue_steering_stop_and_parent_callback(self) -> None:
        auth = self._auth()
        self._request("PUT", "/api/subagents/config", {"maxParallel": 2, "mode": "background"}, headers=auth)

        status, parent = self._request("POST", "/api/sessions", {"title": "Swarm Parent"}, headers=auth)
        self.assertEqual(status, 200, parent)
        pid = parent["id"]

        gate = threading.Event()
        started_ids: list[str] = []
        started_lock = threading.Lock()
        parent_callbacks: list[tuple[str, str, dict | None]] = []
        steered_msgs: list[tuple[str, str, dict | None]] = []

        def fake_ask(sid: str, msg: str, timeout_ms: int = 0) -> str:
            with started_lock:
                started_ids.append(sid)
            gate.wait(timeout=5)
            return f"Done: {msg}"

        def fake_prompt(sid: str, msg: str, options=None) -> None:
            if sid == pid:
                parent_callbacks.append((sid, msg, options))
            else:
                steered_msgs.append((sid, msg, options))

        with mock.patch.object(sessions, "ask", side_effect=fake_ask), mock.patch.object(
            sessions, "prompt", side_effect=fake_prompt
        ):
            # Fan out 3 workers with maxParallel=2 -> 2 running, 1 queued!
            s1, w1 = self._request(
                "POST", f"/api/sessions/{pid}/subagents", {"title": "W1", "task": "Task 1", "background": True}, headers=auth
            )
            s2, w2 = self._request(
                "POST", f"/api/sessions/{pid}/subagents", {"title": "W2", "task": "Task 2", "background": True}, headers=auth
            )
            s3, w3 = self._request(
                "POST", f"/api/sessions/{pid}/subagents", {"title": "W3", "task": "Task 3", "background": True}, headers=auth
            )
            self.assertEqual((s1, s2, s3), (200, 200, 200))

            # Wait until 2 workers have entered fake_ask.
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with started_lock:
                    if len(started_ids) >= 2:
                        break
                time.sleep(0.01)

            status, listed = self._request("GET", f"/api/sessions/{pid}/subagents", headers=auth)
            self.assertEqual(status, 200, listed)
            self.assertEqual(listed["pool"]["running"], 2)
            self.assertEqual(listed["pool"]["queued"], 1)
            by_id = {item["id"]: item for item in listed["subagents"]}
            self.assertEqual(by_id[w3["id"]]["status"], "queued")

            # Steer running worker W1 mid-flight!
            status, steered = self._request(
                "POST",
                f"/api/sessions/{pid}/subagents/{w1['id']}/message",
                {"message": "Focus on edge cases"},
                headers=auth,
            )
            self.assertEqual(status, 200, steered)
            self.assertTrue(steered.get("steered"))
            self.assertEqual(
                steered_msgs,
                [(w1["id"], "Focus on edge cases", {"streamingBehavior": "steer"})],
            )

            # Stop queued worker W3 before it ever starts!
            status, stopped = self._request(
                "POST",
                f"/api/sessions/{pid}/subagents/{w3['id']}/stop",
                {},
                headers=auth,
            )
            self.assertEqual(status, 200, stopped)
            self.assertEqual(stopped["status"], "stopped")

            # Release W1 and W2 and wait for parent callbacks!
            gate.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if len(parent_callbacks) >= 2 and subagents.pool_stats()["running"] == 0:
                    break
                time.sleep(0.02)

            self.assertEqual(subagents.pool_stats()["running"], 0)
            self.assertEqual(subagents.pool_stats()["queued"], 0)
            # W3 was cancelled while queued so it never entered fake_ask.
            self.assertNotIn(w3["id"], started_ids)
            # Parent received structured <subagent-result> messages queued as followUp!
            joined = "\n".join(msg for _, msg, _ in parent_callbacks)
            self.assertIn("<subagent-result", joined)
            self.assertIn("Done: Task 1", joined)
            self.assertIn("Done: Task 2", joined)
            for _, _, opts in parent_callbacks:
                self.assertEqual(opts, {"streamingBehavior": "followUp"})

        # Internal subagents action="models" returns provider/modelId entries for swarm delegation.
        class _ModelClient:
            def get_models(self):
                return [
                    {"provider": "google-ai-ultra", "id": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen", "contextWindow": 1000000, "reasoning": True},
                    {"provider": "llama-server=http://10.0.0.157:8080", "id": "qwen4-35b", "name": "qwen4-35b"},
                ]

        with mock.patch("pythagoras.api_subagents.sessions.client", return_value=_ModelClient()):
            status, mdata = self._request(
                "POST",
                "/api/internal/subagents/manage",
                {"parentId": pid, "action": "models"},
                headers={"X-Pythagoras-Internal": INTERNAL_TOKEN},
            )
            self.assertEqual(status, 200)
            specs = [m["spec"] for m in mdata["models"]]
            self.assertIn("google-ai-ultra/gemini-4-hydrogen", specs)
            self.assertIn("llama-server=http://10.0.0.157:8080/qwen4-35b", specs)

        self._request("DELETE", f"/api/sessions/{pid}", headers=auth)


if __name__ == "__main__":
    unittest.main()
