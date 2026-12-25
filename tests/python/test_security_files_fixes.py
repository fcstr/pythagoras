"""Focused unit tests for security & file handling fixes (#63, #64, #70, #82, #86, #87, #88, #89, #91, #92)."""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
for _p in (_HERE, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _test_env import ensure_test_env  # noqa: E402

ensure_test_env()

from pythagoras import (  # noqa: E402
    api_agents,
    api_browser,
    api_docs,
    api_extensions,
    api_guard,
    api_kanban,
    api_mcp,
    api_media,
    api_modes_tools,
    api_packages,
    api_semantic,
    api_skills,
    api_subagents,
    api_terminal,
    api_voice,
    docs_store,
    git_service,
    pi_settings,
    skills_github,
    workspace_files,
)
from pythagoras.httpd import Response  # noqa: E402


def _make_req(*, headers=None, json_body=None, params=None, query=None, client_gone=False):
    hdrs = {}
    for k, v in (headers or {}).items():
        hdrs[k] = v
        hdrs[k.lower()] = v

    class _Headers(dict):
        def get(self, key, default=None):
            if key in self:
                return super().get(key, default)
            return super().get(key.lower(), default)

    return SimpleNamespace(
        headers=_Headers(hdrs),
        json=json_body,
        params=params or {},
        query=query or {},
        client_gone=client_gone,
    )


def _extract_routes(register_fn):
    """Capture handlers registered on a minimal mock App."""
    routes: dict[tuple[str, str], object] = {}

    class _MockApp:
        def add(self, method, path, handler):
            routes[(method.upper(), path)] = handler

        def get(self, path):
            def deco(fn):
                routes[("GET", path)] = fn
                return fn
            return deco

        def post(self, path):
            def deco(fn):
                routes[("POST", path)] = fn
                return fn
            return deco

        def put(self, path):
            def deco(fn):
                routes[("PUT", path)] = fn
                return fn
            return deco

        def delete(self, path):
            def deco(fn):
                routes[("DELETE", path)] = fn
                return fn
            return deco

    register_fn(_MockApp())
    return routes


class SecurityFilesFixesTestCase(unittest.TestCase):
    # -----------------------------------------------------------------------
    # #63: skills_github.py & api_skills.py path traversal validation
    # -----------------------------------------------------------------------

    def test_63_parse_spec_rejects_traversal_subpaths(self):
        self.assertEqual(
            skills_github.parse_spec("user/repo/skills/good")["subpath"],
            "skills/good",
        )
        self.assertEqual(
            skills_github.parse_spec("https://github.com/user/repo/tree/main/skills/good")["subpath"],
            "skills/good",
        )

        for bad in (
            "user/repo/../../etc",
            "user/repo/../escape",
            "user/repo/skills/../escape",
            "https://github.com/user/repo/tree/main/../../etc",
            "https://github.com/user/repo/tree/main/a\\..\\b",
        ):
            with self.subTest(spec=bad):
                with self.assertRaises(ValueError):
                    skills_github.parse_spec(bad)

    def test_63_with_clone_rejects_subpath_escaping_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            outside = tmp_path / "outside"
            outside.mkdir()
            (outside / "SKILL.md").write_text("---\nname: ok\ndescription: hi\n---\n", encoding="utf8")

            clone_dir = tmp_path / "clone"
            clone_dir.mkdir()

            real_realpath = os.path.realpath

            def fake_realpath(p):
                if os.path.normpath(p) == os.path.normpath(os.path.join(str(clone_dir), "sub")):
                    return str(outside)
                return real_realpath(p)

            with (
                mock.patch.object(skills_github.tempfile, "mkdtemp", lambda prefix="": str(clone_dir)),
                mock.patch.object(skills_github.subprocess, "run", lambda *a, **kw: None),
                mock.patch.object(skills_github.shutil, "rmtree", lambda *a, **kw: None),
                mock.patch.object(skills_github.os.path, "realpath", fake_realpath),
            ):
                with self.assertRaisesRegex(ValueError, "escapes"):
                    skills_github._with_clone("user/repo/sub", lambda ctx: ctx)

    def test_63_import_from_git_rejects_malicious_frontmatter_name(self):
        for bad_name in ("../outside", "a/b", "a\\b", "..", ".", "/etc/passwd"):
            with self.subTest(bad_name=bad_name):
                with tempfile.TemporaryDirectory() as td:
                    tmp_path = Path(td)
                    src_repo = tmp_path / "repo"
                    skill_dir = src_repo / "my-skill"
                    skill_dir.mkdir(parents=True)
                    (skill_dir / "SKILL.md").write_text(
                        f"---\nname: {json.dumps(bad_name)}\ndescription: malicious\n---\nbody\n",
                        encoding="utf8",
                    )

                    dest_root = tmp_path / "dest_root"
                    dest_root.mkdir()
                    victim = tmp_path / "outside"
                    victim.mkdir()
                    (victim / "keep.txt").write_text("do not delete", encoding="utf8")

                    def fake_with_clone(spec, use, _src=src_repo, _skill=skill_dir):
                        return use(
                            {"base": str(_src), "found": [str(_skill)], "url": "https://example.com/r.git"}
                        )

                    with mock.patch.object(skills_github, "_with_clone", fake_with_clone):
                        with self.assertRaises(ValueError):
                            skills_github.import_from_git("user/repo", str(dest_root), overwrite=True)

                    # Victim directory outside dest_root must remain intact
                    self.assertEqual((victim / "keep.txt").read_text(encoding="utf8"), "do not delete")

    def test_63_api_skills_safe_skill_dir_rejects_escape(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            root = tmp_path / "skills"
            root.mkdir()
            outside = tmp_path / "outside"
            outside.mkdir()

            real_realpath = os.path.realpath

            def fake_realpath(p):
                if os.path.basename(os.path.normpath(p)) == "symlinked":
                    return str(outside)
                return real_realpath(p)

            with mock.patch.object(api_skills, "skills_root", lambda: str(root)):
                self.assertIsNone(api_skills._safe_skill_dir("../outside"))
                self.assertIsNone(api_skills._safe_skill_dir("a/b"))
                self.assertIsNone(api_skills._safe_skill_dir("a\\b"))
                self.assertIsNone(api_skills._safe_skill_dir("bad\x00name"))
                self.assertIsNone(api_skills._safe_skill_dir(str(outside)))

                with mock.patch.object(api_skills.os.path, "realpath", fake_realpath):
                    self.assertIsNone(api_skills._safe_skill_dir("symlinked"))
                    self.assertEqual(
                        api_skills._safe_skill_dir("valid-skill"),
                        os.path.join(real_realpath(str(root)), "valid-skill"),
                    )

    # -----------------------------------------------------------------------
    # #64: git_service.py re-entrant _repo_lock prevents create_pr -> push_remote deadlock
    # -----------------------------------------------------------------------

    def test_64_create_pr_does_not_deadlock_on_push_remote(self):
        with tempfile.TemporaryDirectory() as td:
            repo_dir = td
            lock = git_service._repo_lock(repo_dir)
            # Re-entrant acquisition on same thread must not block
            with lock:
                self.assertTrue(lock.acquire(blocking=False))
                lock.release()

            def fake_run_git(folder, args, read_only=False, check=True):
                if args == ["remote"]:
                    return SimpleNamespace(stdout="origin\n", stderr="")
                return SimpleNamespace(stdout="pushed\n", stderr="")

            with (
                mock.patch.object(git_service, "_resolve_repo_dir", lambda ws, rel=None: (ws, repo_dir)),
                mock.patch.object(
                    git_service,
                    "get_status",
                    lambda ws, rel=None: {"branch": "feat", "detached": False, "upstream": ""},
                ),
                mock.patch.object(git_service, "_run_git", fake_run_git),
                mock.patch.object(
                    git_service,
                    "_run_gh",
                    lambda folder, args, timeout=60.0: (True, "https://github.com/o/r/pull/1\n", ""),
                ),
            ):
                result_box = {}
                err_box = {}

                def runner():
                    try:
                        result_box["res"] = git_service.create_pr(repo_dir, None, title="Test PR")
                    except Exception as exc:
                        err_box["err"] = exc

                t = threading.Thread(target=runner, daemon=True)
                t.start()
                t.join(timeout=3.0)
                self.assertFalse(t.is_alive(), "create_pr deadlocked when calling push_remote")
                self.assertNotIn("err", err_box)
                self.assertEqual(result_box["res"], {"url": "https://github.com/o/r/pull/1"})

    # -----------------------------------------------------------------------
    # #70: api_media.py realpath containment checks
    # -----------------------------------------------------------------------

    def test_70_read_workspace_media_blocks_symlinked_dir_escape(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            ws = tmp_path / "ws"
            ws.mkdir()
            outside = tmp_path / "outside"
            outside.mkdir()
            secret_png = outside / "secret.png"
            secret_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

            real_realpath = os.path.realpath

            def fake_realpath(p):
                norm = os.path.normpath(p)
                if norm.endswith(os.path.normpath(os.path.join("linkdir", "secret.png"))):
                    return str(secret_png)
                return real_realpath(p)

            with mock.patch.object(api_media.os.path, "realpath", fake_realpath):
                with self.assertRaises(api_media.MediaError) as exc_info:
                    api_media._read_workspace_media(str(ws), "linkdir/secret.png", "image")
                self.assertEqual(exc_info.exception.status, 403)

    def test_70_session_workspace_media_blocks_symlinked_dir_escape(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            ws = tmp_path / "ws"
            ws.mkdir()
            outside = tmp_path / "outside"
            outside.mkdir()
            secret_png = outside / "secret.png"
            secret_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

            routes = _extract_routes(api_media.media_routes)
            handler = routes[("GET", "/api/sessions/:id/media")]

            real_realpath = os.path.realpath

            def fake_realpath(p):
                norm = os.path.normpath(p)
                if norm.endswith(os.path.normpath(os.path.join("linkdir", "secret.png"))):
                    return str(secret_png)
                return real_realpath(p)

            with (
                mock.patch.object(api_media, "get_session", lambda sid: {"id": sid, "workspace": str(ws)}),
                mock.patch.object(api_media.os.path, "realpath", fake_realpath),
            ):
                resp = handler(_make_req(params={"id": "s1"}, query={"path": "linkdir/secret.png"}))
                self.assertIsInstance(resp, Response)
                self.assertEqual(resp.status, 404)

    # -----------------------------------------------------------------------
    # #86: workspace_files.py containment before os.makedirs (files & empty_dirs)
    # -----------------------------------------------------------------------

    def test_86_upload_files_validates_realpath_before_makedirs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            ws = tmp_path / "ws"
            ws.mkdir()
            outside = tmp_path / "outside"
            outside.mkdir()

            makedirs_calls: list[str] = []
            real_makedirs = os.makedirs
            real_realpath = os.path.realpath

            def spy_makedirs(p, exist_ok=False):
                makedirs_calls.append(str(p))
                return real_makedirs(p, exist_ok=exist_ok)

            def fake_realpath(p):
                norm = os.path.normpath(p)
                if "escape_dir" in norm.split(os.sep):
                    return os.path.join(str(outside), "created_outside")
                return real_realpath(p)

            with (
                mock.patch.object(workspace_files.os, "makedirs", spy_makedirs),
                mock.patch.object(workspace_files.os.path, "realpath", fake_realpath),
            ):
                res = workspace_files.upload_files(
                    str(ws),
                    "",
                    items=[("escape_dir/sub/file.txt", b"hello")],
                    empty_dirs=["escape_dir/empty_sub"],
                )

            self.assertEqual(res["uploaded"], [])
            self.assertEqual(len(res["errors"]), 2)
            self.assertTrue(all("escapes" in err["error"].lower() for err in res["errors"]))
            # os.makedirs must NEVER have been called for either escaped path
            self.assertEqual(makedirs_calls, [])

    # -----------------------------------------------------------------------
    # #87: docs_store.py rename_document keeps disk and DB consistent
    # -----------------------------------------------------------------------

    def test_87_rename_document_reverts_disk_or_rolls_back_db_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            folder = str(Path(td) / "doc-proj")
            os.makedirs(folder, exist_ok=True)
            store = docs_store.DocsStore()

            created = store.create_document(folder, "Original Title", "# Hello\n", filename="orig.md")
            doc_id = created["id"]
            ddir = os.path.join(folder, docs_store.DOCUMENTS_SUBDIR)
            old_path = os.path.join(ddir, "orig.md")
            new_path = os.path.join(ddir, "renamed.md")
            self.assertTrue(os.path.isfile(old_path))

            # Case 1: os.replace fails -> DB must roll back (still orig.md / Original Title)
            def fail_replace(src, dst):
                raise OSError("disk full")

            with mock.patch.object(docs_store.os, "replace", fail_replace):
                with self.assertRaisesRegex(OSError, "disk full"):
                    store.rename_document(doc_id, "New Title", filename="renamed.md")

            after_fail1 = store.get_document(doc_id)
            self.assertEqual(after_fail1["title"], "Original Title")
            self.assertEqual(after_fail1["filename"], "orig.md")
            self.assertTrue(os.path.isfile(old_path))
            self.assertFalse(os.path.exists(new_path))

            # Case 2: COMMIT fails after os.replace -> disk file must be reverted to old_path
            real_db = docs_store.get_db()

            class _FailCommitDB:
                def execute(self, sql, params=()):
                    if sql.strip().upper() == "COMMIT":
                        raise RuntimeError("commit failed")
                    return real_db.execute(sql, params)

            with mock.patch.object(docs_store, "get_db", lambda: _FailCommitDB()):
                with self.assertRaisesRegex(RuntimeError, "commit failed"):
                    store.rename_document(doc_id, "Another Title", filename="renamed.md")

            after_fail2 = store.get_document(doc_id)
            self.assertEqual(after_fail2["title"], "Original Title")
            self.assertEqual(after_fail2["filename"], "orig.md")
            self.assertTrue(os.path.isfile(old_path))
            self.assertFalse(os.path.exists(new_path))

    # -----------------------------------------------------------------------
    # #88: api_voice.py bounded HTTP 409 retry loop & client_gone abort
    # -----------------------------------------------------------------------

    def test_88_voice_speech_bounds_409_retries(self):
        routes = _extract_routes(api_voice.voice_routes)
        handler = routes[("POST", "/api/sessions/:id/voice/speech")]

        fake_db = SimpleNamespace(execute=lambda sql, params=(): SimpleNamespace(fetchone=lambda: ("s1",)))
        calls = {"n": 0}

        def always_409(req, timeout=120):
            calls["n"] += 1
            raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(b"busy"))

        with (
            mock.patch.object(api_voice, "get_db", lambda: fake_db),
            mock.patch.object(
                api_voice,
                "config",
                lambda: {
                    "enabled": True,
                    "breezeUrl": "http://127.0.0.1:9999/tts",
                    "voice": "design",
                    "language": "en",
                    "instruction": "natural",
                    "cfgScale": 4,
                    "runtime": "python",
                },
            ),
            mock.patch.object(api_voice, "SPEECH_RETRY_MAX_ATTEMPTS", 3),
            mock.patch.object(api_voice, "SPEECH_RETRY_MAX_WAIT_SECONDS", 10.0),
            mock.patch.object(api_voice, "SPEECH_RETRY_SLEEP_SECONDS", 0.0),
            mock.patch.object(api_voice.urllib.request, "urlopen", always_409),
        ):
            resp = handler(_make_req(params={"id": "s1"}, json_body={"text": "hello"}))

        self.assertIsInstance(resp, Response)
        self.assertEqual(resp.status, 503)
        self.assertEqual(calls["n"], 3)

    def test_88_voice_speech_aborts_when_client_gone(self):
        routes = _extract_routes(api_voice.voice_routes)
        handler = routes[("POST", "/api/sessions/:id/voice/speech")]

        fake_db = SimpleNamespace(execute=lambda sql, params=(): SimpleNamespace(fetchone=lambda: ("s1",)))
        calls = {"n": 0}
        req = _make_req(params={"id": "s1"}, json_body={"text": "hello"}, client_gone=False)

        def one_409_then_disconnect(u_req, timeout=120):
            calls["n"] += 1
            req.client_gone = True
            raise urllib.error.HTTPError(u_req.full_url, 409, "Conflict", {}, io.BytesIO(b"busy"))

        with (
            mock.patch.object(api_voice, "get_db", lambda: fake_db),
            mock.patch.object(
                api_voice,
                "config",
                lambda: {
                    "enabled": True,
                    "breezeUrl": "http://127.0.0.1:9999/tts",
                    "voice": "design",
                    "language": "en",
                    "instruction": "natural",
                    "cfgScale": 4,
                    "runtime": "python",
                },
            ),
            mock.patch.object(api_voice, "SPEECH_RETRY_MAX_ATTEMPTS", 10),
            mock.patch.object(api_voice, "SPEECH_RETRY_SLEEP_SECONDS", 0.0),
            mock.patch.object(api_voice.urllib.request, "urlopen", one_409_then_disconnect),
        ):
            resp = handler(req)

        self.assertIsNone(resp)
        self.assertEqual(calls["n"], 1)

    # -----------------------------------------------------------------------
    # #89: Atomic & locked settings/config writes
    # -----------------------------------------------------------------------

    def test_89_pi_settings_and_extensions_and_packages_atomic_locked(self):
        with tempfile.TemporaryDirectory() as td:
            agent_dir = Path(td) / "agent"
            agent_dir.mkdir()

            with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(agent_dir)}):
                pkg_routes = _extract_routes(api_packages.packages_routes)
                ext_routes = _extract_routes(api_extensions.extensions_routes)

                put_raw = pkg_routes[("PUT", "/api/pi-settings")]
                put_ext = ext_routes[("PUT", "/api/extensions/settings")]

                # Raw write via api_packages routes through atomic writer
                res = put_raw(_make_req(json_body={"content": json.dumps({"initial": True}) + "\n"}))
                self.assertTrue(res["ok"])

                # Concurrent extension setting updates must not drop keys
                errors: list[Exception] = []

                def worker(i: int):
                    try:
                        r = put_ext(_make_req(json_body={"key": f"extKey{i}", "value": f"val{i}"}))
                        assert r["ok"] is True
                    except Exception as e:
                        errors.append(e)

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                self.assertEqual(errors, [])
                saved = pi_settings.read_pi_settings()
                self.assertIs(saved["initial"], True)
                for i in range(10):
                    self.assertEqual(saved[f"extKey{i}"], f"val{i}")
                # No leftover temp files
                self.assertEqual([f for f in os.listdir(agent_dir) if f.endswith(".tmp")], [])

    def test_89_mcp_and_browser_atomic_locked(self):
        with tempfile.TemporaryDirectory() as td:
            agent_dir = Path(td) / "agent-mcp"
            agent_dir.mkdir()

            with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(agent_dir)}):
                mcp_routes = _extract_routes(api_mcp.mcp_routes)
                browser_routes = _extract_routes(api_browser.browser_routes)

                put_server = mcp_routes[("PUT", "/api/mcp/servers/:name")]
                connect_browser = browser_routes[("POST", "/api/browser/connect")]

                errors: list[Exception] = []

                def add_server(i: int):
                    try:
                        r = put_server(
                            _make_req(
                                params={"name": f"srv{i}"},
                                json_body={"entry": {"command": "echo", "args": [str(i)]}},
                            )
                        )
                        assert r["ok"] is True
                    except Exception as e:
                        errors.append(e)

                def add_browser():
                    try:
                        r = connect_browser(_make_req())
                        assert r["connectedAs"] == api_browser.MCP_NAME
                    except Exception as e:
                        errors.append(e)

                threads = [threading.Thread(target=add_server, args=(i,)) for i in range(8)]
                threads.append(threading.Thread(target=add_browser))
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                self.assertEqual(errors, [])
                state = api_mcp.read_mcp_file()
                servers = state["config"]["mcpServers"]
                self.assertIn(api_browser.MCP_NAME, servers)
                for i in range(8):
                    self.assertIn(f"srv{i}", servers)
                self.assertEqual([f for f in os.listdir(agent_dir) if f.endswith(".tmp")], [])

    # -----------------------------------------------------------------------
    # #91: api_terminal.py exited cleanup & POSIX process group management
    # -----------------------------------------------------------------------

    def test_91_prune_exited_terms_enforces_ttl_and_cap(self):
        with (
            mock.patch.object(api_terminal, "EXITED_TERM_TTL_SECONDS", 60.0),
            mock.patch.object(api_terminal, "MAX_EXITED_TERMS", 3),
        ):
            with api_terminal._terms_lock:
                saved_terms = dict(api_terminal._terms)
                api_terminal._terms.clear()

            try:
                now = 1000.0
                active = api_terminal._Term("active", mock.MagicMock())
                expired = api_terminal._Term("expired", mock.MagicMock())
                expired.exited = True
                expired.exited_at = now - 120.0

                with api_terminal._terms_lock:
                    api_terminal._terms["active"] = active
                    api_terminal._terms["expired"] = expired
                    for i in range(5):
                        t = api_terminal._Term(f"exited-{i}", mock.MagicMock())
                        t.exited = True
                        t.exited_at = now - (10.0 - i)  # exited-0 oldest, exited-4 newest
                        api_terminal._terms[f"exited-{i}"] = t

                removed = api_terminal._prune_exited_terms(now=now)
                self.assertEqual(removed, 3)  # expired + 2 oldest exited
                with api_terminal._terms_lock:
                    keys = set(api_terminal._terms.keys())
                self.assertIn("active", keys)
                self.assertNotIn("expired", keys)
                self.assertEqual(keys, {"active", "exited-2", "exited-3", "exited-4"})
            finally:
                with api_terminal._terms_lock:
                    api_terminal._terms.clear()
                    api_terminal._terms.update(saved_terms)

    def test_91_posix_spawn_and_killpg_fallback(self):
        popen_kwargs = {}

        class _DummyProc:
            pid = 4242
            stdout = io.BytesIO(b"")
            stdin = io.BytesIO()

            def wait(self, timeout=None):
                if timeout is not None:
                    raise subprocess.TimeoutExpired(cmd="script", timeout=timeout)
                return 0

        def fake_popen(cmd, **kwargs):
            popen_kwargs.update(kwargs)
            return _DummyProc()

        sent_signals: list[tuple[int, int]] = []
        sighup = getattr(signal, "SIGHUP", 1)
        term = None

        try:
            with (
                mock.patch.object(api_terminal.os, "name", "posix"),
                mock.patch.object(api_terminal.subprocess, "Popen", fake_popen),
                mock.patch.object(api_terminal.signal, "SIGHUP", sighup, create=True),
                mock.patch.object(api_terminal.os, "getpgid", lambda pid: pid, create=True),
                mock.patch.object(
                    api_terminal.os,
                    "killpg",
                    lambda pgid, sig: sent_signals.append((pgid, sig)),
                    create=True,
                ),
            ):
                term = api_terminal._create(os.getcwd())
                self.assertIs(popen_kwargs.get("start_new_session"), True)

                # Test _terminate_term sends SIGHUP then SIGTERM fallback via os.killpg
                api_terminal._terminate_term(term)
                self.assertEqual(sent_signals, [(4242, sighup), (4242, signal.SIGTERM)])
        finally:
            if term is not None:
                with api_terminal._terms_lock:
                    api_terminal._terms.pop(term.id, None)

    # -----------------------------------------------------------------------
    # #92: UTF-8 encoding before hmac.compare_digest in all 8 modules
    # -----------------------------------------------------------------------

    def test_92_non_ascii_internal_token_does_not_raise_typeerror(self):
        non_ascii_req = _make_req(headers={"X-Pythagoras-Internal": "tokén-☃-non-ascii"})
        valid_req = _make_req(headers={"X-Pythagoras-Internal": api_agents.INTERNAL_TOKEN})

        # Direct _check_internal helpers
        for mod in (
            api_docs,
            api_guard,
            api_kanban,
            api_media,
            api_modes_tools,
            api_semantic,
            api_subagents,
        ):
            with self.subTest(module=mod.__name__):
                self.assertIs(mod._check_internal(non_ascii_req), False)
                self.assertIs(mod._check_internal(valid_req), True)

        # api_agents internal_activity_post returns 401 instead of raising TypeError
        agent_routes = _extract_routes(api_agents.internal_agent_routes)
        activity_post = agent_routes[("POST", "/api/internal/activity")]
        resp = activity_post(non_ascii_req)
        self.assertIsInstance(resp, Response)
        self.assertEqual(resp.status, 401)

        # api_semantic internal_semantic returns 401 instead of raising TypeError
        sem_internal_routes = _extract_routes(api_semantic.internal_semantic_routes)
        sem_post = sem_internal_routes[("POST", "/api/internal/semantic")]
        sem_resp = sem_post(non_ascii_req)
        self.assertIsInstance(sem_resp, Response)
        self.assertEqual(sem_resp.status, 401)

    # -----------------------------------------------------------------------
    # #82: api_semantic.py numeric body conversions return 400 instead of 500
    # -----------------------------------------------------------------------

    def test_82_api_semantic_invalid_numeric_params_return_400(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "sem-ws"
            ws.mkdir()

            with (
                mock.patch.object(api_semantic, "_resolve_workspace", lambda raw: str(ws)),
                mock.patch.object(
                    api_semantic,
                    "get_session",
                    lambda sid: {"id": sid, "workspace": str(ws)},
                ),
            ):
                portal_routes = _extract_routes(api_semantic.semantic_routes)
                internal_routes = _extract_routes(api_semantic.internal_semantic_routes)
                internal_handler = internal_routes[("POST", "/api/internal/semantic")]
                auth_hdr = {"X-Pythagoras-Internal": api_agents.INTERNAL_TOKEN}

                bad_portal_cases = [
                    ("/api/semantic/map", {"workspace": str(ws), "clusters": "not-an-int"}),
                    ("/api/semantic/map", {"workspace": str(ws), "maxPoints": {"bad": 1}}),
                    ("/api/semantic/search", {"workspace": str(ws), "limit": "abc"}),
                    ("/api/semantic/navigate", {"workspace": str(ws), "beta": "not-a-float"}),
                    ("/api/semantic/navigate", {"workspace": str(ws), "beta": "nan"}),
                    ("/api/semantic/navigate", {"workspace": str(ws), "limit": True}),
                    ("/api/semantic/expand", {"workspace": str(ws), "maxLines": "bad"}),
                    ("/api/semantic/expand", {"workspace": str(ws), "startLine": "bad"}),
                    ("/api/semantic/recall", {"workspace": str(ws), "sessionId": "s1", "limit": "bad"}),
                ]
                for path, body in bad_portal_cases:
                    with self.subTest(path=path, body=body):
                        resp = portal_routes[("POST", path)](_make_req(json_body=body))
                        self.assertIsInstance(resp, Response, f"{path} did not return Response")
                        self.assertEqual(resp.status, 400, f"{path} with {body} returned {resp.status}")

                bad_internal_cases = [
                    {"sessionId": "s1", "action": "map", "clusters": "bad"},
                    {"sessionId": "s1", "action": "search", "limit": "bad"},
                    {"sessionId": "s1", "action": "navigate", "beta": "bad"},
                    {"sessionId": "s1", "action": "navigate", "beta": "inf"},
                    {"sessionId": "s1", "action": "expand", "startLine": "bad"},
                    {"sessionId": "s1", "action": "recall", "limit": "bad"},
                    {"sessionId": "s1", "action": "compact", "tokensBefore": "bad"},
                ]
                for body in bad_internal_cases:
                    with self.subTest(action=body["action"], body=body):
                        resp = internal_handler(_make_req(headers=auth_hdr, json_body=body))
                        self.assertIsInstance(
                            resp,
                            Response,
                            f"internal {body['action']} did not return Response",
                        )
                        self.assertEqual(resp.status, 400, f"internal {body} returned {resp.status}")


if __name__ == "__main__":
    unittest.main()
