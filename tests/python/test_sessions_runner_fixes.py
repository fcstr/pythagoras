"""Focused unit tests for sessions-runner fixes (#61, #66, #68, #74)."""

from __future__ import annotations

import ast
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

from pythagoras.db import create_session, get_session, update_session  # noqa: E402
from pythagoras.pi_rpc import PiError, PiRpcClient, state_is_idle  # noqa: E402
from pythagoras.runner import RunnerServer, SUBSCRIBER_SEND_TIMEOUT, _Subscriber  # noqa: E402
from pythagoras.runner_client import RemotePiClient  # noqa: E402
from pythagoras.session_manager import SessionManager  # noqa: E402


class Issue61IsIdleTests(unittest.TestCase):
    """#61: PiRpcClient.is_idle() and RemotePiClient.is_idle() accurately detect idle state."""

    def test_state_is_idle_helper(self) -> None:
        self.assertTrue(state_is_idle({"isStreaming": False}))
        self.assertTrue(
            state_is_idle({"isStreaming": False, "isCompacting": False, "pendingMessageCount": 0})
        )
        self.assertFalse(state_is_idle({"isStreaming": True}))
        self.assertFalse(state_is_idle({"isStreaming": False, "isCompacting": True}))
        self.assertFalse(state_is_idle({"isStreaming": False, "pendingMessageCount": 1}))
        # Missing or non-bool isStreaming must NOT be treated as idle.
        self.assertFalse(state_is_idle({"model": "test-model"}))
        self.assertFalse(state_is_idle(None))
        self.assertFalse(state_is_idle("idle"))

    def _make_bare_pi_rpc_client(self) -> PiRpcClient:
        client = object.__new__(PiRpcClient)
        client._session_file = None
        client._buffer = ""
        client._pending = {}
        client._closed = False
        client._in_turn = False
        client._lock = threading.Lock()
        client._write_lock = threading.Lock()
        client._listeners = {"event": [], "stderr": [], "exit": [], "error": []}
        client._stderr_tail = ""
        client._stderr_done = threading.Event()
        return client

    def test_pi_rpc_client_is_idle_tracks_turn_and_state(self) -> None:
        client = self._make_bare_pi_rpc_client()
        get_state_calls = []

        def fake_get_state():
            get_state_calls.append(1)
            return {"isStreaming": False, "isCompacting": False, "pendingMessageCount": 0}

        client.get_state = fake_get_state  # type: ignore[method-assign]

        # Idle when no turn active and get_state reports not streaming.
        self.assertTrue(client.is_idle())
        self.assertEqual(len(get_state_calls), 1)

        # Once agent_start arrives, is_idle() returns False without calling get_state().
        client._dispatch({"type": "agent_start"})
        self.assertFalse(client.is_idle())
        self.assertEqual(len(get_state_calls), 1)

        # After agent_settled, is_idle() queries get_state() again and returns True.
        client._dispatch({"type": "agent_settled"})
        self.assertTrue(client.is_idle())
        self.assertEqual(len(get_state_calls), 2)

        # If get_state reports isStreaming=True (e.g. before agent_start arrives), returns False.
        client.get_state = lambda: {"isStreaming": True}  # type: ignore[method-assign]
        self.assertFalse(client.is_idle())

        # If get_state raises PiError, returns False conservatively.
        def failing_state():
            raise PiError("timed out")

        client.get_state = failing_state  # type: ignore[method-assign]
        self.assertFalse(client.is_idle())

        # Closed client returns False.
        client._closed = True
        client.get_state = fake_get_state  # type: ignore[method-assign]
        self.assertFalse(client.is_idle())

    def test_remote_pi_client_is_idle(self) -> None:
        fake_runner = mock.MagicMock()
        client = RemotePiClient(fake_runner, "sess-1")

        fake_runner.rpc.return_value = {
            "success": True,
            "data": {"isStreaming": False, "isCompacting": False, "pendingMessageCount": 0},
        }
        self.assertTrue(client.is_idle())

        fake_runner.rpc.return_value = {
            "success": True,
            "data": {"isStreaming": True, "isCompacting": False, "pendingMessageCount": 0},
        }
        self.assertFalse(client.is_idle())

        fake_runner.rpc.return_value = {"success": True, "data": {"model": "test-model"}}
        self.assertFalse(client.is_idle())

        fake_runner.rpc.side_effect = PiError("runner disconnected")
        self.assertFalse(client.is_idle())

        fake_runner.rpc.side_effect = None
        fake_runner.rpc.return_value = {"success": True, "data": {"isStreaming": False}}
        client._disposed = True
        self.assertFalse(client.is_idle())

    def test_slash_command_clears_running_status_when_client_is_idle(self) -> None:
        ws = tempfile.mkdtemp(prefix="pyt-issue61-")
        sid = "sess-slash-cmd-61"
        create_session({"id": sid, "title": "Slash Cmd", "workspace": ws, "executor": "host"})

        with mock.patch.dict(os.environ, {"RUNNER_MODE": "inprocess"}):
            mgr = SessionManager(auto_reconcile=False)

        fake_client = mock.MagicMock()
        fake_client.running = True
        fake_client.get_commands.return_value = [{"name": "ext-cmd"}]
        fake_client.is_idle.return_value = True
        mgr._live[sid] = {"client": fake_client, "executor": None}

        statuses: list[str] = []
        mgr.on(
            f"session:{sid}",
            lambda row: statuses.append(row["type"]) if row.get("type") == "portal_status" else None,
        )

        mgr.prompt(sid, "/ext-cmd")

        fake_client.prompt.assert_called_once()
        fake_client.is_idle.assert_called_once()
        self.assertEqual(get_session(sid)["status"], "idle")
        self.assertGreaterEqual(len(statuses), 2)

        # Conversely, a normal prompt where is_idle() is False stays "running".
        fake_client.is_idle.return_value = False
        mgr.prompt(sid, "hello world")
        self.assertEqual(get_session(sid)["status"], "running")


