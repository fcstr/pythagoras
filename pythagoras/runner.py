"""Persistent `pi` session runner daemon.

Owns all running `pi --mode rpc` child processes independently of the web
portal so that updating or restarting Pythagoras never interrupts in-flight
agent runs.

Communication with the web portal happens over a Unix domain socket using
newline-delimited JSON. Every non-ephemeral event emitted by `pi` is persisted
directly to SQLite (WAL mode) by the runner, so events produced while the web
portal is restarting are never lost and replay seamlessly over SSE.

Run standalone:
    python3 -m pythagoras.runner
"""

from __future__ import annotations

import json
import os
import signal
import socket
import threading
import time
from typing import Any, Callable, Optional

from . import __version__
from .db import (
    DATA_DIR,
    append_event,
    get_session,
    mark_orphaned_sessions_interrupted,
    update_session,
)
from .executors import EXECUTOR_KIND, apply_initial_model, build_executor
from .live_events import LiveEvents
from .pi_rpc import PiError

SESSION_ROOT = os.path.abspath(os.environ.get("SESSION_DIR", "./data/sessions"))

# Keep in sync with session_manager.EPHEMERAL_EVENTS.
EPHEMERAL_EVENTS = {
    "queue_update",
    "extension_ui_request",
    "extension_ui_cancel",
    "portal_prefill",
    "portal_queue",
    "portal_events_removed",
    "subagent_update",
    "user_question_request",
    "user_question_cancel",
    "kanban_update",
}


def default_socket_path() -> str:
    env = os.environ.get("RUNNER_SOCKET", "").strip()
    if env:
        return os.path.abspath(env)
    return os.path.abspath(os.path.join(DATA_DIR, "run", "runner.sock"))


def is_socket_alive(socket_path: str, timeout: float = 1.0) -> bool:
    if not os.path.exists(socket_path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path)
        return True
    except OSError:
        return False
    finally:
        sock.close()


SUBSCRIBER_SEND_TIMEOUT = 5.0


class _Subscriber:
    """One connected web portal listening for live session events."""

    def __init__(self, conn: socket.socket, send_timeout: float = SUBSCRIBER_SEND_TIMEOUT):
        self.conn = conn
        self._lock = threading.Lock()
        self.closed = False
        try:
            self.conn.settimeout(send_timeout)
        except OSError:
            pass

    def send(self, msg: dict) -> bool:
        if self.closed:
            return False
        raw = (json.dumps(msg) + "\n").encode("utf-8")
        with self._lock:
            if self.closed:
                return False
            try:
                self.conn.sendall(raw)
                return True
            except (socket.timeout, OSError):
                self.closed = True
                try:
                    self.conn.close()
                except OSError:
                    pass
                return False

    def close(self) -> None:
        self.closed = True
        try:
            self.conn.close()
        except OSError:
            pass


