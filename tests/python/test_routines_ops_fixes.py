"""Unit and API tests for routines, DB cleanup, and ops/Docker fixes (#75, #78, #79, #97, #103, #104, #105, #106, #107)."""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone, tzinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _test_env import ensure_test_env  # noqa: E402

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.agents import DEFAULT_AGENT, create_agent  # noqa: E402
from pythagoras.db import (  # noqa: E402
    create_session,
    delete_sessions,
    find_routine_session,
    get_db,
    list_routine_sessions,
)
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.routine_cron import is_due, parse_cron  # noqa: E402
from pythagoras.routine_supervisor import (  # noqa: E402
    RoutineSupervisor,
    format_utc_iso,
    when_next,
)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
UTC_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


class _US2026Eastern(tzinfo):
    """Minimal US Eastern tzinfo for 2026 DST transitions (no tzdata dependency).

    Spring forward: 2026-03-08 02:00 EST -> 03:00 EDT (2026-03-08 07:00 UTC)
    Fall back:      2026-11-01 02:00 EDT -> 01:00 EST (2026-11-01 06:00 UTC)
    """

    _STD = timedelta(hours=-5)
    _DST = timedelta(hours=1)
    _SPRING_LOCAL = datetime(2026, 3, 8, 2, 0)
    _FALL_START_LOCAL = datetime(2026, 11, 1, 1, 0)
    _FALL_END_LOCAL = datetime(2026, 11, 1, 2, 0)
    _SPRING_UTC = datetime(2026, 3, 8, 7, 0)
    _FALL_UTC = datetime(2026, 11, 1, 6, 0)

    def _is_dst(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        naive = dt.replace(tzinfo=None)
        if naive < self._SPRING_LOCAL:
            return False
        if naive < self._FALL_START_LOCAL:
            return True
        if naive < self._FALL_END_LOCAL:
            return dt.fold == 0
        return False

    def fromutc(self, dt: datetime) -> datetime:
        naive_utc = dt.replace(tzinfo=None)
        if self._SPRING_UTC <= naive_utc < self._FALL_UTC:
            return (naive_utc + self._STD + self._DST).replace(tzinfo=self, fold=0)
        local = naive_utc + self._STD
        fold = 1 if self._FALL_START_LOCAL <= local < self._FALL_END_LOCAL else 0
        return local.replace(tzinfo=self, fold=fold)

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._STD + (self._DST if self._is_dst(dt) else timedelta(0))

    def dst(self, dt: datetime | None) -> timedelta:
        return self._DST if self._is_dst(dt) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "EDT" if self._is_dst(dt) else "EST"


class RoutinesOpsUnitTestCase(unittest.TestCase):
    def test_75_find_routine_session_returns_newest_and_resumes_after_agent_reassign(self) -> None:
        slug = "routine-reassign-75"
        other_agent = create_agent("Reviewer 75")

        row = {
            "id": "r-75",
            "slug": slug,
            "name": "Reassign Test",
            "fresh_session": 0,
            "agent_id": DEFAULT_AGENT,
        }

        s1 = RoutineSupervisor._session_for(row)
        self.assertEqual(s1["agent_id"], DEFAULT_AGENT)

        # Same agent reuses s1
        s1_again = RoutineSupervisor._session_for(row)
        self.assertEqual(s1_again["id"], s1["id"])

        # Reassign routine to other_agent -> creates new session s2
        row["agent_id"] = other_agent["id"]
        s2 = RoutineSupervisor._session_for(row)
        self.assertNotEqual(s2["id"], s1["id"])
        self.assertEqual(s2["agent_id"], other_agent["id"])

        # find_routine_session must return the newest session (s2)
        found = find_routine_session(slug)
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], s2["id"])

        # Next run on other_agent must reuse s2 rather than creating s3
        s2_again = RoutineSupervisor._session_for(row)
        self.assertEqual(s2_again["id"], s2["id"])
        self.assertEqual(len(list_routine_sessions(slug)), 2)

    def test_103_when_next_normalizes_one_off_run_at_to_utc_z(self) -> None:
        row = {
            "enabled": 1,
            "schedule": "",
            "run_at": "2026-06-15T14:30:00+02:00",
            "last_run": None,
        }
        nxt = when_next(row)
        self.assertEqual(nxt, "2026-06-15T12:30:00.000Z")
        self.assertRegex(nxt, UTC_Z_RE)

        # Already-run one-off returns None
        row["last_run"] = "2026-06-15T12:30:01.000Z"
        self.assertIsNone(when_next(row))

        # Recurring nextRun uses exact same format
        recurring = {
            "enabled": 1,
            "schedule": "0 * * * *",
            "run_at": None,
            "last_run": None,
        }
        rec_next = when_next(recurring)
        self.assertIsNotNone(rec_next)
        self.assertRegex(rec_next, UTC_Z_RE)

        # Direct helper check
        dt = datetime(2026, 7, 1, 8, 5, 6, 789123, tzinfo=timezone(timedelta(hours=-4)))
        self.assertEqual(format_utc_iso(dt), "2026-07-01T12:05:06.789Z")

    def test_104_is_due_prevents_dst_fallback_double_fire_and_handles_spring_forward(self) -> None:
        tz = _US2026Eastern()
        cron_130 = parse_cron("30 1 * * *")

        # First 01:30 EDT on fall-back day (2026-11-01 05:30:10 UTC)
        first_130_utc = datetime(2026, 11, 1, 5, 30, 10, tzinfo=timezone.utc)
        self.assertTrue(is_due(cron_130, first_130_utc, None, tz=tz))

        # Same minute tick later (05:30:40 UTC) must not fire again
        same_min_utc = datetime(2026, 11, 1, 5, 30, 40, tzinfo=timezone.utc)
        self.assertFalse(is_due(cron_130, same_min_utc, first_130_utc, tz=tz))

        # Second 01:30 EST one hour later (2026-11-01 06:30:10 UTC) must NOT double-fire
        second_130_utc = datetime(2026, 11, 1, 6, 30, 10, tzinfo=timezone.utc)
        self.assertEqual(second_130_utc.astimezone(tz).hour, 1)
        self.assertEqual(second_130_utc.astimezone(tz).minute, 30)
        self.assertFalse(is_due(cron_130, second_130_utc, first_130_utc, tz=tz))

        # Next day 01:30 EST (2026-11-02 06:30:10 UTC) MUST fire
        next_day_130_utc = datetime(2026, 11, 2, 6, 30, 10, tzinfo=timezone.utc)
        self.assertTrue(is_due(cron_130, next_day_130_utc, first_130_utc, tz=tz))

        # Multi-minute cron during fall-back hour (0,30 1 * * *): after 01:30 EDT ran,
        # neither 01:00 EST nor 01:30 EST should double-fire.
        cron_half = parse_cron("0,30 1 * * *")
        second_100_utc = datetime(2026, 11, 1, 6, 0, 10, tzinfo=timezone.utc)
        self.assertFalse(is_due(cron_half, second_100_utc, first_130_utc, tz=tz))
        self.assertFalse(is_due(cron_half, second_130_utc, first_130_utc, tz=tz))

        # Spring forward on 2026-03-08: 02:30 does not exist; 01:59 EST -> 03:00 EDT
        cron_230 = parse_cron("30 2 * * *")
        cron_300 = parse_cron("0 3 * * *")
        before_jump = datetime(2026, 3, 8, 6, 59, 30, tzinfo=timezone.utc)  # 01:59 EST
        after_jump = datetime(2026, 3, 8, 7, 0, 30, tzinfo=timezone.utc)    # 03:00 EDT
        at_330 = datetime(2026, 3, 8, 7, 30, 30, tzinfo=timezone.utc)       # 03:30 EDT
        self.assertFalse(is_due(cron_230, before_jump, None, tz=tz))
        self.assertFalse(is_due(cron_230, after_jump, None, tz=tz))
        self.assertFalse(is_due(cron_230, at_330, None, tz=tz))
        self.assertTrue(is_due(cron_300, after_jump, None, tz=tz))
        # Next day 02:30 EDT fires normally
        next_day_230 = datetime(2026, 3, 9, 6, 30, 10, tzinfo=timezone.utc)
        self.assertTrue(is_due(cron_230, next_day_230, None, tz=tz))

    def test_107_delete_sessions_cleans_notes_and_questions(self) -> None:
        d = get_db()
        create_session({"id": "s-del-parent", "title": "Parent", "workspace": "/tmp", "executor": "host"})
        create_session({
            "id": "s-del-child",
            "title": "Child",
            "workspace": "/tmp",
            "executor": "host",
            "parent_id": "s-del-parent",
        })
        create_session({"id": "s-keep", "title": "Keep", "workspace": "/tmp", "executor": "host"})

        for sid in ("s-del-parent", "s-del-child", "s-keep"):
            d.execute("INSERT INTO notes (session_id, text) VALUES (?, ?)", (sid, f"note-{sid}"))
            d.execute(
                "INSERT INTO questions (id, session_id, person_key, channel_slug, channel_key, question) "
                "VALUES (?, ?, 'p1', 'tg', 'tg:1', ?)",
                (f"q-{sid}", sid, f"question-{sid}"),
            )

        deleted = delete_sessions(["s-del-parent"])
        self.assertCountEqual(deleted, ["s-del-parent", "s-del-child"])

        for sid in ("s-del-parent", "s-del-child"):
            self.assertEqual(
                d.execute("SELECT COUNT(*) FROM notes WHERE session_id = ?", (sid,)).fetchone()[0],
                0,
            )
            self.assertEqual(
                d.execute("SELECT COUNT(*) FROM questions WHERE session_id = ?", (sid,)).fetchone()[0],
                0,
            )

        # Unrelated session's notes and questions remain untouched
        self.assertEqual(
            d.execute("SELECT COUNT(*) FROM notes WHERE session_id = 's-keep'").fetchone()[0],
            1,
        )
        self.assertEqual(
            d.execute("SELECT COUNT(*) FROM questions WHERE session_id = 's-keep'").fetchone()[0],
            1,
        )


class RoutinesApiFixesTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = app_mod.build_app(web_dist=None)
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = cls._login()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    @classmethod
    def _login(cls) -> str:
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        body = json.dumps({"password": os.environ["PORTAL_PASSWORD"]})
        conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        cookie = resp.getheader("Set-Cookie") or ""
        conn.close()
        return cookie.split(";")[0]

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Cookie": self.cookie}
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else {}

    def test_97_patch_routine_slug_migrates_sessions(self) -> None:
        status, created = self._req(
            "POST",
            "/api/routines",
            {"name": "Daily Digest", "slug": "daily-digest-97", "schedule": "0 9 * * *", "instructions": "Hi"},
        )
        self.assertEqual(status, 200)
        rid = created["id"]

        # Create historical sessions under the original slug
        create_session({
            "id": "sess-97-a",
            "title": "Daily Digest",
            "workspace": "/tmp",
            "executor": "host",
            "kind": "routine",
            "routine_slug": "daily-digest-97",
        })
        create_session({
            "id": "sess-97-b",
            "title": "Daily Digest — 2",
            "workspace": "/tmp",
            "executor": "host",
            "kind": "routine",
            "routine_slug": "daily-digest-97",
        })

        # Rename slug via PATCH
        status, updated = self._req("PATCH", f"/api/routines/{rid}", {"slug": "morning-digest-97"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["slug"], "morning-digest-97")

        # Old slug has 0 sessions; new slug has both historical sessions
        self.assertEqual(len(list_routine_sessions("daily-digest-97")), 0)
        migrated = list_routine_sessions("morning-digest-97")
        self.assertCountEqual([s["id"] for s in migrated], ["sess-97-a", "sess-97-b"])

        # API endpoints see the migrated sessions too
        status, sess_res = self._req("GET", f"/api/routines/{rid}/sessions")
        self.assertEqual(status, 200)
        self.assertCountEqual([s["id"] for s in sess_res["sessions"]], ["sess-97-a", "sess-97-b"])

        status, del_res = self._req("DELETE", f"/api/routines/{rid}")
        self.assertEqual(status, 200)
        self.assertEqual(del_res["keptSessions"], 2)

    def test_103_api_normalizes_one_off_run_at_on_post_and_patch(self) -> None:
        status, created = self._req(
            "POST",
            "/api/routines",
            {
                "name": "One-off 103",
                "runAt": "2026-08-10T15:00:00+03:00",
                "instructions": "Run once",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(created["runAt"], "2026-08-10T12:00:00.000Z")
        self.assertEqual(created["nextRun"], "2026-08-10T12:00:00.000Z")
        self.assertRegex(created["runAt"], UTC_Z_RE)

        status, patched = self._req(
            "PATCH",
            f"/api/routines/{created['id']}",
            {"runAt": "2026-08-11T09:15:30.500-04:00"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(patched["runAt"], "2026-08-11T13:15:30.500Z")
        self.assertEqual(patched["nextRun"], "2026-08-11T13:15:30.500Z")


class DockerAndEnvConfigTestCase(unittest.TestCase):
    def _read(self, relpath: str) -> str:
        with open(os.path.join(REPO_ROOT, relpath), encoding="utf-8") as f:
            return f.read()

    def test_78_portainer_runner_image_parameterized(self) -> None:
        text = self._read("docker-compose.portainer.yml")
        occurrences = re.findall(
            r"^\s*image:\s*\$\{PYTHAGORAS_IMAGE:-ghcr\.io/fcstr/pythagoras:latest\}\s*$",
            text,
            flags=re.MULTILINE,
        )
        self.assertEqual(len(occurrences), 2, "Both pythagoras-runner and pythagoras must use ${PYTHAGORAS_IMAGE:-...}")

    def test_79_compose_does_not_bind_mount_dev_null_onto_certs(self) -> None:
        text = self._read("docker-compose.yml")
        self.assertNotIn("/dev/null:/certs", text)
        self.assertNotIn(":-/dev/null}:/certs", text)

    def test_105_dockerfile_port_aligned_with_compose(self) -> None:
        dockerfile = self._read("Dockerfile")
        self.assertIn("ENV PORT=4100", dockerfile)
        self.assertIn("EXPOSE 4100", dockerfile)
        self.assertNotIn("ENV PORT=3000", dockerfile)
        self.assertNotIn("EXPOSE 3000", dockerfile)

    def test_106_env_example_contains_compose_vars(self) -> None:
        env_text = self._read(".env.example")
        keys = {
            line.split("=", 1)[0].strip()
            for line in env_text.splitlines()
            if line.strip() and not line.strip().startswith("#") and "=" in line
        }
        required = {
            "PORT",
            "PORTAL_TLS_DIR",
            "PORTAL_TLS_CERT",
            "PORTAL_TLS_KEY",
            "LLAMA_DISK_CACHE_MODELS",
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "PI_THINKING_LEVEL",
            "GOOGLE_API_KEY",
        }
        self.assertTrue(required.issubset(keys), f"Missing keys in .env.example: {sorted(required - keys)}")


if __name__ == "__main__":
    unittest.main()
