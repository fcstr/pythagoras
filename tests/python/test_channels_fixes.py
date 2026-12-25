"""Focused unit and integration tests for channel subsystem fixes (#65, #77, #84, #85, #98, #99, #100, #101, #102, #107, #108)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "tests" / "python") not in sys.path:
    sys.path.insert(0, str(_ROOT / "tests" / "python"))

from _test_env import ensure_test_env  # noqa: E402

ensure_test_env()

from pythagoras import channel_loader, channel_supervisor as cs_mod, db, questions  # noqa: E402
from pythagoras.agent import resolve_channel_session, scope_key  # noqa: E402
from pythagoras.api_channels import channels_routes  # noqa: E402
from pythagoras.channel_supervisor import ChannelSupervisor, _NodeChannelHandle  # noqa: E402
from pythagoras.httpd import App  # noqa: E402
from pythagoras.people import person_key, seen  # noqa: E402


def _make_channel(cid: str, slug: str, kind: str = "webhook", name: str = "Test") -> None:
    with db._db_lock:
        db.get_db().execute(
            "INSERT OR REPLACE INTO channels (id, slug, kind, name, enabled, config) VALUES (?, ?, ?, ?, 1, '{}')",
            (cid, slug, kind, name),
        )


def _run_node(script: str, timeout: int = 20) -> dict:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Node script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


class ChannelsFixesTestCase(unittest.TestCase):
    def setUp(self) -> None:
        db.get_db()
        with db._db_lock:
            d = db.get_db()
            for tbl in ("questions", "notes", "grants", "tool_rules", "audit", "events", "sessions", "channels", "people", "settings"):
                d.execute(f"DELETE FROM {tbl}")

    # ------------------------------------------------------------------
    # #65: ask_question wired via ask_primary + no double-scoping bug
    # ------------------------------------------------------------------
    def test_issue_65_ask_primary_round_trip_and_no_double_scoping(self) -> None:
        _make_channel("ch-tg", "telegram", kind="telegram", name="Telegram")
        # Create primary user and colleague
        primary = seen(person_key("telegram", "primary-1"), "Alice")
        colleague = seen(person_key("telegram", "colleague-1"), "Bob")
        with db._db_lock:
            db.get_db().execute("UPDATE people SET role = 'primary' WHERE key = ?", (primary["key"],))
            db.get_db().execute("UPDATE people SET role = 'colleague' WHERE key = ?", (colleague["key"],))
        db.set_default_report_to({"channel": "telegram", "target": "chat:999"})

        # Create colleague's channel session (channel_key is stored scoped as 'telegram:chat:123')
        colleague_sess, _ = resolve_channel_session(
            channel_slug="telegram",
            key="chat:123",
            title="Bob Chat",
            executor="host",
        )
        with db._db_lock:
            db.get_db().execute(
                "UPDATE sessions SET last_person_key = ? WHERE id = ?",
                (colleague["key"], colleague_sess["id"]),
            )

        sup = ChannelSupervisor()
        sent_messages: list[tuple[str, str, list | None]] = []
        sup._running["ch-tg"] = {
            "slug": "telegram",
            "state": "running",
            "stop_event": threading.Event(),
            "log": [],
            "send": lambda target, text, options=None: sent_messages.append((target, text, options)),
        }

        # 1. ask_question itself must normalize already-scoped channel_key
        q_direct = questions.ask_question(
            session_id=colleague_sess["id"],
            person_key=colleague["key"],
            person_name="Bob",
            channel_slug="telegram",
            channel_key="telegram:chat:123",
            question="Direct test",
        )
        self.assertEqual(q_direct["channel_key"], "chat:123")
        questions.record_answer(q_direct["id"], "done")

        # 2. Full round-trip via ask_primary -> primary replies `#id approve` -> grant + resume
        res = sup.ask_primary(
            colleague_sess["id"],
            "Bob wants to list files",
            action_tool="bash",
            action="ls -la",
        )
        q = res["question"]
        self.assertEqual(q["channel_key"], "chat:123")
        self.assertEqual(res["delivery"], "sent")
        self.assertEqual(len(sent_messages), 1)
        self.assertEqual(sent_messages[0][0], "chat:999")
        self.assertIn(f"#{q['id']} approve", sent_messages[0][1])

        resumed_calls: list[tuple] = []
        with mock.patch.object(sup, "_resume", side_effect=lambda *args: resumed_calls.append(args)):
            reply = sup._ask(
                "ch-tg",
                f"#{q['id']} approve",
                {"session": "chat:999", "from": {"id": "primary-1", "name": "Alice"}},
            )
            # Give daemon thread a brief moment
            deadline = time.monotonic() + 2.0
            while not resumed_calls and time.monotonic() < deadline:
                time.sleep(0.02)

        self.assertIn("Approved", reply)
        self.assertEqual(len(resumed_calls), 1)
        self.assertEqual(resumed_calls[0][0], colleague_sess["id"])
        self.assertTrue(resumed_calls[0][3])  # approves=True
        # Verify the answer was sent to unscoped target 'chat:123'
        self.assertEqual(sent_messages[1][0], "chat:123")
        # Verify question was marked answered and grant was created
        updated_q = questions.get_question(q["id"])
        self.assertIsNotNone(updated_q["answered_at"])
        grants = db._rows(db.get_db().execute("SELECT * FROM grants WHERE session_id = ?", (colleague_sess["id"],)))
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0]["subject"], "ls -la")

    # ------------------------------------------------------------------
    # #84: _db_lock wraps direct get_db() writes in channel_supervisor.py
    # ------------------------------------------------------------------
    def test_issue_84_db_lock_used_on_session_updates(self) -> None:
        _make_channel("ch-1", "demo", kind="webhook", name="Demo")
        primary = seen(person_key("demo", "p1"), "Alice")
        colleague = seen(person_key("demo", "c1"), "Bob")
        with db._db_lock:
            db.get_db().execute("UPDATE people SET role = 'primary' WHERE key = ?", (primary["key"],))
            db.get_db().execute("UPDATE people SET role = 'colleague' WHERE key = ?", (colleague["key"],))

        sup = ChannelSupervisor()
        lock_enters = 0
        real_lock = cs_mod._db_lock

        class CountingLock:
            def __enter__(self):
                nonlocal lock_enters
                lock_enters += 1
                return real_lock.__enter__()

            def __exit__(self, *exc):
                return real_lock.__exit__(*exc)

        with (
            mock.patch.object(cs_mod, "_db_lock", CountingLock()),
            mock.patch.object(cs_mod.sessions, "ask", return_value="ok"),
            mock.patch.object(cs_mod.sessions, "shutdown_session"),
            mock.patch.object(cs_mod.sessions, "set_speaker"),
        ):
            out = sup._ask("ch-1", "hello", {"session": "s1", "from": {"id": "c1", "name": "Bob"}})

        self.assertEqual(out, "ok")
        # Must have acquired _db_lock for channel lookup + role/last_person_key updates
        self.assertGreaterEqual(lock_enters, 2)
        sess = db.find_channel_session(scope_key("demo", "s1"))
        self.assertEqual(sess["last_person_key"], colleague["key"])

    # ------------------------------------------------------------------
    # #85: concurrent _pending_ui keyed by request.id per session
    # ------------------------------------------------------------------
    def test_issue_85_pending_ui_concurrent_and_targeted_cancel(self) -> None:
        _make_channel("ch-ui", "demo-ui", kind="webhook", name="DemoUI")
        sup = ChannelSupervisor()
        captured_on_ui = {}
        replies: list[str] = []

        def fake_ask(sid, prompt_text, on_reply=None, stream_text=False, on_ui=None):
            captured_on_ui["fn"] = on_ui
            captured_on_ui["sid"] = sid
            # Emit two concurrent UI requests for the same session
            on_ui({"id": "req-1", "method": "confirm", "title": "First?"})
            on_ui({"id": "req-2", "method": "confirm", "title": "Second?"})
            return "done"

        with mock.patch.object(cs_mod.sessions, "ask", side_effect=fake_ask):
            sup._ask("ch-ui", "run", {"session": "s-ui", "onReply": replies.append})

        sid = captured_on_ui["sid"]
        self.assertEqual(list(sup._pending_ui[sid].keys()), ["req-1", "req-2"])

        # Cancelling req-2 must NOT remove req-1
        captured_on_ui["fn"]({"id": "req-2", "cancelled": True})
        self.assertEqual(list(sup._pending_ui[sid].keys()), ["req-1"])
        self.assertIn("That question timed out.", replies)

        # Cancelling an unknown id must NOT remove req-1
        captured_on_ui["fn"]({"id": "req-unknown", "cancelled": True})
        self.assertEqual(list(sup._pending_ui[sid].keys()), ["req-1"])

        # User answering resolves req-1
        responded: list[tuple] = []
        with mock.patch.object(
            cs_mod.sessions,
            "respond_ui",
            side_effect=lambda s, rid, payload: (responded.append((s, rid, payload)), True)[1],
        ):
            res = sup._ask("ch-ui", "yes", {"session": "s-ui"})
        self.assertEqual(res, "")
        self.assertEqual(responded, [(sid, "req-1", {"confirmed": True, "value": True})])
        self.assertNotIn(sid, sup._pending_ui)

    # ------------------------------------------------------------------
    # #101: _stop_channel() and shutdown() clear _pending_ui entries
    # ------------------------------------------------------------------
    def test_issue_101_stop_channel_and_shutdown_clear_pending_ui(self) -> None:
        sup = ChannelSupervisor()
        sup._running["ch-a"] = {"slug": "a", "state": "running", "stop_event": threading.Event(), "log": []}
        sup._running["ch-b"] = {"slug": "b", "state": "running", "stop_event": threading.Event(), "log": []}
        sup._pending_ui["sess-1"] = {
            "r1": {"id": "r1", "method": "confirm", "options": None, "channel_id": "ch-a"},
            "r2": {"id": "r2", "method": "confirm", "options": None, "channel_id": "ch-b"},
        }
        sup._pending_ui["sess-2"] = {
            "r3": {"id": "r3", "method": "confirm", "options": None, "channel_id": "ch-a"},
        }

        cancelled: list[tuple[str, str]] = []
        with mock.patch.object(
            cs_mod.sessions,
            "respond_ui",
            side_effect=lambda sid, rid, payload: cancelled.append((sid, rid)),
        ):
            sup._stop_channel("ch-a")
            self.assertEqual(set(cancelled), {("sess-1", "r1"), ("sess-2", "r3")})
            self.assertNotIn("sess-2", sup._pending_ui)
            self.assertEqual(list(sup._pending_ui["sess-1"].keys()), ["r2"])

            sup.shutdown()
            self.assertEqual(sup._pending_ui, {})
            self.assertIn(("sess-1", "r2"), cancelled)

    # ------------------------------------------------------------------
    # #98: _NodeChannelHandle passes config via stdin, not process.argv
    # ------------------------------------------------------------------
    def test_issue_98_node_bridge_config_via_stdin_not_argv(self) -> None:
        secret_value = "super-secret-token-xyz-98765"
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, "channel.mjs")
            out_file = os.path.join(td, "seen.json")
            with open(entry, "w", encoding="utf8") as f:
                f.write(
                    f"""
