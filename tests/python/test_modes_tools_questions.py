"""Unit and HTTP API tests for Chat Modes, Per-Chat Tool Toggles, QuestionCard,
Chat-History Search, Mid-Run Steering, and Stop-Wait Semantics.
"""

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
from pythagoras.child_chats import create_child_chat  # noqa: E402
from pythagoras.db import append_event, get_session, update_session  # noqa: E402
from pythagoras.executors import _pi_args  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.session_manager import sessions  # noqa: E402
from pythagoras.user_questions import user_questions  # noqa: E402


class ModesToolsQuestionsUnitTestCase(unittest.TestCase):
    def test_executor_args_for_mode_tools_and_extensions(self) -> None:
        args = _pi_args(
            {
                "modeInstructions": "Be concise and read-only.",
                "excludeTools": ["bash", "edit", "write"],
                "askUserEnabled": True,
                "chatHistoryEnabled": True,
                "subagentEnabled": True,
            },
            "/tmp/s-mode",
            host=True,
        )
        self.assertIn("--append-system-prompt", args)
        self.assertIn("Be concise and read-only.", args)
        self.assertIn("--tools", args)
        tools_mod = set(args[args.index("--tools") + 1].split(","))
        self.assertTrue({"+read", "+grep", "+find", "+ls", "+ask_user", "+chat_history", "+subagent", "+subagents"} <= tools_mod)
        self.assertFalse({"+bash", "+edit", "+write"} & tools_mod)
        self.assertIn("--exclude-tools", args)
        self.assertIn("bash,edit,write", args)
        self.assertTrue(any(a.endswith("ask-user.mjs") for a in args))
        self.assertTrue(any(a.endswith("chat-history.mjs") for a in args))
        self.assertTrue(any(a.endswith("subagent.mjs") for a in args))

        # Excluding ask_user / chat_history suppresses loading those extensions too,
        # and excluding grep omits +grep from --tools.
        args2 = _pi_args(
            {
                "excludeTools": ["ask_user", "chat_history", "grep"],
                "askUserEnabled": True,
                "chatHistoryEnabled": True,
            },
            "/tmp/s-excl",
            host=True,
        )
        self.assertFalse(any(a.endswith("ask-user.mjs") for a in args2))
        self.assertFalse(any(a.endswith("chat-history.mjs") for a in args2))
        tools_mod2 = set(args2[args2.index("--tools") + 1].split(","))
        self.assertNotIn("+grep", tools_mod2)
        self.assertNotIn("+ask_user", tools_mod2)
        self.assertTrue({"+read", "+bash", "+edit", "+write", "+find", "+ls"} <= tools_mod2)

    def test_remote_pi_client_forwards_streaming_behavior(self) -> None:
        from pythagoras.runner_client import RemotePiClient

        sent: list[tuple[str, dict | None]] = []

        class _FakeRunner:
            def rpc(self, session_id: str, type_: str, params=None, timeout_ms: int = 30_000):
                sent.append((type_, params))
                return {"success": True}

        client = RemotePiClient(_FakeRunner(), "s-steer")  # type: ignore[arg-type]
        client.prompt("pivot now", {"streamingBehavior": "steer"})
        client.prompt("after this", {"streamingBehavior": "followUp"})
        client.prompt("normal")
        self.assertEqual(
            sent,
            [
                ("prompt", {"message": "pivot now", "streamingBehavior": "steer"}),
                ("prompt", {"message": "after this", "streamingBehavior": "followUp"}),
                ("prompt", {"message": "normal"}),
            ],
        )


