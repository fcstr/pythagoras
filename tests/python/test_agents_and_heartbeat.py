"""Unit and HTTP API tests for Multi-Agent management, Heartbeat, Activity, and Routine timeouts."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.activity import add_note  # noqa: E402
from pythagoras.agents import DEFAULT_AGENT, get_agent  # noqa: E402
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.db import get_session  # noqa: E402
from pythagoras.executors import _pi_args, agent_context_files  # noqa: E402
from pythagoras.heartbeat import heartbeat_due, in_quiet_hours  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.routine_supervisor import (  # noqa: E402
    RoutineSupervisor,
    default_timeout_minutes,
    timeout_ms_for,
)
from pythagoras.session_manager import sessions  # noqa: E402


class HeartbeatUnitTestCase(unittest.TestCase):
    def test_quiet_hours_and_due_logic(self) -> None:
        # Daytime window 09:00-17:00
        self.assertTrue(in_quiet_hours(datetime(2026, 12, 14, 12, 0), "09:00", "17:00"))
        self.assertFalse(in_quiet_hours(datetime(2026, 12, 14, 17, 0), "09:00", "17:00"))

        # Overnight wrap 22:00-07:00
        self.assertTrue(in_quiet_hours(datetime(2026, 12, 14, 23, 30), "22:00", "07:00"))
        self.assertTrue(in_quiet_hours(datetime(2026, 12, 14, 6, 59), "22:00", "07:00"))
        self.assertFalse(in_quiet_hours(datetime(2026, 12, 14, 7, 0), "22:00", "07:00"))
        self.assertFalse(in_quiet_hours(datetime(2026, 12, 14, 15, 0), "22:00", "07:00"))

        # Disabled quiet hours
        self.assertFalse(in_quiet_hours(datetime(2026, 12, 14, 23, 0), None, None))
        self.assertFalse(in_quiet_hours(datetime(2026, 12, 14, 23, 0), "22:00", "22:00"))

        now = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)
        self.assertFalse(heartbeat_due({"heartbeat_minutes": None}, now))
        self.assertTrue(heartbeat_due({"heartbeat_minutes": 30, "last_heartbeat": None}, now))
        recent = (now - timedelta(minutes=10)).isoformat()
        old = (now - timedelta(minutes=31)).isoformat()
        self.assertFalse(heartbeat_due({"heartbeat_minutes": 30, "last_heartbeat": recent}, now))
        self.assertTrue(heartbeat_due({"heartbeat_minutes": 30, "last_heartbeat": old}, now))
        self.assertFalse(
            heartbeat_due(
                {"heartbeat_minutes": 30, "last_heartbeat": old, "quiet_start": "13:00", "quiet_end": "15:00"},
                now,
            )
        )

    def test_executor_context_files_and_heartbeat_args(self) -> None:
        tmp = tempfile.mkdtemp(prefix="pyt-ctx-")
        try:
            for fn in ("SOUL.md", "PrimaryUser.md", "MEMORY.md", "TEAM.md"):
                with open(os.path.join(tmp, fn), "w", encoding="utf-8") as f:
                    f.write(f"# {fn}\n")

            primary_files = agent_context_files(tmp, "primary")
            self.assertEqual([os.path.basename(p) for p in primary_files], ["SOUL.md", "PrimaryUser.md", "MEMORY.md"])

            guest_files = agent_context_files(tmp, "guest")
            self.assertEqual([os.path.basename(p) for p in guest_files], ["SOUL.md", "TEAM.md"])

            args = _pi_args({"agentHome": tmp, "role": "primary", "sessionKind": "heartbeat"}, "/tmp/s1", host=True)
            self.assertIn("--append-system-prompt", args)
            self.assertIn(os.path.join(tmp, "SOUL.md"), args)
            self.assertIn("--tools", args)
            self.assertIn("read,grep,find,ls,note_activity", args)
            self.assertIn("-e", args)
            self.assertTrue(any(a.endswith("heartbeat-note.mjs") for a in args))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_internal_token_persists_across_reloads(self) -> None:
        from pythagoras import api_agents

        tok1 = api_agents._load_or_create_internal_token()
        tok2 = api_agents._load_or_create_internal_token()
        self.assertEqual(tok1, tok2)
        self.assertGreaterEqual(len(tok1), 32)

    def test_routine_timeout_env_and_override(self) -> None:
        with mock.patch.dict(os.environ, {"ROUTINE_RUN_TIMEOUT_MIN": "25"}):
            self.assertEqual(default_timeout_minutes(), 25)
            self.assertEqual(timeout_ms_for({"timeout_minutes": None}), 25 * 60_000)
            self.assertEqual(timeout_ms_for({"timeout_minutes": 10}), 10 * 60_000)


class MultiAgentApiTestCase(unittest.TestCase):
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

    def test_agent_crud_files_and_sessions(self) -> None:
        auth = self._auth()

        # Default 'home' agent exists and cannot be deleted.
        status, listed = self._request("GET", "/api/agents", headers=auth)
        self.assertEqual(status, 200, listed)
        self.assertTrue(any(a["id"] == DEFAULT_AGENT and a["first"] for a in listed["agents"]))

        status, _ = self._request("DELETE", "/api/agents/home", headers=auth)
        self.assertEqual(status, 409)

        # Create a new agent with inline wizard setup.
        status, arch = self._request(
            "POST",
            "/api/agents",
            {
                "name": "Architect",
                "setup": {"userName": "Alice", "vibe": "Systems designer"},
            },
            headers=auth,
        )
        self.assertEqual(status, 200, arch)
        self.assertEqual(arch["id"], "architect")
        self.assertTrue(arch["initialised"])
        self.assertTrue(os.path.isdir(arch["home"]))

        # Duplicate name gets deduplicated id.
        status, arch2 = self._request("POST", "/api/agents", {"name": "Architect"}, headers=auth)
        self.assertEqual(status, 200, arch2)
        self.assertEqual(arch2["id"], "architect-2")

        # Rename agent.
        status, renamed = self._request(
            "PATCH",
            f"/api/agents/{arch2['id']}",
            {"name": "Reviewer"},
            headers=auth,
        )
        self.assertEqual(status, 200, renamed)
        self.assertEqual(renamed["name"], "Reviewer")

        # Write WATCH.md and read back via setup endpoint.
        status, setup = self._request(
            "PUT",
            f"/api/agents/{arch['id']}/files/WATCH.md",
            {"content": "- Watch CI status"},
            headers=auth,
        )
        self.assertEqual(status, 200, setup)
        watch_entry = next(f for f in setup["files"] if f["name"] == "WATCH.md")
        self.assertTrue(watch_entry["exists"])
        self.assertIn("Watch CI status", watch_entry["content"])

        # Starting a session with agentId and no workspace puts it in that agent's Home.
        status, s_home = self._request(
            "POST",
            "/api/sessions",
            {"agentId": arch["id"]},
            headers=auth,
        )
        self.assertEqual(status, 200, s_home)
        self.assertEqual(s_home["workspace"], arch["home"])
        self.assertEqual(s_home["agent_id"], arch["id"])

        # Starting a session inside a Project with an explicit agentId preserves both!
        status, proj = self._request("POST", "/api/projects", {"name": "Swarm Repo"}, headers=auth)
        self.assertEqual(status, 200, proj)
        status, s_proj = self._request(
            "POST",
            "/api/sessions",
            {"workspace": proj["path"], "agentId": arch["id"]},
            headers=auth,
        )
        self.assertEqual(status, 200, s_proj)
        self.assertEqual(s_proj["workspace"], proj["path"])
        self.assertEqual(s_proj["agent_id"], arch["id"])

        # Unknown agentId rejected.
        status, _ = self._request("POST", "/api/sessions", {"agentId": "does-not-exist"}, headers=auth)
        self.assertEqual(status, 400)

        # /api/projects?bare=1 includes registered agents for FolderTree.
        status, bare = self._request("GET", "/api/projects?bare=1", headers=auth)
        self.assertEqual(status, 200, bare)
        self.assertTrue(any(a["id"] == arch["id"] for a in bare["agents"]))

        # Delete second agent WITH deleteFolder=1 removes its folder.
        arch2_home = arch2["home"]
        status, deleted = self._request(
            "DELETE",
            f"/api/agents/{arch2['id']}?deleteFolder=1",
            headers=auth,
        )
        self.assertEqual(status, 200, deleted)
        self.assertFalse(os.path.exists(arch2_home))

        # Delete first created agent WITHOUT deleteFolder keeps files on disk, deletes its sessions.
        arch_home = arch["home"]
        status, deleted1 = self._request("DELETE", f"/api/agents/{arch['id']}", headers=auth)
        self.assertEqual(status, 200, deleted1)
        self.assertEqual(deleted1["sessionsDeleted"], 2)
        self.assertTrue(os.path.isdir(arch_home))
        self.assertIsNone(get_session(s_home["id"]))
        self.assertIsNone(get_session(s_proj["id"]))

        # Clean up project & leftover folder.
        self._request("DELETE", "/api/projects/swarm-repo", headers=auth)
        shutil.rmtree(arch_home, ignore_errors=True)

    def test_heartbeat_activity_and_internal_auth(self) -> None:
        auth = self._auth()
        status, agent = self._request("POST", "/api/agents", {"name": "Watcher"}, headers=auth)
        self.assertEqual(status, 200, agent)
        aid = agent["id"]

        # Validation: too short interval, mismatched quiet hours, invalid clock.
        status, _ = self._request(
            "PUT",
            f"/api/agents/{aid}/heartbeat",
            {"minutes": 5, "quietStart": "", "quietEnd": ""},
            headers=auth,
        )
        self.assertEqual(status, 400)

        status, _ = self._request(
            "PUT",
            f"/api/agents/{aid}/heartbeat",
            {"minutes": 30, "quietStart": "22:00", "quietEnd": ""},
            headers=auth,
        )
        self.assertEqual(status, 400)

        status, _ = self._request(
            "PUT",
            f"/api/agents/{aid}/heartbeat",
            {"minutes": 30, "quietStart": "25:99", "quietEnd": "07:00"},
            headers=auth,
        )
        self.assertEqual(status, 400)

        # Valid schedule saves cleanly.
        status, updated = self._request(
            "PUT",
            f"/api/agents/{aid}/heartbeat",
            {"minutes": 60, "quietStart": "22:00", "quietEnd": "07:00"},
            headers=auth,
        )
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["heartbeat"]["minutes"], 60)
        self.assertEqual(updated["heartbeat"]["quietStart"], "22:00")

        # Running heartbeat when WATCH.md is empty reports cleanly without launching pi.
        status, run_empty = self._request("POST", f"/api/agents/{aid}/heartbeat/run", {}, headers=auth)
        self.assertEqual(status, 200, run_empty)
        self.assertIn("WATCH.md is empty", run_empty["agent"]["heartbeat"]["status"])

        # Add WATCH.md and simulate a look that posts a note via internal callback!
        self._request(
            "PUT",
            f"/api/agents/{aid}/files/WATCH.md",
            {"content": "- Check disk space"},
            headers=auth,
        )

        # Internal endpoint rejects missing/wrong token.
        status, _ = self._request(
            "POST",
            "/api/internal/activity",
            {"agentId": aid, "title": "Unauthorized note"},
        )
        self.assertEqual(status, 401)

        def fake_ask(session_id: str, prompt_text: str, timeout_ms: int = 0) -> str:
            self.assertIn("Check disk space", prompt_text)
            st, note = self._request(
                "POST",
                "/api/internal/activity",
                {"agentId": aid, "sessionId": session_id, "title": "Disk at 92%", "detail": "/data nearly full"},
                headers={"X-Pythagoras-Internal": INTERNAL_TOKEN},
            )
            self.assertEqual(st, 200, note)
            return "Noted."

        with mock.patch.object(sessions, "ask", side_effect=fake_ask):
            status, run_res = self._request("POST", f"/api/agents/{aid}/heartbeat/run", {}, headers=auth)
        self.assertEqual(status, 200, run_res)
        self.assertEqual(run_res["agent"]["heartbeat"]["status"], "1 new note")
        self.assertEqual(run_res["agent"]["unreadNotes"], 1)

        # List, mark read, add another, mark all read, delete.
        status, act = self._request("GET", f"/api/agents/{aid}/activity", headers=auth)
        self.assertEqual(status, 200, act)
        self.assertEqual(act["unread"], 1)
        note_id = act["notes"][0]["id"]
        self.assertEqual(act["notes"][0]["title"], "Disk at 92%")

        status, read_one = self._request(
            "POST",
            f"/api/agents/{aid}/activity/{note_id}/read",
            {},
            headers=auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(read_one["unread"], 0)

        add_note(aid, None, "Second alert", "Details")
        status, read_all = self._request("POST", f"/api/agents/{aid}/activity/read", {}, headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(read_all["unread"], 0)

        status, del_note = self._request("DELETE", f"/api/agents/{aid}/activity/{note_id}", headers=auth)
        self.assertEqual(status, 200, del_note)

        # Clean up agent.
        self._request("DELETE", f"/api/agents/{aid}?deleteFolder=1", headers=auth)

    def test_routine_agent_assignment_and_timeout(self) -> None:
        auth = self._auth()
        status, agent = self._request("POST", "/api/agents", {"name": "OpsBot"}, headers=auth)
        self.assertEqual(status, 200, agent)
        aid = agent["id"]

        # Create routine assigned to OpsBot with custom timeout.
        status, routine = self._request(
            "POST",
            "/api/routines",
            {
                "name": "Nightly audit",
                "schedule": "0 3 * * *",
                "instructions": "Run checks",
                "agentId": aid,
                "timeoutMinutes": 15,
            },
            headers=auth,
        )
        self.assertEqual(status, 200, routine)
        self.assertEqual(routine["agentId"], aid)
        self.assertEqual(routine["timeoutMinutes"], 15)

        # Invalid timeout rejected.
        status, _ = self._request(
            "PATCH",
            f"/api/routines/{routine['id']}",
            {"timeoutMinutes": 9999},
            headers=auth,
        )
        self.assertEqual(status, 400)

        # Agent referenced by a routine cannot be deleted until reassigned.
        status, err = self._request("DELETE", f"/api/agents/{aid}", headers=auth)
        self.assertEqual(status, 409, err)

        # RoutineSupervisor creates session in OpsBot's home with OpsBot's agent_id.
        row_db = {
            "id": routine["id"],
            "slug": routine["slug"],
            "name": routine["name"],
            "fresh_session": 0,
            "agent_id": aid,
            "timeout_minutes": 15,
        }
        sess = RoutineSupervisor._session_for(row_db)
        self.assertEqual(sess["workspace"], get_agent(aid)["home"])
        self.assertEqual(sess["agent_id"], aid)

        # Reassign routine to default agent -> OpsBot can now be deleted cleanly.
        status, patched = self._request(
            "PATCH",
            f"/api/routines/{routine['id']}",
            {"agentId": DEFAULT_AGENT, "timeoutMinutes": None},
            headers=auth,
        )
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["agentId"], DEFAULT_AGENT)
        self.assertIsNone(patched["timeoutMinutes"])

        status, _ = self._request("DELETE", f"/api/agents/{aid}?deleteFolder=1", headers=auth)
        self.assertEqual(status, 200)
        self._request("DELETE", f"/api/routines/{routine['id']}", headers=auth)

    def test_agent_sessions_includes_task_chats_and_excludes_children(self) -> None:
        from pythagoras.child_chats import create_child_chat

        auth = self._auth()
        status, agent = self._request("POST", "/api/agents", {"name": "Researcher"}, headers=auth)
        self.assertEqual(status, 200, agent)
        aid = agent["id"]

        # Create a sidebar task chat + a direct browser agent conversation + a child subagent chat.
        status, task_chat = self._request(
            "POST",
            "/api/sessions",
            {"title": "Sidebar task chat", "agentId": aid},
            headers=auth,
        )
        self.assertEqual(status, 200, task_chat)
        status, direct_chat = self._request(
            "POST",
            f"/api/agents/{aid}/sessions",
            {"title": "Direct agent chat"},
            headers=auth,
        )
        self.assertEqual(status, 200, direct_chat)
        child = create_child_chat(parent_id=task_chat["id"], title="Worker child", listed=True)

        # GET /api/agents/:id/sessions includes both top-level task & agent chats, not the child chat.
        status, listed = self._request("GET", f"/api/agents/{aid}/sessions", headers=auth)
        self.assertEqual(status, 200, listed)
        ids = {s["id"] for s in listed["sessions"]}
        self.assertIn(task_chat["id"], ids)
        self.assertIn(direct_chat["id"], ids)
        self.assertNotIn(child["id"], ids)
        self.assertEqual(listed["agent"]["chats"], len(listed["sessions"]))

        # GET /api/agents count matches GET /api/agents/:id/sessions length.
        status, all_agents = self._request("GET", "/api/agents", headers=auth)
        self.assertEqual(status, 200)
        matched = next(a for a in all_agents["agents"] if a["id"] == aid)
        self.assertEqual(matched["chats"], len(listed["sessions"]))

        # Clean up.
        self._request("DELETE", f"/api/sessions/{task_chat['id']}", headers=auth)
        self._request("DELETE", f"/api/sessions/{direct_chat['id']}", headers=auth)
        self._request("DELETE", f"/api/agents/{aid}?deleteFolder=1", headers=auth)


if __name__ == "__main__":
    unittest.main()
