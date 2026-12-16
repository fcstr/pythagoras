"""Media generation, editing, magic-byte validation, and gallery store.

Supports:
- OpenAI-compatible `/v1/images/generations` & `/v1/images/edits` (OpenAI,
  `stable-diffusion.cpp` server with `<sd_cpp_extra_args>`, LocalAI, LiteLLM,
  OpenRouter, ComfyUI proxies)
- Google Gemini / Imagen (`generativelanguage.googleapis.com`)
- OpenAI-compatible / `stable-diffusion.cpp` `/v1/videos/generations`
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from .db import _db_lock, _row, _rows, get_db, get_setting, put_setting, utcnow_iso
from .executors import resolve_gemini_key
from .live_events import nanoid
from .projects import is_within

MEDIA_CONFIG_KEY = "media_config"
GENERATED_SUBDIR = "generated"
ATTACHMENTS_SUBDIR = "attachments"
MAX_PROMPT_CHARS = 4000
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_EDIT_SOURCES = 8
VALID_IMAGE_FORMATS = ("png", "jpeg", "webp")

_SIZE_RE = re.compile(r"^(\d{2,4})x(\d{2,4})$", re.IGNORECASE)


class MediaError(RuntimeError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def media_root() -> str:
    data = os.path.abspath(os.environ.get("DATA_DIR", "./data"))
    return os.path.join(data, "media")


# ---------------------------------------------------------------------------
# Magic-Byte Sniffing
# ---------------------------------------------------------------------------

def sniff_media(data: bytes) -> Optional[dict[str, str]]:
    """Inspect leading magic bytes and return `{kind, mime, ext}` or None."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        return None
    head = bytes(data[:32])
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"kind": "image", "mime": "image/png", "ext": "png"}
    if head.startswith(b"\xff\xd8\xff"):
        return {"kind": "image", "mime": "image/jpeg", "ext": "jpg"}
    if head.startswith((b"GIF87a", b"GIF89a")):
        return {"kind": "image", "mime": "image/gif", "ext": "gif"}
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return {"kind": "image", "mime": "image/webp", "ext": "webp"}
    if head[4:8] == b"ftyp":
        return {"kind": "video", "mime": "video/mp4", "ext": "mp4"}
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return {"kind": "video", "mime": "video/webm", "ext": "webm"}
    return None


def parse_size(raw: Optional[str], *, min_side: int = 64, max_side: int = 8192) -> Optional[str]:
    if raw is None or not str(raw).strip():
        return None
    m = _SIZE_RE.match(str(raw).strip())
    if not m:
        raise MediaError('Size must be written as WIDTHxHEIGHT (e.g. "1024x1024").', 400)
    w, h = int(m.group(1)), int(m.group(2))
    if not (min_side <= w <= max_side and min_side <= h <= max_side):
        raise MediaError(f"Each side must be between {min_side} and {max_side} pixels.", 400)
    return f"{w}x{h}"


# ---------------------------------------------------------------------------
# Configuration (persisted in SQLite settings, redacted on read)
# ---------------------------------------------------------------------------

def default_media_config() -> dict[str, Any]:
    return {
        "image": {
            "enabled": False,
            "baseUrl": "",
            "apiKey": "",
            "model": "",
            "defaultSize": "1024x1024",
            "outputFormat": "png",
            "compression": 85,
            "sdCppExtra": False,
            "timeoutSeconds": 300,
            "editBaseUrl": "",
            "editApiKey": "",
            "editModel": "",
        },
        "video": {
            "enabled": False,
            "baseUrl": "",
            "apiKey": "",
            "model": "",
            "defaultSize": "832x480",
            "defaultFrames": 49,
            "defaultFps": 16,
            "timeoutSeconds": 1800,
        },
    }


def _merge_section(base: dict[str, Any], raw: Any) -> dict[str, Any]:
    out = dict(base)
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k in out:
            out[k] = v
    return out


def get_raw_media_config() -> dict[str, Any]:
    defaults = default_media_config()
    raw = get_setting(MEDIA_CONFIG_KEY)
    if not raw:
        return defaults
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return defaults
        return {
            "image": _merge_section(defaults["image"], parsed.get("image")),
            "video": _merge_section(defaults["video"], parsed.get("video")),
        }
    except ValueError:
        return defaults