import fs from "node:fs";
export async function start(ctx) {{
  fs.writeFileSync({json.dumps(out_file)}, JSON.stringify({{
    argv: process.argv,
    config: ctx.config,
  }}));
  return {{ stop() {{}} }};
}}
"""
                )
            handle = _NodeChannelHandle(
                entry,
                {"botToken": secret_value, "port": 1234},
                log_fn=lambda _t: None,
                ask_fn=lambda _t, _m: "",
            )
            try:
                with open(out_file, encoding="utf8") as f:
                    seen_data = json.load(f)
            finally:
                handle.stop()

        self.assertEqual(seen_data["config"]["botToken"], secret_value)
        joined_argv = " ".join(seen_data["argv"])
        self.assertNotIn(secret_value, joined_argv)

    # ------------------------------------------------------------------
    # #107: DELETE /api/channels/:id?sessions=delete cleans notes & questions
    # ------------------------------------------------------------------
    def test_issue_107_delete_channel_cleans_notes_and_questions(self) -> None:
        _make_channel("ch-del", "to-delete", kind="webhook", name="ToDelete")
        sess, _ = resolve_channel_session(channel_slug="to-delete", key="k1", title="K1", executor="host")
        db.add_note(sess["id"], "pending note", pending_delivery=True)
        questions.ask_question(
            session_id=sess["id"],
            person_key="to-delete:u1",
            person_name="Bob",
            channel_slug="to-delete",
            channel_key="k1",
            question="Can I run this?",
        )

        app = App()
        channels_routes(app)

        class FakeReq:
            def __init__(self):
                self.method = "DELETE"
                self.path = "/api/channels/ch-del"
                self.params = {}
                self.query = {"sessions": "delete"}
                self.json = None

        with mock.patch("pythagoras.api_channels._sync_async"):
            result = app.dispatch(FakeReq())

        self.assertTrue(result["ok"])
        self.assertEqual(result["deleted"], 1)
        d = db.get_db()
        self.assertEqual(d.execute("SELECT COUNT(*) FROM sessions WHERE channel_slug = 'to-delete'").fetchone()[0], 0)
        self.assertEqual(d.execute("SELECT COUNT(*) FROM notes WHERE session_id = ?", (sess["id"],)).fetchone()[0], 0)
        self.assertEqual(d.execute("SELECT COUNT(*) FROM questions WHERE session_id = ?", (sess["id"],)).fetchone()[0], 0)
        self.assertEqual(d.execute("SELECT COUNT(*) FROM channels WHERE id = 'ch-del'").fetchone()[0], 0)

    # ------------------------------------------------------------------
    # #108: remove_channel_package checks npm remove return code
    # ------------------------------------------------------------------
    def test_issue_108_remove_channel_package_checks_npm_returncode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg_json = os.path.join(td, "package.json")
            pkg_dir = os.path.join(td, "node_modules", "pythagoras-channel-foo")
            os.makedirs(pkg_dir, exist_ok=True)
            with open(pkg_json, "w", encoding="utf8") as f:
                json.dump({"name": "pythagoras-channels", "dependencies": {"pythagoras-channel-foo": "1.0.0"}}, f)

            failed = subprocess.CompletedProcess(
                args=["npm", "remove", "pythagoras-channel-foo"],
                returncode=1,
                stdout="",
                stderr="npm ERR! permission denied",
            )
            with (
                mock.patch.object(channel_loader, "channels_dir", return_value=td),
                mock.patch.object(channel_loader.subprocess, "run", return_value=failed),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    channel_loader.remove_channel_package("pythagoras-channel-foo")
                self.assertIn("permission denied", str(ctx.exception))
                # node_modules/<pkg> must NOT be blindly deleted when npm remove failed
                self.assertTrue(os.path.isdir(pkg_dir))

    # ------------------------------------------------------------------
    # #77 & #102: Telegram callback_query allowedChatIds + monotonic prompt keys
    # ------------------------------------------------------------------
    def test_issues_77_and_102_telegram_callbacks_and_prompt_keys(self) -> None:
        script = r"""
