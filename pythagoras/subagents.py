"""Swarm Subagent Manager — global concurrency pool, child-chat execution,
background result callbacks, steering, and cancellation.

Each subagent runs in a real persisted child chat (`parent_id = parent.id`),
so users can inspect its live transcript at `/s/<childId>`, watch all active
workers in the Subagents side panel, steer them mid-turn, or continue finished
workers by ID.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .agents import get_agent, list_agents
from .child_chats import ChildChatError, create_child_chat, parse_model_spec
from .db import (
    _db_lock,
    get_db,
    get_session,
    list_child_sessions,
    utcnow_iso,
)
from .projects import title_from
from .session_manager import sessions

MAX_PARALLEL_LIMIT = 16
SUBAGENT_TIMEOUT_MS = 30 * 60_000
MAX_RESULT_CHARS = 16_000

_CONFIG_KEY = "subagent_config"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mode": "background",
    "maxParallel": 3,
    "keepChats": True,
    "model": "auto",
}


def format_wait(ms: int) -> str:
    secs = round(ms / 1000)
    if secs < 1:
        return "under a second"
    if secs < 60:
        return f"{secs} s"
    mins, rem = divmod(secs, 60)
    return f"{mins} min {rem} s" if rem else f"{mins} min"


@dataclass
class SubagentRun:
    child_id: str
    parent_id: str
    title: str
    task: str
    agent_id: str
    model: Optional[str]
    background: bool
    status: str = "queued"  # queued | running | done | stopped | error
    queued_at_mono: float = field(default_factory=time.monotonic)
    queued_at: str = field(default_factory=utcnow_iso)
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    waited_ms: int = 0
    answer: str = ""
    error: Optional[str] = None
    suppress_parent_callback: bool = False
    cancelled: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)


class SubagentManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._running_ids: set[str] = set()
        self._runs: dict[str, SubagentRun] = {}  # child_id -> latest run

    # --- settings ---

    def get_config(self) -> dict[str, Any]:
        with _db_lock:
            row = get_db().execute(
                "SELECT value FROM settings WHERE key = ?", (_CONFIG_KEY,)
            ).fetchone()
        stored: dict[str, Any] = {}
        if row and row[0]:
            try:
                parsed = json.loads(row[0])
                if isinstance(parsed, dict):
                    stored = parsed
            except ValueError:
                pass
        out = {**DEFAULT_CONFIG}
        if isinstance(stored.get("enabled"), bool):
            out["enabled"] = stored["enabled"]
        if stored.get("mode") in ("background", "interrupt"):
            out["mode"] = stored["mode"]
        mp = stored.get("maxParallel")
        if isinstance(mp, int) and not isinstance(mp, bool) and 1 <= mp <= MAX_PARALLEL_LIMIT:
            out["maxParallel"] = mp
        if isinstance(stored.get("keepChats"), bool):
            out["keepChats"] = stored["keepChats"]
        if isinstance(stored.get("model"), str) and stored["model"].strip():
            out["model"] = stored["model"].strip()
        return out

    def set_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ChildChatError("Settings payload must be an object", 400)
        current = self.get_config()
        if "enabled" in patch:
            if not isinstance(patch["enabled"], bool):
                raise ChildChatError("enabled must be a boolean", 400)
            current["enabled"] = patch["enabled"]
        if "mode" in patch:
            if patch["mode"] not in ("background", "interrupt"):
                raise ChildChatError('mode must be "background" or "interrupt"', 400)
            current["mode"] = patch["mode"]
        if "maxParallel" in patch:
            mp = patch["maxParallel"]
            if isinstance(mp, bool) or not isinstance(mp, int) or mp < 1 or mp > MAX_PARALLEL_LIMIT:
                raise ChildChatError(
                    f"maxParallel must be an integer between 1 and {MAX_PARALLEL_LIMIT}", 400
                )
            current["maxParallel"] = mp
        if "keepChats" in patch:
            if not isinstance(patch["keepChats"], bool):
                raise ChildChatError("keepChats must be a boolean", 400)
            current["keepChats"] = patch["keepChats"]
        if "model" in patch:
            raw_model = patch["model"]
            if raw_model is None or raw_model == "":
                current["model"] = "auto"
            elif isinstance(raw_model, str):
                cleaned = raw_model.strip()
                if cleaned.lower() == "auto":
                    current["model"] = "auto"
                else:
                    parse_model_spec(cleaned)
                    current["model"] = cleaned
            else:
                raise ChildChatError('model must be "auto" or "provider/modelId"', 400)

        with _db_lock:
            get_db().execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_CONFIG_KEY, json.dumps(current)),
            )
        # Wake any queued subagents in case maxParallel was increased.
        with self._cond:
            self._cond.notify_all()
        return current

    # --- pool state ---

    def pool_stats(self) -> dict[str, int]:
        cfg = self.get_config()
        with self._lock:
            running = len(self._running_ids)
            queued = sum(1 for r in self._runs.values() if r.status == "queued")
        return {
            "running": running,
            "queued": queued,
            "maxParallel": cfg["maxParallel"],
        }

    def _emit_parent(self, parent_id: str, payload: dict[str, Any]) -> None:
        try:
            sessions._record(parent_id, "subagent_update", payload)
        except Exception:
            pass

    def _acquire_slot(self, run: SubagentRun) -> bool:
        with self._cond:
            while True:
                if run.cancelled.is_set():
                    run.status = "stopped"
                    run.finished_at = utcnow_iso()
                    return False
                limit = self.get_config()["maxParallel"]
                if len(self._running_ids) < limit and run.child_id not in self._running_ids:
                    self._running_ids.add(run.child_id)
                    run.waited_ms = int((time.monotonic() - run.queued_at_mono) * 1000)
                    run.started_at = utcnow_iso()
                    run.status = "running"
                    return True
                self._cond.wait(timeout=1.0)

    def _release_slot(self, child_id: str) -> None:
        with self._cond:
            self._running_ids.discard(child_id)
            self._cond.notify_all()

    def _format_parent_callback(self, run: SubagentRun, *, tainted: bool = False) -> str:
        from .guard import wrap_untrusted

        agent = get_agent(run.agent_id)
        agent_name = agent["name"] if agent else run.agent_id
        body = (run.answer or "").strip()
        if run.status == "error":
            body = f"Error: {run.error or 'Subagent failed.'}" + (f"\n\nPartial output:\n{body}" if body else "")
        elif run.status == "stopped":
            body = "Stopped before completion." + (f"\n\nPartial output:\n{body}" if body else "")
        elif not body:
            body = "(No text response returned.)"
        if len(body) > MAX_RESULT_CHARS:
            body = body[:MAX_RESULT_CHARS] + "\n…(truncated)"
        if tainted:
            _, body = wrap_untrusted(body, short=True)
        return "\n".join([
            f'<subagent-result id="{run.child_id}" title="{run.title}" agent="{agent_name}" status="{run.status}">',
            body,
            "</subagent-result>",
        ])

    def _execute(self, run: SubagentRun) -> None:
        from .guard import guard

        acquired = False
        try:
            acquired = self._acquire_slot(run)
            if not acquired:
                self._emit_parent(run.parent_id, self._run_summary(run))
                return
            self._emit_parent(run.parent_id, self._run_summary(run))
            answer = sessions.ask(run.child_id, run.task, timeout_ms=SUBAGENT_TIMEOUT_MS)
            with self._lock:
                run.answer = answer or ""
                if run.cancelled.is_set():
                    run.status = "stopped"
                else:
                    run.status = "done"
                run.finished_at = utcnow_iso()
        except Exception as e:
            with self._lock:
                if run.cancelled.is_set():
                    run.status = "stopped"
                else:
                    run.status = "error"
                    run.error = (str(e) or e.__class__.__name__).splitlines()[0]
                run.finished_at = utcnow_iso()
        finally:
            if acquired:
                self._release_slot(run.child_id)
            child_tainted = guard.session_tainted(run.child_id)
            if child_tainted:
                guard.taint_session(
                    run.parent_id,
                    reason=f'subagent "{run.title}" ({run.child_id}) read flagged content',
                )
            run.done_event.set()
            self._emit_parent(run.parent_id, self._run_summary(run))
            if run.background and not run.suppress_parent_callback:
                parent = get_session(run.parent_id)
                if parent:
                    try:
                        sessions.prompt(
                            run.parent_id,
                            self._format_parent_callback(run, tainted=child_tainted),
                            {"streamingBehavior": "followUp"},
                        )
                    except Exception:
                        pass

    def _run_summary(self, run: SubagentRun) -> dict[str, Any]:
        agent = get_agent(run.agent_id)
        return {
            "id": run.child_id,
            "parentId": run.parent_id,
            "title": run.title,
            "task": run.task[:300],
            "agentId": run.agent_id,
            "agentName": agent["name"] if agent else run.agent_id,
            "model": run.model,
            "status": run.status,
            "background": run.background,
            "queuedAt": run.queued_at,
            "startedAt": run.started_at,
            "finishedAt": run.finished_at,
            "waitedMs": run.waited_ms,
            "answer": (run.answer or "")[:1000],
            "error": run.error,
        }

    # --- public operations ---

    def run_subagent(
        self,
        *,
        parent_id: str,
        task: str,
        title: Optional[str] = None,
        child_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        mode: Optional[str] = None,
        model: Optional[str] = None,
        background: Optional[bool] = None,
        from_tool: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(task, str) or not task.strip():
            raise ChildChatError("task is required", 400)
        clean_task = task.strip()
        cfg = self.get_config()
        if from_tool and not cfg["enabled"]:
            raise ChildChatError("Subagents are disabled in Settings → Swarm", 403)

        use_bg = cfg["mode"] == "background" if background is None else bool(background)

        # Case 1: continuing or steering an existing subagent child chat.
        if child_id and isinstance(child_id, str) and child_id.strip():
            cid = child_id.strip()
            child = get_session(cid)
            if not child or child.get("parent_id") != parent_id:
                raise ChildChatError(f'No subagent "{cid}" under this chat', 404)
            with self._lock:
                existing_run = self._runs.get(cid)
                is_active = bool(existing_run and existing_run.status in ("queued", "running"))
            if is_active or sessions.is_busy(cid):
                sessions.prompt(cid, clean_task, {"streamingBehavior": "steer"})
                return {
                    "id": cid,
                    "title": child["title"],
                    "status": "running",
                    "steered": True,
                    "pool": self.pool_stats(),
                    "message": f'Sent message to running subagent "{child["title"]}" ({cid}).',
                }
            # Continue an idle kept child chat.
            effective_model = (
                f'{child["provider"]}/{child["model"]}'
                if child.get("provider") and child.get("model")
                else child.get("model")
            )
            run = SubagentRun(
                child_id=cid,
                parent_id=parent_id,
                title=child["title"],
                task=clean_task,
                agent_id=child.get("agent_id") or "home",
                model=effective_model,
                background=use_bg,
            )
        else:
            # Case 2: spawn a brand-new child chat.
            derived_title = (title or "").strip() or title_from(clean_task) or "Subagent"
            effective_model_choice = model if (isinstance(model, str) and model.strip()) else cfg["model"]
            child = create_child_chat(
                parent_id=parent_id,
                title=derived_title,
                creator="subagent",
                agent_id=agent_id,
                mode=mode,
                model=effective_model_choice,
                listed=cfg["keepChats"],
            )
            effective_model = (
                f'{child["provider"]}/{child["model"]}'
                if child.get("provider") and child.get("model")
                else child.get("model")
            )
            run = SubagentRun(
                child_id=child["id"],
                parent_id=parent_id,
                title=child["title"],
                task=clean_task,
                agent_id=child.get("agent_id") or "home",
                model=effective_model,
                background=use_bg,
            )

        with self._lock:
            self._runs[run.child_id] = run
        self._emit_parent(parent_id, self._run_summary(run))

        if use_bg:
            threading.Thread(target=self._execute, args=(run,), daemon=True).start()
            # Give the thread a brief moment to claim an immediately available slot
            # so callers see "running" rather than transient "queued" when slots are free.
            deadline = time.monotonic() + 0.05
            while time.monotonic() < deadline:
                with self._lock:
                    if run.status != "queued":
                        break
                time.sleep(0.005)
            pool = self.pool_stats()
            summary = self._run_summary(run)
            return {
                **summary,
                "pool": pool,
                "message": (
                    f'Started subagent "{run.title}" ({run.child_id}) in the background '
                    f'({pool["running"]}/{pool["maxParallel"]} running'
                    + (f', {pool["queued"]} queued' if pool["queued"] else "")
                    + "). Its final answer will arrive as a message."
                ),
            }

        # Blocking ("interrupt") mode: run synchronously in caller's thread.
        self._execute(run)
        pool = self.pool_stats()
        summary = self._run_summary(run)
        return {
            **summary,
            "answer": run.answer,
            "pool": pool,
            "message": run.answer or (f"Error: {run.error}" if run.error else "(No output)"),
        }

    def message_subagent(self, parent_id: str, child_id: str, message: str) -> dict[str, Any]:
        return self.run_subagent(
            parent_id=parent_id,
            child_id=child_id,
            task=message,
            background=True,
        )

    def stop_subagent(self, parent_id: str, child_id: str) -> dict[str, Any]:
        child = get_session(child_id)
        if not child or child.get("parent_id") != parent_id:
            raise ChildChatError(f'No subagent "{child_id}" under this chat', 404)
        with self._cond:
            run = self._runs.get(child_id)
            if run:
                run.cancelled.set()
                was_queued = run.status == "queued"
                if was_queued:
                    run.status = "stopped"
                    run.finished_at = utcnow_iso()
                self._cond.notify_all()
        if sessions.is_busy(child_id) or sessions.is_running(child_id):
            try:
                sessions.abort(child_id)
            except Exception:
                pass
        with self._lock:
            run = self._runs.get(child_id)
            if run and run.status in ("queued", "running"):
                run.status = "stopped"
                run.finished_at = utcnow_iso()
            summary = self._run_summary(run) if run else {
                "id": child_id,
                "parentId": parent_id,
                "title": child["title"],
                "status": "stopped",
            }
        self._emit_parent(parent_id, summary)
        return {**summary, "ok": True, "pool": self.pool_stats()}

    def stop_children_of(self, parent_id: str) -> None:
        """Stop all queued/running children of a parent being deleted."""
        children = list_child_sessions(parent_id)
        for child in children:
            cid = child["id"]
            with self._cond:
                run = self._runs.get(cid)
                if run:
                    run.suppress_parent_callback = True
                    run.cancelled.set()
                    if run.status == "queued":
                        run.status = "stopped"
                        run.finished_at = utcnow_iso()
                    self._cond.notify_all()
            try:
                sessions.stop(cid)
            except Exception:
                pass
            with self._lock:
                self._runs.pop(cid, None)

    def list_for_parent(self, parent_id: str) -> dict[str, Any]:
        parent = get_session(parent_id)
        if not parent:
            raise ChildChatError(f"There is no chat {parent_id}", 404)
        children = list_child_sessions(parent_id)
        agents_by_id = {a["id"]: a["name"] for a in list_agents()}
        items: list[dict[str, Any]] = []
        for child in children:
            cid = child["id"]
            with self._lock:
                run = self._runs.get(cid)
            if run:
                item = self._run_summary(run)
                item["listed"] = bool(child.get("listed", 1))
                item["updatedAt"] = child.get("updated_at")
            else:
                db_status = child.get("status") or "idle"
                mapped = (
                    "running"
                    if db_status == "running"
                    else ("error" if db_status == "error" else "done")
                )
                aid = child.get("agent_id") or "home"
                item = {
                    "id": cid,
                    "parentId": parent_id,
                    "title": child["title"],
                    "task": "",
                    "agentId": aid,
                    "agentName": agents_by_id.get(aid, aid),
                    "model": (
                        f'{child["provider"]}/{child["model"]}'
                        if child.get("provider") and child.get("model")
                        else child.get("model")
                    ),
                    "status": mapped,
                    "background": True,
                    "queuedAt": child.get("created_at"),
                    "startedAt": child.get("created_at"),
                    "finishedAt": child.get("updated_at") if mapped != "running" else None,
                    "waitedMs": 0,
                    "answer": "",
                    "error": child.get("last_error"),
                    "listed": bool(child.get("listed", 1)),
                    "updatedAt": child.get("updated_at"),
                }
            items.append(item)
        return {
            "subagents": items,
            "pool": self.pool_stats(),
            "config": self.get_config(),
        }


subagents = SubagentManager()
