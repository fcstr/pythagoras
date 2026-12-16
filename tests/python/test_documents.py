"""Unit and HTTP API tests for Workspace Documents, Revisions, Comment Threads,
Secret Scanning, Quoted Edits, and Internal Agent Tools (`doc_*`).
"""

from __future__ import annotations

import http.client
import json
import os
import threading
import unittest

from _test_env import ensure_test_env

ensure_test_env()

import pythagoras.app as app_mod  # noqa: E402
from pythagoras.api_agents import INTERNAL_TOKEN  # noqa: E402
from pythagoras.docs_store import DocError, apply_quoted_edits, detect_secret  # noqa: E402
from pythagoras.executors import _pi_args  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402


class DocumentsUnitTestCase(unittest.TestCase):
    def test_apply_quoted_edits_and_conflicts(self) -> None:
        md = "# Plan\n\nAlpha line.\nBeta line.\nGamma line.\n"
        res = apply_quoted_edits(
            md,
            [
                {"oldText": "Alpha line.", "newText": "Alpha updated."},
                {"oldText": "Gamma line.", "newText": "Gamma updated."},
            ],
        )
        self.assertIn("Alpha updated.", res)
        self.assertIn("Beta line.", res)
        self.assertIn("Gamma updated.", res)

        # Missing quote -> quote_not_found
        with self.assertRaises(DocError) as ctx:
            apply_quoted_edits(md, [{"oldText": "Not there", "newText": "X"}])
        self.assertEqual(ctx.exception.code, "quote_not_found")

        # Ambiguous quote -> quote_ambiguous
        with self.assertRaises(DocError) as ctx2:
            apply_quoted_edits("dup\ndup\n", [{"oldText": "dup", "newText": "x"}])
        self.assertEqual(ctx2.exception.code, "quote_ambiguous")

        # Overlapping edits -> edits_overlap
        with self.assertRaises(DocError) as ctx3:
            apply_quoted_edits(
                "abcdef",
                [
                    {"oldText": "abcd", "newText": "1"},
                    {"oldText": "cdef", "newText": "2"},
                ],
            )
        self.assertEqual(ctx3.exception.code, "edits_overlap")

    def test_secret_detection_and_executor_args(self) -> None:
        self.assertIsNone(detect_secret("Just regular markdown documentation."))
        self.assertIsNotNone(detect_secret("-----BEGIN RSA PRIVATE KEY-----\nabc"))
        self.assertIsNotNone(detect_secret("token: ghp_abcdefghijklmnopqrstuvwxyz123456"))

        args = _pi_args({"docsEnabled": True}, "/tmp/s-docs", host=True)
        self.assertTrue(any(a.endswith("docs.mjs") for a in args))
        tools_mod = set(args[args.index("--tools") + 1].split(","))
        self.assertTrue({"+doc_list", "+doc_read", "+doc_create", "+doc_edit", "+doc_comment"} <= tools_mod)


