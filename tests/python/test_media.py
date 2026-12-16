"""Unit and HTTP API tests for Media Studio, Image/Video Generation & Editing,
Magic-Byte Sniffing, Byte-Range Serving, and Internal Agent Media Tools.
"""

from __future__ import annotations

import base64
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
from pythagoras.executors import _pi_args  # noqa: E402
from pythagoras.httpd import make_server  # noqa: E402
from pythagoras.media import (  # noqa: E402
    MediaError,
    _append_sd_cpp_args,
    parse_size,
    save_media_config,
    sniff_media,
)

# Minimal valid 1x1 PNG bytes and minimal MP4 ftyp header bytes for tests.
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02"
    b"\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)
TINY_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08free"


class MediaUnitTestCase(unittest.TestCase):
    def test_sniff_media_and_size_validation(self) -> None:
        self.assertEqual(sniff_media(TINY_PNG), {"kind": "image", "mime": "image/png", "ext": "png"})
        self.assertEqual(sniff_media(TINY_MP4), {"kind": "video", "mime": "video/mp4", "ext": "mp4"})
        self.assertIsNone(sniff_media(b"<html><script>alert(1)</script></html>"))

        self.assertEqual(parse_size("1024x768"), "1024x768")
        with self.assertRaises(MediaError):
            parse_size("not-a-size")
        with self.assertRaises(MediaError):
            parse_size("16x16")

        extra = _append_sd_cpp_args("a cat", negative_prompt="blurry", seed=42, steps=20, strength=0.6)
        self.assertIn("<sd_cpp_extra_args>", extra)
        self.assertIn('"seed":42', extra)
        self.assertIn('"sample_steps":20', extra)

        args = _pi_args({"mediaEnabled": True}, "/tmp/s-media", host=True)
        self.assertTrue(any(a.endswith("media.mjs") for a in args))
        mods = set(args[args.index("--tools") + 1].split(","))
        self.assertTrue({"+generate_image", "+edit_image", "+generate_video", "+show_image", "+show_video"} <= mods)