class Issue66SingleIsBusyTests(unittest.TestCase):
    """#66: SessionManager defines a single is_busy() checking _compacting, _asking, and DB status."""

    def test_single_is_busy_definition_in_source(self) -> None:
        src_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "pythagoras", "session_manager.py")
        )
        with open(src_path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=src_path)

        sm_cls = next(
            node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SessionManager"
        )
        is_busy_defs = [
            node for node in sm_cls.body if isinstance(node, ast.FunctionDef) and node.name == "is_busy"
        ]
        self.assertEqual(len(is_busy_defs), 1, "SessionManager must define is_busy exactly once")

    def test_is_busy_checks_compacting_asking_and_db_status(self) -> None:
        ws = tempfile.mkdtemp(prefix="pyt-issue66-")
        sid = "sess-busy-66"
        create_session({"id": sid, "title": "Busy Test", "workspace": ws, "executor": "host"})

        with mock.patch.dict(os.environ, {"RUNNER_MODE": "inprocess"}):
            mgr = SessionManager(auto_reconcile=False)

        self.assertFalse(mgr.is_busy(sid))

        # 1. _compacting makes is_busy() and any_busy() True even when DB status is idle.
        mgr._compacting[sid] = threading.Event()
        try:
            self.assertTrue(mgr.is_busy(sid))
            self.assertTrue(mgr.any_busy())
        finally:
            mgr._compacting.pop(sid, None)
        self.assertFalse(mgr.is_busy(sid))

        # 2. Locked _asking lock makes is_busy() True.
        lk = threading.Lock()
        mgr._asking[sid] = lk
        with lk:
            self.assertTrue(mgr.is_busy(sid))
            self.assertTrue(mgr.any_busy())
        self.assertFalse(mgr.is_busy(sid))

        # 3. DB status == "running" makes is_busy() True.
        update_session(sid, {"status": "running"})
        self.assertTrue(mgr.is_busy(sid))
        update_session(sid, {"status": "idle"})
        self.assertFalse(mgr.is_busy(sid))


