"""Owns every running pi process — port of session-manager.ts.

The important property: a run is tied to this manager, not to any HTTP
request. Once a prompt is accepted the browser can disappear — output keeps
streaming into the event log, and a later reconnect replays it.

The TS version is single-threaded async; here a monitor thread per session
does the waiting and the HTTP handler threads only kick work off. All shared
maps are guarded by one lock.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Optional

from .db import (
    append_event,
    delete_event,
    delete_event_range,
    get_session,
    get_settings,
    list_session_prompts,
    mark_orphaned_sessions_interrupted,
    browser_allowed,
    browser_allowlist,
    routine_guards,
    update_session,
)
from .executors import apply_initial_model, build_executor, EXECUTOR_KIND
from .live_events import LiveEvents
from .pi_builtins import find_server_builtin, run_builtin
from .projects import remove_session_files
from .runner import default_socket_path, is_socket_alive
from .runner_client import RemotePiClient, RunnerClient, spawn_detached_runner
from .session_edit import cut_pi_session_file, resolve_session_file

# Thinking markers that escape into the answer.
#
# A reasoning model sometimes closes a thought inside the text it means to say,
# and a stray </think> then travels to whoever is reading — a chat window, a
# Telegram message. Stripped where the text leaves the portal rather than in
# the stored events, so the record of what the model actually produced stays
# intact.
_THINKING = re.compile(r"</?think(ing)?>", re.IGNORECASE)


def strip_thinking_markers(text: str) -> str:
    return _THINKING.sub("", text).strip()


def summarize_tool_input(p: dict) -> Optional[str]:
    """Mirrors what the web transcript shows, so a chat and the UI agree."""
    input_ = p.get("input") or p.get("args") or p.get("parameters")
    if not input_:
        return None

    def trim(v: str) -> str:
        return v[:79] + "…" if len(v) > 80 else v

    if isinstance(input_, str):
        return trim(input_)
    if isinstance(input_, dict):
        first = input_.get("command") or input_.get("file_path") or input_.get("path") or input_.get("pattern") or input_.get("query")
        if isinstance(first, str):
            return trim(first)
        return trim(json.dumps(input_))
    return None


SESSION_ROOT = os.path.abspath(os.environ.get("SESSION_DIR", "./data/sessions"))

# Events that must not be persisted.
#
# Beyond noise, extension dialogs are strictly live: a stored
# extension_ui_request would be replayed to every future reader, so reloading
# the page reopened a dialog whose extension had long since stopped waiting.
EPHEMERAL_EVENTS = {
    "queue_update",
    "extension_ui_request",
    "extension_ui_cancel",
    # Prefill progress: a hundred rows per long prompt, and meaningless once the
    # answer has arrived. Delivered to whoever is watching, never stored.
    "portal_prefill",
    # Editable prompt queue snapshot and live event-deletion notifications.
    "portal_queue",
    "portal_events_removed",
    # Live subagent status transitions pushed to the parent chat's SSE listeners.
    "subagent_update",
    # Interactive QuestionCard requests/cancellations (also queryable via HTTP on reload).
    "user_question_request",
    "user_question_cancel",
    # Live Kanban tool updates so a chat's Board side panel refreshes immediately.
    "kanban_update",
}

SETTLE_TIMEOUT_MS = 15 * 60_000
COMPACT_SETTLE_MS = 60_000


class SessionEditError(RuntimeError):
    """Typed failure for message edit/delete and prompt-queue mutations."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SessionManager:
    def __init__(self, *, runner_socket: Optional[str] = None, auto_reconcile: bool = True):
        self._live: dict[str, dict] = {}  # id -> {"client": ..., "executor": ...}
        self._stream = LiveEvents(append_event)
        self._listeners: dict[str, list[Callable]] = {}
        self._lock = threading.RLock()
        # In-flight ask() per session, so messages in one chat are answered in turn.
        self._asking: dict[str, threading.Lock] = {}
        # Who sent the message being handled, per session. Per message rather
        # than per session because a group conversation has many senders.
        self._speaker: dict[str, dict] = {}
        # Compaction in flight, per session. A cancelled one is still running
        # until pi has unwound it, and both Stop and the next prompt have to wait.
        self._compacting: dict[str, threading.Event] = {}
        # A Stop that arrived before there was anything to stop.
        self._cancel_pending: set[str] = set()
        # Client startup in flight, so two callers cannot launch two of them.
        self._starting: dict[str, dict[str, Any]] = {}
        # Busy sessions queued to drop their pi process once their current turn settles
        # (used when toggling the OS sandbox so tools switch cleanly).
        self._pending_reload: set[str] = set()
        # Prompts queued while a session was already running: session_id -> [{seq, message, deliver, voice}]
        self._queued: dict[str, list[dict[str, Any]]] = {}
        # Strictly decreasing negative sequence counter for ephemeral events.
        self._last_ephemeral_seq: int = 0
        # Optional external runner daemon so `pi` sessions survive portal restarts.
        self._runner: Optional[RunnerClient] = None
        self._runner_version: Optional[str] = None

        os.makedirs(SESSION_ROOT, exist_ok=True)
        mode = os.environ.get("RUNNER_MODE", "auto").strip().lower()
        sock = runner_socket or default_socket_path()
        if mode != "inprocess" and is_socket_alive(sock, timeout=0.5):
            self.attach_runner(RunnerClient(sock), reconcile=auto_reconcile)
        elif auto_reconcile:
            orphaned = mark_orphaned_sessions_interrupted()
            if orphaned > 0:
                print(f"[portal] marked {orphaned} session(s) interrupted (server restarted mid-run)")

    # --- runner daemon integration ---

    @property
    def runner_connected(self) -> bool:
        return bool(self._runner and self._runner.connected)

    @property
    def runner_version(self) -> Optional[str]:
        if not self.runner_connected:
            return None
        return self._runner_version

    @property
    def runner_outdated(self) -> bool:
        from . import __version__

        if not self.runner_connected:
            return False
        # Pre-v0.1.9 runners omit `version` from `ping`, which also means outdated.
        return self._runner_version != __version__

    def busy_session_ids(self) -> list[str]:
        return [sid for sid in self.active_session_ids() if self.is_busy(sid)]

    def restart_runner(self, *, force: bool = False) -> dict[str, Any]:
        """Restart the detached runner daemon onto the current portal code.

        Refuses when any session is actively streaming unless `force=True`.
        Idle sessions resume seamlessly from their persisted pi session files
        on their next turn.
        """
        if os.environ.get("RUNNER_MODE", "auto").strip().lower() == "inprocess":
            raise RuntimeError("Runner daemon is disabled (RUNNER_MODE=inprocess)")
        busy = self.busy_session_ids()
        if busy and not force:
            raise RuntimeError(
                f"{len(busy)} chat(s) are currently running. Wait for them to finish or force restart."
            )
        sock = self._runner.socket_path if self._runner else default_socket_path()
        old = self._runner
        if old is not None:
            old.shutdown_daemon()
            old.close()
        with self._lock:
            self._runner = None
            self._runner_version = None
            self._live.clear()
        if not spawn_detached_runner(sock):
            raise RuntimeError("Failed to start a fresh pythagoras-runner daemon")
        self.attach_runner(RunnerClient(sock), reconcile=False)
        return {
            "ok": True,
            "runnerConnected": self.runner_connected,
            "runnerVersion": self.runner_version,
            "runnerOutdated": self.runner_outdated,
        }

    def ensure_runner(self, socket_path: Optional[str] = None) -> bool:
        """Connect to (or auto-start) the detached runner daemon so sessions survive
        web portal updates and restarts."""
        if os.environ.get("RUNNER_MODE", "auto").strip().lower() == "inprocess":
            return False
        if self._runner and self._runner.connected:
            return True
        sock = socket_path or default_socket_path()
        if not is_socket_alive(sock, timeout=0.5):
            if os.environ.get("RUNNER_AUTOSTART", "1").strip() == "0":
                return False
            if not spawn_detached_runner(sock):
                return False
        self.attach_runner(RunnerClient(sock), reconcile=True)
        return True

    def attach_runner(self, runner: RunnerClient, *, reconcile: bool = True) -> None:
        """Attach to an existing `RunnerClient` and adopt any already-running sessions."""
        self._runner = runner
        try:
            ping_info = runner.ping()
            ver = ping_info.get("version")
            self._runner_version = str(ver).strip() if isinstance(ver, str) and ver.strip() else None
        except Exception:
            self._runner_version = None
        runner.start_subscriber(self._on_runner_event)
        active_ids: set[str] = set()
        try:
            for item in runner.list_sessions():
                sid = str(item.get("sessionId") or "")
                if sid and item.get("running"):
                    active_ids.add(sid)
                    with self._lock:
                        self._live[sid] = {
                            "client": RemotePiClient(runner, sid, item.get("sessionFile")),
                            "executor": None,
                        }
        except Exception as e:
            print(f"[portal] failed to query runner sessions: {e}")
        if reconcile:
            orphaned = mark_orphaned_sessions_interrupted(exclude_ids=active_ids)
            if orphaned > 0:
                print(f"[portal] marked {orphaned} session(s) interrupted (server restarted mid-run)")
            if active_ids:
                print(f"[portal] reattached to {len(active_ids)} running session(s) in runner")
        # If the runner daemon is stale and holds zero live sessions, recycle it
        # automatically right away so the next chat launches with the new code.
        if self.runner_outdated and not active_ids and os.environ.get("RUNNER_AUTOSTART", "1").strip() != "0":
            try:
                print(
                    f"[portal] recycling idle stale runner daemon ({self._runner_version or 'legacy'})",
                    flush=True,
                )
                self.restart_runner(force=False)
            except Exception as e:
                print(f"[portal] automatic runner refresh skipped: {e}", flush=True)

    def _on_runner_event(self, session_id: str, row: dict) -> None:
        self._emit(f"session:{session_id}", row)
        rtype = row.get("type")
        if rtype == "queue_update":
            try:
                payload = json.loads(row.get("payload") or "{}")
            except ValueError:
                payload = {}
            self._sync_queue_from_pi(session_id, payload)
        elif rtype == "agent_settled":
            self._clear_tracked_queue(session_id)
            self._maybe_deferred_reload(session_id)

    def _maybe_deferred_reload(self, session_id: str) -> None:
        with self._lock:
            due = session_id in self._pending_reload
            self._pending_reload.discard(session_id)
        if due:
            threading.Thread(target=self.stop, args=(session_id,), daemon=True).start()

    def active_session_ids(self) -> list[str]:
        if self._runner:
            try:
                return [str(s["sessionId"]) for s in self._runner.list_sessions() if s.get("running")]
            except Exception:
                pass
        with self._lock:
            return [sid for sid, entry in self._live.items() if entry["client"].running]

    # --- subscription (one event name per session, like the TS EventEmitter) ---

    def on(self, name: str, cb: Callable) -> None:
        with self._lock:
            self._listeners.setdefault(name, []).append(cb)

    def off(self, name: str, cb: Callable) -> None:
        with self._lock:
            try:
                self._listeners.get(name, []).remove(cb)
            except ValueError:
                pass

    def _emit(self, name: str, row: dict) -> None:
        with self._lock:
            listeners = list(self._listeners.get(name, []))
        for cb in listeners:
            try:
                cb(row)
            except Exception:
                import traceback
                traceback.print_exc()

    # --- status ---

    def is_running(self, session_id: str) -> bool:
        if self._runner:
            try:
                return any(
                    s.get("sessionId") == session_id and s.get("running")
                    for s in self._runner.list_sessions()
                )
            except Exception:
                pass
        with self._lock:
            live = self._live.get(session_id)
        return bool(live and live["client"].running)

    def is_busy(self, session_id: str) -> bool:
        """True while a session is actively executing a turn, ask(), or compaction."""
        with self._lock:
            if session_id in self._compacting:
                return True
            ask_lock = self._asking.get(session_id)
            if ask_lock is not None and ask_lock.locked():
                return True
        session = get_session(session_id)
        return bool(session and session.get("status") == "running")

    def any_busy(self) -> bool:
        """True while any session in the portal is running, compacting, or mid-ask."""
        with self._lock:
            if self._compacting:
                return True
            if any(lk.locked() for lk in self._asking.values()):
                return True
        from .db import _db_lock, get_db

        with _db_lock:
            row = get_db().execute(
                "SELECT 1 FROM sessions WHERE status = 'running' LIMIT 1"
            ).fetchone()
        return row is not None

    def remove_files(self, session_id: str) -> bool:
        """Remove pi's on-disk conversation folder for a deleted session."""
        return remove_session_files(SESSION_ROOT, session_id)

    def live_snapshot(self, session_id: str) -> list[dict]:
        if self._runner:
            return self._runner.snapshot(session_id)
        return self._stream.snapshot(session_id)

    def _mark(self, session_id: str, status: str) -> None:
        """Move a session's status and tell whoever is watching, in that order."""
        current = get_session(session_id)
        if current and current.get("status") == status:
            return
        if status == "running":
            update_session(session_id, {"status": status, "last_error": None})
        else:
            update_session(session_id, {"status": status})
        self._record(session_id, "portal_status", {"status": status})

    def _next_ephemeral_seq(self) -> int:
        now_neg = -int(time.time() * 1000)
        with self._lock:
            seq = min(now_neg, self._last_ephemeral_seq - 1)
            self._last_ephemeral_seq = seq
            return seq

    def _record(self, session_id: str, type_: str, payload: Any) -> Optional[dict]:
        """Stream updates in memory; persist completed messages and lifecycle metadata."""
        if type_ in EPHEMERAL_EVENTS:
            # Still deliver it to anyone attached right now, with a strictly unique
            # negative seq so it can never be confused with a stored event during
            # replay or collide with another ephemeral event in the same millisecond.
            row = {
                "seq": self._next_ephemeral_seq(),
                "session_id": session_id,
                "type": type_,
                "payload": json.dumps(payload),
            }
            self._emit(f"session:{session_id}", row)
            return row
        row = self._stream.record(session_id, type_, payload)
        self._emit(f"session:{session_id}", row)
        return row

    # --- client lifecycle ---

    def _ensure_client(self, session_id: str):
        """Start pi for a session, once.

        Two callers arriving on a cold session both used to get past the check
        and both launch; the second dropped the first on the floor. The
        starting map makes them share the one launch.
        """
        with self._lock:
            live = self._live.get(session_id)
            if live and live["client"].running:
                return live["client"]
            slot = self._starting.get(session_id)
            if slot is None:
                slot = {"event": threading.Event(), "result": None}
                self._starting[session_id] = slot
                leader = True
            else:
                leader = False
        if leader:
            try:
                slot["result"] = self._start_client(session_id)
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
            raise RuntimeError(f"Failed to start pi for session {session_id}")
        return result

    def _start_client(self, session_id: str):
        session = get_session(session_id)
        if not session:
            raise RuntimeError(f"Unknown session {session_id}")

        os.makedirs(os.path.join(SESSION_ROOT, session_id), exist_ok=True)

        # The session's own choices win over the portal defaults. Without this a
        # restart relaunched pi on the default model, quietly undoing the pick.
        from .agents import resolve_session_agent
        from .api_agents import INTERNAL_TOKEN
        from .api_mcp import has_deferred_mcp_servers
        from .chat_modes import effective_excluded_tools, enabled_opt_in_tools, get_mode
        from .executors import _SEMANTIC_TOOL_SET, build_host_launch_spec, has_real_gemini_key, has_real_openrouter_key
        from .sandbox import identity_of, prepare_folder, project_skill_paths, resolve_pi_module_path, sandbox_on
        from .semantic import get_semantic_config
        from .subagents import subagents
        from .tool_lazy import build_lean_skills_prompt, get_lean_context

        settings = get_settings()
        provider = session.get("provider") or settings.get("provider")
        model = session.get("model") or settings.get("model")
        if provider == "openrouter" and has_real_gemini_key() and not has_real_openrouter_key():
            provider = settings.get("provider") or "google"
            model = settings.get("model") or "gemini-3.5-flash"
            update_session(session_id, {"provider": provider, "model": model})

        owner_agent = resolve_session_agent(session)
        portal_port = int(os.environ.get("PORT", "3000"))
        sub_cfg = subagents.get_config()
        session_kind = session.get("kind") or "task"
        can_subagent = (
            bool(sub_cfg.get("enabled"))
            and not session.get("parent_id")
            and session_kind in ("task", "agent")
        )
        mode_entry = get_mode(session.get("mode"))
        mode_instructions = (mode_entry or {}).get("instructions") or ""
        if mode_entry and mode_entry.get("temperature") is not None:
            temp_note = f"\n\nPreferred response temperature: {mode_entry['temperature']}."
            mode_instructions = (mode_instructions + temp_note).strip()
        exclude_tools = effective_excluded_tools(session)
        mode_id = (mode_entry or {}).get("id") or "standard"
        sem_cfg = get_semantic_config()
        compact_all = bool(sem_cfg.get("semanticCompactionAllModes"))
        enabled_semantic_tools = (
            sorted(
                set(enabled_opt_in_tools(session, semantic_compaction_all_modes=compact_all))
                & _SEMANTIC_TOOL_SET
            )
            if session_kind in ("task", "agent", "routine")
            else []
        )
        semantic_tools_enabled = bool(enabled_semantic_tools)
        semantic_compact_enabled = session_kind in ("task", "agent", "routine") and (
            mode_id == "semantic" or compact_all
        )
        lean_enabled = get_lean_context()
        lean_skills_prompt = build_lean_skills_prompt()[0] if lean_enabled else ""
        tool_search_enabled = has_deferred_mcp_servers()

        sandbox_opts: dict[str, Any] = {"sandboxEnabled": False}
        if EXECUTOR_KIND == "host" and sandbox_on():
            try:
                prepare_folder(session["workspace"], owner_agent["id"])
                who = identity_of(owner_agent["id"])
                pi_mod = resolve_pi_module_path()
                if pi_mod:
                    sandbox_opts = {
                        "sandboxEnabled": True,
                        "sandboxWho": who,
                        "sandboxPiModule": pi_mod,
                        "sandboxSkillPaths": project_skill_paths(session["workspace"]),
                    }
            except Exception as e:
                print(f"[sandbox] failed to prepare session {session_id}: {e}", flush=True)

        launch_opts = {
            "sessionId": session_id,
            "workspacePath": session["workspace"],
            "agentId": owner_agent["id"],
            "agentHome": owner_agent["home"],
            "sessionKind": session_kind,
            "internalUrl": f"http://127.0.0.1:{portal_port}",
            "internalToken": INTERNAL_TOKEN,
            "guardEnabled": True,
            **sandbox_opts,
            "subagentEnabled": can_subagent,
            "subagentMode": sub_cfg.get("mode", "background"),
            "subagentMaxParallel": sub_cfg.get("maxParallel", 3),
            "modeInstructions": mode_instructions,
            "leanContext": lean_enabled,
            "leanSkillsPrompt": lean_skills_prompt,
            "toolSearchEnabled": tool_search_enabled,
            "excludeTools": exclude_tools,
            "askUserEnabled": session_kind == "task" and not session.get("parent_id"),
            "chatHistoryEnabled": session_kind in ("task", "agent"),
            "kanbanEnabled": session_kind in ("task", "agent", "routine"),
            "docsEnabled": session_kind in ("task", "agent", "routine"),
            "mediaEnabled": session_kind in ("task", "agent", "routine"),
            "semanticTools": enabled_semantic_tools,
            "semanticToolsEnabled": semantic_tools_enabled,
            "semanticCompactEnabled": semantic_compact_enabled,
            "provider": provider,
            "model": model,
            "thinkingLevel": session.get("thinking_level") or settings.get("thinkingLevel"),
            "sessionFile": session.get("pi_session_file"),
            # Channels only. A task session works inside somebody's repository and
            # has no business rescheduling anything; a routine run is excluded too,
            # since a routine that can create routines can build a chain unwatched.
            "routineTools": session.get("kind") == "agent",
            # A routine run gets the report tool instead: it is the one kind of
            # session with nobody on the other end to read what it found.
            "routineSlug": session.get("routine_slug") if session.get("kind") == "routine" else None,
            # A routine may be exempted from the taint rules; nothing else can be.
            "enforceTaint": routine_guards(session.get("routine_slug")) if session.get("kind") == "routine" else True,
            "role": session.get("role"),
        }
        if EXECUTOR_KIND == "host":
            launch_opts["launchSpec"] = build_host_launch_spec(launch_opts, SESSION_ROOT)

        if self._runner:
            info = self._runner.launch(session_id, launch_opts)
            client = RemotePiClient(self._runner, session_id, info.get("sessionFile"))
            with self._lock:
                self._live[session_id] = {"client": client, "executor": None}
            return client

        executor = build_executor(EXECUTOR_KIND, SESSION_ROOT)
        client = executor.launch(launch_opts)

        # pi writes the file lazily, so it usually does not exist yet at launch.
        # Recorded the first time it appears; from then on this exact conversation
        # is what gets reopened.
        recorded = {"file": session.get("pi_session_file")}

        def remember_session_file(candidate: Optional[str] = None):
            file = candidate or client.session_file
            if not isinstance(file, str) or not file.strip() or file == recorded["file"]:
                return
            recorded["file"] = file
            update_session(session_id, {"pi_session_file": file})

        remember_session_file()
        timing = {"first_token_at": None}

        def on_event(msg):
            import time as _time

            remember_session_file()
            mtype = msg.get("type")
            if mtype == "message_update":
                inner = msg.get("assistantMessageEvent") or {}
                if timing["first_token_at"] is None and inner.get("type") in ("text_delta", "thinking_delta"):
                    timing["first_token_at"] = int(_time.time() * 1000)
            elif mtype == "message_end":
                if (msg.get("message") or {}).get("role") == "assistant":
                    ended_at = int(_time.time() * 1000)
                    msg = {
                        **msg,
                        "endedAt": ended_at,
                        **({"firstTokenAt": timing["first_token_at"]} if timing["first_token_at"] is not None else {}),
                    }
                    timing["first_token_at"] = None
            elif mtype in ("agent_start", "agent_settled"):
                timing["first_token_at"] = None
            self._record(session_id, mtype, msg)
            if mtype == "queue_update":
                self._sync_queue_from_pi(session_id, msg)
            # Status follows pi's own run state rather than being guessed at.
            # agent_start covers a run nobody here asked for — a queued follow-up
            # picked up on its own, a routine, a message through a channel.
            if mtype == "agent_start":
                self._mark(session_id, "running")
            # agent_settled, not agent_end: agent_end fires once per agent run, and
            # a run is followed by retries, auto-compaction and any queued message,
            # all of it still the model working.
            if mtype == "agent_settled":
                self._clear_tracked_queue(session_id)
                self._mark(session_id, "idle")
                self._maybe_deferred_reload(session_id)

        def on_stderr(chunk: str):
            text = chunk.strip()
            if text:
                self._record(session_id, "stderr", {"text": text})

        def on_exit(code, _signal):
            with self._lock:
                self._live.pop(session_id, None)
            self._stream.clear(session_id)
            current = get_session(session_id)
            # A clean exit after a finished run is normal; anything else is a failure
            # worth surfacing in the UI rather than leaving as a silent stall.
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

        apply_initial_model(client, launch_opts, label=f"session:{session_id}")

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
        return client

    # --- prompting ---

    def prompt(self, session_id: str, message: str, options: Optional[dict] = None) -> None:
        """Submit a prompt. Returns as soon as pi accepts it; the run continues
        regardless of what the browser does next."""
        was_running = (get_session(session_id) or {}).get("status") == "running"
        self._mark(session_id, "running")
        # A session mid-compaction is detached from agent events, and a prompt
        # started there is invisible.
        self._settle_compaction(session_id)
        # The compaction published idle on its way out, after this prompt had
        # already claimed the session. Reclaim it.
        self._mark(session_id, "running")
        try:
            self._submit(session_id, message, {**(options or {}), "_wasRunning": was_running})
        except Exception as e:
            update_session(session_id, {"status": "error", "last_error": str(e)})
            self._record(session_id, "portal_status", {"status": "error", "error": str(e)})
            raise

    def _submit(self, session_id: str, message: str, options: dict) -> None:
        client = self._ensure_client(session_id)

        attachments = options.get("attachments") if isinstance(options.get("attachments"), list) else []

        # A slash command is an instruction to the agent, not something said in
        # the conversation, so it should not appear as a chat message.
        is_command = False if attachments else self._looks_like_command(client, message)

        # Portal builtins never reach the model — they act on the session itself.
        m = re.match(r"^/([\w-]+)\s*(.*)$", message.strip()) if not attachments else None
        server_builtin = find_server_builtin(m.group(1)) if m else None
        if server_builtin:
            # Run in a thread: /compact is a model call and would hold the
            # request open. Same contract as a prompt — accept it, report
            # through the event stream.
            def run():
                try:
                    text = run_builtin(server_builtin["name"], m.group(2), client)
                    self._record(session_id, "portal_notice", {"text": text})
                except Exception as e:
                    self._record(session_id, "portal_notice", {"text": str(e), "error": True})
                finally:
                    self._mark(session_id, "idle")

            threading.Thread(target=run, daemon=True).start()
            return

        pi_message = message
        if attachments:
            notes = "\n".join(
                f"[Attached {a.get('kind') or 'media'}: {a.get('relPath') or a.get('filename') or a.get('id')}]"
                for a in attachments
            )
            pi_message = f"{message}\n\n{notes}" if message.strip() else notes

        was_running = bool(options.get("_wasRunning"))
        prompt_row: Optional[dict] = None
        if not is_command:
            payload: dict[str, Any] = {"message": message}
            if options.get("voice"):
                payload["voice"] = True
            if attachments:
                payload["attachments"] = attachments
            prompt_row = self._record(session_id, "portal_prompt", payload)
        client.prompt(pi_message, options)
        if not is_command and was_running and prompt_row and isinstance(prompt_row.get("seq"), int):
            deliver = options.get("streamingBehavior")
            if deliver not in ("steer", "followUp"):
                deliver = "followUp"
            with self._lock:
                q = self._queued.setdefault(session_id, [])
                entry: dict[str, Any] = {
                    "seq": prompt_row["seq"],
                    "message": message,
                    "piMessage": pi_message,
                    "deliver": deliver,
                    "voice": bool(options.get("voice")),
                }
                if attachments:
                    entry["attachments"] = attachments
                if options.get("images"):
                    entry["images"] = options["images"]
                q.append(entry)
            self._emit_queue(session_id)
        # A slash command completes inside prompt() without ever starting an
        # agent turn, so no agent_settled arrives to clear the status.
        if client.is_idle():
            self._clear_tracked_queue(session_id)
            self._mark(session_id, "idle")

    # --- editable prompt queue ---

    def queued_prompts(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for item in self._queued.get(session_id, []):
                pub = {k: v for k, v in item.items() if k not in ("images", "piMessage")}
                out.append(pub)
            return out

    def _emit_queue(self, session_id: str) -> None:
        self._record(session_id, "portal_queue", {"queued": self.queued_prompts(session_id)})

    def _clear_tracked_queue(self, session_id: str) -> None:
        with self._lock:
            had = bool(self._queued.pop(session_id, None))
        if had:
            self._record(session_id, "portal_queue", {"queued": []})

    def _sync_queue_from_pi(self, session_id: str, msg: dict[str, Any]) -> None:
        steering = [str(x) for x in (msg.get("steering") or []) if isinstance(x, str)]
        follow_up = [str(x) for x in (msg.get("followUp") or []) if isinstance(x, str)]
        pool = list(steering) + list(follow_up)
        changed = False
        with self._lock:
            cur = self._queued.get(session_id)
            if not cur:
                return
            kept: list[dict[str, Any]] = []
            for item in cur:
                text = item.get("piMessage") or item["message"]
                if text in pool:
                    pool.remove(text)
                    kept.append(item)
                else:
                    changed = True
            if kept:
                self._queued[session_id] = kept
            else:
                self._queued.pop(session_id, None)
        if changed:
            self._emit_queue(session_id)

    def _mutate_queue(
        self,
        session_id: str,
        seq: int,
        *,
        mode: str,
        new_message: Optional[str] = None,
        new_deliver: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            cur = [dict(x) for x in self._queued.get(session_id, [])]
        idx = next((i for i, x in enumerate(cur) if x["seq"] == seq), -1)
        if idx < 0:
            raise SessionEditError("busy", "That message has already been picked up by the agent.")
        if mode == "edit":
            cleaned = (new_message or "").strip()
            if not cleaned:
                raise SessionEditError("empty", "Message cannot be empty.")

        client = self._ensure_client(session_id)
        try:
            client.clear_queue()
        except Exception as e:
            raise SessionEditError("unsupported", f"Could not update queue: {e}") from e

        with self._lock:
            self._queued.pop(session_id, None)
        for item in cur:
            delete_event(item["seq"])
            self._record(session_id, "portal_events_removed", {"from": item["seq"], "to": item["seq"] + 1})

        chosen = cur[idx]
        rest = cur[:idx] + cur[idx + 1:]

        if mode == "remove":
            to_requeue = rest
            send_first = None
        elif mode == "edit":
            chosen = {
                **chosen,
                "message": (new_message or "").strip(),
                "deliver": new_deliver if new_deliver in ("steer", "followUp") else chosen["deliver"],
            }
            to_requeue = cur[:idx] + [chosen] + cur[idx + 1:]
            send_first = None
        elif mode == "send":
            send_first = chosen
            to_requeue = rest
        else:
            raise SessionEditError("invalid", f"Unknown queue mode: {mode}")

        if send_first is not None:
            self.abort(session_id)
            send_opts: dict[str, Any] = {}
            if send_first.get("voice"):
                send_opts["voice"] = True
            if send_first.get("attachments"):
                send_opts["attachments"] = send_first["attachments"]
            if send_first.get("images"):
                send_opts["images"] = send_first["images"]
            self.prompt(session_id, send_first["message"], send_opts)

        for item in to_requeue:
            deliver = "followUp" if send_first is not None else item["deliver"]
            opts: dict[str, Any] = {"streamingBehavior": deliver}
            if item.get("voice"):
                opts["voice"] = True
            if item.get("attachments"):
                opts["attachments"] = item["attachments"]
            if item.get("images"):
                opts["images"] = item["images"]
            self.prompt(session_id, item["message"], opts)

        self._emit_queue(session_id)
        return self.queued_prompts(session_id)

    def remove_queued(self, session_id: str, seq: int) -> list[dict[str, Any]]:
        return self._mutate_queue(session_id, seq, mode="remove")

    def edit_queued(
        self,
        session_id: str,
        seq: int,
        message: str,
        deliver: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        return self._mutate_queue(session_id, seq, mode="edit", new_message=message, new_deliver=deliver)

    def send_queued_now(self, session_id: str, seq: int) -> list[dict[str, Any]]:
        return self._mutate_queue(session_id, seq, mode="send")

    # --- editing & deleting past messages ---

    def _locate_prompt_turn(self, session_id: str, seq: int) -> tuple[int, Optional[int]]:
        prompts = list_session_prompts(session_id)
        idx = next((i for i, p in enumerate(prompts) if p["seq"] == seq), -1)
        if idx < 0:
            raise SessionEditError("missing", "Message not found in this conversation.")
        next_seq = prompts[idx + 1]["seq"] if idx + 1 < len(prompts) else None
        return idx, next_seq

    def delete_message(self, session_id: str, seq: int) -> dict[str, Any]:
        session = get_session(session_id)
        if not session:
            raise SessionEditError("missing", "Unknown session.")
        if self.is_busy(session_id):
            raise SessionEditError("busy", "Stop the running turn before deleting messages.")
        turn_idx, next_seq = self._locate_prompt_turn(session_id, seq)

        if self.is_running(session_id):
            self.stop(session_id)

        sfile = resolve_session_file(SESSION_ROOT, session_id, session.get("pi_session_file"))
        cut_pi_session_file(sfile, turn_idx, scope="turn")
        removed = delete_event_range(session_id, seq, next_seq)
        self._record(session_id, "portal_events_removed", {"from": seq, "to": next_seq})
        return {"ok": True, "removed": removed, "from": seq, "to": next_seq}

    def edit_message(self, session_id: str, seq: int, new_message: str) -> dict[str, Any]:
        session = get_session(session_id)
        if not session:
            raise SessionEditError("missing", "Unknown session.")
        cleaned = (new_message or "").strip()
        if not cleaned:
            raise SessionEditError("empty", "Message cannot be empty.")
        if self.is_busy(session_id):
            raise SessionEditError("busy", "Stop the running turn before editing messages.")
        turn_idx, _ = self._locate_prompt_turn(session_id, seq)

        if self.is_running(session_id):
            self.stop(session_id)

        sfile = resolve_session_file(SESSION_ROOT, session_id, session.get("pi_session_file"))
        cut_pi_session_file(sfile, turn_idx, scope="tail")
        delete_event_range(session_id, seq, None)
        self._record(session_id, "portal_events_removed", {"from": seq, "to": None})
        self.prompt(session_id, cleaned)
        return {"ok": True, "status": "running"}

    def _looks_like_command(self, client, message: str) -> bool:
        """True when the message invokes a command pi actually knows about."""
        m = re.match(r"^/([\w:-]+)", message.strip())
        if not m:
            return False
        try:
            return any(c.get("name") == m.group(1) for c in client.get_commands())
        except Exception:
            return False

    # --- ask: prompt and wait for the answer (channels) ---

    def ask(self, session_id: str, message: str, *, timeout_ms: int = SETTLE_TIMEOUT_MS,
            on_reply: Optional[Callable[[str], None]] = None, stream_text: bool = True,
            on_ui: Optional[Callable[[dict], None]] = None) -> str:
        """Prompt and wait for the answer.

        The inverse of prompt(), which returns the moment pi accepts a message.
        A channel needs the opposite: somebody is sitting in a chat waiting for
        a reply, so this blocks until the turn finishes and hands back what the
        agent said.

        Serialised per session: two messages arriving in the same chat while
        the agent is still working would otherwise interleave.
        """
        with self._lock:
            lock = self._asking.setdefault(session_id, threading.Lock())
        with lock:
            return self._ask_now(session_id, message, timeout_ms, on_reply, stream_text, on_ui)

    def _ask_now(self, session_id: str, message: str, timeout_ms: int,
                 on_reply: Optional[Callable[[str], None]], stream_text: bool,
                 on_ui: Optional[Callable[[dict], None]]) -> str:
        self._ensure_client(session_id)

        # pi emits one assistant message per stretch of talking, broken up by
        # tool calls. Each is flushed as it closes so a channel can relay
        # progress rather than sitting silent while a long task runs.
        state = {"current": "", "all": []}
        settled = threading.Event()
        failure: list[Optional[Exception]] = [None]

        def relay(line: str):
            # Delivery is the channel's problem; a failure there must not take
            # down the run that produced it.
            if on_reply:
                try:
                    on_reply(line)
                except Exception:
                    pass

        def flush():
            done = state["current"].strip()
            state["current"] = ""
            if not done:
                return
            state["all"].append(done)
            if stream_text:
                relay(done)

        def on_event(row):
            try:
                payload = json.loads(row.get("payload") or "{}")
            except ValueError:
                return
            type_ = row.get("type")
            if type_ == "message_update":
                inner = payload.get("assistantMessageEvent") or {}
                # Thinking deltas are not the answer, and nobody in a chat wants them.
                if inner.get("type") == "text_delta" and isinstance(inner.get("delta"), str):
                    state["current"] += inner["delta"]
            elif type_ == "message_end":
                flush()
            elif type_ == "tool_execution_start":
                if not on_reply:
                    return
                # Prose first: a tool line landing mid-sentence reads badly.
                flush()
                name = str(payload.get("toolName") or payload.get("name") or "tool")
                detail = summarize_tool_input(payload)
                relay(f"⚙ {name} · {detail}" if detail else f"⚙ {name}")
            elif type_ == "portal_notice":
                # Output from a builtin like /session or /compact. It is the
                # answer as far as whoever asked is concerned.
                flush()
                text = payload.get("text")
                if isinstance(text, str) and text.strip():
                    state["all"].append(text.strip())
                    if stream_text:
                        relay(text.strip())
            elif type_ == "extension_ui_request":
                # An extension is blocking on an answer; hand it straight over.
                flush()
                if on_ui:
                    on_ui(payload)
            elif type_ == "extension_ui_cancel":
                if on_ui:
                    on_ui({**payload, "cancelled": True})
            elif type_ == "agent_end":
                # Not the end of the work — a retry, a compaction or a queued
                # message all come after it, and answering here cut them off.
                flush()
            elif type_ == "agent_settled":
                flush()
                settled.set()
            elif type_ == "portal_status":
                if payload.get("status") == "error":
                    failure[0] = RuntimeError(str(payload.get("error") or "run failed"))
                    settled.set()
                # Settled on idle, not only on agent_end: a slash command
                # completes without ever starting an agent turn, and waiting
                # for agent_end hung until the timeout.
                if payload.get("status") == "idle":
                    flush()
                    settled.set()

        # Attached before prompting: a fast reply would otherwise finish before
        # anyone was listening.
        name = f"session:{session_id}"
        self.on(name, on_event)
        try:
            self.prompt(session_id, message)
            if not settled.wait(timeout_ms / 1000):
                raise TimeoutError(f"The agent did not finish within {round(timeout_ms / 1000)}s")
            if failure[0]:
                raise failure[0]
            # Already relayed piece by piece; handing it back would post it twice.
            return "" if on_reply and stream_text else "\n\n".join(state["all"]).strip()
        finally:
            self.off(name, on_event)

    # --- speakers ---

    def set_speaker(self, session_id: str, person: dict) -> None:
        with self._lock:
            self._speaker[session_id] = person

    def speaker_role(self, session_id: str) -> str:
        """The role in force right now.

        Falls back to the conversation's own role, never to "primary". Only
        channel messages identify a speaker; a message sent through the
        portal's prompt endpoint identifies nobody, and defaulting to primary
        there handed a colleague's conversation full privileges.
        """
        with self._lock:
            live = self._speaker.get(session_id)
        if live:
            return live.get("role", "guest")
        row = get_session(session_id)
        return (row or {}).get("role") or "guest"

    def speaker_key(self, session_id: str) -> Optional[str]:
        """Who is speaking, surviving a restart via the session's own record."""
        with self._lock:
            live = self._speaker.get(session_id)
        if live:
            return live.get("key")
        return (get_session(session_id) or {}).get("last_person_key")

    def current_speaker(self, session_id: str) -> Optional[dict]:
        with self._lock:
            return self._speaker.get(session_id)

    def client(self, session_id: str):
        """Access the live client for config reads and writes, starting pi if needed."""
        return self._ensure_client(session_id)

    def respond_ui(self, session_id: str, id_: str, response: dict) -> bool:
        """Answer an extension dialog for a live session."""
        if self._runner:
            return self._runner.respond_ui(session_id, id_, response)
        with self._lock:
            live = self._live.get(session_id)
        return live["client"].respond_ui(id_, response) if live else False

    # --- compaction ---

    def compact(self, session_id: str) -> None:
        """Compact on request.

        Marked running for the same reason a prompt is: it takes a model call
        and a minute, and without it the composer showed nothing and there was
        no Stop to press.
        """
        with self._lock:
            if session_id in self._compacting:
                # One at a time; a second request waits for the first.
                pass
            else:
                done = threading.Event()
                self._compacting[session_id] = done
                # Before starting pi, not after: on a cold session that takes
                # seconds, and those are exactly the seconds with no activity
                # line and no Stop.
                self._mark(session_id, "running")

                def run():
                    try:
                        client = self._ensure_client(session_id)
                        # Stop pressed while pi was still starting; honoured here
                        # rather than starting a compaction already declined.
                        with self._lock:
                            cancelled = session_id in self._cancel_pending
                            self._cancel_pending.discard(session_id)
                        if not cancelled:
                            client.compact()
                    finally:
                        with self._lock:
                            self._compacting.pop(session_id, None)
                            self._cancel_pending.discard(session_id)
                        # No agent run, so no agent_settled arrives to clear it.
                        self._mark(session_id, "idle")
                        done.set()

                threading.Thread(target=run, daemon=True).start()
                # The request itself reports once the compaction is over — the
                # UI answers the POST when the thing it describes has happened.
        ev = self._compacting.get(session_id)
        if ev is not None:
            self._settle_compaction(session_id)

    def _settle_compaction(self, session_id: str, timeout_ms: int = COMPACT_SETTLE_MS) -> None:
        """Resolves once any in-flight compaction has finished unwinding.

        Bounded, and it gives up by failing rather than by carrying on: the
        compaction is still running, the session is still detached from agent
        events, and proceeding anyway would start a turn that reaches nobody.
        """
        ev = self._compacting.get(session_id)
        if ev is None:
            return
        if not ev.wait(timeout_ms / 1000):
            raise RuntimeError(
                "The conversation is still being compacted. Nothing else can run until it finishes."
            )

    def reload_idle(self) -> dict[str, int]:
        """Restart idle open pi sessions so sandbox/tool changes take effect on next turn.

        Busy sessions are queued to drop their process once their current turn settles.
        """
        ids = self.active_session_ids()
        reloaded = 0
        waiting = 0
        for sid in ids:
            if self.is_busy(sid):
                with self._lock:
                    self._pending_reload.add(sid)
                waiting += 1
            else:
                try:
                    self.stop(sid)
                    reloaded += 1
                except Exception:
                    pass
        return {"reloaded": reloaded, "waiting": waiting}

    def refresh_settings(self) -> int:
        """Push a change to pi's settings file into every session already open.

        Failures are swallowed per session: one client that cannot reload is
        not a reason to fail the save.
        """
        with self._lock:
            live = list(self._live.values())
        refreshed = 0
        for s in live:
            try:
                s["client"].refresh_settings()
                refreshed += 1
            except Exception:
                pass
        return refreshed

    def report_prefill(self, session_id: str, prefill: Any) -> None:
        """How far llama.cpp has got through the prompt. Straight out to the browser."""
        self._record(session_id, "portal_prefill", prefill)

    # --- stopping ---

    def abort(self, session_id: str, *, wait_timeout_sec: float = 4.0) -> None:
        from .user_questions import user_questions

        user_questions.cancel_session(session_id)
        self._clear_tracked_queue(session_id)
        was_running = bool((get_session(session_id) or {}).get("status") == "running")

        settled = threading.Event()

        def _on_ev(row: dict) -> None:
            if row.get("type") in ("agent_settled", "agent_end"):
                settled.set()

        if was_running:
            self.on(f"session:{session_id}", _on_ev)
        try:
            if self._runner:
                if not self.is_running(session_id):
                    with self._lock:
                        if session_id in self._compacting:
                            self._cancel_pending.add(session_id)
                    self._settle_compaction(session_id)
                    return
                self._runner.abort(session_id)
                if was_running and wait_timeout_sec > 0:
                    settled.wait(timeout=wait_timeout_sec)
                self._settle_compaction(session_id)
                update_session(session_id, {"status": "idle"})
                self._record(session_id, "portal_status", {"status": "idle", "aborted": True})
                return

            with self._lock:
                live = self._live.get(session_id)
            if not live or not live["client"].running:
                with self._lock:
                    if session_id in self._compacting:
                        self._cancel_pending.add(session_id)
                self._settle_compaction(session_id)
                return
            try:
                live["client"].abort()
            except Exception:
                pass
            # Stop-wait semantics: wait briefly for pi's aborting turn to settle
            # so a prompt sent right after Stop gets its own clean turn.
            if was_running and wait_timeout_sec > 0 and live["client"].running:
                settled.wait(timeout=wait_timeout_sec)
            self._settle_compaction(session_id)
            update_session(session_id, {"status": "idle"})
            self._record(session_id, "portal_status", {"status": "idle", "aborted": True})
        finally:
            if was_running:
                self.off(f"session:{session_id}", _on_ev)

    def stop(self, session_id: str) -> None:
        from .user_questions import user_questions

        user_questions.cancel_session(session_id)
        with self._lock:
            live = self._live.pop(session_id, None)
        if self._runner:
            self._runner.stop(session_id)
            return
        if not live:
            return
        live["client"].dispose()
        self._stream.clear(session_id)
        try:
            if live.get("executor") is not None:
                live["executor"].cleanup(session_id)
        except Exception:
            pass

    def shutdown_session(self, session_id: str) -> None:
        """Drop the running process so the next turn rebuilds it — used when a
        session's role changes and its context files must be reloaded."""
        self.stop(session_id)

    def shutdown(self) -> None:
        if self._runner:
            # Leave running `pi` sessions alive in the external runner daemon
            # so they survive web portal updates and restarts.
            self._runner.close()
            return
        with self._lock:
            ids = list(self._live.keys())
        for session_id in ids:
            self.stop(session_id)


sessions = SessionManager()