def _validate_url(url: str, label: str) -> str:
    clean = url.strip().rstrip("/")
    if not clean:
        return ""
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MediaError(f"{label} must be an http:// or https:// URL.", 400)
    return clean


def save_media_config(patch: Any) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise MediaError("Media config must be an object.", 400)
    cur = get_raw_media_config()
    img = dict(cur["image"])
    vid = dict(cur["video"])

    if isinstance(patch.get("image"), dict):
        pi = patch["image"]
        if isinstance(pi.get("enabled"), bool):
            img["enabled"] = pi["enabled"]
        if isinstance(pi.get("baseUrl"), str):
            img["baseUrl"] = _validate_url(pi["baseUrl"], "Image endpoint URL")
        if "apiKey" in pi:
            img["apiKey"] = "" if pi["apiKey"] is None else str(pi["apiKey"]).strip()
        if isinstance(pi.get("model"), str):
            img["model"] = pi["model"].strip()
        if "defaultSize" in pi:
            img["defaultSize"] = parse_size(pi.get("defaultSize")) or "1024x1024"
        if isinstance(pi.get("outputFormat"), str) and pi["outputFormat"] in VALID_IMAGE_FORMATS:
            img["outputFormat"] = pi["outputFormat"]
        if isinstance(pi.get("compression"), (int, float)):
            img["compression"] = max(0, min(100, int(pi["compression"])))
        if isinstance(pi.get("sdCppExtra"), bool):
            img["sdCppExtra"] = pi["sdCppExtra"]
        if isinstance(pi.get("timeoutSeconds"), (int, float)):
            img["timeoutSeconds"] = max(30, min(3600, int(pi["timeoutSeconds"])))
        if isinstance(pi.get("editBaseUrl"), str):
            img["editBaseUrl"] = _validate_url(pi["editBaseUrl"], "Image edit URL")
        if "editApiKey" in pi:
            img["editApiKey"] = "" if pi["editApiKey"] is None else str(pi["editApiKey"]).strip()
        if isinstance(pi.get("editModel"), str):
            img["editModel"] = pi["editModel"].strip()

    if isinstance(patch.get("video"), dict):
        pv = patch["video"]
        if isinstance(pv.get("enabled"), bool):
            vid["enabled"] = pv["enabled"]
        if isinstance(pv.get("baseUrl"), str):
            vid["baseUrl"] = _validate_url(pv["baseUrl"], "Video endpoint URL")
        if "apiKey" in pv:
            vid["apiKey"] = "" if pv["apiKey"] is None else str(pv["apiKey"]).strip()
        if isinstance(pv.get("model"), str):
            vid["model"] = pv["model"].strip()
        if "defaultSize" in pv:
            vid["defaultSize"] = parse_size(pv.get("defaultSize"), max_side=4096) or "832x480"
        if isinstance(pv.get("defaultFrames"), (int, float)):
            vid["defaultFrames"] = max(1, min(1000, int(pv["defaultFrames"])))
        if isinstance(pv.get("defaultFps"), (int, float)):
            vid["defaultFps"] = max(1, min(120, int(pv["defaultFps"])))
        if isinstance(pv.get("timeoutSeconds"), (int, float)):
            vid["timeoutSeconds"] = max(30, min(14400, int(pv["timeoutSeconds"])))

    put_setting(MEDIA_CONFIG_KEY, json.dumps({"image": img, "video": vid}))
    return public_media_config()