class ModesToolsQuestionsApiTestCase(unittest.TestCase):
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

    def test_modes_crud_and_per_chat_tool_switches(self) -> None:
        auth = self._auth()

        status, data = self._request("GET", "/api/modes", headers=auth)
        self.assertEqual(status, 200, data)
        ids = [m["id"] for m in data["modes"]]
        self.assertIn("standard", ids)
        self.assertIn("code", ids)
        self.assertIn("plan", ids)

        # Built-in modes cannot be mutated or deleted.
        status, _ = self._request("PATCH", "/api/modes/plan", {"name": "Hacked"}, headers=auth)
        self.assertEqual(status, 400)
        status, _ = self._request("DELETE", "/api/modes/code", headers=auth)
        self.assertEqual(status, 400)

        # Invalid temperature rejected.
        status, _ = self._request("POST", "/api/modes", {"name": "Hot", "temperature": 3.5}, headers=auth)
        self.assertEqual(status, 400)

        # Create custom mode with temperature & toolsOff.
        status, custom = self._request(
            "POST",
            "/api/modes",
            {
                "name": "Security Reviewer",
                "description": "Strict read-only security audit",
                "instructions": "Look for injection, auth bypass, and symlink bugs.",
                "toolsOff": ["bash", "write"],
                "temperature": 0.2,
            },
            headers=auth,
        )
        self.assertEqual(status, 200, custom)
        mid = custom["id"]
        self.assertEqual(custom["temperature"], 0.2)
        self.assertEqual(custom["toolsOff"], ["bash", "write"])

        # Create session in custom mode.
        status, sess = self._request("POST", "/api/sessions", {"title": "Audit", "mode": mid}, headers=auth)
        self.assertEqual(status, 200, sess)
        sid = sess["id"]
        self.assertEqual(sess["mode"], mid)

        status, tools = self._request("GET", f"/api/sessions/{sid}/tools", headers=auth)
        self.assertEqual(status, 200, tools)
        self.assertEqual(tools["excluded"], ["bash", "write"])

        # Re-enable `bash` and disable `grep` for this single chat.
        status, tools2 = self._request(
            "PUT", f"/api/sessions/{sid}/tools", {"tool": "bash", "enabled": True}, headers=auth
        )
        self.assertEqual(status, 200, tools2)
        self.assertEqual(tools2["excluded"], ["write"])

        status, tools3 = self._request(
            "PUT", f"/api/sessions/{sid}/tools", {"tool": "grep", "enabled": False}, headers=auth
        )
        self.assertEqual(status, 200, tools3)
        self.assertEqual(tools3["excluded"], ["grep", "write"])

        # Child chat inherits mode or can explicitly switch to `plan`.
        child = create_child_chat(parent_id=sid, title="Planner child", mode="plan")
        self.assertEqual(child["mode"], "plan")

        # Deleting the custom mode resets sessions using it back to None/standard.
        status, _ = self._request("DELETE", f"/api/modes/{mid}", headers=auth)
        self.assertEqual(status, 200)
        self.assertIsNone(get_session(sid)["mode"])

        # Switch chat to `plan` mode via PUT /api/sessions/:id/mode.
        status, switched = self._request("PUT", f"/api/sessions/{sid}/mode", {"mode": "plan"}, headers=auth)
        self.assertEqual(status, 200, switched)
        self.assertEqual(switched["mode"], "plan")
        self.assertIn("write", switched["tools"]["excluded"])

        self._request("DELETE", f"/api/sessions/{sid}", headers=auth)

    def test_interactive_question_card_and_abort_cancellation(self) -> None:
        auth = self._auth()
        internal = {"X-Pythagoras-Internal": INTERNAL_TOKEN}

        status, sess = self._request("POST", "/api/sessions", {"title": "Clarify"}, headers=auth)
        self.assertEqual(status, 200, sess)
        sid = sess["id"]

        # Reject unauthorized internal ask.
        status, _ = self._request("POST", "/api/internal/questions/ask", {"sessionId": sid, "question": "Hi?"})
        self.assertEqual(status, 401)

        # 1. Start ask_user call in background thread, answer from browser API.
        result_box: dict = {}

        def ask_thread() -> None:
            st, res = self._request(
                "POST",
                "/api/internal/questions/ask",
                {
                    "sessionId": sid,
                    "question": "Which architecture?",
                    "options": ["Monolith", "Swarm"],
                    "allowCustom": True,
                    "multiple": False,
                },
                headers=internal,
            )
            result_box["status"] = st
            result_box["res"] = res

        t = threading.Thread(target=ask_thread, daemon=True)
        t.start()

        # Poll pending questions until visible.
        qid = None
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            st, pending = self._request("GET", f"/api/sessions/{sid}/user-questions", headers=auth)
            self.assertEqual(st, 200)
            if pending["questions"]:
                qid = pending["questions"][0]["id"]
                break
            time.sleep(0.01)
        self.assertIsNotNone(qid)

        status, ans = self._request(
            "POST",
            f"/api/sessions/{sid}/user-questions/{qid}/answer",
            {"selected": ["Swarm"], "answer": "Swarm"},
            headers=auth,
        )
        self.assertEqual(status, 200, ans)
        self.assertTrue(ans["ok"])
        t.join(timeout=3)
        self.assertEqual(result_box.get("status"), 200)
        self.assertFalse(result_box["res"]["cancelled"])
        self.assertEqual(result_box["res"]["answer"], "Swarm")

        # 2. Aborting the session cancels any pending question automatically!
        cancel_box: dict = {}

        def ask_thread_2() -> None:
            cancel_box["res"] = user_questions.ask(session_id=sid, question="Will this cancel?", timeout_sec=10)

        t2 = threading.Thread(target=ask_thread_2, daemon=True)
        t2.start()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not user_questions.list_for_session(sid):
            time.sleep(0.01)

        sessions.abort(sid, wait_timeout_sec=0.1)
        t2.join(timeout=2)
        self.assertTrue(cancel_box.get("res", {}).get("cancelled"))

        # 3. Chunked start/wait/cancel flow avoids long single-request header timeouts.
        status, started = self._request(
            "POST",
            "/api/internal/questions/start",
            {
                "sessionId": sid,
                "question": "Pick deployment target",
                "options": ["Staging", "Prod"],
                "timeoutSec": 5,
            },
            headers=internal,
        )
        self.assertEqual(status, 200, started)
        qid3 = started["id"]

        # Short wait chunk returns pending=True while still unanswered.
        status, poll1 = self._request(
            "POST",
            "/api/internal/questions/wait",
            {"sessionId": sid, "questionId": qid3, "waitSec": 0.05},
            headers=internal,
        )
        self.assertEqual(status, 200, poll1)
        self.assertTrue(poll1["pending"])

        # Answer arrives BETWEEN polls; subsequent /wait collects it immediately without racing.
        status, ans3 = self._request(
            "POST",
            f"/api/sessions/{sid}/user-questions/{qid3}/answer",
            {"selected": ["Staging"], "answer": "Staging"},
            headers=auth,
        )
        self.assertEqual(status, 200, ans3)
        status, poll2 = self._request(
            "POST",
            "/api/internal/questions/wait",
            {"sessionId": sid, "questionId": qid3, "waitSec": 1},
            headers=internal,
        )
        self.assertEqual(status, 200, poll2)
        self.assertFalse(poll2["pending"])
        self.assertFalse(poll2["cancelled"])
        self.assertEqual(poll2["answer"], "Staging")

        # 4. Explicit /cancel (used when pi aborts the tool) removes the pending UI card.
        status, started4 = self._request(
            "POST",
            "/api/internal/questions/start",
            {"sessionId": sid, "question": "Aborted question", "timeoutSec": 10},
            headers=internal,
        )
        self.assertEqual(status, 200, started4)
        qid4 = started4["id"]
        self.assertEqual(len(user_questions.list_for_session(sid)), 1)
        status, cancelled4 = self._request(
            "POST",
            "/api/internal/questions/cancel",
            {"sessionId": sid, "questionId": qid4, "reason": "Aborted"},
            headers=internal,
        )
        self.assertEqual(status, 200, cancelled4)
        self.assertTrue(cancelled4["cancelled"])
        self.assertEqual(user_questions.list_for_session(sid), [])

        # 5. Short timeout expires cleanly and clears the card.
        status, started5 = self._request(
            "POST",
            "/api/internal/questions/start",
            {"sessionId": sid, "question": "Will expire", "timeoutSec": 0.08},
            headers=internal,
        )
        self.assertEqual(status, 200, started5)
        status, poll5 = self._request(
            "POST",
            "/api/internal/questions/wait",
            {"sessionId": sid, "questionId": started5["id"], "waitSec": 1},
            headers=internal,
        )
        self.assertEqual(status, 200, poll5)
        self.assertFalse(poll5["pending"])
        self.assertTrue(poll5["cancelled"])
        self.assertIn("Timed out", poll5["reason"])
        self.assertEqual(user_questions.list_for_session(sid), [])

        self._request("DELETE", f"/api/sessions/{sid}", headers=auth)

    def test_chat_history_list_read_search_and_isolation(self) -> None:
        auth = self._auth()
        internal = {"X-Pythagoras-Internal": INTERNAL_TOKEN}

        # Create two chats for default agent and one private chat for a separate agent.
        _, s1 = self._request("POST", "/api/sessions", {"title": "Deploy notes"}, headers=auth)
        _, s2 = self._request("POST", "/api/sessions", {"title": "Current chat"}, headers=auth)
        _, other_agent = self._request("POST", "/api/agents", {"name": "PrivateAgent"}, headers=auth)
        _, s_private = self._request(
            "POST", "/api/sessions", {"title": "Secret chat", "agentId": other_agent["id"]}, headers=auth
        )

        append_event(s1["id"], "portal_prompt", {"message": "Remember port 8443 for TLS ingress"})
        append_event(
            s1["id"],
            "message_end",
            {"message": {"role": "assistant", "content": [{"type": "text", "text": "Noted: TLS ingress on port 8443."}]}},
        )
        append_event(s_private["id"], "portal_prompt", {"message": "Top secret passphrase zebra-99"})

        # List excludes caller (s2) and excludes other agent's private home chat (s_private).
        status, listed = self._request(
            "POST", "/api/internal/history", {"sessionId": s2["id"], "action": "list"}, headers=internal
        )
        self.assertEqual(status, 200, listed)
        chat_ids = [c["id"] for c in listed["chats"]]
        self.assertIn(s1["id"], chat_ids)
        self.assertNotIn(s2["id"], chat_ids)
        self.assertNotIn(s_private["id"], chat_ids)

        # Read s1 transcript.
        status, transcript = self._request(
            "POST",
            "/api/internal/history",
            {"sessionId": s2["id"], "action": "read", "chatId": s1["id"]},
            headers=internal,
        )
        self.assertEqual(status, 200, transcript)
        self.assertEqual(transcript["totalMessages"], 2)
        self.assertEqual(transcript["messages"][0]["role"], "user")
        self.assertIn("8443", transcript["messages"][1]["text"])

        # Reading s_private is refused!
        status, _ = self._request(
            "POST",
            "/api/internal/history",
            {"sessionId": s2["id"], "action": "read", "chatId": s_private["id"]},
            headers=internal,
        )
        self.assertEqual(status, 400)

        # Search matches s1 and NOT s_private.
        status, search_res = self._request(
            "POST",
            "/api/internal/history",
            {"sessionId": s2["id"], "action": "search", "query": "8443"},
            headers=internal,
        )
        self.assertEqual(status, 200, search_res)
        self.assertTrue(any(h["id"] == s1["id"] for h in search_res["hits"]))

        status, secret_search = self._request(
            "POST",
            "/api/internal/history",
            {"sessionId": s2["id"], "action": "search", "query": "zebra-99"},
            headers=internal,
        )
        self.assertEqual(status, 200, secret_search)
        self.assertEqual(secret_search["hits"], [])

        self._request("DELETE", f"/api/sessions/{s1['id']}", headers=auth)
        self._request("DELETE", f"/api/sessions/{s2['id']}", headers=auth)
        self._request("DELETE", f"/api/agents/{other_agent['id']}?deleteFolder=1", headers=auth)

    def test_steering_delivery_and_stop_wait(self) -> None:
        auth = self._auth()
        _, sess = self._request("POST", "/api/sessions", {"title": "Steer test"}, headers=auth)
        sid = sess["id"]

        captured: dict = {}

        def fake_prompt(session_id: str, message: str, options=None) -> None:
            captured["session_id"] = session_id
            captured["message"] = message
            captured["options"] = options

        with mock.patch.object(sessions, "prompt", side_effect=fake_prompt):
            status, _ = self._request(
                "POST",
                f"/api/sessions/{sid}/prompt",
                {"message": "Change course", "deliver": "steer"},
                headers=auth,
            )
            self.assertEqual(status, 200)
        self.assertEqual(captured["options"].get("streamingBehavior"), "steer")

        # Verify abort() waits until agent_settled arrives.
        update_session(sid, {"status": "running"})

        class _FakeClient:
            running = True

            def abort(self) -> None:
                def settle() -> None:
                    time.sleep(0.08)
                    sessions._emit(f"session:{sid}", {"type": "agent_settled", "payload": "{}"})

                threading.Thread(target=settle, daemon=True).start()

        with sessions._lock:
            sessions._live[sid] = {"client": _FakeClient(), "executor": None}
        try:
            t0 = time.monotonic()
            sessions.abort(sid, wait_timeout_sec=2.0)
            elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.05)
            self.assertEqual(get_session(sid)["status"], "idle")
        finally:
            with sessions._lock:
                sessions._live.pop(sid, None)

        self._request("DELETE", f"/api/sessions/{sid}", headers=auth)


if __name__ == "__main__":
    unittest.main()