class MediaApiTestCase(unittest.TestCase):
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
    ) -> tuple[int, dict[str, str], bytes]:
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
        data = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, resp_hdrs, data

    def test_config_upload_generate_edit_video_range_and_agent_tools(self) -> None:
        try:
            # Configure image + video endpoints; verify API keys are redacted on read.
            st, _, raw = self._req(
                "PUT",
                "/api/media/config",
                {
                    "image": {
                        "enabled": True,
                        "baseUrl": "http://127.0.0.1:9991",
                        "apiKey": "secret-img-key",
                        "model": "flux-dev",
                        "sdCppExtra": True,
                    },
                    "video": {
                        "enabled": True,
                        "baseUrl": "http://127.0.0.1:9992",
                        "apiKey": "secret-vid-key",
                        "model": "wan2.1",
                    },
                },
            )
            self.assertEqual(st, 200)
            cfg = json.loads(raw.decode())
            self.assertTrue(cfg["imageReady"])
            self.assertTrue(cfg["videoReady"])
            self.assertTrue(cfg["image"]["hasApiKey"])
            self.assertNotIn("apiKey", cfg["image"])

            # Upload image to gallery (and reject non-media payload).
            st_bad, _, _ = self._req(
                "POST",
                "/api/media/images/upload",
                {"dataUrl": "data:text/html;base64," + base64.b64encode(b"<html>bad</html>").decode()},
            )
            self.assertEqual(st_bad, 400)

            b64_png = base64.b64encode(TINY_PNG).decode()
            st, _, raw = self._req(
                "POST",
                "/api/media/images/upload",
                {"dataUrl": f"data:image/png;base64,{b64_png}", "filename": "ref.png"},
            )
            self.assertEqual(st, 200)
            uploaded = json.loads(raw.decode())["item"]

            # Sync image generation, image edit, and video generation via mocked upstream callers.
            with mock.patch(
                "pythagoras.api_media.call_image_generate",
                return_value=([TINY_PNG], {"model": "flux-dev", "size": "1024x1024"}),
            ):
                st, _, raw = self._req(
                    "POST",
                    "/api/media/images/generate",
                    {"prompt": "A sunny mountain lake", "sync": True},
                )
            self.assertEqual(st, 200)
            gen_img = json.loads(raw.decode())["items"][0]

            with mock.patch(
                "pythagoras.api_media.call_image_edit",
                return_value=([TINY_PNG], {"model": "flux-dev", "size": "1024x1024"}),
            ):
                st, _, raw = self._req(
                    "POST",
                    "/api/media/images/edit",
                    {"prompt": "Make it sunset", "sourceIds": [uploaded["id"]], "sync": True},
                )
            self.assertEqual(st, 200)
            edited_img = json.loads(raw.decode())["items"][0]

            with mock.patch(
                "pythagoras.api_media.call_video_generate",
                return_value=(TINY_MP4, {"model": "wan2.1", "size": "832x480", "frames": 49, "fps": 16}),
            ):
                st, _, raw = self._req(
                    "POST",
                    "/api/media/videos/generate",
                    {"prompt": "Gentle waves", "sourceId": gen_img["id"], "sync": True},
                )
            self.assertEqual(st, 200)
            gen_vid = json.loads(raw.decode())["items"][0]

            # Byte-range serving on generated video file (206 Partial Content).
            st, hdrs, part = self._req("GET", f"/api/media/{gen_vid['id']}/file", headers={"Range": "bytes=0-11"})
            self.assertEqual(st, 206)
            self.assertEqual(part, TINY_MP4[:12])
            self.assertIn("bytes 0-11/", hdrs.get("content-range", ""))

            # Internal agent tools: generate_image, show_image, and workspace media serving.
            ws = os.path.join(app_mod.WORKSPACE_ROOT, "media-chat")
            os.makedirs(ws, exist_ok=True)
            _, _, sraw = self._req("POST", "/api/sessions", {"workspace": ws, "title": "Media Chat"})
            sid = json.loads(sraw.decode())["id"]
            ih = {"X-Pythagoras-Internal": INTERNAL_TOKEN}

            with mock.patch(
                "pythagoras.api_media.call_image_generate",
                return_value=([TINY_PNG], {"model": "flux-dev", "size": "1024x1024"}),
            ):
                st, _, raw = self._req(
                    "POST",
                    "/api/internal/media",
                    {"sessionId": sid, "action": "generate_image", "prompt": "Robot mascot", "title": "Mascot"},
                    headers=ih,
                )
            self.assertEqual(st, 200)
            chat_img = json.loads(raw.decode())["media"]
            self.assertTrue(chat_img["relPath"].startswith("generated/"))

            st, _, raw = self._req(
                "POST",
                "/api/internal/media",
                {"sessionId": sid, "action": "show_image", "path": chat_img["relPath"], "title": "Shown"},
                headers=ih,
            )
            self.assertEqual(st, 200)
            shown = json.loads(raw.decode())["media"]
            st_file, _, file_bytes = self._req("GET", shown["url"])
            self.assertEqual(st_file, 200)
            self.assertEqual(file_bytes, TINY_PNG)

            # Cleanup items and session
            for item_id in (uploaded["id"], gen_img["id"], edited_img["id"], gen_vid["id"], chat_img["id"]):
                st_del, _, _ = self._req("DELETE", f"/api/media/{item_id}")
                self.assertEqual(st_del, 200)
            self._req("DELETE", f"/api/sessions/{sid}")
        finally:
            save_media_config({"image": {"enabled": False, "baseUrl": "", "apiKey": ""}, "video": {"enabled": False, "baseUrl": "", "apiKey": ""}})

    def test_session_media_upload_and_prompt_with_attachments(self) -> None:
        ws1 = os.path.join(app_mod.WORKSPACE_ROOT, "attach-chat-1")
        ws2 = os.path.join(app_mod.WORKSPACE_ROOT, "attach-chat-2")
        os.makedirs(ws1, exist_ok=True)
        os.makedirs(ws2, exist_ok=True)
        _, _, s1_raw = self._req("POST", "/api/sessions", {"workspace": ws1})
        sid1 = json.loads(s1_raw.decode())["id"]
        _, _, s2_raw = self._req("POST", "/api/sessions", {"workspace": ws2, "title": "Other"})
        sid2 = json.loads(s2_raw.decode())["id"]

        created_ids: list[str] = []
        try:
            # Upload pasted PNG image to session 1
            png_data_url = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode()
            st, _, raw = self._req(
                "POST",
                f"/api/sessions/{sid1}/media/upload",
                {"dataUrl": png_data_url, "filename": "screenshot.png"},
            )
            self.assertEqual(st, 200)
            img_item = json.loads(raw.decode())["item"]
            created_ids.append(img_item["id"])
            self.assertEqual(img_item["kind"], "image")
            self.assertEqual(img_item["sessionId"], sid1)
            self.assertTrue((img_item.get("relPath") or "").startswith("attachments/"))

            # Upload MP4 video to session 1
            mp4_data_url = "data:video/mp4;base64," + base64.b64encode(TINY_MP4).decode()
            st, _, raw = self._req(
                "POST",
                f"/api/sessions/{sid1}/media/upload",
                {"dataUrl": mp4_data_url, "filename": "clip.mp4"},
            )
            self.assertEqual(st, 200)
            vid_item = json.loads(raw.decode())["item"]
            created_ids.append(vid_item["id"])
            self.assertEqual(vid_item["kind"], "video")
            self.assertTrue((vid_item.get("relPath") or "").startswith("attachments/"))

            # Reject invalid media payload
            st, _, _ = self._req(
                "POST",
                f"/api/sessions/{sid1}/media/upload",
                {"base64": base64.b64encode(b"not-a-valid-media-file").decode()},
            )
            self.assertEqual(st, 400)

            # Reject empty message without mediaIds
            st, _, _ = self._req("POST", f"/api/sessions/{sid1}/prompt", {"message": "   "})
            self.assertEqual(st, 400)

            # Reject unknown mediaId
            st, _, _ = self._req("POST", f"/api/sessions/{sid1}/prompt", {"message": "", "mediaIds": ["img-nope"]})
            self.assertEqual(st, 404)

            # Reject cross-session media attachment
            st, _, _ = self._req(
                "POST",
                f"/api/sessions/{sid2}/prompt",
                {"message": "steal", "mediaIds": [img_item["id"]]},
            )
            self.assertEqual(st, 403)

            # Mock live pi client and send image-only + video+text prompts
            sent_calls: list[tuple[str, dict]] = []

            class FakeClient:
                running = True
                session_file = None

                def is_idle(self) -> bool:
                    return True

                def get_commands(self) -> list:
                    return []

                def prompt(self, message: str, options: dict | None = None) -> None:
                    sent_calls.append((message, dict(options or {})))

            fake = FakeClient()
            with mock.patch.object(app_mod.sessions, "_ensure_client", return_value=fake):
                # 1) Image-only prompt (empty text)
                st, _, _ = self._req(
                    "POST",
                    f"/api/sessions/{sid1}/prompt",
                    {"message": "", "mediaIds": [img_item["id"]]},
                )
                self.assertEqual(st, 200)
                self.assertEqual(len(sent_calls), 1)
                pi_msg, pi_opts = sent_calls[0]
                self.assertIn(f"[Attached image: {img_item['relPath']}]", pi_msg)
                self.assertEqual(len(pi_opts.get("images") or []), 1)
                self.assertEqual(pi_opts["images"][0]["type"], "image")
                self.assertEqual(pi_opts["images"][0]["mimeType"], "image/png")
                self.assertEqual(base64.b64decode(pi_opts["images"][0]["data"]), TINY_PNG)

                # 2) Text + video prompt (video is referenced by path, not in RPC images)
                st, _, _ = self._req(
                    "POST",
                    f"/api/sessions/{sid1}/prompt",
                    {"message": "Summarize this clip", "mediaIds": [vid_item["id"]]},
                )
                self.assertEqual(st, 200)
                self.assertEqual(len(sent_calls), 2)
                pi_msg2, pi_opts2 = sent_calls[1]
                self.assertIn("Summarize this clip", pi_msg2)
                self.assertIn(f"[Attached video: {vid_item['relPath']}]", pi_msg2)
                self.assertNotIn("images", pi_opts2)

            # Verify portal_prompt events carry structured attachments without base64 blobs
            st, _, ev_raw = self._req("GET", f"/api/sessions/{sid1}/events/before?before=999999")
            self.assertEqual(st, 200)
            events = json.loads(ev_raw.decode()).get("events") or []
            prompts = [e for e in events if e.get("type") == "portal_prompt"]
            self.assertEqual(len(prompts), 2)
            self.assertEqual(prompts[0]["payload"]["message"], "")
            self.assertEqual(prompts[0]["payload"]["attachments"][0]["id"], img_item["id"])
            self.assertEqual(prompts[1]["payload"]["message"], "Summarize this clip")
            self.assertEqual(prompts[1]["payload"]["attachments"][0]["id"], vid_item["id"])
        finally:
            for item_id in created_ids:
                self._req("DELETE", f"/api/media/{item_id}")
            self._req("DELETE", f"/api/sessions/{sid1}")
            self._req("DELETE", f"/api/sessions/{sid2}")


if __name__ == "__main__":
    unittest.main()