class RunnerServer:
    """Unix-socket server that owns `pi` child processes."""

    def __init__(
        self,
        socket_path: Optional[str] = None,
        *,
        executor_factory: Optional[Callable[[], Any]] = None,
        reconcile_orphans: bool = True,
        subscriber_send_timeout: float = SUBSCRIBER_SEND_TIMEOUT,
    ):
        self.socket_path = socket_path or default_socket_path()
        self._executor_factory = executor_factory or (lambda: build_executor(EXECUTOR_KIND, SESSION_ROOT))
        self._stream = LiveEvents(append_event)
        self._lock = threading.RLock()
        self._live: dict[str, dict] = {}  # session_id -> {"client": ..., "executor": ...}
        self._starting: dict[str, dict[str, Any]] = {}
        self._subscribers: list[_Subscriber] = []
        self._subscriber_send_timeout = subscriber_send_timeout
        self._last_ephemeral_seq = 0
        self._server_sock: Optional[socket.socket] = None
        self._stop_event = threading.Event()
        self._accept_thread: Optional[threading.Thread] = None

        os.makedirs(SESSION_ROOT, exist_ok=True)
        if reconcile_orphans:
            orphaned = mark_orphaned_sessions_interrupted()
            if orphaned > 0:
                print(f"[runner] marked {orphaned} orphaned session(s) interrupted on boot")

    # --- event recording & broadcast ---

    def _broadcast(self, session_id: str, row: dict) -> None:
        dead: list[_Subscriber] = []
        with self._lock:
            subs = list(self._subscribers)
        payload = {"type": "event", "sessionId": session_id, "row": row}
        for sub in subs:
            if not sub.send(payload):
                dead.append(sub)
        if dead:
            with self._lock:
                for sub in dead:
                    if sub in self._subscribers:
                        self._subscribers.remove(sub)
                    sub.close()

    def _next_ephemeral_seq(self) -> int:
        now_neg = -int(time.time() * 1000)
        with self._lock:
            seq = min(now_neg, self._last_ephemeral_seq - 1)
            self._last_ephemeral_seq = seq
            return seq

    def _record(self, session_id: str, type_: str, payload: Any) -> dict:
        if type_ in EPHEMERAL_EVENTS:
            row = {
                "seq": self._next_ephemeral_seq(),
                "session_id": session_id,
                "type": type_,
                "payload": json.dumps(payload),
            }
            self._broadcast(session_id, row)
            return row
        row = self._stream.record(session_id, type_, payload)
        self._broadcast(session_id, row)
        return row

    def _mark(self, session_id: str, status: str) -> None:
        current = get_session(session_id)
        if current and current.get("status") == status:
            return
        if status == "running":
            update_session(session_id, {"status": status, "last_error": None})
        else:
            update_session(session_id, {"status": status})
        self._record(session_id, "portal_status", {"status": status})

    # --- session lifecycle ---

    def active_sessions(self) -> list[dict]:
        with self._lock:
            items = list(self._live.items())
        out = []
        for sid, entry in items:
            client = entry["client"]
            if client.running:
                out.append({
                    "sessionId": sid,
                    "running": True,
                    "sessionFile": client.session_file,
                })
        return out

    def launch(self, session_id: str, opts: dict) -> dict:
        with self._lock:
            live = self._live.get(session_id)
            if live and live["client"].running:
                return {
                    "sessionId": session_id,
                    "running": True,
                    "sessionFile": live["client"].session_file,
                }
            slot = self._starting.get(session_id)
            if slot is None:
                slot = {"event": threading.Event(), "result": None}
                self._starting[session_id] = slot
                leader = True
            else:
                leader = False

        if leader:
            try:
                slot["result"] = self._launch_now(session_id, opts)
            except Exception as e:
                slot["result"] = e
            finally:
                with self._lock:
                    self._starting.pop(session_id, None)
                slot["event"].set()
        else:
            slot["event"].wait()

        result = slot["result"]
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise RuntimeError(f"Failed to launch pi for session {session_id}")
        return result

    def _launch_now(self, session_id: str, opts: dict) -> dict:
        executor = self._executor_factory()
        os.makedirs(os.path.join(SESSION_ROOT, session_id), exist_ok=True)
        session = get_session(session_id) or {}
        if not opts.get("sessionFile") and session.get("pi_session_file"):
            opts = {**opts, "sessionFile": session["pi_session_file"]}
        client = executor.launch(opts)

        recorded = {"file": session.get("pi_session_file") or opts.get("sessionFile")}

        def remember_session_file(candidate: Optional[str] = None) -> None:
            file = candidate or client.session_file
            if not isinstance(file, str) or not file.strip() or file == recorded["file"]:
                return
            recorded["file"] = file
            update_session(session_id, {"pi_session_file": file})

        remember_session_file()
        timing = {"first_token_at": None}

        def on_event(msg: dict) -> None:
            remember_session_file()
            mtype = msg.get("type")
            if mtype == "message_update":
                inner = msg.get("assistantMessageEvent") or {}
                if timing["first_token_at"] is None and inner.get("type") in ("text_delta", "thinking_delta"):
                    timing["first_token_at"] = int(time.time() * 1000)
            elif mtype == "message_end":
                if (msg.get("message") or {}).get("role") == "assistant":
                    ended_at = int(time.time() * 1000)
                    msg = {
                        **msg,
                        "endedAt": ended_at,
                        **({"firstTokenAt": timing["first_token_at"]} if timing["first_token_at"] is not None else {}),
                    }
                    timing["first_token_at"] = None
            elif mtype in ("agent_start", "agent_settled"):
                timing["first_token_at"] = None
            self._record(session_id, mtype, msg)
            if mtype == "agent_start":
                self._mark(session_id, "running")
            if mtype == "agent_settled":
                self._mark(session_id, "idle")

        def on_stderr(chunk: str) -> None:
            text = chunk.strip()
            if text:
                print(f"[runner:{session_id}] stderr: {text}", flush=True)
                self._record(session_id, "stderr", {"text": text})

        def on_exit(code, _signal) -> None:
            with self._lock:
                self._live.pop(session_id, None)
            self._stream.clear(session_id)
            if code not in (0, None):
                tail = getattr(client, "_stderr_tail", "").strip()
                print(f"[runner:{session_id}] pi exited (code={code}) {tail}", flush=True)
            current = get_session(session_id)
            if current and current.get("status") == "running":
                message = f"pi exited unexpectedly (code={code})"
                update_session(session_id, {"status": "error", "last_error": message})
                self._record(session_id, "portal_status", {"status": "error", "error": message})
            try:
                executor.cleanup(session_id)
            except Exception:
                pass

        client.on("event", on_event)
        client.on("stderr", on_stderr)
        client.on("exit", on_exit)

        apply_initial_model(client, opts, label=f"runner:{session_id}")

        if client.running and not client.session_file:
            try:
                state = client.get_state()
                if isinstance(state, dict):
                    sf = state.get("sessionFile")
                    if isinstance(sf, str) and sf.strip():
                        remember_session_file(sf.strip())
            except Exception:
                pass
        remember_session_file()

        if client.running:
            with self._lock:
                self._live[session_id] = {"client": client, "executor": executor}
        return {
            "sessionId": session_id,
            "running": client.running,
            "sessionFile": client.session_file or recorded["file"],
        }

    def stop_session(self, session_id: str) -> None:
        with self._lock:
            live = self._live.pop(session_id, None)
        if not live:
            return
        try:
            live["client"].dispose()
        except Exception:
            pass
        self._stream.clear(session_id)
        try:
            live["executor"].cleanup(session_id)
        except Exception:
            pass

    # --- request dispatch ---

    def _handle_request(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if cmd == "ping":
            return {
                "ok": True,
                "pid": os.getpid(),
                "version": __version__,
                "sessions": [s["sessionId"] for s in self.active_sessions()],
            }
        if cmd == "shutdown":
            # Stop asynchronously after replying so the client receives `{ok: True}`.
            threading.Thread(target=self.shutdown, daemon=True).start()
            return {"ok": True}
        if cmd == "list":
            return {"ok": True, "sessions": self.active_sessions()}
        if cmd == "launch":
            sid = str(req["sessionId"])
            opts = req.get("opts") or {}
            info = self.launch(sid, opts)
            return {"ok": True, **info}
        if cmd == "rpc":
            sid = str(req["sessionId"])
            with self._lock:
                live = self._live.get(sid)
            if not live or not live["client"].running:
                return {"ok": False, "error": "pi process is not running"}
            type_ = str(req["type"])
            params = req.get("params")
            timeout_ms = int(req.get("timeoutMs") or 30_000)
            try:
                resp = live["client"].send(type_, params, timeout_ms)
                return {"ok": True, "response": resp}
            except PiError as e:
                return {"ok": False, "error": str(e)}
        if cmd == "respond_ui":
            sid = str(req["sessionId"])
            with self._lock:
                live = self._live.get(sid)
            if not live or not live["client"].running:
                return {"ok": True, "delivered": False}
            delivered = bool(live["client"].respond_ui(str(req["uiId"]), req.get("response") or {}))
            return {"ok": True, "delivered": delivered}
        if cmd == "snapshot":
            sid = str(req["sessionId"])
            return {"ok": True, "rows": self._stream.snapshot(sid)}
        if cmd == "abort":
            sid = str(req["sessionId"])
            with self._lock:
                live = self._live.get(sid)
            if live and live["client"].running:
                live["client"].abort()
            return {"ok": True}
        if cmd == "stop":
            sid = str(req["sessionId"])
            self.stop_session(sid)
            return {"ok": True}
        return {"ok": False, "error": f"unknown command: {cmd}"}

    def _serve_client(self, conn: socket.socket) -> None:
        buf = b""
        is_subscriber = False
        sub: Optional[_Subscriber] = None
        try:
            while not self._stop_event.is_set():
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    text = line.decode("utf-8", "replace").strip()
                    if not text:
                        continue
                    try:
                        req = json.loads(text)
                    except ValueError:
                        continue
                    req_id = req.get("id")
                    if req.get("cmd") == "subscribe":
                        is_subscriber = True
                        sub = _Subscriber(conn, send_timeout=self._subscriber_send_timeout)
                        with self._lock:
                            self._subscribers.append(sub)
                        if not sub.send({"id": req_id, "ok": True}):
                            return
                        # Keep socket open until peer disconnects or subscriber is dropped.
                        while not self._stop_event.is_set() and not sub.closed:
                            try:
                                more = conn.recv(4096)
                                if not more:
                                    break
                            except socket.timeout:
                                continue
                            except OSError:
                                break
                        return
                    try:
                        res = self._handle_request(req)
                    except Exception as e:
                        res = {"ok": False, "error": str(e)}
                    if req_id is not None:
                        res["id"] = req_id
                    conn.sendall((json.dumps(res) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            if is_subscriber and sub is not None:
                with self._lock:
                    if sub in self._subscribers:
                        self._subscribers.remove(sub)
                sub.close()
            else:
                try:
                    conn.close()
                except OSError:
                    pass

    # --- server lifecycle ---

    def start(self) -> None:
        sock_dir = os.path.dirname(self.socket_path)
        if sock_dir:
            os.makedirs(sock_dir, exist_ok=True)
        if os.path.exists(self.socket_path):
            if is_socket_alive(self.socket_path):
                raise RuntimeError(f"Runner already listening on {self.socket_path}")
            os.unlink(self.socket_path)

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.socket_path)
        try:
            os.chmod(self.socket_path, 0o660)
        except OSError:
            pass
        srv.listen(64)
        srv.settimeout(0.5)
        self._server_sock = srv

        def accept_loop() -> None:
            while not self._stop_event.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()

        self._accept_thread = threading.Thread(target=accept_loop, daemon=True)
        self._accept_thread.start()

    def serve_forever(self) -> None:
        self.start()
        print(f"pythagoras-runner listening on {self.socket_path} (pid={os.getpid()})")
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(0.5)
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        with self._lock:
            subs = list(self._subscribers)
            self._subscribers.clear()
            sids = list(self._live.keys())
        for sub in subs:
            sub.close()
        for sid in sids:
            self.stop_session(sid)
        try:
            if os.path.exists(self.socket_path):
                os.unlink(self.socket_path)
        except OSError:
            pass


def main() -> None:
    server = RunnerServer()

    def _on_signal(signum, _frame) -> None:
        print(f"[runner] {signal.Signals(signum).name} received — shutting down")
        server.shutdown()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    server.serve_forever()


if __name__ == "__main__":
    main()
