"""Interactive QuestionCard broker for the `ask_user` pi tool.

Allows an agent (e.g. an orchestrator clarifying requirements before fanning
out a swarm) to pause cleanly and ask the user a structured question in the
browser chat. Pending questions are also queryable over HTTP so reloading the
page re-displays any open question card, and aborting/stopping a session
automatically cancels pending questions so the tool never hangs.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from .db import get_session, utcnow_iso
from .live_events import nanoid
from .session_manager import sessions

DEFAULT_QUESTION_TIMEOUT_SEC = 10 * 60


@dataclass
class PendingUserQuestion:
    id: str
    session_id: str
    question: str
    options: list[str]
    allow_custom: bool
    multiple: bool
    created_at: str = field(default_factory=utcnow_iso)
    done: threading.Event = field(default_factory=threading.Event)
    answer: Optional[str] = None
    selected: list[str] = field(default_factory=list)
    cancelled: bool = False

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

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                q.to_api()
                for q in self._pending.values()
                if q.session_id == session_id and not q.done.is_set()
            ]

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

        q = PendingUserQuestion(
            id=nanoid(10),
            session_id=session_id,
            question=clean_q[:2000],
            options=clean_opts,
            allow_custom=bool(allow_custom) if clean_opts else True,
            multiple=bool(multiple),
        )
        with self._lock:
            self._pending[q.id] = q

        sessions._record(session_id, "user_question_request", q.to_api())

        answered = q.done.wait(timeout=timeout_sec)
        with self._lock:
            self._pending.pop(q.id, None)

        if not answered:
            sessions._record(session_id, "user_question_cancel", {"id": q.id})
            return {"cancelled": True, "reason": "Timed out waiting for an answer"}

        if q.cancelled:
            return {"cancelled": True, "reason": "User dismissed the question"}

        return {
            "cancelled": False,
            "answer": q.answer or "",
            "selected": list(q.selected),
        }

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
            q.selected = [str(x).strip() for x in (selected or []) if str(x).strip()]
            q.answer = (answer or "").strip() or ", ".join(q.selected)
            q.done.set()
        sessions._record(session_id, "user_question_cancel", {"id": question_id})
        return True

    def cancel_session(self, session_id: str) -> int:
        cancelled_ids: list[str] = []
        with self._lock:
            for q in list(self._pending.values()):
                if q.session_id == session_id and not q.done.is_set():
                    q.cancelled = True
                    q.done.set()
                    cancelled_ids.append(q.id)
        for qid in cancelled_ids:
            try:
                sessions._record(session_id, "user_question_cancel", {"id": qid})
            except Exception:
                pass
        return len(cancelled_ids)


user_questions = UserQuestionBroker()
