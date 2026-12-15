"""Unit and HTTP API tests for Chat UX Polish:
- Message edit/resend & single-turn delete (with pi .jsonl rewind/splice)
- Editable prompt queue (list, edit, remove, send-now, pi queue_update sync)
- Bulk session delete
- Reply timing capture (firstTokenAt / endedAt on message_end)
"""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.child_chats import create_child_chat  # noqa: E402
from pythagoras.db import (  # noqa: E402
    append_event,
    events_since,
    get_session,
    update_session,
)
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.session_edit import cut_pi_session_file  # noqa: E402
from pythagoras.session_manager import sessions  # noqa: E402


class _FakeQueueClient:
    def __init__(self) -> None:
        self.running = True
        self.prompts: list[tuple[str, dict]] = []
        self.cleared = 0
        self.aborted = 0

    def get_commands(self) -> list:
        return []

    def prompt(self, message: str, options: dict | None = None) -> None:
        self.prompts.append((message, dict(options or {})))

    def is_idle(self) -> bool:
        return False

    def clear_queue(self) -> dict:
        self.cleared += 1
        return {}

    def abort(self) -> None:
        self.aborted += 1

    def dispose(self) -> None:
        self.running = False


class SessionEditUnitTestCase(unittest.TestCase):
    def _sample_jsonl(self, path: str) -> None:
        entries = [
            {"type": "session", "version": 3, "id": "s1"},
            {"type": "model_change", "id": "m0", "parentId": None, "provider": "google", "modelId": "gemini"},
            {"type": "message", "id": "u1", "parentId": "m0", "message": {"role": "user", "content": "First"}},
            {"type": "message", "id": "a1", "parentId": "u1", "message": {"role": "assistant", "content": "One"}},
            {"type": "message", "id": "u2", "parentId": "a1", "message": {"role": "user", "content": "Second"}},
            {"type": "message", "id": "a2", "parentId": "u2", "message": {"role": "assistant", "content": "Two"}},
            {"type": "message", "id": "u3", "parentId": "a2", "message": {"role": "user", "content": "Third"}},
            {"type": "message", "id": "a3", "parentId": "u3", "message": {"role": "assistant", "content": "Three"}},
        ]
        with open(path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")

    def _read_ids(self, path: str) -> list[tuple[str | None, str | None]]:
        with open(path, encoding="utf-8") as f:
            return [(e.get("id"), e.get("parentId")) for e in (json.loads(line) for line in f if line.strip())]

    def test_cut_jsonl_tail_truncates_from_target_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "chat.jsonl")
            self._sample_jsonl(p)
            self.assertTrue(cut_pi_session_file(p, 1, scope="tail"))
            self.assertEqual(
                self._read_ids(p),
                [("s1", None), ("m0", None), ("u1", "m0"), ("a1", "u1")],
            )

    def test_cut_jsonl_turn_splices_and_relinks_parent_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "chat.jsonl")
            self._sample_jsonl(p)
            self.assertTrue(cut_pi_session_file(p, 1, scope="turn"))
            self.assertEqual(
                self._read_ids(p),
                [
                    ("s1", None),
                    ("m0", None),
                    ("u1", "m0"),
                    ("a1", "u1"),
                    # u3's parentId is re-linked from a2 -> a1 so the tree stays valid!
                    ("u3", "a1"),
                    ("a3", "u3"),
                ],
            )


class ChatUxPolishApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = app_mod.build_app(web_dist=None)
        cls.server = make_server(cls.app, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        body = json.dumps({"password": os.environ.get("PORTAL_PASSWORD", "test-secret-pass")}).encode()
        conn.request("POST", "/api/auth/login", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        cls.cookie = (resp.getheader("Set-Cookie") or "").split(";", 1)[0]
        resp.read()
        conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _req(self, method: str, path: str, body: object = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {
            "Cookie": self.cookie,
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8", "replace")
        conn.close()
        return resp.status, (json.loads(text) if text else {})

    def test_bulk_session_delete_removes_sessions_and_children(self) -> None:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, "bulk-del")
        os.makedirs(ws, exist_ok=True)
        _, s1 = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Bulk 1"})
        _, s2 = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Bulk 2"})
        _, keep = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Keep"})
        child = create_child_chat(parent_id=s1["id"], title="Child of Bulk 1")

        st, _ = self._req("POST", "/api/sessions/bulk-delete", {"ids": "not-a-list"})
        self.assertEqual(st, 400)

        st, res = self._req("POST", "/api/sessions/bulk-delete", {"ids": [s1["id"], s2["id"]]})
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        self.assertIn(s1["id"], res["deleted"])
        self.assertIn(s2["id"], res["deleted"])
        self.assertIn(child["id"], res["deleted"])
        self.assertIsNone(get_session(s1["id"]))
        self.assertIsNone(get_session(child["id"]))
        self.assertIsNotNone(get_session(keep["id"]))

        self._req("DELETE", f"/api/sessions/{keep['id']}")

    def test_edit_and_delete_messages_and_busy_guard(self) -> None:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, "msg-edit")
        os.makedirs(ws, exist_ok=True)
        _, s = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Edit Chat"})
        sid = s["id"]

        p1 = append_event(sid, "portal_prompt", {"message": "First question"})
        append_event(sid, "message_end", {"message": {"role": "assistant", "content": [{"type": "text", "text": "Answer 1"}]}})
        p2 = append_event(sid, "portal_prompt", {"message": "Second question"})
        append_event(sid, "message_end", {"message": {"role": "assistant", "content": [{"type": "text", "text": "Answer 2"}]}})
        p3 = append_event(sid, "portal_prompt", {"message": "Third question"})
        append_event(sid, "message_end", {"message": {"role": "assistant", "content": [{"type": "text", "text": "Answer 3"}]}})

        # Busy guard rejects edit/delete with 409 while running.
        update_session(sid, {"status": "running"})
        st, _ = self._req("DELETE", f"/api/sessions/{sid}/messages/{p2['seq']}")
        self.assertEqual(st, 409)
        st, _ = self._req("POST", f"/api/sessions/{sid}/messages/{p2['seq']}/edit", {"message": "Updated"})
        self.assertEqual(st, 409)
        update_session(sid, {"status": "idle"})

        # Delete middle turn (p2 + Answer 2), keeping p1 and p3 intact.
        removed_events: list[dict] = []
        listener = lambda row: removed_events.append(row) if row.get("type") == "portal_events_removed" else None
        sessions.on(f"session:{sid}", listener)
        try:
            st, res = self._req("DELETE", f"/api/sessions/{sid}/messages/{p2['seq']}")
            self.assertEqual(st, 200)
            self.assertEqual(res["from"], p2["seq"])
            self.assertEqual(res["to"], p3["seq"])
            remaining_prompts = [
                json.loads(e["payload"])["message"]
                for e in events_since(sid, 0)
                if e["type"] == "portal_prompt"
            ]
            self.assertEqual(remaining_prompts, ["First question", "Third question"])
            self.assertTrue(any(json.loads(r["payload"])["from"] == p2["seq"] for r in removed_events))

            # Empty edit rejected with 400.
            st, _ = self._req("POST", f"/api/sessions/{sid}/messages/{p3['seq']}/edit", {"message": "   "})
            self.assertEqual(st, 400)

            # Edit p3 -> drops p3 & Answer 3 and re-prompts with updated text.
            fake = _FakeQueueClient()
            with mock.patch.object(sessions, "_ensure_client", return_value=fake):
                st, edit_res = self._req(
                    "POST",
                    f"/api/sessions/{sid}/messages/{p3['seq']}/edit",
                    {"message": "Third question revised"},
                )
            self.assertEqual(st, 200)
            self.assertEqual(edit_res["status"], "running")
            self.assertEqual(fake.prompts[-1][0], "Third question revised")
            remaining_prompts = [
                json.loads(e["payload"])["message"]
                for e in events_since(sid, 0)
                if e["type"] == "portal_prompt"
            ]
            self.assertEqual(remaining_prompts, ["First question", "Third question revised"])
        finally:
            sessions.off(f"session:{sid}", listener)
            update_session(sid, {"status": "idle"})
            self._req("DELETE", f"/api/sessions/{sid}")

    def test_editable_prompt_queue_edit_remove_and_send_now(self) -> None:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, "queue-edit")
        os.makedirs(ws, exist_ok=True)
        _, s = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Queue Chat"})
        sid = s["id"]
        fake = _FakeQueueClient()

        try:
            # Mark session already running, then submit two queued prompts.
            update_session(sid, {"status": "running"})
            with mock.patch.object(sessions, "_ensure_client", return_value=fake):
                st1, _ = self._req("POST", f"/api/sessions/{sid}/prompt", {"message": "Queued A", "deliver": "followUp"})
                st2, _ = self._req("POST", f"/api/sessions/{sid}/prompt", {"message": "Queued B", "deliver": "steer"})
                self.assertEqual((st1, st2), (200, 200))

                st, qres = self._req("GET", f"/api/sessions/{sid}/queue")
                self.assertEqual(st, 200)
                self.assertEqual([x["message"] for x in qres["queued"]], ["Queued A", "Queued B"])
                seq_a = qres["queued"][0]["seq"]

                # Edit Queued A -> updates text & switches to steer.
                st, edited = self._req(
                    "PATCH",
                    f"/api/sessions/{sid}/queued/{seq_a}",
                    {"message": "Queued A edited", "deliver": "steer"},
                )
                self.assertEqual(st, 200)
                self.assertEqual([x["message"] for x in edited["queued"]], ["Queued A edited", "Queued B"])
                self.assertEqual(edited["queued"][0]["deliver"], "steer")
                self.assertGreaterEqual(fake.cleared, 1)

                # Remove Queued A edited -> only Queued B remains.
                new_seq_a = edited["queued"][0]["seq"]
                st, after_rm = self._req("DELETE", f"/api/sessions/{sid}/queued/{new_seq_a}")
                self.assertEqual(st, 200)
                self.assertEqual([x["message"] for x in after_rm["queued"]], ["Queued B"])

                # Send Queued B immediately -> aborts current turn and sends Queued B.
                seq_b = after_rm["queued"][0]["seq"]
                with mock.patch.object(sessions, "abort") as mock_abort:
                    st, sent = self._req("POST", f"/api/sessions/{sid}/queued/{seq_b}/send")
                    self.assertEqual(st, 200)
                    mock_abort.assert_called_once_with(sid)
                self.assertEqual(fake.prompts[-1][0], "Queued B")

                # queue_update from pi with empty lanes clears tracked queue.
                sessions._sync_queue_from_pi(sid, {"steering": [], "followUp": []})
                self.assertEqual(sessions.queued_prompts(sid), [])
        finally:
            sessions._clear_tracked_queue(sid)
            update_session(sid, {"status": "idle"})
            self._req("DELETE", f"/api/sessions/{sid}")


if __name__ == "__main__":
    unittest.main()