class Issue68SubscriberTimeoutTests(unittest.TestCase):
    """#68: _Subscriber sets a socket write timeout and drops stalled subscribers."""

    def test_subscriber_sets_timeout_and_closes_on_socket_timeout(self) -> None:
        conn = mock.MagicMock(spec=socket.socket)
        sub = _Subscriber(conn)
        conn.settimeout.assert_called_once_with(SUBSCRIBER_SEND_TIMEOUT)

        conn.sendall.side_effect = socket.timeout("timed out")
        ok = sub.send({"type": "event", "row": {"seq": 1}})
        self.assertFalse(ok)
        self.assertTrue(sub.closed)
        conn.close.assert_called_once()

        # Subsequent sends short-circuit without touching the socket.
        conn.sendall.reset_mock()
        self.assertFalse(sub.send({"type": "event", "row": {"seq": 2}}))
        conn.sendall.assert_not_called()

    def test_broadcast_drops_stalled_subscriber_and_delivers_to_healthy_ones(self) -> None:
        tmp = tempfile.mkdtemp(prefix="pyt-issue68-")
        sock_path = os.path.join(tmp, "runner.sock")
        server = RunnerServer(sock_path, reconcile_orphans=False, subscriber_send_timeout=0.5)

        stalled_conn = mock.MagicMock(spec=socket.socket)
        stalled_conn.sendall.side_effect = socket.timeout("write stalled")
        stalled_sub = _Subscriber(stalled_conn, send_timeout=0.5)

        healthy_conn = mock.MagicMock(spec=socket.socket)
        healthy_sub = _Subscriber(healthy_conn, send_timeout=0.5)

        server._subscribers = [stalled_sub, healthy_sub]
        server._broadcast("sess-1", {"seq": 42, "type": "agent_start"})

        self.assertTrue(stalled_sub.closed)
        self.assertFalse(healthy_sub.closed)
        self.assertEqual(server._subscribers, [healthy_sub])
        healthy_conn.sendall.assert_called_once()
        stalled_conn.close.assert_called()


class Issue74EphemeralSeqTests(unittest.TestCase):
    """#74: Ephemeral events receive strictly unique monotonic negative sequence numbers."""

    def test_session_manager_ephemeral_seq_unique_same_millisecond_and_multithreaded(self) -> None:
        with mock.patch.dict(os.environ, {"RUNNER_MODE": "inprocess"}):
            mgr = SessionManager(auto_reconcile=False)

        seqs: list[int] = []
        # Freeze wall clock to force same-millisecond collisions if unguarded.
        with mock.patch("pythagoras.session_manager.time.time", return_value=1_700_000_000.123):
            for i in range(50):
                row = mgr._record("sess-74", "portal_prefill", {"i": i})
                assert row is not None
                seqs.append(row["seq"])

            # Clock jumping backwards must still stay strictly decreasing.
        with mock.patch("pythagoras.session_manager.time.time", return_value=1_600_000_000.000):
            row = mgr._record("sess-74", "portal_prefill", {"i": 50})
            assert row is not None
            seqs.append(row["seq"])

        self.assertTrue(all(s < 0 for s in seqs))
        self.assertEqual(len(seqs), len(set(seqs)))
        self.assertEqual(seqs, sorted(seqs, reverse=True))

        # Concurrent emissions across threads must also be strictly unique.
        thread_seqs: list[int] = []
        seq_lock = threading.Lock()

        def worker():
            local = []
            for j in range(50):
                r = mgr._record("sess-74", "queue_update", {"j": j})
                assert r is not None
                local.append(r["seq"])
            with seq_lock:
                thread_seqs.extend(local)

        with mock.patch("pythagoras.session_manager.time.time", return_value=1_700_000_000.123):
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(len(thread_seqs), 200)
        self.assertEqual(len(set(thread_seqs)), 200)
        self.assertTrue(all(s < 0 for s in thread_seqs))

    def test_runner_ephemeral_seq_unique_same_millisecond(self) -> None:
        tmp = tempfile.mkdtemp(prefix="pyt-issue74-")
        sock_path = os.path.join(tmp, "runner.sock")
        server = RunnerServer(sock_path, reconcile_orphans=False)

        seqs: list[int] = []
        with mock.patch("pythagoras.runner.time.time", return_value=1_700_000_000.500):
            for i in range(30):
                row = server._record("sess-74", "portal_prefill", {"i": i})
                seqs.append(row["seq"])

        self.assertTrue(all(s < 0 for s in seqs))
        self.assertEqual(len(seqs), len(set(seqs)))
        self.assertEqual(seqs, sorted(seqs, reverse=True))


if __name__ == "__main__":
    unittest.main()