def public_media_config() -> dict[str, Any]:
    raw = get_raw_media_config()
    img = raw["image"]
    vid = raw["video"]
    img_ready = bool(img["enabled"] and img["baseUrl"])
    edit_ready = bool(img["enabled"] and (img["editBaseUrl"] or img["baseUrl"]))
    vid_ready = bool(vid["enabled"] and vid["baseUrl"])
    return {
        "imageReady": img_ready,
        "editReady": edit_ready,
        "videoReady": vid_ready,
        "image": {
            "enabled": bool(img["enabled"]),
            "baseUrl": img["baseUrl"],
            "hasApiKey": bool(img["apiKey"]),
            "model": img["model"],
            "defaultSize": img["defaultSize"],
            "outputFormat": img["outputFormat"],
            "compression": img["compression"],
            "sdCppExtra": bool(img["sdCppExtra"]),
            "timeoutSeconds": img["timeoutSeconds"],
            "editBaseUrl": img["editBaseUrl"],
            "hasEditApiKey": bool(img["editApiKey"]),
            "editModel": img["editModel"],
        },
        "video": {
            "enabled": bool(vid["enabled"]),
            "baseUrl": vid["baseUrl"],
            "hasApiKey": bool(vid["apiKey"]),
            "model": vid["model"],
            "defaultSize": vid["defaultSize"],
            "defaultFrames": vid["defaultFrames"],
            "defaultFps": vid["defaultFps"],
            "timeoutSeconds": vid["timeoutSeconds"],
        },
    }


# ---------------------------------------------------------------------------
# Endpoint Callers (OpenAI Images / Edits, sd.cpp extra args, Gemini, Video)
# ---------------------------------------------------------------------------

def _append_sd_cpp_args(
    prompt: str,
    *,
    negative_prompt: Optional[str] = None,
    seed: Optional[int] = None,
    steps: Optional[int] = None,
    strength: Optional[float] = None,
) -> str:
    extra: dict[str, Any] = {}
    if negative_prompt and negative_prompt.strip():
        extra["negative_prompt"] = negative_prompt.strip()[:MAX_PROMPT_CHARS]
    if seed is not None:
        extra["seed"] = int(seed)
    if steps is not None:
        extra["sample_params"] = {"sample_steps": max(1, min(100, int(steps)))}
    if strength is not None:
        extra["strength"] = max(0.0, min(1.0, float(strength)))
    if not extra:
        return prompt
    return f"{prompt} <sd_cpp_extra_args>{json.dumps(extra, separators=(',', ':'))}</sd_cpp_extra_args>"


