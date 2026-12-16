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


if __name__ == "__main__":
    unittest.main()
