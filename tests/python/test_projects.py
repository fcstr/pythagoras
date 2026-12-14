"""Unit and HTTP API tests for Home & Projects."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

# Ensure isolated temp dirs if this file is run standalone.
_OWN_TMP: str | None = None
if "DATA_DIR" not in os.environ:
    _OWN_TMP = tempfile.mkdtemp(prefix="pythagoras-projects-test-")
    os.environ["DATA_DIR"] = os.path.join(_OWN_TMP, "data")
    os.environ["WORKSPACE_ROOT"] = os.path.join(_OWN_TMP, "workspaces")
    os.environ["AGENT_HOME"] = os.path.join(_OWN_TMP, "agent-home")
    os.environ["SESSION_DIR"] = os.path.join(_OWN_TMP, "sessions")
    os.environ["PORTAL_PASSWORD"] = "test-secret-pass"
    os.environ["PORTAL_SECRET"] = "test-signing-key-1234567890"

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.agent import agent_home  # noqa: E402
from pythagoras.db import get_session, update_session  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.pi_builtins import get_builtin_commands  # noqa: E402
from pythagoras.projects import (  # noqa: E402
    INSTRUCTIONS_FILE,
    MAX_INSTRUCTIONS,
    NEW_CHAT_TITLE,
    ProjectError,
    create_project,
    delete_project_folder,
    describe_project,
    get_project,
    list_projects,
    read_instructions,
    remove_session_files,
    title_from,
    write_instructions,
)
from pythagoras.session_manager import SESSION_ROOT, sessions  # noqa: E402


class ProjectsUnitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="pyt-proj-unit-")
        self.root = os.path.join(self.tmp, "workspaces")
        self.outside = os.path.join(self.tmp, "outside")
        os.makedirs(self.root, exist_ok=True)
        os.makedirs(self.outside, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create_list_get_and_delete(self) -> None:
        info = create_project(self.root, "Cool Project!", "Follow strict typing.\n")
        self.assertEqual(info["name"], "cool-project")
        self.assertTrue(info["hasInstructions"])
        self.assertFalse(info["isGit"])
        self.assertEqual(read_instructions(self.root, "cool-project"), "Follow strict typing.\n")

        # Dot-folders and symlinks are ignored by list_projects.
        os.makedirs(os.path.join(self.root, ".hidden"), exist_ok=True)
        os.symlink(self.outside, os.path.join(self.root, "linked"))
        listed = list_projects(self.root)
        self.assertEqual([p["name"] for p in listed], ["cool-project"])

        # Rejects symlink lookup directly.
        with self.assertRaises(ProjectError) as ctx:
            get_project(self.root, "linked")
        self.assertEqual(ctx.exception.code, "invalid")

        # Duplicate creation fails with exists.
        with self.assertRaises(ProjectError) as ctx:
            create_project(self.root, "cool-project")
        self.assertEqual(ctx.exception.code, "exists")

        # Reserved "home" name is rejected.
        with self.assertRaises(ProjectError) as ctx:
            create_project(self.root, "Home")
        self.assertEqual(ctx.exception.code, "invalid")

        # Oversized instructions fail BEFORE creating the directory.
        with self.assertRaises(ProjectError) as ctx:
            create_project(self.root, "too-big", "x" * (MAX_INSTRUCTIONS + 1))
        self.assertEqual(ctx.exception.code, "invalid")
        self.assertFalse(os.path.exists(os.path.join(self.root, "too-big")))

        # Describe and delete.
        with open(os.path.join(info["path"], "notes.txt"), "w", encoding="utf-8") as f:
            f.write("hello")
        desc = describe_project(self.root, "cool-project")
        self.assertTrue(desc["complete"])
        self.assertEqual(desc["files"], 2)  # AGENTS.md + notes.txt
        self.assertGreater(desc["bytes"], 5)

        delete_project_folder(self.root, "cool-project")
        self.assertFalse(os.path.exists(info["path"]))

    def test_instructions_safety_and_clearing(self) -> None:
        create_project(self.root, "safe-proj")
        self.assertEqual(read_instructions(self.root, "safe-proj"), "")

        write_instructions(self.root, "safe-proj", "Line 1   \n\n")
        self.assertEqual(read_instructions(self.root, "safe-proj"), "Line 1\n")

        # Blank text removes AGENTS.md cleanly.
        write_instructions(self.root, "safe-proj", "   \n  ")
        self.assertFalse(get_project(self.root, "safe-proj")["hasInstructions"])
        self.assertEqual(read_instructions(self.root, "safe-proj"), "")

        # Symlinked AGENTS.md is refused on read, write, and clear.
        secret = os.path.join(self.outside, "secret.txt")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("top-secret")
        agents_md = os.path.join(self.root, "safe-proj", INSTRUCTIONS_FILE)
        os.symlink(secret, agents_md)
        with self.assertRaises(ProjectError) as ctx:
            read_instructions(self.root, "safe-proj")
        self.assertEqual(ctx.exception.code, "invalid")
        with self.assertRaises(ProjectError) as ctx:
            write_instructions(self.root, "safe-proj", "overwrite")
        self.assertEqual(ctx.exception.code, "invalid")
        with self.assertRaises(ProjectError) as ctx:
            write_instructions(self.root, "safe-proj", "")
        self.assertEqual(ctx.exception.code, "invalid")
        with open(secret, encoding="utf-8") as f:
            self.assertEqual(f.read(), "top-secret")
        os.unlink(agents_md)

        # Hardlinked AGENTS.md is refused on write.
        os.link(secret, agents_md)
        with self.assertRaises(ProjectError) as ctx:
            write_instructions(self.root, "safe-proj", "overwrite")
        self.assertEqual(ctx.exception.code, "invalid")
        with open(secret, encoding="utf-8") as f:
            self.assertEqual(f.read(), "top-secret")

    def test_remove_session_files(self) -> None:
        sroot = os.path.join(self.tmp, "sessions")
        os.makedirs(sroot, exist_ok=True)
        sid = "AbC123_-xyz9"
        sdir = os.path.join(sroot, sid)
        os.makedirs(sdir, exist_ok=True)
        with open(os.path.join(sdir, "conv.jsonl"), "w", encoding="utf-8") as f:
            f.write("{}\n")

        self.assertTrue(remove_session_files(sroot, sid))
        self.assertFalse(os.path.exists(sdir))
        self.assertFalse(remove_session_files(sroot, sid))

        # Symlink in session dir is unlinked, target stays untouched.
        target_dir = os.path.join(self.outside, "keep-me")
        os.makedirs(target_dir, exist_ok=True)
        os.symlink(target_dir, sdir)
        self.assertTrue(remove_session_files(sroot, sid))
        self.assertTrue(os.path.isdir(target_dir))

        # Invalid session IDs are rejected.
        for bad in ("", "../escape", "a/b", ".hidden"):
            with self.assertRaises(ValueError):
                remove_session_files(sroot, bad)

    def test_title_from(self) -> None:
        self.assertIsNone(title_from(""))
        self.assertIsNone(title_from("   \n\t  "))
        self.assertIsNone(title_from("/reload"))
        self.assertIsNone(title_from("  /model sonnet"))
        self.assertEqual(title_from("\n  Fix   the\tbug  \nsecond line"), "Fix the bug")
        long_msg = "🚀 " + ("a" * 60)
        titled = title_from(long_msg)
        self.assertIsNotNone(titled)
        assert titled is not None
        self.assertTrue(titled.endswith("…"))
        self.assertLessEqual(len(titled), 48)

    def test_clear_builtin_command(self) -> None:
        by_name = {c["name"]: c for c in get_builtin_commands()}
        self.assertIn("clear", by_name)
        self.assertEqual(by_name["clear"]["where"], "client")
        self.assertIn("folder", by_name["new"]["description"])


class ProjectsApiTestCase(unittest.TestCase):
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
        if _OWN_TMP:
            shutil.rmtree(_OWN_TMP, ignore_errors=True)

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

    def test_home_session_and_auto_title(self) -> None:
        auth = self._auth()
        # Omitting workspace starts a session in Home with placeholder title + auto_title=1.
        status, sess = self._request("POST", "/api/sessions", {}, headers=auth)
        self.assertEqual(status, 200, sess)
        self.assertEqual(sess["workspace"], agent_home())
        self.assertEqual(sess["title"], NEW_CHAT_TITLE)
        self.assertEqual(get_session(sess["id"])["auto_title"], 1)

        sid = sess["id"]
        # Seed a fake pi session file dir to verify DELETE cleans it up.
        sdir = os.path.join(SESSION_ROOT, sid)
        os.makedirs(sdir, exist_ok=True)
        with open(os.path.join(sdir, "session.jsonl"), "w", encoding="utf-8") as f:
            f.write("{}\n")

        with mock.patch.object(sessions, "prompt", return_value=None):
            # Slash commands do NOT auto-title.
            status, _ = self._request("POST", f"/api/sessions/{sid}/prompt", {"message": "/reload"}, headers=auth)
            self.assertEqual(status, 200)
            self.assertEqual(get_session(sid)["title"], NEW_CHAT_TITLE)
            self.assertEqual(get_session(sid)["auto_title"], 1)

            # First real prompt sets title and clears auto_title.
            status, _ = self._request(
                "POST",
                f"/api/sessions/{sid}/prompt",
                {"message": "Build the swarm orchestrator\nwith tests"},
                headers=auth,
            )
            self.assertEqual(status, 200)
            self.assertEqual(get_session(sid)["title"], "Build the swarm orchestrator")
            self.assertEqual(get_session(sid)["auto_title"], 0)

            # Subsequent prompt does NOT overwrite the title.
            status, _ = self._request(
                "POST",
                f"/api/sessions/{sid}/prompt",
                {"message": "Second message"},
                headers=auth,
            )
            self.assertEqual(status, 200)
            self.assertEqual(get_session(sid)["title"], "Build the swarm orchestrator")

        # Deleting session removes both DB row and pi session directory.
        status, _ = self._request("DELETE", f"/api/sessions/{sid}", headers=auth)
        self.assertEqual(status, 200)
        self.assertIsNone(get_session(sid))
        self.assertFalse(os.path.exists(sdir))

    def test_manual_rename_clears_auto_title(self) -> None:
        auth = self._auth()
        status, sess = self._request("POST", "/api/sessions", {}, headers=auth)
        self.assertEqual(status, 200, sess)
        sid = sess["id"]

        status, renamed = self._request("PATCH", f"/api/sessions/{sid}", {"title": "New chat"}, headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(get_session(sid)["auto_title"], 0)

        with mock.patch.object(sessions, "prompt", return_value=None):
            status, _ = self._request("POST", f"/api/sessions/{sid}/prompt", {"message": "Hello world"}, headers=auth)
            self.assertEqual(status, 200)
        self.assertEqual(get_session(sid)["title"], "New chat")

        self._request("DELETE", f"/api/sessions/{sid}", headers=auth)

    def test_project_lifecycle_and_busy_delete_guard(self) -> None:
        auth = self._auth()
        # Create project with instructions.
        status, proj = self._request(
            "POST",
            "/api/projects",
            {"name": "Swarm Core", "instructions": "Coordinate workers cleanly."},
            headers=auth,
        )
        self.assertEqual(status, 200, proj)
        self.assertEqual(proj["name"], "swarm-core")
        self.assertTrue(proj["hasInstructions"])

        # Create a session inside the project and one inside a subfolder of the project.
        sub = os.path.join(proj["path"], "sub")
        os.makedirs(sub, exist_ok=True)
        status, s1 = self._request("POST", "/api/sessions", {"workspace": proj["path"]}, headers=auth)
        self.assertEqual(status, 200, s1)
        status, s2 = self._request("POST", "/api/sessions", {"workspace": sub, "title": "Sub task"}, headers=auth)
        self.assertEqual(status, 200, s2)

        # GET /api/projects includes counts, home, and root; ?bare=1 returns bare places.
        status, listing = self._request("GET", "/api/projects", headers=auth)
        self.assertEqual(status, 200, listing)
        self.assertEqual(listing["home"], agent_home())
        match = next(p for p in listing["projects"] if p["name"] == "swarm-core")
        self.assertEqual(match["sessions"], 2)
        self.assertIsNotNone(match["lastActive"])

        status, bare = self._request("GET", "/api/projects?bare=1", headers=auth)
        self.assertEqual(status, 200, bare)
        self.assertEqual(bare["home"], agent_home())
        bare_match = next(p for p in bare["projects"] if p["name"] == "swarm-core")
        self.assertNotIn("sessions", bare_match)

        # Instructions GET/PUT.
        status, instr = self._request("GET", "/api/projects/swarm-core/instructions", headers=auth)
        self.assertEqual(status, 200, instr)
        self.assertEqual(instr["text"], "Coordinate workers cleanly.\n")

        status, _ = self._request(
            "PUT",
            "/api/projects/swarm-core/instructions",
            {"text": "Updated instructions"},
            headers=auth,
        )
        self.assertEqual(status, 200)
        status, instr2 = self._request("GET", "/api/projects/swarm-core/instructions", headers=auth)
        self.assertEqual(instr2["text"], "Updated instructions\n")

        # Contents summary for delete confirmation.
        status, contents = self._request("GET", "/api/projects/swarm-core", headers=auth)
        self.assertEqual(status, 200, contents)
        self.assertEqual(contents["sessions"], 2)
        self.assertEqual(contents["files"], 1)
        self.assertTrue(contents["complete"])

        # Refuse deleting while any chat in the project is running.
        update_session(s1["id"], {"status": "running"})
        status, err = self._request("DELETE", "/api/projects/swarm-core", headers=auth)
        self.assertEqual(status, 409, err)
        self.assertTrue(os.path.isdir(proj["path"]))

        # Once idle, deleting removes folder and both sessions atomically.
        update_session(s1["id"], {"status": "idle"})
        status, deleted = self._request("DELETE", "/api/projects/swarm-core", headers=auth)
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted["sessionsDeleted"], 2)
        self.assertFalse(os.path.exists(proj["path"]))
        self.assertIsNone(get_session(s1["id"]))
        self.assertIsNone(get_session(s2["id"]))

    def test_session_rejects_symlink_escaping_workspace_root(self) -> None:
        auth = self._auth()
        outside = tempfile.mkdtemp(prefix="pyt-outside-")
        link = os.path.join(app_mod.WORKSPACE_ROOT, "escape-link")
        try:
            os.symlink(outside, link)
            status, payload = self._request("POST", "/api/sessions", {"workspace": link}, headers=auth)
            self.assertEqual(status, 400, payload)
        finally:
            if os.path.lexists(link):
                os.unlink(link)
            shutil.rmtree(outside, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