import { start } from "./channels/telegram/index.js";

const sentCallbacks = [];
const sentMessages = [];
const editedMessages = [];
const askCalls = [];
const logs = [];
let updateBatches = [];
let batchIdx = 0;

globalThis.fetch = async (url, opts) => {
  const method = url.split("/").pop();
  const body = JSON.parse(opts.body || "{}");
  if (method === "getMe") {
    return { json: async () => ({ ok: true, result: { username: "testbot" } }) };
  }
  if (method === "getUpdates") {
    if (batchIdx < updateBatches.length) {
      const batch = updateBatches[batchIdx++];
      return { json: async () => ({ ok: true, result: batch }) };
    }
    await new Promise((r) => setTimeout(r, 30));
    return { json: async () => ({ ok: true, result: [] }) };
  }
  if (method === "sendMessage") {
    sentMessages.push(body);
    return { json: async () => ({ ok: true, result: { message_id: 100 + sentMessages.length } }) };
  }
  if (method === "answerCallbackQuery") {
    sentCallbacks.push(body);
    return { json: async () => ({ ok: true, result: true }) };
  }
  if (method === "editMessageText" || method === "editMessageReplyMarkup") {
    editedMessages.push({ method, body });
    return { json: async () => ({ ok: true, result: true }) };
  }
  return { json: async () => ({ ok: true, result: true }) };
};

