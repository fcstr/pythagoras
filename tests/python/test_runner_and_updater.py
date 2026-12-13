"""Tests for the decoupled `pythagoras-runner` daemon and git-tag auto-updater."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

# Ensure isolated DATA_DIR if this file is run standalone.
_OWN_TMP: str | None = None
if "DATA_DIR" not in os.environ:
    _OWN_TMP = tempfile.mkdtemp(prefix="pythagoras-runner-test-")
    os.environ["DATA_DIR"] = os.path.join(_OWN_TMP, "data")
    os.environ["WORKSPACE_ROOT"] = os.path.join(_OWN_TMP, "workspaces")
    os.environ["PORTAL_PASSWORD"] = "test-secret-pass"
    os.environ["PORTAL_SECRET"] = "test-signing-key-1234567890"

from pythagoras.api_updater import updater_routes  # noqa: E402
from pythagoras.db import create_session, events_since, get_session  # noqa: E402
from pythagoras.executors import _pi_args, apply_initial_model  # noqa: E402
from pythagoras.httpd import App, make_server  # noqa: E402
from pythagoras.runner import RunnerServer  # noqa: E402
from pythagoras.runner_client import RunnerClient  # noqa: E402
from pythagoras.session_manager import SessionManager  # noqa: E402
from pythagoras.updater import (  # noqa: E402
    Updater,
    _npm_deps_changed,
    compare_semver,
    detect_mode,
    parse_semver,
    select_latest_tag,
)


class _FakePiClient:
    """In-memory stand-in for `PiRpcClient` used to test runner persistence."""

    def __init__(self, session_file: str = "/tmp/fake-session.jsonl"):
        self._listeners: dict[str, list] = {"event": [], "stderr": [], "exit": []}
        self._closed = False
        self._session_file = session_file
        self.commands_received: list[tuple[str, dict | None]] = []

    def on(self, name: str, cb) -> None:
        self._listeners.setdefault(name, []).append(cb)

    def emit_event(self, msg: dict) -> None:
        for cb in list(self._listeners.get("event", [])):
            cb(msg)

    def send(self, type_: str, params=None, timeout_ms: int = 30_000) -> dict:
        self.commands_received.append((type_, params))
        if type_ == "get_state":
            return {"type": "response", "success": True, "data": {"model": "test-model"}}
        return {"type": "response", "success": True, "data": {}}

    def respond_ui(self, id_: str, response: dict) -> bool:
        self.commands_received.append(("ui", {"id": id_, **response}))
        return True

    def abort(self) -> None:
        self.commands_received.append(("abort", None))

    def dispose(self) -> None:
        if not self._closed:
            self._closed = True
            for cb in list(self._listeners.get("exit", [])):
                cb(0, None)

    @property
    def running(self) -> bool:
        return not self._closed

    @property
    def session_file(self) -> str:
        return self._session_file


class _FakeExecutor:
    def __init__(self) -> None:
        self.clients: dict[str, _FakePiClient] = {}

    def launch(self, opts: dict) -> _FakePiClient:
        c = _FakePiClient(session_file=f"/tmp/{opts['sessionId']}.jsonl")
        self.clients[opts["sessionId"]] = c
        return c

    def cleanup(self, session_id: str) -> None:
        pass


class RunnerPersistenceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="pyt-runner-")
        self.sock = os.path.join(self.tmp, "runner.sock")
        self.fake_exec = _FakeExecutor()
        self.runner = RunnerServer(
            self.sock,
            executor_factory=lambda: self.fake_exec,
            reconcile_orphans=False,
        )
        self.runner.start()

    def tearDown(self) -> None:
        self.runner.shutdown()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_session_survives_web_portal_restart(self) -> None:
        sid = "live-session-1"
        ws = os.path.join(self.tmp, "ws")
        os.makedirs(ws, exist_ok=True)
        create_session({"id": sid, "title": "Survives Restart", "workspace": ws, "executor": "host"})

        # 1. Portal #1 connects to the runner and starts a session.
        mgr1 = SessionManager(runner_socket=self.sock, auto_reconcile=False)
        self.assertTrue(mgr1.runner_connected)

        received_by_mgr1: list[dict] = []
        mgr1.on(f"session:{sid}", received_by_mgr1.append)

        client1 = mgr1.client(sid)
        self.assertEqual(client1.get_state(), {"model": "test-model"})
        self.assertIn(sid, self.fake_exec.clients)
        pi = self.fake_exec.clients[sid]

        # pi begins a run.
        pi.emit_event({"type": "agent_start"})
        time.sleep(0.15)
        self.assertEqual(get_session(sid)["status"], "running")
        self.assertTrue(any(r.get("type") == "agent_start" for r in received_by_mgr1))

        # 2. Portal #1 shuts down (simulating a web app update/restart).
        mgr1.shutdown()

        # The pi process MUST still be alive inside the runner!
        self.assertTrue(pi.running)

        # 3. While no web portal is connected, pi emits events directly to SQLite.
        pi.emit_event({
            "type": "message_end",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "finished during update"}]},
        })
        time.sleep(0.05)

        stored = events_since(sid, 0)
        self.assertTrue(any(e["type"] == "message_end" for e in stored))
        self.assertEqual(get_session(sid)["status"], "running")

        # 4. Portal #2 boots up and attaches to the same runner.
        mgr2 = SessionManager(runner_socket=self.sock, auto_reconcile=True)
        try:
            self.assertTrue(mgr2.runner_connected)
            # Session must NOT have been marked interrupted!
            self.assertEqual(get_session(sid)["status"], "running")
            self.assertTrue(mgr2.is_running(sid))

            received_by_mgr2: list[dict] = []
            mgr2.on(f"session:{sid}", received_by_mgr2.append)

            # Portal #2 can still send RPC commands to the surviving pi process.
            self.assertEqual(mgr2.client(sid).get_state(), {"model": "test-model"})

            # pi finishes its turn and Portal #2 receives the live event.
            pi.emit_event({"type": "agent_settled"})
            time.sleep(0.15)
            self.assertEqual(get_session(sid)["status"], "idle")
            self.assertTrue(any(r.get("type") == "agent_settled" for r in received_by_mgr2))
        finally:
            mgr2.shutdown()

    def test_offline_provider_falls_back_and_allows_model_switch(self) -> None:
        # CLI args must never pass --provider/--model, because an offline local
        # provider (e.g. llama-server) causes pi to exit(1) before RPC starts.
        args = _pi_args(
            {"provider": "llama-server=http://10.0.0.157:8080", "model": "qwen4-35b"},
            "/tmp/sess",
        )
        self.assertEqual(args, ["--mode", "rpc", "--session-dir", "/tmp/sess"])

        # Simulate pi rejecting the offline local model on initial set_model,
        # while staying alive so switching to Gemini succeeds.
        class _FallbackFakePi(_FakePiClient):
            def __init__(self) -> None:
                super().__init__()
                self.current = {"provider": "google-ai-ultra", "id": "gemini-4-neon"}

            def send(self, type_: str, params=None, timeout_ms: int = 30_000) -> dict:
                self.commands_received.append((type_, params))
                if type_ == "set_model":
                    prov = (params or {}).get("provider")
                    mid = (params or {}).get("modelId")
                    if prov == "llama-server=http://10.0.0.157:8080":
                        return {"type": "response", "success": False, "error": f"Model not found: {prov}/{mid}"}
                    self.current = {"provider": prov, "id": mid}
                    return {"type": "response", "success": True, "data": self.current}
                if type_ == "get_state":
                    return {"type": "response", "success": True, "data": {"model": self.current}}
                return {"type": "response", "success": True, "data": {}}

        fake = _FallbackFakePi()
        apply_initial_model(
            fake,
            {
                "provider": "llama-server=http://10.0.0.157:8080",
                "model": "qwen4-35b",
                "thinkingLevel": "medium",
            },
            label="test",
        )
        # Process stayed alive on fallback model, and switching to google succeeds.
        self.assertTrue(fake.running)
        self.assertEqual(fake.current["provider"], "google-ai-ultra")
        res = fake.send("set_model", {"provider": "google", "modelId": "gemini-3.5-flash"})
        self.assertTrue(res["success"])
        self.assertEqual(fake.current, {"provider": "google", "id": "gemini-3.5-flash"})


class SemverAndUpdaterTestCase(unittest.TestCase):
    def _create_git_fixture(self, initial_files: dict[str, str], tag: str = "v0.1.0") -> tuple[str, str]:
        tmp = tempfile.mkdtemp(prefix="pyt-git-upd-")
        remote = os.path.join(tmp, "remote.git")
        work = os.path.join(tmp, "work")
        subprocess.run(["git", "init", "--bare", remote], check=True, capture_output=True)
        subprocess.run(["git", "clone", remote, work], check=True, capture_output=True)
        subprocess.run(["git", "-C", work, "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", work, "config", "user.name", "Test"], check=True)
        self._commit_and_tag(work, initial_files, tag, push=True)
        return tmp, work

    def _commit_and_tag(self, work: str, files: dict[str, str], tag: str, *, push: bool = True) -> None:
        for rel_path, content in files.items():
            full = os.path.join(work, rel_path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
        subprocess.run(["git", "-C", work, "add", "."], check=True)
        subprocess.run(["git", "-C", work, "commit", "-m", tag], check=True, capture_output=True)
        subprocess.run(["git", "-C", work, "tag", tag], check=True)
        if push:
            subprocess.run(["git", "-C", work, "push", "origin", "HEAD", "--tags"], check=True, capture_output=True)

    def _wait_for_state(self, upd: Updater, targets: tuple[str, ...], timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st = upd.status()
            if st["state"] in targets:
                return st
            time.sleep(0.05)
        self.fail(f"Timed out waiting for state in {targets}; last status={upd.status()}")

    def test_semver_parsing_and_selection(self) -> None:
        self.assertEqual(parse_semver("v1.2.3"), (1, 2, 3, ""))
        self.assertEqual(parse_semver("v1.2.3-rc.1"), (1, 2, 3, "rc.1"))
        self.assertIsNone(parse_semver("not-a-tag"))

        self.assertEqual(compare_semver("v1.0.0", "v1.0.1"), -1)
        self.assertEqual(compare_semver("v1.2.0", "v1.2.0-rc.1"), 1)
        self.assertEqual(compare_semver("v2.0.0", "v1.9.9"), 1)

        tags = ["v0.1.0", "v0.2.0-rc.1", "v0.1.5", "random"]
        self.assertEqual(select_latest_tag(tags, include_prerelease=False), "v0.1.5")
        self.assertEqual(select_latest_tag(tags, include_prerelease=True), "v0.2.0-rc.1")

    def test_git_tag_check_and_apply_triggers_live_restart(self) -> None:
        tmp, work = self._create_git_fixture({"pythagoras/mod.py": "VERSION = 1\n"}, "v0.1.0")
        try:
            self._commit_and_tag(work, {"pythagoras/mod.py": "VERSION = 2\n"}, "v0.2.0")
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.2.0"], check=True, capture_output=True)

            restarted = threading.Event()
            upd = Updater(repo_root=work, on_restart=restarted.set)
            st = upd.check()
            self.assertEqual(st["mode"], "git")
            self.assertEqual(st["currentVersion"], "v0.1.0")
            self.assertEqual(st["latestVersion"], "v0.2.0")
            self.assertTrue(st["updateAvailable"])

            upd.start_update("v0.2.0")
            self.assertTrue(restarted.wait(timeout=10.0), "expected live restart callback to fire")
            with open(os.path.join(work, "pythagoras", "mod.py")) as f:
                self.assertIn("VERSION = 2", f.read())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_git_version_bump_skips_npm_and_keeps_lockfile_clean(self) -> None:
        pkg_v1 = json.dumps({"name": "pythagoras", "version": "0.1.0", "dependencies": {"a": "1.0.0"}})
        lock_v1 = json.dumps({"name": "pythagoras", "version": "0.1.0", "lockfileVersion": 3, "packages": {"": {"version": "0.1.0"}}})
        pkg_v2 = json.dumps({"name": "pythagoras", "version": "0.1.1", "dependencies": {"a": "1.0.0"}})
        lock_v2 = json.dumps({"name": "pythagoras", "version": "0.1.1", "lockfileVersion": 3, "packages": {"": {"version": "0.1.1"}}})
        tmp, work = self._create_git_fixture(
            {"pythagoras/__init__.py": '__version__ = "0.1.0"\n', "package.json": pkg_v1, "package-lock.json": lock_v1},
            "v0.1.0",
        )
        try:
            self._commit_and_tag(
                work,
                {"pythagoras/__init__.py": '__version__ = "0.1.1"\n', "package.json": pkg_v2, "package-lock.json": lock_v2},
                "v0.1.1",
            )
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.1.1"], check=True, capture_output=True)

            restarted = threading.Event()
            upd = Updater(repo_root=work, on_restart=restarted.set)
            upd.check()
            real_run = subprocess.run
            npm_calls: list[list[str]] = []

            def spy_run(cmd, *args, **kwargs):
                if isinstance(cmd, list) and cmd and cmd[0] == "npm":
                    npm_calls.append(cmd)
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return real_run(cmd, *args, **kwargs)

            with mock.patch("pythagoras.updater.subprocess.run", side_effect=spy_run):
                upd.start_update("v0.1.1")
                self.assertTrue(restarted.wait(timeout=10.0))

            self.assertFalse(_npm_deps_changed("v0.1.0", "v0.1.1", ["package.json", "package-lock.json"], work))
            self.assertEqual(npm_calls, [])
            dirty = subprocess.run(["git", "-C", work, "status", "--porcelain"], capture_output=True, text=True, check=True)
            self.assertEqual(dirty.stdout.strip(), "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_git_real_dep_change_runs_npm_ci_not_npm_install(self) -> None:
        pkg_v1 = json.dumps({"name": "pythagoras", "version": "0.1.0", "dependencies": {"a": "1.0.0"}})
        lock_v1 = json.dumps({"name": "pythagoras", "version": "0.1.0", "lockfileVersion": 3, "packages": {"": {"version": "0.1.0"}}})
        pkg_v2 = json.dumps({"name": "pythagoras", "version": "0.2.0", "dependencies": {"a": "2.0.0"}})
        lock_v2 = json.dumps({"name": "pythagoras", "version": "0.2.0", "lockfileVersion": 3, "packages": {"": {"version": "0.2.0"}}})
        tmp, work = self._create_git_fixture({"package.json": pkg_v1, "package-lock.json": lock_v1}, "v0.1.0")
        try:
            self._commit_and_tag(work, {"package.json": pkg_v2, "package-lock.json": lock_v2}, "v0.2.0")
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.2.0"], check=True, capture_output=True)

            upd = Updater(repo_root=work)
            upd.check()
            real_run = subprocess.run
            npm_calls: list[list[str]] = []

            def spy_run(cmd, *args, **kwargs):
                if isinstance(cmd, list) and cmd and cmd[0] == "npm":
                    npm_calls.append(cmd)
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return real_run(cmd, *args, **kwargs)

            with mock.patch("pythagoras.updater.subprocess.run", side_effect=spy_run):
                upd.start_update("v0.2.0")
                st = self._wait_for_state(upd, ("idle", "error"))

            self.assertEqual(st["state"], "idle")
            self.assertEqual(st["currentVersion"], "v0.2.0")
            self.assertIn(["npm", "ci", "--no-audit", "--no-fund"], npm_calls)
            self.assertIn(["npm", "run", "build", "-w", "@pythagoras/web"], npm_calls)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_git_docs_only_update_skips_restart(self) -> None:
        tmp, work = self._create_git_fixture({"README.md": "hello\n"}, "v0.1.0")
        try:
            self._commit_and_tag(work, {"README.md": "hello v2\n"}, "v0.1.1")
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.1.1"], check=True, capture_output=True)

            restarted = threading.Event()
            upd = Updater(repo_root=work, on_restart=restarted.set)
            upd.check()
            upd.start_update("v0.1.1")
            st = self._wait_for_state(upd, ("idle", "error"))
            self.assertEqual(st["state"], "idle")
            self.assertEqual(st["currentVersion"], "v0.1.1")
            self.assertFalse(st["updateAvailable"])
            self.assertFalse(restarted.is_set())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_git_dirty_tree_and_build_failure_rollback(self) -> None:
        tmp, work = self._create_git_fixture({"web/src/a.ts": "export const v = 1;\n"}, "v0.1.0")
        try:
            self._commit_and_tag(work, {"web/src/a.ts": "export const v = 2;\n"}, "v0.2.0")
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.2.0"], check=True, capture_output=True)

            upd = Updater(repo_root=work)
            upd.check()

            # 1. Dirty tree is rejected cleanly.
            with open(os.path.join(work, "web", "src", "a.ts"), "w") as f:
                f.write("dirty\n")
            upd.start_update("v0.2.0")
            st = self._wait_for_state(upd, ("error",))
            self.assertIn("uncommitted changes", st["lastError"])
            subprocess.run(["git", "-C", work, "checkout", "--", "web/src/a.ts"], check=True)

            # 2. Failed frontend build rolls checkout back to v0.1.0.
            real_run = subprocess.run

            def failing_build(cmd, *args, **kwargs):
                if isinstance(cmd, list) and cmd[:3] == ["npm", "run", "build"]:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="vite build exploded")
                return real_run(cmd, *args, **kwargs)

            with mock.patch("pythagoras.updater.subprocess.run", side_effect=failing_build):
                upd.start_update("v0.2.0")
                st2 = self._wait_for_state(upd, ("error",))

            self.assertIn("vite build exploded", st2["lastError"])
            with open(os.path.join(work, "web", "src", "a.ts")) as f:
                self.assertIn("v = 1", f.read())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_auto_apply_poll_loop_and_notify_fallback(self) -> None:
        tmp_no_git = tempfile.mkdtemp(prefix="pyt-nogit-")
        try:
            with mock.patch("pythagoras.updater.docker_sock.docker_available", return_value=False):
                self.assertEqual(detect_mode(tmp_no_git), "notify")
        finally:
            shutil.rmtree(tmp_no_git, ignore_errors=True)

        class _FakeSessions:
            runner_connected = True

            @staticmethod
            def active_session_ids() -> list[str]:
                return ["sess-1"]

        tmp, work = self._create_git_fixture({"pythagoras/mod.py": "VERSION = 1\n"}, "v0.1.0")
        restarted = threading.Event()
        upd = Updater(repo_root=work, session_manager=_FakeSessions(), on_restart=restarted.set)
        try:
            self._commit_and_tag(work, {"pythagoras/mod.py": "VERSION = 2\n"}, "v0.2.0")
            subprocess.run(["git", "-C", work, "checkout", "--quiet", "v0.1.0"], check=True)
            subprocess.run(["git", "-C", work, "tag", "-d", "v0.2.0"], check=True, capture_output=True)

            upd.update_config({"enabled": True, "autoApply": True, "includePrerelease": False})
            calls = {"n": 0}

            def fake_wait(_t):
                calls["n"] += 1
                if calls["n"] == 1:
                    return False
                upd._stop.set()
                return True

            with mock.patch.object(upd._stop, "wait", side_effect=fake_wait):
                upd._poll_loop()

            self.assertTrue(restarted.wait(timeout=10.0), "expected autoApply poll loop to trigger restart")
        finally:
            upd.update_config({"autoApply": False})
            shutil.rmtree(tmp, ignore_errors=True)

    def test_updater_http_api(self) -> None:
        upd = Updater(tag_fetcher=lambda: ["v0.1.0", "v1.0.0"])
        app = App()
        updater_routes(app, service=upd)
        server = make_server(app, 0, "127.0.0.1")
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/api/updater/check")
            resp = conn.getresponse()
            body = json.loads(resp.read().decode())
            self.assertEqual(resp.status, 200)
            self.assertEqual(body["latestVersion"], "v1.0.0")
            self.assertTrue(body["updateAvailable"])

            patch = json.dumps({"autoApply": True, "intervalMinutes": 30}).encode()
            conn.request("PATCH", "/api/updater/config", body=patch, headers={"Content-Type": "application/json"})
            resp2 = conn.getresponse()
            body2 = json.loads(resp2.read().decode())
            self.assertEqual(resp2.status, 200)
            self.assertTrue(body2["config"]["autoApply"])
            self.assertEqual(body2["config"]["intervalMinutes"], 30)
            conn.close()
        finally:
            upd.update_config({"autoApply": False, "intervalMinutes": 360})
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