class DocumentsApiTestCase(unittest.TestCase):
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

    def _req(
        self,
        method: str,
        path: str,
        body: object = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if "X-Pythagoras-Internal" not in hdrs:
            hdrs["Cookie"] = self.cookie
            hdrs.setdefault("Origin", f"http://127.0.0.1:{self.port}")
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8", "replace")
        conn.close()
        return resp.status, (json.loads(text) if text else {})

    def test_full_document_lifecycle_revisions_threads_and_agent_tools(self) -> None:
        ws = os.path.join(app_mod.WORKSPACE_ROOT, "docs-proj")
        os.makedirs(ws, exist_ok=True)
        st, sess = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Docs Chat"})
        self.assertEqual(st, 200)
        sid = sess["id"]

        # Create document via browser API
        st, doc = self._req(
            "POST",
            "/api/docs",
            {"folder": ws, "title": "Design Spec", "markdown": "# Design Spec\n\nInitial draft.\n"},
        )
        self.assertEqual(st, 200)
        doc_id = doc["id"]
        self.assertEqual(doc["revision"], 1)
        self.assertTrue(os.path.isfile(os.path.join(ws, "documents", doc["filename"])))

        # Save revision 2
        st, doc2 = self._req(
            "PUT",
            f"/api/docs/{doc_id}",
            {"markdown": "# Design Spec\n\nSecond draft.\n", "base": 1},
        )
        self.assertEqual(st, 200)
        self.assertEqual(doc2["revision"], 2)

        # Optimistic concurrency rejects stale base revision 1 with 409
        st, _ = self._req(
            "PUT",
            f"/api/docs/{doc_id}",
            {"markdown": "# Stale\n", "base": 1},
        )
        self.assertEqual(st, 409)

        # Restore revision 1 -> creates revision 3
        st, doc3 = self._req("POST", f"/api/docs/{doc_id}/restore", {"revision": 1})
        self.assertEqual(st, 200)
        self.assertEqual(doc3["revision"], 3)
        self.assertIn("Initial draft.", doc3["markdown"])

        # Comment thread: create -> reply -> resolve -> reopen
        st, t1 = self._req(
            "POST",
            f"/api/docs/{doc_id}/threads",
            {"quote": "Initial draft.", "body": "Let's expand this section."},
        )
        self.assertEqual(st, 200)
        tid = t1["thread"]["id"]
        st, t2 = self._req(
            "POST",
            f"/api/docs/{doc_id}/threads/{tid}/comments",
            {"body": "Agreed, adding details."},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(t2["thread"]["comments"]), 2)
        st, t3 = self._req("POST", f"/api/docs/{doc_id}/threads/{tid}/resolve", {"body": "Done."})
        self.assertEqual(st, 200)
        self.assertTrue(t3["thread"]["resolved"])
        st, t4 = self._req("POST", f"/api/docs/{doc_id}/threads/{tid}/reopen")
        self.assertEqual(st, 200)
        self.assertFalse(t4["thread"]["resolved"])

        # Internal agent tools: list, read, secret rejection, quoted edit, comment reply
        ih = {"X-Pythagoras-Internal": INTERNAL_TOKEN}
        st, _ = self._req("POST", "/api/internal/docs", {"sessionId": sid, "action": "list"}, headers={"X-Pythagoras-Internal": "bad"})
        self.assertEqual(st, 403)

        st, listed = self._req("POST", "/api/internal/docs", {"sessionId": sid, "action": "list"}, headers=ih)
        self.assertEqual(st, 200)
        self.assertTrue(any(d["id"] == doc_id for d in listed["documents"]))

        # Agent create refuses secret leaks
        st, secret_err = self._req(
            "POST",
            "/api/internal/docs",
            {
                "sessionId": sid,
                "action": "create",
                "title": "Leaked",
                "markdown": "my key is AIzaSyD123456789012345678901234567890",
            },
            headers=ih,
        )
        self.assertEqual(st, 422)
        self.assertIn("secret", secret_err["error"])

        # Agent quoted edit on rev 3 -> rev 4
        st, edited = self._req(
            "POST",
            "/api/internal/docs",
            {
                "sessionId": sid,
                "action": "edit",
                "docId": doc_id,
                "baseRevision": 3,
                "edits": [{"oldText": "Initial draft.", "newText": "Expanded architecture section."}],
                "note": "Expanded draft",
            },
            headers=ih,
        )
        self.assertEqual(st, 200)
        self.assertEqual(edited["revision"], 4)
        self.assertIn("Expanded architecture section.", edited["markdown"])

        # Agent comment resolve
        st, cres = self._req(
            "POST",
            "/api/internal/docs",
            {
                "sessionId": sid,
                "action": "comment",
                "docId": doc_id,
                "op": "resolve",
                "threadId": tid,
                "body": "Expanded as requested.",
            },
            headers=ih,
        )
        self.assertEqual(st, 200)
        self.assertTrue(cres["thread"]["resolved"])

        # Rename & delete
        st, renamed = self._req("POST", f"/api/docs/{doc_id}/rename", {"title": "Final Spec"})
        self.assertEqual(st, 200)
        self.assertEqual(renamed["title"], "Final Spec")

        st, _ = self._req("DELETE", f"/api/docs/{doc_id}")
        self.assertEqual(st, 200)
        self.assertFalse(os.path.exists(os.path.join(ws, "documents", doc["filename"])))
        self._req("DELETE", f"/api/sessions/{sid}")


if __name__ == "__main__":
    unittest.main()