def _endpoint_url(base_url: str, suffix: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith(suffix):
        return clean
    if clean.endswith("/v1") and suffix.startswith("/v1/"):
        return clean + suffix[3:]
    return clean + suffix


def _build_multipart(fields: list[tuple[str, str]], files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----PythagorasBoundary{secrets.token_hex(12)}"
    chunks: list[bytes] = []
    for name, val in fields:
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{val}\r\n".encode("utf-8")
        )
    for field_name, fname, ctype, payload in files:
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{fname}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
        )
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _download_bytes(url: str, timeout: float = 60.0) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise MediaError("Endpoint returned a non-HTTP media URL.", 502)
    req = urllib.request.Request(url, headers={"User-Agent": "pythagoras-media"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_UPLOAD_BYTES + 1)
    except OSError as e:
        raise MediaError(f"Failed to fetch generated media from {url}: {e}", 502) from e
    if len(data) > MAX_UPLOAD_BYTES:
        raise MediaError("Generated media exceeded maximum allowed size.", 502)
    return data


def _extract_media_bytes_from_response(resp_obj: dict[str, Any], expected_kind: str, timeout: float) -> list[bytes]:
    out: list[bytes] = []
    # OpenAI format: {"data": [{"b64_json": ...} | {"url": ...}]}
    items = resp_obj.get("data")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            b64 = item.get("b64_json") or item.get("b64")
            if isinstance(b64, str) and b64:
                out.append(base64.b64decode(b64))
            elif isinstance(item.get("url"), str) and item["url"]:
                out.append(_download_bytes(item["url"], timeout=timeout))
    # Gemini generateContent inlineData format
    candidates = resp_obj.get("candidates")
    if not out and isinstance(candidates, list):
        for cand in candidates:
            parts = (((cand or {}).get("content") or {}).get("parts")) or []
            for p in parts:
                inline = (p or {}).get("inlineData") or (p or {}).get("inline_data")
                if isinstance(inline, dict) and isinstance(inline.get("data"), str):
                    out.append(base64.b64decode(inline["data"]))
    # Direct b64/url video response
    if not out:
        for k in ("b64_json", "video_b64", "data"):
            v = resp_obj.get(k)
            if isinstance(v, str) and len(v) > 64:
                out.append(base64.b64decode(v))
                break
        if not out and isinstance(resp_obj.get("url"), str):
            out.append(_download_bytes(resp_obj["url"], timeout=timeout))

    if not out:
        raise MediaError(f"Media endpoint returned no {expected_kind} data.", 502)
    return out


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    api_key: str = "",
    timeout: float = 300.0,
) -> tuple[bytes, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")[:300]
        raise MediaError(f"Media endpoint returned HTTP {e.code}: {msg or e.reason}", 502) from e
    except OSError as e:
        raise MediaError(f"Could not reach media endpoint: {e}", 502) from e


def _http_post_multipart(
    url: str,
    fields: list[tuple[str, str]],
    files: list[tuple[str, str, str, bytes]],
    *,
    api_key: str = "",
    timeout: float = 300.0,
) -> tuple[bytes, str]:
    body, ctype = _build_multipart(fields, files)
    headers = {"Content-Type": ctype, "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")[:300]
        raise MediaError(f"Media endpoint returned HTTP {e.code}: {msg or e.reason}", 502) from e
    except OSError as e:
        raise MediaError(f"Could not reach media endpoint: {e}", 502) from e


def call_image_generate(
    prompt: str,
    *,
    size: Optional[str] = None,
    model: Optional[str] = None,
    output_format: Optional[str] = None,
    count: int = 1,
    seed: Optional[int] = None,
    steps: Optional[int] = None,
    negative_prompt: Optional[str] = None,
) -> tuple[list[bytes], dict[str, Any]]:
    cfg = get_raw_media_config()["image"]
    if not cfg["enabled"] or not cfg["baseUrl"]:
        raise MediaError("Image generation is not configured yet (open Settings → Media).", 409)
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise MediaError("Prompt is required.", 400)
    if len(clean_prompt) > MAX_PROMPT_CHARS:
        raise MediaError(f"Prompt exceeds {MAX_PROMPT_CHARS} characters.", 400)

    eff_size = parse_size(size) if size else cfg["defaultSize"]
    eff_model = (model or cfg["model"] or "").strip()
    eff_fmt = output_format if output_format in VALID_IMAGE_FORMATS else cfg["outputFormat"]
    eff_n = max(1, min(4, int(count or 1)))
    timeout = float(cfg["timeoutSeconds"])
    base = cfg["baseUrl"]

    # Gemini API native path when baseUrl points at generativelanguage.googleapis.com
    if "generativelanguage.googleapis.com" in base.lower():
        gkey = cfg["apiKey"] or resolve_gemini_key()
        if not gkey:
            raise MediaError("Gemini API key is required for Google image generation.", 409)
        mname = eff_model or "gemini-2.5-flash-image-preview"
        url = f"{base.rstrip('/')}/v1beta/models/{urllib.parse.quote(mname)}:generateContent?key={urllib.parse.quote(gkey)}"
        payload = {
            "contents": [{"parts": [{"text": clean_prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        raw, _ = _http_post_json(url, payload, timeout=timeout)
        imgs = _extract_media_bytes_from_response(json.loads(raw.decode("utf-8")), "image", timeout)
        return imgs, {"model": mname, "size": eff_size}

    wire_prompt = (
        _append_sd_cpp_args(clean_prompt, negative_prompt=negative_prompt, seed=seed, steps=steps)
        if cfg["sdCppExtra"]
        else clean_prompt
    )
    body: dict[str, Any] = {"prompt": wire_prompt, "n": eff_n, "response_format": "b64_json"}
    if eff_model:
        body["model"] = eff_model
    if eff_size:
        body["size"] = eff_size
    if eff_fmt:
        body["output_format"] = eff_fmt
        if eff_fmt in ("jpeg", "webp") and cfg.get("compression") is not None:
            body["output_compression"] = int(cfg["compression"])

    url = _endpoint_url(base, "/v1/images/generations")
    raw, ctype = _http_post_json(url, body, api_key=cfg["apiKey"], timeout=timeout)
    if ctype.startswith("image/") or sniff_media(raw):
        return [raw], {"model": eff_model, "size": eff_size}
    imgs = _extract_media_bytes_from_response(json.loads(raw.decode("utf-8")), "image", timeout)
    return imgs, {"model": eff_model, "size": eff_size, "seed": seed, "steps": steps}


def call_image_edit(
    prompt: str,
    sources: list[tuple[str, str, bytes]],
    *,
    size: Optional[str] = None,
    model: Optional[str] = None,
    strength: Optional[float] = None,
    seed: Optional[int] = None,
    steps: Optional[int] = None,
    negative_prompt: Optional[str] = None,
) -> tuple[list[bytes], dict[str, Any]]:
    cfg = get_raw_media_config()["image"]
    base = cfg["editBaseUrl"] or cfg["baseUrl"]
    if not cfg["enabled"] or not base:
        raise MediaError("Image editing is not configured yet (open Settings → Media).", 409)
    if not sources or len(sources) > MAX_EDIT_SOURCES:
        raise MediaError(f"Provide between 1 and {MAX_EDIT_SOURCES} source images.", 400)
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise MediaError("Edit prompt is required.", 400)

    eff_size = parse_size(size) if size else cfg["defaultSize"]
    eff_model = (model or cfg["editModel"] or cfg["model"] or "").strip()
    api_key = cfg["editApiKey"] or cfg["apiKey"]
    timeout = float(cfg["timeoutSeconds"])

    wire_prompt = (
        _append_sd_cpp_args(
            clean_prompt,
            negative_prompt=negative_prompt,
            seed=seed,
            steps=steps,
            strength=strength,
        )
        if cfg["sdCppExtra"]
        else clean_prompt
    )
    fields: list[tuple[str, str]] = [("prompt", wire_prompt), ("response_format", "b64_json")]
    if eff_model:
        fields.append(("model", eff_model))
    if eff_size:
        fields.append(("size", eff_size))
    field_key = "image[]" if len(sources) > 1 else "image"
    files = [(field_key, fname, mime, blob) for fname, mime, blob in sources]

    url = _endpoint_url(base, "/v1/images/edits")
    raw, ctype = _http_post_multipart(url, fields, files, api_key=api_key, timeout=timeout)
    if ctype.startswith("image/") or sniff_media(raw):
        return [raw], {"model": eff_model, "size": eff_size}
    imgs = _extract_media_bytes_from_response(json.loads(raw.decode("utf-8")), "image", timeout)
    return imgs, {"model": eff_model, "size": eff_size, "strength": strength}


def call_video_generate(
    prompt: str,
    *,
    size: Optional[str] = None,
    model: Optional[str] = None,
    frames: Optional[int] = None,
    fps: Optional[int] = None,
    seed: Optional[int] = None,
    steps: Optional[int] = None,
    negative_prompt: Optional[str] = None,
    source_image: Optional[tuple[str, str, bytes]] = None,
    strength: Optional[float] = None,
) -> tuple[bytes, dict[str, Any]]:
    cfg = get_raw_media_config()["video"]
    if not cfg["enabled"] or not cfg["baseUrl"]:
        raise MediaError("Video generation is not configured yet (open Settings → Media).", 409)
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise MediaError("Prompt is required.", 400)

    eff_size = parse_size(size, max_side=4096) if size else cfg["defaultSize"]
    eff_model = (model or cfg["model"] or "").strip()
    eff_frames = max(1, min(1000, int(frames or cfg["defaultFrames"])))
    eff_fps = max(1, min(120, int(fps or cfg["defaultFps"])))
    timeout = float(cfg["timeoutSeconds"])

    url = _endpoint_url(cfg["baseUrl"], "/v1/videos/generations")
    if source_image is not None:
        fields: list[tuple[str, str]] = [
            ("prompt", clean_prompt),
            ("size", eff_size),
            ("frames", str(eff_frames)),
            ("fps", str(eff_fps)),
        ]
        if eff_model:
            fields.append(("model", eff_model))
        if negative_prompt:
            fields.append(("negative_prompt", negative_prompt.strip()))
        if seed is not None:
            fields.append(("seed", str(int(seed))))
        if steps is not None:
            fields.append(("sample_steps", str(max(1, min(100, int(steps))))))
        if strength is not None:
            fields.append(("strength", str(max(0.0, min(1.0, float(strength))))))
        fname, mime, blob = source_image
        raw, ctype = _http_post_multipart(url, fields, [("image", fname, mime, blob)], api_key=cfg["apiKey"], timeout=timeout)
    else:
        body: dict[str, Any] = {
            "prompt": clean_prompt,
            "size": eff_size,
            "frames": eff_frames,
            "fps": eff_fps,
        }
        if eff_model:
            body["model"] = eff_model
        if negative_prompt:
            body["negative_prompt"] = negative_prompt.strip()
        if seed is not None:
            body["seed"] = int(seed)
        if steps is not None:
            body["sample_steps"] = max(1, min(100, int(steps)))
        raw, ctype = _http_post_json(url, body, api_key=cfg["apiKey"], timeout=timeout)

    if ctype.startswith("video/") or (sniff_media(raw) or {}).get("kind") == "video":
        return raw, {"model": eff_model, "size": eff_size, "frames": eff_frames, "fps": eff_fps}
    clips = _extract_media_bytes_from_response(json.loads(raw.decode("utf-8")), "video", timeout)
    return clips[0], {"model": eff_model, "size": eff_size, "frames": eff_frames, "fps": eff_fps}


# ---------------------------------------------------------------------------
# Gallery Store & Background Jobs
# ---------------------------------------------------------------------------

def _gen_filename(prefix: str, ext: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3)}.{ext}"


class MediaStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            try:
                self._listeners.remove(cb)
            except ValueError:
                pass

    def _notify(self, event: dict[str, Any]) -> None:
        with self._lock:
            cbs = list(self._listeners)
        for cb in cbs:
            try:
                cb(event)
            except Exception:
                pass

    def save_blob(
        self,
        data: bytes,
        *,
        expected_kind: Optional[str] = None,
        prompt: str = "",
        title: str = "",
        model: str = "",
        params: Optional[dict[str, Any]] = None,
        session_id: Optional[str] = None,
        workspace: Optional[str] = None,
        filename: Optional[str] = None,
        subdir: str = GENERATED_SUBDIR,
    ) -> dict[str, Any]:
        info = sniff_media(data)
        if not info:
            raise MediaError("Unrecognized or unsupported media format.", 400)
        if expected_kind and info["kind"] != expected_kind:
            raise MediaError(f"Expected {expected_kind}, got {info['kind']}.", 400)

        kind = info["kind"]
        ext = info["ext"]
        mime = info["mime"]
        prefix = "image" if kind == "image" else "video"
        fname = filename or _gen_filename(prefix, ext)
        # Sanitize filename
        fname = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(fname)).strip(".-") or _gen_filename(prefix, ext)
        if not fname.lower().endswith(f".{ext}"):
            fname = f"{fname}.{ext}"

        if workspace and os.path.isdir(workspace):
            safe_sub = re.sub(r"[^A-Za-z0-9._-]+", "", subdir or GENERATED_SUBDIR) or GENERATED_SUBDIR
            dest_dir = os.path.join(os.path.abspath(workspace), safe_sub)
        else:
            dest_dir = os.path.join(media_root(), f"{kind}s")
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, fname)
        if os.path.exists(dest_path):
            fname = _gen_filename(prefix, ext)
            dest_path = os.path.join(dest_dir, fname)

        with open(dest_path, "wb") as f:
            f.write(data)

        item_id = f"{'img' if kind == 'image' else 'vid'}-{nanoid(8)}"
        clean_title = (title or prompt[:80] or fname).strip()
        now = utcnow_iso()
        with _db_lock:
            get_db().execute(
                "INSERT INTO media_items "
                "(id, kind, filename, file_path, mime, size_bytes, prompt, title, model, params, session_id, workspace, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    kind,
                    fname,
                    os.path.abspath(dest_path),
                    mime,
                    len(data),
                    prompt,
                    clean_title,
                    model,
                    json.dumps(params or {}),
                    session_id,
                    os.path.abspath(workspace) if workspace else None,
                    now,
                ),
            )
        item = self.get_item(item_id)
        assert item is not None
        self._notify({"kind": "created", "item": item})
        return item

    def _to_api(self, row: dict[str, Any]) -> dict[str, Any]:
        rel_path = None
        if row.get("workspace") and row.get("file_path"):
            try:
                if is_within(row["workspace"], row["file_path"]):
                    rel_path = os.path.relpath(row["file_path"], row["workspace"]).replace("\\", "/")
            except Exception:
                pass
        try:
            params = json.loads(row.get("params") or "{}")
        except ValueError:
            params = {}
        return {
            "id": row["id"],
            "kind": row["kind"],
            "filename": row["filename"],
            "mime": row["mime"],
            "sizeBytes": row["size_bytes"],
            "prompt": row["prompt"],
            "title": row["title"],
            "model": row["model"],
            "params": params,
            "sessionId": row.get("session_id"),
            "workspace": row.get("workspace"),
            "relPath": rel_path,
            "url": f"/api/media/{row['id']}/file",
            "createdAt": row["created_at"],
        }

    def get_item(self, item_id: str) -> Optional[dict[str, Any]]:
        with _db_lock:
            row = _row(get_db().execute("SELECT * FROM media_items WHERE id = ?", (item_id,)))
        if not row or not os.path.isfile(row["file_path"]):
            return None
        return self._to_api(row)

    def get_item_file(self, item_id: str) -> Optional[tuple[str, str, str]]:
        """Returns `(file_path, mime, filename)` or None."""
        with _db_lock:
            row = _row(get_db().execute("SELECT file_path, mime, filename FROM media_items WHERE id = ?", (item_id,)))
        if not row or not os.path.isfile(row["file_path"]) or os.path.islink(row["file_path"]):
            return None
        return row["file_path"], row["mime"], row["filename"]

    def list_items(
        self,
        *,
        kind: Optional[str] = None,
        query: str = "",
        session_id: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if kind in ("image", "video"):
            clauses.append("kind = ?")
            args.append(kind)
        if session_id:
            clauses.append("session_id = ?")
            args.append(session_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with _db_lock:
            rows = _rows(
                get_db().execute(
                    f"SELECT * FROM media_items {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (*args, limit),
                )
            )
        q = query.strip().lower()
        out: list[dict[str, Any]] = []
        for r in rows:
            if not os.path.isfile(r["file_path"]):
                continue
            if q and q not in (r["prompt"] + " " + r["title"] + " " + r["filename"] + " " + r["model"]).lower():
                continue
            out.append(self._to_api(r))
        return out

    def delete_item(self, item_id: str) -> bool:
        with _db_lock:
            d = get_db()
            row = _row(d.execute("SELECT file_path FROM media_items WHERE id = ?", (item_id,)))
            if not row:
                return False
            d.execute("DELETE FROM media_items WHERE id = ?", (item_id,))
        try:
            if os.path.isfile(row["file_path"]) and not os.path.islink(row["file_path"]):
                os.unlink(row["file_path"])
        except OSError:
            pass
        self._notify({"kind": "deleted", "id": item_id})
        return True

    # --- job tracking for UI feedback ---

    def active_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(j) for j in self._jobs.values()]

    def start_job(self, kind: str, prompt: str, work: Callable[[], list[dict[str, Any]]]) -> dict[str, Any]:
        jid = f"job-{nanoid(8)}"
        job = {
            "id": jid,
            "kind": kind,
            "prompt": prompt[:200],
            "status": "running",
            "startedAt": utcnow_iso(),
            "error": None,
            "itemIds": [],
        }
        with self._lock:
            self._jobs[jid] = job
        self._notify({"kind": "job", "job": dict(job)})

        def run() -> None:
            try:
                items = work()
                with self._lock:
                    job["status"] = "done"
                    job["itemIds"] = [it["id"] for it in items]
                    job["finishedAt"] = utcnow_iso()
            except Exception as e:
                with self._lock:
                    job["status"] = "error"
                    job["error"] = str(e)
                    job["finishedAt"] = utcnow_iso()
            self._notify({"kind": "job", "job": dict(job)})
            # Keep finished job visible briefly, then prune.
            time.sleep(30)
            with self._lock:
                self._jobs.pop(jid, None)

        threading.Thread(target=run, daemon=True).start()
        return dict(job)


media_store = MediaStore()