const ac = new AbortController();
const handle = await start({
  config: { botToken: "tok", allowedChatIds: "111" },
  signal: ac.signal,
  log: (m) => logs.push(m),
  ask: async (text, meta) => {
    askCalls.push({ text, session: meta.session });
    return "";
  },
});

// #102: two requests with identical last 16 chars AND colons in request.id
const p1 = handle.prompt("chat:111", {
  id: "prefix-a:same-suffix-12345678",
  method: "select",
  question: "Pick A",
  options: ["Alpha", "Beta"],
});
const p2 = handle.prompt("chat:111", {
  id: "prefix-b:same-suffix-12345678",
  method: "select",
  question: "Pick B",
  options: ["One", "Two"],
});

await new Promise((r) => setTimeout(r, 40));

const cb1 = sentMessages[0].reply_markup.inline_keyboard[0][0].callback_data;
const cb2 = sentMessages[1].reply_markup.inline_keyboard[1][0].callback_data;

// Queue callback_queries:
// 1. Missing q.message (must not crash)
// 2. Unauthorized chat 999 trying say: and prompt callback (must be ignored)
// 3. Authorized chat 111 answering both prompts + say:
updateBatches.push([
  { update_id: 1, callback_query: { id: "q-no-msg", data: "say:hi", from: { id: 1 } } },
  { update_id: 2, callback_query: { id: "q-unauth-say", data: "say:evil", from: { id: 9 }, message: { chat: { id: 999 }, message_id: 1 } } },
  { update_id: 3, callback_query: { id: "q-unauth-prompt", data: cb1, from: { id: 9 }, message: { chat: { id: 999 }, message_id: 2 } } },
  { update_id: 4, callback_query: { id: "q-ok-1", data: cb1, from: { id: 1 }, message: { chat: { id: 111 }, message_id: 3 } } },
  { update_id: 5, callback_query: { id: "q-ok-2", data: cb2, from: { id: 1 }, message: { chat: { id: 111 }, message_id: 4 } } },
  { update_id: 6, callback_query: { id: "q-ok-say", data: "say:good", from: { id: 1 }, message: { chat: { id: 111 }, message_id: 5 } } },
]);

