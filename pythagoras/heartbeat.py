"""Autonomous agent heartbeat — periodic read-only check-ins based on WATCH.md.

Every so often, an agent with a heartbeat reads what its WATCH.md asks it to
keep an eye on and decides whether anything deserves attention. Heartbeat runs
are read-only (`read,grep,find,ls` + `note_activity`) and wait while any chat
or other heartbeat is busy so they never contend for a local model.
"""

from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from .activity import count_notes
from .agents import AgentError, get_agent, list_agents
from .db import _db_lock, _row, create_session, get_db, utcnow_iso
from .executors import EXECUTOR_KIND
from .live_events import nanoid
from .session_manager import sessions

WATCH_FILE = "WATCH.md"
NOTE_TOOL = "note_activity"

# Shortest allowed interval: each look takes a model turn.
MIN_MINUTES = 15
# Up to once a week.
MAX_MINUTES = 7 * 24 * 60
LOOK_TIMEOUT_MS = 20 * 60_000
TICK_SECONDS = 60

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def watch_list(agent: dict[str, Any]) -> str:
    try:
        with open(os.path.join(agent["home"], WATCH_FILE), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _minute_of_day(hhmm: str) -> Optional[int]:
    m = _HHMM.match(hhmm)
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def in_quiet_hours(now: datetime, start: Optional[str], end: Optional[str]) -> bool:
    """Whether `now` falls within quiet hours (on `now`'s clock). Wraps across midnight."""
    if not start or not end:
        return False
    from_min = _minute_of_day(start)
    to_min = _minute_of_day(end)
    if from_min is None or to_min is None or from_min == to_min:
        return False
    at = now.hour * 60 + now.minute
    return (from_min <= at < to_min) if from_min < to_min else (at >= from_min or at < to_min)


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def heartbeat_due(agent: dict[str, Any], now: Optional[datetime] = None) -> bool:
    """Whether a scheduled look is due: enabled, outside quiet hours, and interval elapsed."""
    minutes = agent.get("heartbeat_minutes")
    if not minutes:
        return False
    current = now or datetime.now().astimezone()
    if in_quiet_hours(current, agent.get("quiet_start"), agent.get("quiet_end")):
        return False
    last_raw = agent.get("last_heartbeat")
    if not last_raw:
        return True
    last_dt = _parse_iso(last_raw)
    if last_dt is None:
        return True
    now_utc = current.astimezone(timezone.utc) if current.tzinfo else current.replace(tzinfo=timezone.utc)
    return (now_utc - last_dt).total_seconds() >= minutes * 60


def set_heartbeat(
    agent_id: str,
    *,
    minutes: Any = None,
    quiet_start: Any = None,
    quiet_end: Any = None,
) -> dict[str, Any]:
    if not get_agent(agent_id):
        raise AgentError("No such agent", 404)

    if minutes is not None and minutes != 0:
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < MIN_MINUTES or minutes > MAX_MINUTES:
            raise AgentError(
                f"Looks are between every {MIN_MINUTES} minutes and once a week",
                400,
            )
    stored_minutes = minutes if minutes else None

    start = quiet_start.strip() if isinstance(quiet_start, str) else ("" if quiet_start is None else None)
    end = quiet_end.strip() if isinstance(quiet_end, str) else ("" if quiet_end is None else None)
    if start is None or end is None or bool(start) != bool(end):
        raise AgentError("Quiet hours need a start and an end, or neither", 400)
    if start and (not _HHMM.match(start) or not _HHMM.match(end)):
        raise AgentError("Quiet hours are times like 22:00", 400)

    with _db_lock:
        get_db().execute(
            "UPDATE agents SET heartbeat_minutes = ?, quiet_start = ?, quiet_end = ? WHERE id = ?",
            (stored_minutes, start or None, end or None, agent_id),
        )
    updated = get_agent(agent_id)
    assert updated is not None
    return updated


def heartbeat_session_for(agent: dict[str, Any]) -> dict[str, Any]:
    """One persistent heartbeat session per agent so each look sees earlier looks."""
    with _db_lock:
        existing = _row(
            get_db().execute(
                "SELECT * FROM sessions WHERE kind = 'heartbeat' AND (agent_id = ? OR workspace = ?) "
                "ORDER BY created_at DESC LIMIT 1",
                (agent["id"], agent["home"]),
            )
        )
    if existing:
        return existing
    sid = nanoid(12)
    create_session({
        "id": sid,
        "title": f'{agent["name"]} · heartbeat',
        "workspace": agent["home"],
        "executor": EXECUTOR_KIND,
        "kind": "heartbeat",
        "agent_id": agent["id"],
    })
    with _db_lock:
        created = _row(get_db().execute("SELECT * FROM sessions WHERE id = ?", (sid,)))
    assert created is not None
    return created


def build_heartbeat_prompt(agent: dict[str, Any], watch: str, trigger: str) -> str:
    how = "asked to look now" if trigger == "manual" else "on its interval"
    return "\n".join([
        f'<heartbeat agent="{agent["name"]}" at="{utcnow_iso()}" trigger="{how}">',
        f"Nobody asked you anything. This is you looking around on your own, at what the person you work for asked you to keep an eye on ({WATCH_FILE}, below).",
        "You can read; you cannot change files, run commands, or send messages externally. Do not try to work around read-only limits.",
        f"When something deserves attention, call {NOTE_TOOL} once for each item.",
        "Your earlier looks are above in this conversation: do not note again what you already noted unless it changed.",
        'When nothing is new, call nothing and reply "Nothing new." Most looks should end that way.',
        "</heartbeat>",
        "",
        watch,
    ])


class HeartbeatSupervisor:
    def __init__(self) -> None:
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            try:
                self._tick()
            except Exception:
                import traceback

                traceback.print_exc()

    def is_running(self, agent_id: str) -> bool:
        with self._lock:
            return agent_id in self._running

    def is_busy(self) -> bool:
        with self._lock:
            if self._running:
                return True
        return sessions.any_busy()

    def _tick(self) -> None:
        if self.is_busy():
            return
        now = datetime.now().astimezone()
        due = next((a for a in list_agents() if heartbeat_due(a, now)), None)
        if due:
            threading.Thread(
                target=self._run_bg,
                args=(due, "schedule"),
                daemon=True,
            ).start()

    def _run_bg(self, agent: dict[str, Any], trigger: str) -> None:
        try:
            self.run(agent, trigger)
        except Exception:
            pass

    def run(self, agent: dict[str, Any], trigger: str = "manual") -> dict[str, Any]:
        """Run one heartbeat check for `agent`."""
        agent_id = agent["id"]
        with self._lock:
            if agent_id in self._running:
                raise AgentError(f'{agent["name"]} is already looking', 409)
            self._running.add(agent_id)

        def _set_status(text: str) -> None:
            with _db_lock:
                get_db().execute(
                    "UPDATE agents SET heartbeat_status = ? WHERE id = ?",
                    (text, agent_id),
                )

        # Record timestamp upfront so a crash mid-run does not busy-loop on restart.
        with _db_lock:
            get_db().execute(
                "UPDATE agents SET last_heartbeat = ? WHERE id = ?",
                (utcnow_iso(), agent_id),
            )

        try:
            if EXECUTOR_KIND != "host":
                _set_status("Looks need the host executor: in a container nothing holds them to reading")
                return get_agent(agent_id) or agent

            watch = watch_list(agent)
            if not watch:
                _set_status(f"Nothing to watch: {WATCH_FILE} is empty")
                return get_agent(agent_id) or agent

            _set_status("Looking")
            before = count_notes(agent_id)
            session = heartbeat_session_for(agent)
            sessions.ask(
                session["id"],
                build_heartbeat_prompt(agent, watch, trigger),
                timeout_ms=LOOK_TIMEOUT_MS,
            )
            left = count_notes(agent_id) - before
            if left > 0:
                _set_status(f'{left} new {"note" if left == 1 else "notes"}')
            else:
                _set_status("Nothing new")
        except Exception as e:
            first_line = (str(e) or e.__class__.__name__).splitlines()[0]
            _set_status(f"Failed: {first_line}")
        finally:
            with self._lock:
                self._running.discard(agent_id)
        return get_agent(agent_id) or agent


heartbeat = HeartbeatSupervisor()
