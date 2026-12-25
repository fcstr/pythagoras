"""Client for the persistent `pythagoras-runner` daemon.

Speaks the newline-delimited JSON protocol over the runner's Unix domain
socket. Each RPC request uses its own short-lived Unix socket connection so a
long command (such as `/compact`) on one session never blocks commands on
another session. A dedicated background connection subscribes to live events
and forwards them into `SessionManager`.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

from .live_events import nanoid
from .pi_rpc import PiError, state_is_idle
from .runner import default_socket_path, is_socket_alive


def spawn_detached_runner(socket_path: Optional[str] = None, wait_timeout: float = 5.0) -> bool:
    """Start `python3 -m pythagoras.runner` detached so it outlives the web portal."""
    sock = socket_path or default_socket_path()
    if is_socket_alive(sock):
        return True
    env = dict(os.environ)
    env["RUNNER_SOCKET"] = sock
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    log_path = os.path.join(os.path.dirname(sock), "runner.log")
    log_file = open(log_path, "ab")
    try:
        subprocess.Popen(
            [sys.executable, "-m", "pythagoras.runner"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        log_file.close()

    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        if is_socket_alive(sock, timeout=0.3):
            return True
        time.sleep(0.05)
    return False


class RunnerClient:
    """Thread-safe client for `RunnerServer`."""

    def __init__(
        self,
        socket_path: Optional[str] = None,
        on_event: Optional[Callable[[str, dict], None]] = None,
    ):
        self.socket_path = socket_path or default_socket_path()
        self._on_event = on_event
        self._stop = threading.Event()
        self._sub_sock: Optional[socket.socket] = None
        self._sub_thread: Optional[threading.Thread] = None
        self._connected = False
        if on_event is not None:
            self.start_subscriber(on_event)

    @property
    def connected(self) -> bool:
        return self._connected or is_socket_alive(self.socket_path, timeout=0.3)

    def start_subscriber(self, on_event: Callable[[str, dict], None]) -> None:
        self._on_event = on_event
        if self._sub_thread is not None and self._sub_thread.is_alive():
            return
        self._sub_thread = threading.Thread(target=self._subscribe_loop, daemon=True)
        self._sub_thread.start()

    def _subscribe_loop(self) -> None:
        while not self._stop.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(5.0)
                sock.connect(self.socket_path)
                req_id = nanoid(8)
                sock.sendall((json.dumps({"id": req_id, "cmd": "subscribe"}) + "\n").encode("utf-8"))
                sock.settimeout(1.0)
                self._sub_sock = sock
                self._connected = True
                buf = b""
                while not self._stop.is_set():
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        text = line.decode("utf-8", "replace").strip()
                        if not text:
                            continue
                        try:
                            msg = json.loads(text)
                        except ValueError:
                            continue
                        if msg.get("type") == "event" and self._on_event:
                            try:
                                self._on_event(str(msg["sessionId"]), msg["row"])
                            except Exception:
                                import traceback
                                traceback.print_exc()
            except OSError:
                pass
            finally:
                self._connected = False
                self._sub_sock = None
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
            if not self._stop.is_set():
                self._stop.wait(0.5)

    def request(self, payload: dict, timeout: float = 35.0) -> dict:
        req = dict(payload)
        req.setdefault("id", nanoid(10))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(self.socket_path)
            sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(65536)
                if not chunk:
                    raise PiError("Runner closed connection before replying")
                buf += chunk
            line, _ = buf.split(b"\n", 1)
            return json.loads(line.decode("utf-8", "replace"))
        except OSError as e:
            raise PiError(f"Runner connection failed: {e}") from e
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def ping(self) -> dict:
        return self.request({"cmd": "ping"}, timeout=3.0)

    def shutdown_daemon(self, wait_timeout: float = 5.0) -> bool:
        """Stop the persistent runner daemon cleanly so a fresh one can be spawned.

        Uses the `shutdown` RPC command when supported; falls back to SIGTERM on
        the PID reported by `ping` so pre-v0.1.9 daemons can also be recycled.
        """
        pid: Optional[int] = None
        try:
            info = self.ping()
            raw_pid = info.get("pid")
            if isinstance(raw_pid, int) and raw_pid > 1:
                pid = raw_pid
        except PiError:
            return not is_socket_alive(self.socket_path, timeout=0.3)

        stopped_via_rpc = False
        try:
            res = self.request({"cmd": "shutdown"}, timeout=3.0)
            stopped_via_rpc = bool(res.get("ok"))
        except PiError:
            stopped_via_rpc = False

        if not stopped_via_rpc and pid is not None and pid != os.getpid():
            import signal as _signal

            try:
                os.kill(pid, _signal.SIGTERM)
            except OSError:
                pass

        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            if not is_socket_alive(self.socket_path, timeout=0.2):
                try:
                    os.unlink(self.socket_path)
                except OSError:
                    pass
                return True
            time.sleep(0.05)
        return not is_socket_alive(self.socket_path, timeout=0.2)

    def list_sessions(self) -> list[dict]:
        res = self.request({"cmd": "list"}, timeout=5.0)
        if not res.get("ok"):
            raise PiError(res.get("error") or "runner list failed")
        return res.get("sessions") or []

    def launch(self, session_id: str, opts: dict) -> dict:
        res = self.request({"cmd": "launch", "sessionId": session_id, "opts": opts}, timeout=30.0)
        if not res.get("ok"):
            raise PiError(res.get("error") or "runner launch failed")
        return res

    def rpc(self, session_id: str, type_: str, params: Optional[dict] = None, timeout_ms: int = 30_000) -> dict:
        res = self.request(
            {
                "cmd": "rpc",
                "sessionId": session_id,
                "type": type_,
                "params": params,
                "timeoutMs": timeout_ms,
            },
            timeout=timeout_ms / 1000.0 + 10.0,
        )
        if not res.get("ok"):
            raise PiError(res.get("error") or f"runner rpc '{type_}' failed")
        return res["response"]

    def respond_ui(self, session_id: str, ui_id: str, response: dict) -> bool:
        res = self.request(
            {"cmd": "respond_ui", "sessionId": session_id, "uiId": ui_id, "response": response},
            timeout=5.0,
        )
        return bool(res.get("ok") and res.get("delivered"))

    def snapshot(self, session_id: str) -> list[dict]:
        try:
            res = self.request({"cmd": "snapshot", "sessionId": session_id}, timeout=5.0)
            return res.get("rows") or [] if res.get("ok") else []
        except PiError:
            return []

    def abort(self, session_id: str) -> None:
        try:
            self.request({"cmd": "abort", "sessionId": session_id}, timeout=10.0)
        except PiError:
            pass

    def stop(self, session_id: str) -> None:
        try:
            self.request({"cmd": "stop", "sessionId": session_id}, timeout=10.0)
        except PiError:
            pass

    def close(self) -> None:
        """Disconnect from the runner WITHOUT stopping its running `pi` sessions."""
        self._stop.set()
        if self._sub_sock is not None:
            try:
                self._sub_sock.close()
            except OSError:
                pass


class RemotePiClient:
    """Drop-in replacement for `PiRpcClient` backed by `RunnerClient`."""

    def __init__(self, runner: RunnerClient, session_id: str, session_file: Optional[str] = None):
        self._runner = runner
        self._session_id = session_id
        self._session_file = session_file
        self._disposed = False

    def send(self, type_: str, params: Optional[dict] = None, timeout_ms: int = 30_000) -> dict:
        if self._disposed:
            raise PiError("pi process is not running")
        return self._runner.rpc(self._session_id, type_, params, timeout_ms)

    def prompt(self, message: str, options: Optional[dict] = None) -> None:
        payload: dict[str, Any] = {"message": message}
        opts = options or {}
        behavior = opts.get("streamingBehavior")
        if behavior in ("steer", "followUp"):
            payload["streamingBehavior"] = behavior
        images = opts.get("images")
        if isinstance(images, list) and images:
            payload["images"] = images
        res = self.send("prompt", payload)
        if res.get("success") is False:
            raise PiError(res.get("error") or "pi rejected the prompt")

    def abort(self) -> None:
        self._runner.abort(self._session_id)

    def clear_queue(self) -> dict:
        res = self.send("clear_queue")
        if res.get("success") is False:
            raise PiError(res.get("error") or "pi rejected 'clear_queue'")
        return res.get("data") or {}

    def dispose(self) -> None:
        self._disposed = True
        self._runner.stop(self._session_id)

    def _data(self, type_: str, params: Optional[dict] = None, timeout_ms: int = 30_000) -> Any:
        res = self.send(type_, params, timeout_ms)
        if res.get("success") is False:
            raise PiError(res.get("error") or f"pi rejected '{type_}'")
        return res.get("data")

    def get_state(self) -> dict:
        data = self._data("get_state")
        if isinstance(data, dict):
            sf = data.get("sessionFile")
            if isinstance(sf, str) and sf.strip():
                self._session_file = sf.strip()
        return data

    def get_stats(self) -> dict:
        return self._data("get_session_stats")

    def get_thinking_levels(self) -> list:
        d = self._data("get_available_thinking_levels")
        return (d or {}).get("levels") or []

    def get_models(self) -> list:
        d = self._data("get_available_models")
        return (d or {}).get("models") or []

    def get_commands(self) -> list:
        d = self._data("get_commands")
        return (d or {}).get("commands") or []

    def set_model(self, provider: str, model_id: str) -> None:
        self._data("set_model", {"provider": provider, "modelId": model_id})

    def set_thinking_level(self, level: str) -> None:
        self._data("set_thinking_level", {"level": level})

    def set_auto_compaction(self, enabled: bool) -> None:
        self._data("set_auto_compaction", {"enabled": enabled})

    def set_auto_retry(self, enabled: bool) -> None:
        self._data("set_auto_retry", {"enabled": enabled})

    def compact(self) -> None:
        self._data("compact", timeout_ms=600_000)

    def reload(self) -> None:
        self._data("reload")

    def refresh_settings(self) -> None:
        self.reload()

    def export_session(self, target: Optional[str] = None) -> str:
        raise PiError("Export is not available over the RPC protocol")

    def respond_ui(self, id_: str, response: dict) -> bool:
        return self._runner.respond_ui(self._session_id, id_, response)

    @property
    def running(self) -> bool:
        if self._disposed:
            return False
        try:
            active = self._runner.list_sessions()
            return any(s.get("sessionId") == self._session_id and s.get("running") for s in active)
        except PiError:
            return False

    @property
    def session_file(self) -> Optional[str]:
        return self._session_file

    def is_idle(self) -> bool:
        if self._disposed:
            return False
        try:
            state = self.get_state()
        except PiError:
            return False
        return state_is_idle(state)
