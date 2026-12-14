"""Unit and HTTP API tests for shared Kanban task boards, agent tools, and swarm dispatch."""

from __future__ import annotations

import http.client
import json
import os
import threading
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.child_chats import create_child_chat  # noqa: E402
from pythagoras.db import delete_session, get_session  # noqa: E402
from pythagoras.executors import _pi_args, _pi_env  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.kanban import (  # noqa: E402
    KANBAN_TOOL_NAMES,
    subscribe_kanban,
    unsubscribe_kanban,
)
from pythagoras.session_manager import sessions  # noqa: E402
from pythagoras.subagents import subagents  # noqa: E402


class KanbanUnitTestCase(unittest.TestCase):
    def test_executor_args_and_env_for_kanban_extension(self) -> None:
        args = _pi_args({"kanbanEnabled": True}, "/tmp/s-kanban", host=True)
        self.assertTrue(any(a.endswith("kanban.mjs") for a in args))

        # Partial exclusion keeps kanban.mjs loaded and passes PYTHAGORAS_EXCLUDE_TOOLS.
        partial_opts = {"kanbanEnabled": True, "excludeTools": ["kanban_archive_card"]}
        args_partial = _pi_args(partial_opts, "/tmp/s-kanban-2", host=True)
        self.assertTrue(any(a.endswith("kanban.mjs") for a in args_partial))
        env_partial = _pi_env(partial_opts)
        self.assertEqual(env_partial.get("PYTHAGORAS_EXCLUDE_TOOLS"), "kanban_archive_card")

        # Excluding all 8 kanban tools skips loading kanban.mjs altogether.
        args_all_off = _pi_args(
            {"kanbanEnabled": True, "excludeTools": list(KANBAN_TOOL_NAMES)},
            "/tmp/s-kanban-3",
            host=True,
        )
        self.assertFalse(any(a.endswith("kanban.mjs") for a in args_all_off))

        # Heartbeat stays read-only and never loads kanban.mjs.
        args_hb = _pi_args({"kanbanEnabled": True, "sessionKind": "heartbeat"}, "/tmp/s-hb", host=True)
        self.assertFalse(any(a.endswith("kanban.mjs") for a in args_hb))


class KanbanApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.makedirs(app_mod.WORKSPACE_ROOT, exist_ok=True)
        cls.app = app_mod.build_app()
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = cls._login()

    @classmethod
    def _login(cls) -> str:
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        try:
            body = json.dumps({"password": os.environ.get("PORTAL_PASSWORD", "test-secret-pass")}).encode()
            conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            cookie = (resp.getheader("Set-Cookie") or "").split(";", 1)[0]
            resp.read()
            return cookie
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        headers: dict | None = None,
        *,
        authed: bool = True,
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            hdrs = dict(headers or {})
            if authed and self.cookie and "Cookie" not in hdrs:
                hdrs["Cookie"] = self.cookie
            payload = None
            if body is not None:
                payload = json.dumps(body).encode()
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdrs)
            res = conn.getresponse()
            raw = res.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                data = {"raw": raw}
            return res.status, data
        finally:
            conn.close()

    def _create_session(self, title: str = "Kanban Chat") -> dict:
        status, data = self._request("POST", "/api/sessions", {"title": title})
        self.assertEqual(status, 200, data)
        return data

    def test_board_columns_cards_lifecycle_and_live_notifications(self) -> None:
        events: list[dict] = []
        subscribe_kanban(events.append)
        try:
            # Create board with default columns
            st, created = self._request(
                "POST",
                "/api/kanban/boards",
                {"name": "Sprint Alpha", "description": "Core roadmap"},
            )
            self.assertEqual(st, 200, created)
            board = created["board"]
            bid = board["id"]
            self.assertTrue(bid.startswith("b-"))
            self.assertEqual([c["name"] for c in board["columns"]], ["To do", "In progress", "Done"])

            # Duplicate board name rejected (case-insensitive)
            st, _ = self._request("POST", "/api/kanban/boards", {"name": "sprint alpha"})
            self.assertEqual(st, 409)

            # Conditional version check
            st, same = self._request("GET", f"/api/kanban/boards/{bid}?version={board['version']}")
            self.assertEqual(st, 200)
            self.assertTrue(same.get("unchanged"))

            # Add Review column at index 2 (between In progress and Done)
            st, col_res = self._request(
                "POST",
                f"/api/kanban/boards/{bid}/columns",
                {"name": "Review", "position": 2},
            )
            self.assertEqual(st, 200, col_res)
            self.assertEqual(
                [c["name"] for c in col_res["board"]["columns"]],
                ["To do", "In progress", "Review", "Done"],
            )
            review_col_id = col_res["column"]["id"]
            todo_col_id = col_res["board"]["columns"][0]["id"]
            inprog_col_id = col_res["board"]["columns"][1]["id"]

            # Add cards and validate bad priority / due date
            st, _ = self._request(
                "POST",
                f"/api/kanban/boards/{bid}/cards",
                {"title": "Bad priority", "priority": "critical"},
            )
            self.assertEqual(st, 400)
            st, _ = self._request(
                "POST",
                f"/api/kanban/boards/{bid}/cards",
                {"title": "Bad due", "due": "2026-99-99"},
            )
            self.assertEqual(st, 400)

            st, c1_res = self._request(
                "POST",
                f"/api/kanban/boards/{bid}/cards",
                {
                    "title": "Build API",
                    "description": "Implement kanban endpoints",
                    "labels": ["backend", "swarm"],
                    "assignee": "Alice",
                    "priority": "high",
                    "due": "2026-12-31",
                },
            )
            self.assertEqual(st, 200, c1_res)
            c1 = c1_res["card"]
            self.assertTrue(c1["id"].startswith("c-"))
            self.assertEqual(c1["priority"], "high")
            self.assertEqual(c1["labels"], ["backend", "swarm"])

            st, c2_res = self._request(
                "POST",
                f"/api/kanban/boards/{bid}/cards",
                {"title": "Build UI", "column": todo_col_id},
            )
            self.assertEqual(st, 200, c2_res)
            c2 = c2_res["card"]

            # Reorder c2 above c1 in To do
            st, mv = self._request(
                "POST",
                f"/api/kanban/cards/{c2['id']}/move",
                {"column": todo_col_id, "position": 0, "note": "Prioritizing UI first"},
            )
            self.assertEqual(st, 200, mv)
            todo_cards = [c["id"] for c in mv["board"]["cards"] if c["column"] == todo_col_id and not c["archived"]]
            self.assertEqual(todo_cards, [c2["id"], c1["id"]])

            # Move c1 into Review, then attempt deleting Review without moveTo -> 409
            st, _ = self._request("POST", f"/api/kanban/cards/{c1['id']}/move", {"column": review_col_id})
            self.assertEqual(st, 200)
            st, _ = self._request("DELETE", f"/api/kanban/boards/{bid}/columns/{review_col_id}")
            self.assertEqual(st, 409)

            # Delete Review with moveTo -> In progress
            st, del_col = self._request(
                "DELETE",
                f"/api/kanban/boards/{bid}/columns/{review_col_id}",
                {"moveTo": inprog_col_id},
            )
            self.assertEqual(st, 200, del_col)
            moved_c1 = next(c for c in del_col["board"]["cards"] if c["id"] == c1["id"])
            self.assertEqual(moved_c1["column"], inprog_col_id)

            # Add note, archive (blocks move), restore, then permanently delete card
            st, note_res = self._request("POST", f"/api/kanban/cards/{c1['id']}/notes", {"note": "Tests green"})
            self.assertEqual(st, 200)
            self.assertEqual(note_res["card"]["activity"][-1]["note"], "Tests green")

            st, arch_res = self._request("PATCH", f"/api/kanban/cards/{c1['id']}", {"archived": True})
            self.assertEqual(st, 200)
            self.assertTrue(arch_res["card"]["archived"])

            st, _ = self._request("POST", f"/api/kanban/cards/{c1['id']}/move", {"column": todo_col_id})
            self.assertEqual(st, 409)

            st, rest_res = self._request("PATCH", f"/api/kanban/cards/{c1['id']}", {"archived": False})
            self.assertEqual(st, 200)
            self.assertFalse(rest_res["card"]["archived"])

            st, del_card = self._request("DELETE", f"/api/kanban/cards/{c1['id']}")
            self.assertEqual(st, 200)
            self.assertTrue(del_card["ok"])

            # Delete board
            st, del_board = self._request("DELETE", f"/api/kanban/boards/{bid}")
            self.assertEqual(st, 200)
            self.assertTrue(del_board["ok"])

            kinds = [e["kind"] for e in events if e.get("boardId") == bid]
            self.assertIn("board_created", kinds)
            self.assertIn("board_updated", kinds)
            self.assertIn("board_deleted", kinds)
        finally:
            unsubscribe_kanban(events.append)

    def test_internal_kanban_tools_and_parent_child_board_tracking(self) -> None:
        parent = self._create_session("Orchestrator Chat")
        child = create_child_chat(parent_id=parent["id"], title="Worker A")

        # Unauthorized call rejected (both browser route without cookie and internal route without token)
        st, _ = self._request("GET", "/api/kanban/boards", authed=False)
        self.assertEqual(st, 401)
        st, _ = self._request("POST", "/api/internal/kanban", {"sessionId": parent["id"], "tool": "kanban_boards"}, authed=False)
        self.assertEqual(st, 401)

        hdrs = {"X-Pythagoras-Internal": INTERNAL_TOKEN}

        # 1. Create board via agent tool
        st, res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": parent["id"],
                "tool": "kanban_create_board",
                "params": {"name": "Swarm Ops", "columns": ["Backlog", "In progress", "Done"]},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, res)
        bid = res["boardId"]
        self.assertEqual(res["details"]["did"], "created-board")

        # 2. Add column at 1-based position 3
        st, res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": parent["id"],
                "tool": "kanban_add_column",
                "params": {"board": "Swarm Ops", "name": "QA", "position": 3},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, res)
        self.assertIn("QA", res["text"])

        # 3. Child subagent adds a card and links its session
        st, add_res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": child["id"],
                "tool": "kanban_add_card",
                "params": {
                    "board": bid,
                    "title": "Audit auth middleware",
                    "priority": "urgent",
                    "labels": ["security"],
                    "assignee": "Worker A",
                    "linkSession": True,
                },
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, add_res)
        cid = add_res["details"]["card"]["id"]

        # 4. Child subagent moves card to In progress with note
        st, mv_res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": child["id"],
                "tool": "kanban_move_card",
                "params": {"card": cid, "column": "In progress", "note": "Starting audit"},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, mv_res)
        self.assertEqual(mv_res["details"]["did"], "moved-card")

        # 5. Update card with no-op fails cleanly, real update succeeds
        st, _ = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": child["id"],
                "tool": "kanban_update_card",
                "params": {"card": cid, "priority": "urgent"},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 400)

        st, upd_res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": child["id"],
                "tool": "kanban_update_card",
                "params": {"card": cid, "note": "Found zero issues"},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, upd_res)

        # 6. Read board filtered by priority & assignee
        st, read_res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": parent["id"],
                "tool": "kanban_board",
                "params": {"board": bid, "priority": "urgent", "assignee": "Worker A"},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, read_res)
        self.assertIn("Audit auth middleware", read_res["text"])
        self.assertIn("Found zero issues", read_res["text"])

        # 7. Parent chat's chatBoardId automatically tracks the board touched by its child subagent
        st, list_res = self._request("GET", f"/api/kanban/boards?sessionId={parent['id']}")
        self.assertEqual(st, 200)
        self.assertEqual(list_res["chatBoardId"], bid)

        # 8. Archive card via tool and check activity attribution
        st, arch_res = self._request(
            "POST",
            "/api/internal/kanban",
            {
                "sessionId": child["id"],
                "tool": "kanban_archive_card",
                "params": {"card": cid, "note": "All done"},
            },
            headers=hdrs,
        )
        self.assertEqual(st, 200, arch_res)

        st, full_board = self._request("GET", f"/api/kanban/boards/{bid}")
        self.assertEqual(st, 200)
        card = next(c for c in full_board["board"]["cards"] if c["id"] == cid)
        self.assertTrue(card["archived"])
        self.assertEqual(card["sessionId"], child["id"])
        self.assertEqual(card["activity"][0]["by"]["kind"], "agent")
        self.assertEqual(card["activity"][0]["by"]["chat"]["id"], child["id"])

        # Deleting the child session clears card.sessionId without losing the card
        delete_session(child["id"])
        st, after_del = self._request("GET", f"/api/kanban/boards/{bid}")
        self.assertEqual(st, 200)
        card_after = next(c for c in after_del["board"]["cards"] if c["id"] == cid)
        self.assertIsNone(card_after["sessionId"])

        self._request("DELETE", f"/api/kanban/boards/{bid}")

    def test_spawn_subagent_and_standalone_session_from_card(self) -> None:
        parent = self._create_session("Swarm Lead")
        st, created = self._request("POST", "/api/kanban/boards", {"name": "Dispatch Board"})
        self.assertEqual(st, 200, created)
        bid = created["board"]["id"]
        st, c_res = self._request(
            "POST",
            f"/api/kanban/boards/{bid}/cards",
            {"title": "Write integration tests", "description": "Cover edge cases"},
        )
        self.assertEqual(st, 200)
        cid = c_res["card"]["id"]

        # Spawn child subagent from card inside parent chat
        with mock.patch.object(
            subagents,
            "run_subagent",
            return_value={"id": "sub-mock-1", "title": "Write integration tests", "status": "queued"},
        ) as mock_run:
            st, sp = self._request(
                "POST",
                f"/api/kanban/cards/{cid}/spawn",
                {"sessionId": parent["id"], "mode": "code"},
            )
            self.assertEqual(st, 200, sp)
            self.assertEqual(sp["kind"], "subagent")
            self.assertEqual(sp["sessionId"], "sub-mock-1")
            self.assertEqual(sp["card"]["sessionId"], "sub-mock-1")
            # Auto-moved from To do -> In progress
            inprog_id = next(c["id"] for c in sp["board"]["columns"] if c["name"] == "In progress")
            self.assertEqual(sp["card"]["column"], inprog_id)
            mock_run.assert_called_once()
            self.assertIn(cid, mock_run.call_args.kwargs["task"])

        # Standalone spawn from /boards creates a fresh task chat and dispatches prompt
        st, c2_res = self._request(
            "POST",
            f"/api/kanban/boards/{bid}/cards",
            {"title": "Refactor CSS tokens"},
        )
        self.assertEqual(st, 200)
        c2id = c2_res["card"]["id"]

        with mock.patch.object(sessions, "prompt") as mock_prompt:
            st, sp2 = self._request(
                "POST",
                f"/api/kanban/cards/{c2id}/spawn",
                {"mode": "code"},
            )
            self.assertEqual(st, 200, sp2)
            self.assertEqual(sp2["kind"], "session")
            new_sid = sp2["sessionId"]
            self.assertIsNotNone(get_session(new_sid))
            self.assertEqual(sp2["card"]["sessionId"], new_sid)
            mock_prompt.assert_called_once()
            self.assertIn(c2id, mock_prompt.call_args.args[1])

        self._request("DELETE", f"/api/kanban/boards/{bid}")


if __name__ == "__main__":
    unittest.main()
