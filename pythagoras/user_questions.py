"""Interactive QuestionCard broker for the `ask_user` pi tool.

Allows an agent (e.g. an orchestrator clarifying requirements before fanning
out a swarm) to pause cleanly and ask the user a structured question in the
browser chat. Pending questions are also queryable over HTTP so reloading the
page re-displays any open question card, and aborting/stopping a session
automatically cancels pending questions so the tool never hangs.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .db import get_session, utcnow_iso
from .live_events import nanoid
from .session_manager import sessions

DEFAULT_QUESTION_TIMEOUT_SEC = 10 * 60
DEFAULT_WAIT_CHUNK_SEC = 20.0
_MAX_WAIT_CHUNK_SEC = 25.0
_RESOLVED_RETENTION_SEC = 60.0


@dataclass
class PendingUserQuestion:
    id: str
    session_id: str
    question: str
    options: list[str]
    allow_custom: bool
    multiple: bool
    created_at: str = field(default_factory=utcnow_iso)
    expires_at: float = field(default_factory=lambda: time.monotonic() + DEFAULT_QUESTION_TIMEOUT_SEC)
    done: threading.Event = field(default_factory=threading.Event)
    answer: Optional[str] = None
    selected: list[str] = field(default_factory=list)
    cancelled: bool = False
    reason: Optional[str] = None
    resolved_at: Optional[float] = None

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sessionId": self.session_id,
            "question": self.question,
            "options": list(self.options),
            "allowCustom": self.allow_custom,
            "multiple": self.multiple,
            "createdAt": self.created_at,
        }


class UserQuestionBroker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, PendingUserQuestion] = {}  # qid -> PendingUserQuestion

    def _prune_locked(self, now: Optional[float] = None) -> list[tuple[str, str]]:
        """Expire unanswered questions past `expires_at` and drop stale resolved entries.
        Returns `(session_id, question_id)` pairs that need a `user_question_cancel` event.
        """
        t = time.monotonic() if now is None else now
        expired_events: list[tuple[str, str]] = []
        for qid, q in list(self._pending.items()):
            if q.done.is_set():
                if q.resolved_at is not None and (t - q.resolved_at) >= _RESOLVED_RETENTION_SEC:
                    self._pending.pop(qid, None)
            elif t >= q.expires_at:
                q.cancelled = True
                q.reason = "Timed out waiting for an answer"
                q.resolved_at = t
                q.done.set()
                self._pending.pop(qid, None)
                expired_events.append((q.session_id, q.id))
        return expired_events

    def _emit_cancels(self, pairs: list[tuple[str, str]]) -> None:
        for sid, qid in pairs:
            try:
                sessions._record(sid, "user_question_cancel", {"id": qid})
            except Exception:
                pass

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            expired = self._prune_locked()
            out = [
                q.to_api()
                for q in self._pending.values()
                if q.session_id == session_id and not q.done.is_set()
            ]
        if expired:
            self._emit_cancels(expired)
        return out

    def start(
        self,
        *,
        session_id: str,
        question: str,
        options: Optional[list[str]] = None,
        allow_custom: bool = True,
        multiple: bool = False,
        timeout_sec: float = DEFAULT_QUESTION_TIMEOUT_SEC,
    ) -> dict[str, Any]:
        """Register a pending question and emit `user_question_request` immediately."""
        if not get_session(session_id):
            raise ValueError(f"Unknown session {session_id}")
        clean_q = (question or "").strip()
        if not clean_q:
            raise ValueError("question is required")
        clean_opts = [
            str(o).strip()[:200]
            for o in (options or [])
            if isinstance(o, str) and o.strip()
        ][:12]
        ttl = max(0.05, float(timeout_sec))

        q = PendingUserQuestion(
            id=nanoid(10),
            session_id=session_id,
            question=clean_q[:2000],
            options=clean_opts,
            allow_custom=bool(allow_custom) if clean_opts else True,
            multiple=bool(multiple),
            expires_at=time.monotonic() + ttl,
        )
        with self._lock:
            expired = self._prune_locked()
            self._pending[q.id] = q
        if expired:
            self._emit_cancels(expired)

        sessions._record(session_id, "user_question_request", q.to_api())
        return {**q.to_api(), "timeoutSec": ttl}

    def wait(
        self,
        session_id: str,
        question_id: str,
        *,
        wait_sec: float = DEFAULT_WAIT_CHUNK_SEC,
    ) -> Optional[dict[str, Any]]:
        """Wait up to `wait_sec` for `question_id` to resolve.

        Returns `None` if unknown, `{"pending": True, "id": ...}` while still waiting
        within the question's deadline, or `{"pending": False, ...}` once resolved or expired.
        """
        with self._lock:
            q = self._pending.get(question_id)
            if not q or q.session_id != session_id:
                return None

        remaining = q.expires_at - time.monotonic()
        chunk = max(0.0, float(wait_sec))
        if not q.done.is_set() and remaining > 0 and chunk > 0:
            q.done.wait(timeout=min(chunk, remaining))

        timed_out_emit = False
        with self._lock:
            if q.done.is_set():
                self._pending.pop(question_id, None)
                if q.cancelled:
                    return {
                        "pending": False,
                        "cancelled": True,
                        "reason": q.reason or "User dismissed the question",
                    }
                return {
                    "pending": False,
                    "cancelled": False,
                    "answer": q.answer or "",
                    "selected": list(q.selected),
                }
            if time.monotonic() >= q.expires_at:
                q.cancelled = True
                q.reason = "Timed out waiting for an answer"
                q.resolved_at = time.monotonic()
                q.done.set()
                self._pending.pop(question_id, None)
                timed_out_emit = True

        if timed_out_emit:
            sessions._record(session_id, "user_question_cancel", {"id": q.id})
            return {
                "pending": False,
                "cancelled": True,
                "reason": "Timed out waiting for an answer",
            }
        return {"pending": True, "id": q.id}

    def cancel(self, session_id: str, question_id: str, *, reason: str = "Cancelled") -> bool:
        """Cancel a specific pending question (e.g. when the tool caller aborts)."""
        with self._lock:
            q = self._pending.get(question_id)
            if not q or q.session_id != session_id or q.done.is_set():
                return False
            q.cancelled = True
            q.reason = (reason or "Cancelled").strip()
            q.resolved_at = time.monotonic()
            q.done.set()
            self._pending.pop(question_id, None)
        sessions._record(session_id, "user_question_cancel", {"id": question_id})
        return True

    def ask(
        self,
        *,
        session_id: str,
        question: str,
        options: Optional[list[str]] = None,
        allow_custom: bool = True,
        multiple: bool = False,
        timeout_sec: float = DEFAULT_QUESTION_TIMEOUT_SEC,
    ) -> dict[str, Any]:
        created = self.start(
            session_id=session_id,
            question=question,
            options=options,
            allow_custom=allow_custom,
            multiple=multiple,
            timeout_sec=timeout_sec,
        )
        qid = created["id"]
        while True:
            res = self.wait(session_id, qid, wait_sec=max(0.05, float(timeout_sec)))
            if res is None:
                return {"cancelled": True, "reason": "Question expired"}
            if not res.get("pending"):
                return {k: v for k, v in res.items() if k != "pending"}

    def resolve(
        self,
        session_id: str,
        question_id: str,
        *,
        answer: str = "",
        selected: Optional[list[str]] = None,
        cancelled: bool = False,
    ) -> bool:
        with self._lock:
            q = self._pending.get(question_id)
            if not q or q.session_id != session_id or q.done.is_set():
                return False
            q.cancelled = bool(cancelled)
            if q.cancelled:
                q.reason = "User dismissed the question"
            q.selected = [str(x).strip() for x in (selected or []) if str(x).strip()]
            q.answer = (answer or "").strip() or ", ".join(q.selected)
            q.resolved_at = time.monotonic()
            q.done.set()
        sessions._record(session_id, "user_question_cancel", {"id": question_id})
        return True

    def cancel_session(self, session_id: str) -> int:
        cancelled_ids: list[str] = []
        now = time.monotonic()
        with self._lock:
            for q in list(self._pending.values()):
                if q.session_id == session_id and not q.done.is_set():
                    q.cancelled = True
                    q.reason = "Session aborted"
                    q.resolved_at = now
                    q.done.set()
                    cancelled_ids.append(q.id)
        for qid in cancelled_ids:
            try:
                sessions._record(session_id, "user_question_cancel", {"id": qid})
            except Exception:
                pass
        return len(cancelled_ids)


user_questions = UserQuestionBroker()
