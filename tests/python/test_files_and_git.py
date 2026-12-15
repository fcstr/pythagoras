"""Unit and HTTP API tests for Workspace Files panel and Git panel."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import subprocess
import tarfile
import threading
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402


class FilesAndGitApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.makedirs(app_mod.WORKSPACE_ROOT, exist_ok=True)
        cls.app = app_mod.build_app()
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = cls._login()

    @classmethod
    def _login(cls) -> str:
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        try:
            body = json.dumps({"password": os.environ.get("PORTAL_PASSWORD", "test-secret-pass")}).encode()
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

    def _req(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict | None = None,
        *,
        authed: bool = True,
        raw_response: bool = False,
    ) -> tuple[int, dict | bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            hdrs = dict(headers or {})
            if authed and self.cookie and "Cookie" not in hdrs:
                hdrs["Cookie"] = self.cookie
            payload = None
            if isinstance(body, bytes):
                payload = body
                hdrs.setdefault("Content-Type", "application/octet-stream")
            elif body is not None:
                payload = json.dumps(body).encode()
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=payload, headers=hdrs)
            res = conn.getresponse()
            raw = res.read()
            if raw_response:
                return res.status, raw
            text = raw.decode("utf-8", errors="replace")
            try:
                return res.status, json.loads(text) if text else {}
            except json.JSONDecodeError:
                return res.status, {"raw": text}
        finally:
            conn.close()

    def _make_project_session(self, name: str) -> tuple[str, str]:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, name)
        os.makedirs(ws, exist_ok=True)
        st, sess = self._req("POST", "/api/sessions", {"title": name, "workspace": ws})
        self.assertEqual(st, 200, sess)
        return sess["id"], ws

    def _git_config_identity(self, repo_dir: str) -> None:
        subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)

    def test_files_crud_conflicts_uploads_archive_and_security(self) -> None:
        sid, ws = self._make_project_session("files-test-proj")

        # Unauthenticated rejected
        st, _ = self._req("GET", f"/api/sessions/{sid}/files", authed=False)
        self.assertEqual(st, 401)

        # Traversal rejected
        st, err = self._req("GET", f"/api/sessions/{sid}/file?path=../secret.txt")
        self.assertEqual(st, 400)
        self.assertEqual(err.get("code"), "invalid")

        # Create folder & file
        st, folder = self._req("POST", f"/api/sessions/{sid}/folder", {"name": "src"})
        self.assertEqual(st, 200, folder)
        self.assertEqual(folder["path"], "src")

        # Duplicate folder rejected
        st, dup = self._req("POST", f"/api/sessions/{sid}/folder", {"name": "src"})
        self.assertEqual(st, 409)
        self.assertEqual(dup.get("code"), "exists")

        # Create file
        st, w1 = self._req(
            "PUT",
            f"/api/sessions/{sid}/file?path=src/hello.md",
            {"content": "# Hello\nworld", "create": True},
        )
        self.assertEqual(st, 200, w1)
        mtime1 = w1["mtime"]

        # Read text file
        st, rd = self._req("GET", f"/api/sessions/{sid}/file?path=src/hello.md")
        self.assertEqual(st, 200, rd)
        self.assertFalse(rd["binary"])
        self.assertEqual(rd["content"], "# Hello\nworld")

        # Conflict check when expected mtime does not match disk
        st, conflict = self._req(
            "PUT",
            f"/api/sessions/{sid}/file?path=src/hello.md",
            {"content": "stale edit", "mtime": mtime1 - 10_000},
        )
        self.assertEqual(st, 409)
        self.assertEqual(conflict.get("code"), "conflict")

        # Matching mtime saves cleanly
        st, w2 = self._req(
            "PUT",
            f"/api/sessions/{sid}/file?path=src/hello.md",
            {"content": "# Updated", "mtime": mtime1},
        )
        self.assertEqual(st, 200, w2)

        # Binary detection & raw download
        with open(os.path.join(ws, "bin.dat"), "wb") as f:
            f.write(b"\x00\x01\x02\x03binary")
        st, bin_meta = self._req("GET", f"/api/sessions/{sid}/file?path=bin.dat")
        self.assertEqual(st, 200)
        self.assertTrue(bin_meta["binary"])

        st, raw_dl = self._req("GET", f"/api/sessions/{sid}/file?path=bin.dat&download=1", raw_response=True)
        self.assertEqual(st, 200)
        self.assertEqual(raw_dl, b"\x00\x01\x02\x03binary")

        # Escaping symlink is listed as type="link" and cannot be read; deleting it preserves outside target
        outside_file = os.path.join(os.path.dirname(app_mod.WORKSPACE_ROOT), "outside-secret.txt")
        with open(outside_file, "w") as f:
            f.write("top secret")
        escape_link = os.path.join(ws, "escape.txt")
        if os.path.lexists(escape_link):
            os.unlink(escape_link)
        os.symlink(outside_file, escape_link)

        st, listing = self._req("GET", f"/api/sessions/{sid}/files")
        self.assertEqual(st, 200)
        names = [e["name"] for e in listing["entries"]]
        self.assertEqual(names[0], "src")  # folders sorted first
        link_entry = next(e for e in listing["entries"] if e["name"] == "escape.txt")
        self.assertEqual(link_entry["type"], "link")
        self.assertTrue(link_entry["link"])

        st, _ = self._req("GET", f"/api/sessions/{sid}/file?path=escape.txt")
        self.assertEqual(st, 400)

        st, _ = self._req("DELETE", f"/api/sessions/{sid}/file?path=escape.txt")
        self.assertEqual(st, 200)
        self.assertTrue(os.path.isfile(outside_file))  # target untouched!

        # Rename file
        st, ren = self._req("PATCH", f"/api/sessions/{sid}/file?path=src/hello.md", {"name": "README.md"})
        self.assertEqual(st, 200, ren)
        self.assertEqual(ren["path"], "src/README.md")

        # Upload with automatic collision numbering & folder structure
        st, up1 = self._req("POST", f"/api/sessions/{sid}/upload?name=notes.txt", b"first")
        self.assertEqual(st, 200, up1)
        self.assertEqual(up1["uploaded"], ["notes.txt"])

        st, up2 = self._req("POST", f"/api/sessions/{sid}/upload?name=notes.txt", b"second")
        self.assertEqual(st, 200, up2)
        self.assertEqual(up2["uploaded"], ["notes (2).txt"])

        st, up3 = self._req(
            "POST",
            f"/api/sessions/{sid}/upload",
            {
                "files": [{"relPath": "src/nested.txt", "contentBase64": base64.b64encode(b"hi").decode()}],
                "emptyDirs": ["src/empty-sub"],
            },
        )
        self.assertEqual(st, 200, up3)
        # Existing `src` folder is never merged — remapped to `src (2)`
        self.assertEqual(up3["uploaded"], ["src (2)/nested.txt"])
        self.assertTrue(os.path.isdir(os.path.join(ws, "src (2)", "empty-sub")))

        # Archive download skips node_modules and includes real files
        os.makedirs(os.path.join(ws, "node_modules", "pkg"), exist_ok=True)
        with open(os.path.join(ws, "node_modules", "pkg", "index.js"), "w") as f:
            f.write("ignored")
        st, tar_bytes = self._req("GET", f"/api/sessions/{sid}/archive", raw_response=True)
        self.assertEqual(st, 200)
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
            members = tf.getnames()
            self.assertIn("src/README.md", members)
            self.assertFalse(any("node_modules" in m for m in members))

    def test_files_unsaved_git_work_guard_on_delete(self) -> None:
        sid, ws = self._make_project_session("files-unsaved-guard")
        subrepo = os.path.join(ws, "dirty-repo")
        os.makedirs(subrepo, exist_ok=True)
        subprocess.run(["git", "init"], cwd=subrepo, check=True, capture_output=True)
        self._git_config_identity(subrepo)
        with open(os.path.join(subrepo, "app.py"), "w") as f:
            f.write("print('unsaved')\n")

        # Preflight reports unsaved git work
        st, uns = self._req("GET", f"/api/sessions/{sid}/unsaved?path=dirty-repo")
        self.assertEqual(st, 200, uns)
        self.assertIsNotNone(uns["unsaved"])
        self.assertGreaterEqual(uns["unsaved"]["changed"], 1)

        # Delete without discard=1 refused with 409 unsaved-work
        st, blocked = self._req("DELETE", f"/api/sessions/{sid}/file?path=dirty-repo")
        self.assertEqual(st, 409)
        self.assertEqual(blocked.get("code"), "unsaved-work")
        self.assertTrue(os.path.isdir(subrepo))

        # Delete with discard=1 succeeds
        st, ok = self._req("DELETE", f"/api/sessions/{sid}/file?path=dirty-repo&discard=1")
        self.assertEqual(st, 200, ok)
        self.assertFalse(os.path.exists(subrepo))

    def test_git_workflow_multi_repo_history_branches_stash_and_prs(self) -> None:
        sid, ws = self._make_project_session("git-panel-proj")

        # Initially not a repo
        st, init_status = self._req("GET", f"/api/sessions/{sid}/git/status")
        self.assertEqual(st, 200)
        self.assertFalse(init_status["isRepo"])

        # git init
        st, after_init = self._req("POST", f"/api/sessions/{sid}/git/init", {})
        self.assertEqual(st, 200, after_init)
        self.assertTrue(after_init["isRepo"])
        self._git_config_identity(ws)

        # Create file -> untracked synthetic diff -> stage -> unstage -> commit all
        with open(os.path.join(ws, "main.py"), "w") as f:
            f.write("def greet():\n    return 'hello'\n")

        st, s1 = self._req("GET", f"/api/sessions/{sid}/git/status")
        self.assertEqual(st, 200)
        self.assertEqual([u["path"] for u in s1["unstaged"]], ["main.py"])
        self.assertTrue(s1["unstaged"][0].get("untracked"))

        st, diff_u = self._req("GET", f"/api/sessions/{sid}/git/diff?path=main.py")
        self.assertEqual(st, 200, diff_u)
        self.assertIn("+def greet():", diff_u["diff"])

        st, s_staged = self._req("POST", f"/api/sessions/{sid}/git/stage", {"paths": ["main.py"]})
        self.assertEqual(st, 200)
        self.assertEqual([f["path"] for f in s_staged["staged"]], ["main.py"])

        st, s_unstaged = self._req("POST", f"/api/sessions/{sid}/git/unstage", {"paths": ["main.py"]})
        self.assertEqual(st, 200)
        self.assertEqual(s_unstaged["staged"], [])

        # Commit all in one step
        st, c1 = self._req(
            "POST",
            f"/api/sessions/{sid}/git/commit",
            {"message": "feat: initial greet", "stageAll": True},
        )
        self.assertEqual(st, 200, c1)
        self.assertEqual(c1["status"]["unstaged"], [])
        self.assertEqual(c1["status"]["staged"], [])
        base_branch = c1["status"]["branch"]

        # Create feature branch, make an edit, stash push & pop, then commit
        st, br = self._req(
            "POST",
            f"/api/sessions/{sid}/git/branches",
            {"action": "create", "name": "feat/demo"},
        )
        self.assertEqual(st, 200, br)
        self.assertEqual(br["status"]["branch"], "feat/demo")

        with open(os.path.join(ws, "main.py"), "w") as f:
            f.write("def greet():\n    return 'hi swarm'\n")

        # Tracked working-tree diff must work even if GIT_EXTERNAL_DIFF is set
        # and on Git versions where `-c diff.external=` would fail.
        with mock.patch.dict(os.environ, {"GIT_EXTERNAL_DIFF": "/nonexistent-ext-diff"}):
            st, tracked_diff = self._req("GET", f"/api/sessions/{sid}/git/diff?path=main.py")
        self.assertEqual(st, 200, tracked_diff)
        self.assertIn("-    return 'hello'", tracked_diff["diff"])
        self.assertIn("+    return 'hi swarm'", tracked_diff["diff"])

        # Stage and verify staged tracked diff too, then unstage before stash test.
        st, _ = self._req("POST", f"/api/sessions/{sid}/git/stage", {"paths": ["main.py"]})
        self.assertEqual(st, 200)
        st, staged_diff = self._req("GET", f"/api/sessions/{sid}/git/diff?path=main.py&staged=1")
        self.assertEqual(st, 200, staged_diff)
        self.assertIn("+    return 'hi swarm'", staged_diff["diff"])
        st, _ = self._req("POST", f"/api/sessions/{sid}/git/unstage", {"paths": ["main.py"]})
        self.assertEqual(st, 200)

        st, stashed = self._req("POST", f"/api/sessions/{sid}/git/stash", {"action": "push", "message": "wip"})
        self.assertEqual(st, 200, stashed)
        self.assertEqual(len(stashed["status"]["stashes"]), 1)

        st, stash_diff = self._req("GET", f"/api/sessions/{sid}/git/diff?stash=stash@{{0}}")
        self.assertEqual(st, 200, stash_diff)
        self.assertIn("+    return 'hi swarm'", stash_diff["diff"])

        st, popped = self._req("POST", f"/api/sessions/{sid}/git/stash", {"action": "pop", "ref": "stash@{0}"})
        self.assertEqual(st, 200, popped)
        self.assertEqual(popped["status"]["stashes"], [])

        st, c2 = self._req(
            "POST",
            f"/api/sessions/{sid}/git/commit",
            {"message": "feat: swarm greeting", "stageAll": True},
        )
        self.assertEqual(st, 200, c2)

        # History, commit detail, and branch compare vs base
        st, log_res = self._req("GET", f"/api/sessions/{sid}/git/log?limit=10")
        self.assertEqual(st, 200)
        self.assertEqual(len(log_res["commits"]), 2)
        head_hash = log_res["commits"][0]["hash"]

        st, detail = self._req("GET", f"/api/sessions/{sid}/git/commit/{head_hash}")
        self.assertEqual(st, 200, detail)
        self.assertEqual(detail["subject"], "feat: swarm greeting")
        self.assertEqual([f["path"] for f in detail["files"]], ["main.py"])

        st, cmp_res = self._req("GET", f"/api/sessions/{sid}/git/compare?base={base_branch}")
        self.assertEqual(st, 200, cmp_res)
        self.assertEqual(len(cmp_res["commits"]), 1)
        self.assertEqual([f["path"] for f in cmp_res["files"]], ["main.py"])

        # Switch back to base_branch and verify unmerged branch delete asks for force
        st, _ = self._req("POST", f"/api/sessions/{sid}/git/branches", {"action": "checkout", "name": base_branch})
        self.assertEqual(st, 200)
        st, unmerged = self._req("POST", f"/api/sessions/{sid}/git/branches", {"action": "delete", "name": "feat/demo"})
        self.assertEqual(st, 409)
        self.assertEqual(unmerged.get("code"), "unmerged")

        st, forced = self._req(
            "POST",
            f"/api/sessions/{sid}/git/branches",
            {"action": "delete", "name": "feat/demo", "force": True},
        )
        self.assertEqual(st, 200, forced)

        # Multi-repo discovery finds nested sub-repo
        sub = os.path.join(ws, "packages", "sublib")
        os.makedirs(sub, exist_ok=True)
        subprocess.run(["git", "init"], cwd=sub, check=True, capture_output=True)
        st, repos_res = self._req("GET", f"/api/sessions/{sid}/git/repos")
        self.assertEqual(st, 200, repos_res)
        repo_paths = [r["path"] for r in repos_res["repos"]]
        self.assertIn(".", repo_paths)
        self.assertIn("packages/sublib", repo_paths)

        # Graceful PR status when `gh` is unavailable
        with mock.patch("pythagoras.git_service._gh_bin", return_value=None):
            st, prs = self._req("GET", f"/api/sessions/{sid}/git/prs")
            self.assertEqual(st, 200, prs)
            self.assertFalse(prs["available"])
            self.assertIn("gh", prs["reason"])


if __name__ == "__main__":
    unittest.main()