const [r1, r2] = await Promise.all([p1, p2]);
await new Promise((r) => setTimeout(r, 80));
ac.abort();
await handle.stop();

console.log(JSON.stringify({ cb1, cb2, r1, r2, askCalls, logs }));
"""
        data = _run_node(script)
        self.assertNotEqual(data["cb1"].split(":")[0], data["cb2"].split(":")[0])
        self.assertEqual(data["cb1"], "p1:0")
        self.assertEqual(data["cb2"], "p2:1")
        self.assertEqual(data["r1"], {"value": "Alpha"})
        self.assertEqual(data["r2"], {"value": "Two"})
        # Only authorized say:good reached ctx.ask; say:evil from chat 999 was blocked
        self.assertEqual(data["askCalls"], [{"text": "good", "session": "chat:111"}])
        self.assertTrue(any("999" in lg for lg in data["logs"]))

    # ------------------------------------------------------------------
    # #99 & #100: Webhook stop() closes keep-alive, 413/401/405 clean handling
    # ------------------------------------------------------------------
    def test_issues_99_and_100_webhook_shutdown_and_http_limits(self) -> None:
        script = r"""
import http from "node:http";
import net from "node:net";
import { start } from "./channels/webhook/index.js";

const ac = new AbortController();
// Pick an ephemeral free port first
const tmp = net.createServer();
await new Promise((r) => tmp.listen(0, "127.0.0.1", r));
const port = tmp.address().port;
await new Promise((r) => tmp.close(r));

const handle = await start({
  config: { secret: "s3cr3t", port },
  signal: ac.signal,
  log: () => {},
  ask: async (msg) => `echo:${msg}`,
});

function reqRaw({ method, headers = {}, body = null }) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, method, path: "/", headers }, (res) => {
      let buf = "";
      res.on("data", (c) => (buf += c));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: buf }));
    });
    req.on("error", reject);
    if (body) req.write(body);
    req.end();
  });
}

const r405 = await reqRaw({ method: "GET" });
const r401 = await reqRaw({ method: "POST", headers: { "x-portal-secret": "wrong" }, body: '{"message":"hi"}' });
const bigBody = JSON.stringify({ message: "x".repeat(1_050_000) });
const r413 = await reqRaw({
  method: "POST",
  headers: { "x-portal-secret": "s3cr3t", "content-type": "application/json" },
  body: bigBody,
});

// #99: Open an idle keep-alive connection, then verify stop() resolves quickly
const agent = new http.Agent({ keepAlive: true });
const r200 = await new Promise((resolve, reject) => {
  const req = http.request(
    { host: "127.0.0.1", port, method: "POST", path: "/", agent, headers: { "x-portal-secret": "s3cr3t" } },
    (res) => {
      let buf = "";
      res.on("data", (c) => (buf += c));
      res.on("end", () => resolve({ status: res.statusCode, body: buf }));
    }
  );
  req.on("error", reject);
  req.end(JSON.stringify({ message: "hello" }));
});

const t0 = Date.now();
await handle.stop();
const stopMs = Date.now() - t0;
agent.destroy();

console.log(JSON.stringify({
  r405: { status: r405.status, conn: r405.headers.connection },
  r401: { status: r401.status, conn: r401.headers.connection },
  r413: { status: r413.status, conn: r413.headers.connection },
  r200,
  stopMs,
}));
"""
        data = _run_node(script)
        self.assertEqual(data["r405"], {"status": 405, "conn": "close"})
        self.assertEqual(data["r401"], {"status": 401, "conn": "close"})
        self.assertEqual(data["r413"], {"status": 413, "conn": "close"})
        self.assertEqual(data["r200"]["status"], 200)
        self.assertEqual(json.loads(data["r200"]["body"]), {"reply": "echo:hello"})
        # Should resolve well under the 3s supervisor timeout (typically < 100ms via closeIdleConnections)
        self.assertLess(data["stopMs"], 2000)


if __name__ == "__main__":
    unittest.main()
