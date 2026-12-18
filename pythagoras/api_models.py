"""Model & provider discovery, credential status/management, and custom providers.

Provides Settings -> Models and Settings -> General with:
1. A safe, secret-redacted inventory of pi providers (`auth.json`, env vars,
   `models.json`, `settings.json`, and live `pi` RPC discovery).
2. API key management in `<pi_agent_dir>/auth.json` (0o600, atomic replace,
   raw secrets never returned in HTTP responses).
3. Custom OpenAI/Anthropic/Google-compatible provider editing in
   `<pi_agent_dir>/models.json` (sharing `_models_lock` with `tool_lazy.py`).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from .db import get_setting_defaults, get_settings, get_stored_settings
from .executors import (
    _is_placeholder_key,
    _pi_env,
    has_real_gemini_key,
    has_real_openrouter_key,
    resolve_gemini_key,
    resolve_pi_bin,
)
from .httpd import App, error_response
from .pi_rpc import PiRpcClient
from .pi_settings import pi_agent_dir, pi_settings_path, read_pi_settings
from .session_manager import sessions
from .tool_lazy import _models_lock, pi_models_path

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_auth_lock = threading.Lock()
_probe_lock = threading.Lock()

_CRED_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/=-]{0,160}$")
_CUSTOM_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_NO_AUTH_API_KEY_SENTINEL = "pythagoras-no-auth"
_ENV_REF_RE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
_SCAN_TIMEOUT_SEC = 10.0
_SCAN_MAX_BYTES = 8 * 1024 * 1024
_SCAN_MAX_PAGES = 5

VALID_CUSTOM_APIS = (
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
)

# Built-in providers from @earendil-works/pi-ai so Settings can show what is
# configured vs available to configure even before any session runs.
_KNOWN_PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "google",
        "name": "Google Gemini",
        "envVars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "authMode": "api_key",
        "placeholder": "AIza... or AQ...",
        "hint": "Gemini API key from Google AI Studio",
    },
    {
        "id": "google-ai-ultra",
        "name": "Google AI Ultra",
        "envVars": [],
        "authMode": "oauth",
        "placeholder": "",
        "hint": "Google AI Ultra OAuth subscription (configured via pi)",
    },
    {
        "id": "google-vertex",
        "name": "Google Vertex AI",
        "envVars": ["GOOGLE_CLOUD_API_KEY"],
        "authMode": "api_key",
        "placeholder": "AIza...",
        "hint": "Vertex API key or gcloud ADC + project & location",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "envVars": ["OPENROUTER_API_KEY"],
        "authMode": "api_key",
        "placeholder": "sk-or-v1-...",
        "hint": "Unified gateway across Gemini, Claude, GPT, and open models",
    },
    {
        "id": "anthropic",
        "name": "Anthropic",
        "envVars": ["ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"],
        "authMode": "api_key",
        "placeholder": "sk-ant-...",
        "hint": "Anthropic API key or OAuth token",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "envVars": ["OPENAI_API_KEY"],
        "authMode": "api_key",
        "placeholder": "sk-...",
        "hint": "OpenAI API key",
    },
    {
        "id": "openai-codex",
        "name": "OpenAI Codex",
        "envVars": [],
        "authMode": "oauth",
        "placeholder": "",
        "hint": "ChatGPT / Codex OAuth subscription (configured via pi)",
    },
    {
        "id": "github-copilot",
        "name": "GitHub Copilot",
        "envVars": ["COPILOT_GITHUB_TOKEN"],
        "authMode": "api_key",
        "placeholder": "ghp_...",
        "hint": "Copilot GitHub token or OAuth",
    },
    {
        "id": "xai",
        "name": "xAI",
        "envVars": ["XAI_API_KEY"],
        "authMode": "api_key",
        "placeholder": "xai-...",
        "hint": "xAI Grok API key",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "envVars": ["DEEPSEEK_API_KEY"],
        "authMode": "api_key",
        "placeholder": "sk-...",
        "hint": "DeepSeek API key",
    },
    {
        "id": "groq",
        "name": "Groq",
        "envVars": ["GROQ_API_KEY"],
        "authMode": "api_key",
        "placeholder": "gsk_...",
        "hint": "Groq API key",
    },
    {
        "id": "mistral",
        "name": "Mistral",
        "envVars": ["MISTRAL_API_KEY"],
        "authMode": "api_key",
        "placeholder": "...",
        "hint": "Mistral API key",
    },
    {
        "id": "amazon-bedrock",
        "name": "Amazon Bedrock",
        "envVars": ["AWS_BEARER_TOKEN_BEDROCK", "AWS_PROFILE"],
        "authMode": "env",
        "placeholder": "",
        "hint": "AWS profile, IAM keys, or Bedrock bearer token",
    },
    {
        "id": "azure",
        "name": "Azure OpenAI",
        "envVars": ["AZURE_OPENAI_API_KEY"],
        "authMode": "api_key",
        "placeholder": "...",
        "hint": "Azure OpenAI API key",
    },
    {
        "id": "together",
        "name": "Together AI",
        "envVars": ["TOGETHER_API_KEY"],
        "authMode": "api_key",
        "placeholder": "...",
        "hint": "Together AI API key",
    },
    {
        "id": "fireworks",
        "name": "Fireworks AI",
        "envVars": ["FIREWORKS_API_KEY"],
        "authMode": "api_key",
        "placeholder": "...",
        "hint": "Fireworks AI API key",
    },
    {
        "id": "nvidia",
        "name": "NVIDIA",
        "envVars": ["NVIDIA_API_KEY"],
        "authMode": "api_key",
        "placeholder": "nvapi-...",
        "hint": "NVIDIA API key",
    },
    {
        "id": "huggingface",
        "name": "Hugging Face",
        "envVars": ["HF_TOKEN"],
        "authMode": "api_key",
        "placeholder": "hf_...",
        "hint": "Hugging Face access token",
    },
    {
        "id": "cerebras",
        "name": "Cerebras",
        "envVars": ["CEREBRAS_API_KEY"],
        "authMode": "api_key",
        "placeholder": "csk-...",
        "hint": "Cerebras API key",
    },
    {
        "id": "vercel-ai-gateway",
        "name": "Vercel AI Gateway",
        "envVars": ["AI_GATEWAY_API_KEY"],
        "authMode": "api_key",
        "placeholder": "...",
        "hint": "Vercel AI Gateway API key",
    },
]
_KNOWN_BY_ID = {entry["id"]: entry for entry in _KNOWN_PROVIDERS}

# Cached live discovery result so opening Settings -> Models is instantaneous
# when a prior discovery succeeded, invalidated on credential/provider edits.
_discovery_cache: dict[str, Any] = {
    "models": None,
    "discoveredFrom": None,
    "error": None,
    "agentDir": None,
}


def pi_auth_path() -> str:
    return os.path.join(pi_agent_dir(), "auth.json")


def _invalidate_discovery_cache() -> None:
    with _probe_lock:
        _discovery_cache["models"] = None
        _discovery_cache["discoveredFrom"] = None
        _discovery_cache["error"] = None
        _discovery_cache["agentDir"] = None


def record_discovered_models(models: Any, source: str) -> None:
    """Seed the in-memory discovery cache from a live session's `get_models()`."""
    if not isinstance(models, list) or not models:
        return
    with _probe_lock:
        _discovery_cache["models"] = list(models)
        _discovery_cache["discoveredFrom"] = source
        _discovery_cache["error"] = None
        _discovery_cache["agentDir"] = pi_agent_dir()


def _read_json_dict(path: str, *, strict: bool = False) -> dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            parsed = json.load(handle)
    except (OSError, ValueError) as exc:
        if strict:
            raise ValueError(f"Failed to read {os.path.basename(path)}: {exc}") from exc
        return {}
    if not isinstance(parsed, dict):
        if strict:
            raise ValueError(f"Invalid {os.path.basename(path)}: expected a JSON object")
        return {}
    return parsed


def _write_json_atomic(path: str, data: dict[str, Any], *, mode: Optional[int] = None) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, indent=2) + "\n")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _validate_provider_id(raw: Any, *, custom: bool = False) -> str:
    if not isinstance(raw, str):
        raise ValueError("Provider id is required")
    pid = raw.strip()
    pattern = _CUSTOM_PROVIDER_RE if custom else _CRED_PROVIDER_RE
    if not pid or ".." in pid or not pattern.match(pid):
        raise ValueError("Invalid provider id")
    return pid


def _has_vertex_adc(env: dict[str, str]) -> bool:
    gac = (env.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    has_creds = bool(gac and os.path.isfile(gac))
    if not has_creds:
        default_adc = os.path.join(
            os.path.expanduser("~"), ".config", "gcloud", "application_default_credentials.json"
        )
        has_creds = os.path.isfile(default_adc)
    has_proj = bool((env.get("GOOGLE_CLOUD_PROJECT") or env.get("GCLOUD_PROJECT") or "").strip())
    has_loc = bool((env.get("GOOGLE_CLOUD_LOCATION") or "").strip())
    return has_creds and has_proj and has_loc


def _env_auth_for_provider(pid: str, env: dict[str, str]) -> Optional[str]:
    if pid == "google":
        if not has_real_gemini_key(env):
            return None
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            val = (env.get(name) or "").strip()
            if val and not _is_placeholder_key(val):
                return name
        if resolve_gemini_key(env):
            return "OPENROUTER_API_KEY (Google key)"
        return None
    if pid == "openrouter":
        return "OPENROUTER_API_KEY" if has_real_openrouter_key(env) else None
    if pid == "google-vertex":
        if not _is_placeholder_key(env.get("GOOGLE_CLOUD_API_KEY", "")):
            return "GOOGLE_CLOUD_API_KEY"
        if _has_vertex_adc(env):
            return "gcloud ADC"
        return None
    if pid == "amazon-bedrock":
        for name in ("AWS_BEARER_TOKEN_BEDROCK", "AWS_PROFILE"):
            if (env.get(name) or "").strip():
                return name
        if (env.get("AWS_ACCESS_KEY_ID") or "").strip() and (env.get("AWS_SECRET_ACCESS_KEY") or "").strip():
            return "AWS_ACCESS_KEY_ID"
        return None
    meta = _KNOWN_BY_ID.get(pid)
    if not meta:
        return None
    for name in meta.get("envVars") or []:
        if not _is_placeholder_key(env.get(name, "")):
            return name
    return None


def _probe_pi_models(timeout_sec: float = 20.0) -> list[dict[str, Any]]:
    """Run a short-lived `pi --mode rpc --no-session` probe to enumerate models."""
    pi_bin = resolve_pi_bin()
    args = [
        pi_bin,
        "--mode",
        "rpc",
        "--no-session",
        "--no-skills",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
    ]
    child = subprocess.Popen(
        args,
        cwd=_REPO_ROOT,
        env=_pi_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    client = PiRpcClient(child)
    try:
        res = client.send("get_available_models", timeout_ms=int(timeout_sec * 1000))
        if res.get("success") is False:
            raise RuntimeError(res.get("error") or "pi rejected 'get_available_models'")
        return (res.get("data") or {}).get("models") or []
    finally:
        client.dispose()
        try:
            child.wait(timeout=2)
        except Exception:
            try:
                child.kill()
            except OSError:
                pass


def _discover_models(
    *,
    refresh: bool = False,
    session_id: Optional[str] = None,
    prefer_probe: bool = False,
) -> tuple[list[dict[str, Any]], bool, Optional[str], Optional[str]]:
    """Return `(models, live_discovered, discovered_from, error)`."""
    agent_dir = pi_agent_dir()
    if not refresh:
        with _probe_lock:
            if (
                _discovery_cache["models"] is not None
                and _discovery_cache["agentDir"] == agent_dir
            ):
                return (
                    list(_discovery_cache["models"]),
                    True,
                    _discovery_cache["discoveredFrom"],
                    None,
                )

    candidate_ids: list[str] = []
    if session_id and sessions.is_running(session_id):
        candidate_ids.append(session_id)
    for sid in sessions.active_session_ids():
        if sid not in candidate_ids:
            candidate_ids.append(sid)

    if not prefer_probe:
        for sid in candidate_ids:
            try:
                models = sessions.client(sid).get_models() or []
                with _probe_lock:
                    _discovery_cache["models"] = list(models)
                    _discovery_cache["discoveredFrom"] = f"session:{sid}"
                    _discovery_cache["error"] = None
                    _discovery_cache["agentDir"] = agent_dir
                return models, True, f"session:{sid}", None
            except Exception:
                continue

    try:
        models = _probe_pi_models()
        with _probe_lock:
            _discovery_cache["models"] = list(models)
            _discovery_cache["discoveredFrom"] = "probe"
            _discovery_cache["error"] = None
            _discovery_cache["agentDir"] = agent_dir
        return models, True, "probe", None
    except FileNotFoundError:
        err = "pi binary not found — check PI_BIN or install @earendil-works/pi-coding-agent"
    except Exception as exc:
        err = str(exc)

    # Fall back to cached models if a refresh probe failed while cache existed.
    with _probe_lock:
        if _discovery_cache["models"] is not None and _discovery_cache["agentDir"] == agent_dir:
            return (
                list(_discovery_cache["models"]),
                True,
                _discovery_cache["discoveredFrom"],
                err,
            )
    return [], False, None, err


def _sanitize_custom_provider(entry: dict[str, Any]) -> dict[str, Any]:
    raw_key = entry.get("apiKey")
    auth_header = bool(entry.get("authHeader", False))
    api_key_ref: Optional[str] = None
    is_no_auth_sentinel = (
        isinstance(raw_key, str)
        and raw_key.strip() == _NO_AUTH_API_KEY_SENTINEL
        and not auth_header
    )
    if isinstance(raw_key, str) and raw_key.strip() and not is_no_auth_sentinel:
        s = raw_key.strip()
        if s.startswith("$") or s.startswith("!"):
            api_key_ref = s
    models_out: list[dict[str, Any]] = []
    if isinstance(entry.get("models"), list):
        for m in entry["models"]:
            if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"].strip():
                continue
            item: dict[str, Any] = {
                "id": m["id"].strip(),
                "name": (m.get("name") or m["id"]).strip(),
                "reasoning": bool(m.get("reasoning", False)),
            }
            if isinstance(m.get("contextWindow"), (int, float)) and m["contextWindow"] > 0:
                item["contextWindow"] = int(m["contextWindow"])
            if isinstance(m.get("maxTokens"), (int, float)) and m["maxTokens"] > 0:
                item["maxTokens"] = int(m["maxTokens"])
            if isinstance(m.get("input"), list):
                item["input"] = [str(x) for x in m["input"] if isinstance(x, str)]
            models_out.append(item)
    return {
        "name": entry.get("name") if isinstance(entry.get("name"), str) else "",
        "baseUrl": entry.get("baseUrl") if isinstance(entry.get("baseUrl"), str) else "",
        "api": entry.get("api") if isinstance(entry.get("api"), str) else "openai-completions",
        "authHeader": auth_header,
        "hasApiKey": bool(isinstance(raw_key, str) and raw_key.strip()) and not is_no_auth_sentinel,
        "apiKeyRef": api_key_ref,
        "models": models_out,
    }


def _display_provider_name(pid: str, custom_entry: Optional[dict[str, Any]]) -> str:
    if isinstance(custom_entry, dict) and isinstance(custom_entry.get("name"), str) and custom_entry["name"].strip():
        return custom_entry["name"].strip()
    meta = _KNOWN_BY_ID.get(pid)
    if meta:
        return meta["name"]
    if "=" in pid:
        prefix, rest = pid.split("=", 1)
        return f"{prefix} ({rest})"
    return pid


def _normalize_live_model(model: dict[str, Any]) -> Optional[dict[str, Any]]:
    pid = str(model.get("provider") or "").strip()
    mid = str(model.get("id") or "").strip()
    if not pid or not mid:
        return None
    out: dict[str, Any] = {
        "id": mid,
        "name": str(model.get("name") or mid).strip(),
        "provider": pid,
        "reasoning": bool(model.get("reasoning", False)),
    }
    if isinstance(model.get("contextWindow"), (int, float)) and model["contextWindow"] > 0:
        out["contextWindow"] = int(model["contextWindow"])
    if isinstance(model.get("maxTokens"), (int, float)) and model["maxTokens"] > 0:
        out["maxTokens"] = int(model["maxTokens"])
    if isinstance(model.get("input"), list):
        out["input"] = [str(x) for x in model["input"] if isinstance(x, str)]
    if isinstance(model.get("cost"), dict):
        out["cost"] = model["cost"]
    return out


def build_models_overview(
    *,
    refresh: bool = False,
    session_id: Optional[str] = None,
    prefer_probe: bool = False,
) -> dict[str, Any]:
    """Assemble safe provider auth status, custom providers, and live models."""
    live_raw, live_discovered, discovered_from, discovery_error = _discover_models(
        refresh=refresh,
        session_id=session_id,
        prefer_probe=prefer_probe,
    )
    live_models = [m for m in (_normalize_live_model(item) for item in live_raw) if m is not None]
    models_by_provider: dict[str, list[dict[str, Any]]] = {}
    for m in live_models:
        models_by_provider.setdefault(m["provider"], []).append(m)

    auth_data = _read_json_dict(pi_auth_path())
    models_file_data = _read_json_dict(pi_models_path())
    custom_providers_raw = (
        models_file_data.get("providers")
        if isinstance(models_file_data.get("providers"), dict)
        else {}
    )
    pi_cfg = read_pi_settings()
    portal_defaults = get_setting_defaults()
    env = dict(os.environ)
    now_ms = int(time.time() * 1000)

    ordered_ids: list[str] = []
    seen: set[str] = set()

    def _add_pid(candidate: Any) -> None:
        if isinstance(candidate, str):
            c = candidate.strip()
            if c and c not in seen:
                seen.add(c)
                ordered_ids.append(c)

    _add_pid(portal_defaults.get("provider"))
    _add_pid(pi_cfg.get("defaultProvider"))
    for pid in models_by_provider:
        _add_pid(pid)
    for pid in auth_data:
        _add_pid(pid)
    for pid in custom_providers_raw:
        _add_pid(pid)
    for meta in _KNOWN_PROVIDERS:
        _add_pid(meta["id"])

    providers_out: list[dict[str, Any]] = []
    for pid in ordered_ids:
        meta = _KNOWN_BY_ID.get(pid)
        auth_entry = auth_data.get(pid) if isinstance(auth_data.get(pid), dict) else None
        custom_entry = (
            custom_providers_raw.get(pid)
            if isinstance(custom_providers_raw.get(pid), dict)
            else None
        )
        is_custom = bool(
            custom_entry
            and (
                isinstance(custom_entry.get("baseUrl"), str)
                and custom_entry["baseUrl"].strip()
                or isinstance(custom_entry.get("models"), list)
            )
        )
        env_var = _env_auth_for_provider(pid, env)
        prov_models = models_by_provider.get(pid, [])

        stored_type = str(auth_entry.get("type") or "") if auth_entry else ""
        has_stored_key = bool(
            auth_entry and stored_type == "api_key" and isinstance(auth_entry.get("key"), str) and auth_entry["key"].strip()
        )
        has_oauth = bool(auth_entry and stored_type == "oauth")
        oauth_expires_at: Optional[int] = None
        oauth_expired = False
        if has_oauth and isinstance(auth_entry.get("expires"), (int, float)):
            oauth_expires_at = int(auth_entry["expires"])
            oauth_expired = oauth_expires_at <= now_ms

        custom_info = _sanitize_custom_provider(custom_entry) if is_custom and custom_entry else None

        auth_status = "none"
        auth_detail = ""
        if has_oauth:
            auth_status = "oauth"
            auth_detail = "OAuth expired (refresh/re-auth in pi)" if oauth_expired else "OAuth in auth.json"
        elif has_stored_key:
            auth_status = "api_key"
            auth_detail = "Stored in auth.json"
        elif custom_info and custom_info["hasApiKey"]:
            auth_status = "api_key"
            auth_detail = (
                f"models.json ({custom_info['apiKeyRef']})"
                if custom_info["apiKeyRef"]
                else "Stored in models.json"
            )
        elif env_var:
            auth_status = "adc" if env_var == "gcloud ADC" else "env"
            auth_detail = env_var if env_var == "gcloud ADC" else f"Env: {env_var}"
        elif is_custom and custom_info and not custom_info["authHeader"]:
            auth_status = "no_auth"
            auth_detail = "Custom endpoint (no auth header)"
        elif prov_models:
            auth_status = "extension"
            auth_detail = "Registered by pi extension"

        source = "custom" if is_custom else ("builtin" if meta else "extension")
        configured = auth_status != "none" or bool(prov_models)
        can_set_api_key = source != "custom" and (
            meta is None or meta.get("authMode") != "oauth"
        )

        providers_out.append({
            "id": pid,
            "name": _display_provider_name(pid, custom_entry),
            "source": source,
            "configured": configured,
            "authStatus": auth_status,
            "authDetail": auth_detail,
            "envVars": meta["envVars"] if meta else [],
            "placeholder": meta["placeholder"] if meta else "",
            "hint": meta["hint"] if meta else ("Custom provider in models.json" if is_custom else "Discovered via pi extension / auth"),
            "hasStoredCredential": has_stored_key or has_oauth,
            "storedCredentialType": stored_type or None,
            "oauthExpiresAt": oauth_expires_at,
            "oauthExpired": oauth_expired,
            "canSetApiKey": can_set_api_key,
            "isDefault": pid == portal_defaults.get("provider"),
            "modelCount": len(prov_models) if live_discovered else len((custom_info or {}).get("models") or []),
            "customConfig": custom_info,
        })

    # Configured / active providers first, then built-ins in catalog order.
    providers_out.sort(key=lambda p: (not p["isDefault"], not p["configured"], p["source"] == "builtin"))

    return {
        "providers": providers_out,
        "models": live_models,
        "liveDiscovered": live_discovered,
        "discoveredFrom": discovered_from,
        "discoveryError": discovery_error,
        "defaults": {
            "settings": get_settings(),
            "stored": get_stored_settings(),
            "defaults": portal_defaults,
            "piSettingsPath": pi_settings_path(),
            "piAuthPath": pi_auth_path(),
            "piModelsPath": pi_models_path(),
        },
    }


def save_provider_credential(provider: str, api_key: str) -> dict[str, Any]:
    pid = _validate_provider_id(provider, custom=False)
    key = api_key.strip() if isinstance(api_key, str) else ""
    if not key:
        raise ValueError("API key is required")

    path = pi_auth_path()
    with _auth_lock:
        data = _read_json_dict(path, strict=True)
        data[pid] = {"type": "api_key", "key": key}
        _write_json_atomic(path, data, mode=0o600)

    _invalidate_discovery_cache()
    reload_info = sessions.reload_idle()
    return {"ok": True, "provider": pid, "reload": reload_info}


def delete_provider_credential(provider: str) -> dict[str, Any]:
    pid = _validate_provider_id(provider, custom=False)
    path = pi_auth_path()
    removed = False
    with _auth_lock:
        if os.path.exists(path):
            data = _read_json_dict(path, strict=True)
            if pid in data:
                data.pop(pid, None)
                removed = True
                _write_json_atomic(path, data, mode=0o600)

    _invalidate_discovery_cache()
    reload_info = sessions.reload_idle()
    return {"ok": True, "provider": pid, "removed": removed, "reload": reload_info}


def _normalize_custom_model_input(raw_models: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_models, list) or not raw_models:
        raise ValueError("At least one model definition is required")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_models:
        if not isinstance(item, dict):
            raise ValueError("Each model entry must be an object")
        mid = (item.get("id") or "").strip() if isinstance(item.get("id"), str) else ""
        if not mid:
            raise ValueError("Each model must have a non-empty id")
        if mid in seen:
            raise ValueError(f"Duplicate model id: {mid}")
        seen.add(mid)
        name = (item.get("name") or "").strip() if isinstance(item.get("name"), str) else ""
        ctx = item.get("contextWindow")
        max_tok = item.get("maxTokens")
        entry: dict[str, Any] = {
            "id": mid,
            "name": name or mid,
            "reasoning": bool(item.get("reasoning", False)),
            "input": ["text", "image"] if item.get("supportsImages") else (
                [str(x) for x in item["input"] if isinstance(x, str)] or ["text"]
                if isinstance(item.get("input"), list)
                else ["text"]
            ),
        }
        if ctx not in (None, ""):
            try:
                ctx_i = int(ctx)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid contextWindow for {mid}") from exc
            if ctx_i < 1024 or ctx_i > 10_000_000:
                raise ValueError(f"contextWindow for {mid} must be between 1,024 and 10,000,000")
            entry["contextWindow"] = ctx_i
        if max_tok not in (None, ""):
            try:
                max_i = int(max_tok)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid maxTokens for {mid}") from exc
            if max_i < 1 or max_i > 2_000_000:
                raise ValueError(f"maxTokens for {mid} must be positive")
            entry["maxTokens"] = max_i
        out.append(entry)
    return out


def save_custom_provider(provider: str, payload: dict[str, Any]) -> dict[str, Any]:
    pid = _validate_provider_id(provider, custom=True)
    if not isinstance(payload, dict):
        raise ValueError("Provider payload must be a JSON object")

    base_url = (payload.get("baseUrl") or "").strip() if isinstance(payload.get("baseUrl"), str) else ""
    parsed_url = urllib.parse.urlsplit(base_url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise ValueError("baseUrl must be an http:// or https:// URL")

    api = (payload.get("api") or "openai-completions").strip() if isinstance(payload.get("api"), str) else "openai-completions"
    if not api:
        raise ValueError("api is required")

    models = _normalize_custom_model_input(payload.get("models"))
    name = (payload.get("name") or "").strip() if isinstance(payload.get("name"), str) else ""
    auth_header = bool(payload.get("authHeader", False))
    api_key = payload.get("apiKey")
    clear_api_key = bool(payload.get("clearApiKey", False))

    path = pi_models_path()
    with _models_lock:
        data = _read_json_dict(path, strict=True)
        providers = data.get("providers")
        if not isinstance(providers, dict):
            providers = {}
            data["providers"] = providers

        prev = providers.get(pid) if isinstance(providers.get(pid), dict) else {}
        next_entry: dict[str, Any] = {
            "baseUrl": base_url,
            "api": api,
            "models": models,
        }
        if name:
            next_entry["name"] = name
        if auth_header:
            next_entry["authHeader"] = True

        explicit_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else ""
        prev_key = prev.get("apiKey").strip() if isinstance(prev.get("apiKey"), str) and prev["apiKey"].strip() else ""
        if explicit_key:
            next_entry["apiKey"] = explicit_key
        elif not clear_api_key and prev_key and not (auth_header and prev_key == _NO_AUTH_API_KEY_SENTINEL):
            next_entry["apiKey"] = prev_key
        elif not auth_header:
            # pi ignores models.json providers without a non-empty apiKey,
            # while only sending Authorization: Bearer when authHeader is true.
            next_entry["apiKey"] = _NO_AUTH_API_KEY_SENTINEL

        if isinstance(prev.get("modelOverrides"), dict) and prev["modelOverrides"]:
            next_entry["modelOverrides"] = prev["modelOverrides"]
        if isinstance(prev.get("headers"), dict) and prev["headers"]:
            next_entry["headers"] = prev["headers"]

        providers[pid] = next_entry
        _write_json_atomic(path, data)

    _invalidate_discovery_cache()
    reload_info = sessions.reload_idle()
    return {"ok": True, "provider": pid, "reload": reload_info}


def delete_custom_provider(provider: str) -> dict[str, Any]:
    pid = _validate_provider_id(provider, custom=False)
    path = pi_models_path()
    removed = False
    with _models_lock:
        if os.path.exists(path):
            data = _read_json_dict(path, strict=True)
            providers = data.get("providers")
            if isinstance(providers, dict) and pid in providers:
                entry = providers.get(pid)
                if isinstance(entry, dict) and isinstance(entry.get("modelOverrides"), dict) and entry["modelOverrides"]:
                    # Keep any per-model context overrides, removing custom endpoint definition.
                    providers[pid] = {"modelOverrides": entry["modelOverrides"]}
                else:
                    providers.pop(pid, None)
                removed = True
                _write_json_atomic(path, data)

    _invalidate_discovery_cache()
    reload_info = sessions.reload_idle()
    return {"ok": True, "provider": pid, "removed": removed, "reload": reload_info}


def _positive_int(raw: Any, *, min_val: int = 1, max_val: int = 10_000_000) -> Optional[int]:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = int(raw)
    if val < min_val or val > max_val:
        return None
    return val


def _resolve_key_value(raw_key: str, *, allow_error_on_missing_env: bool = True) -> Optional[str]:
    s = raw_key.strip()
    if not s or s == _NO_AUTH_API_KEY_SENTINEL:
        return None
    if s.startswith("!"):
        if allow_error_on_missing_env:
            raise ValueError(
                "Shell command (!...) keys are not executed during endpoint scan; enter a literal key or $ENV_VAR"
            )
        return None
    env_match = _ENV_REF_RE.match(s)
    if env_match:
        var_name = env_match.group(1)
        val = (os.environ.get(var_name) or "").strip()
        if not val and allow_error_on_missing_env:
            raise ValueError(f"Environment variable ${var_name} is not set")
        return val or None
    return s


def _resolve_scan_credentials(payload: dict[str, Any]) -> tuple[Optional[str], dict[str, str], bool]:
    raw_pid = payload.get("provider")
    pid = _validate_provider_id(raw_pid, custom=False) if isinstance(raw_pid, str) and raw_pid.strip() else ""
    explicit_auth = payload.get("authHeader")
    clear_api_key = bool(payload.get("clearApiKey", False))
    explicit_key = payload.get("apiKey") if isinstance(payload.get("apiKey"), str) else ""

    extra_headers: dict[str, str] = {}
    saved_entry: dict[str, Any] = {}
    if pid:
        models_data = _read_json_dict(pi_models_path(), strict=False)
        providers = models_data.get("providers") if isinstance(models_data.get("providers"), dict) else {}
        if isinstance(providers.get(pid), dict):
            saved_entry = providers[pid]
        if isinstance(saved_entry.get("headers"), dict):
            for k, v in saved_entry["headers"].items():
                if isinstance(k, str) and isinstance(v, str) and k.strip():
                    extra_headers[k.strip()] = v

    auth_header = (
        bool(explicit_auth)
        if isinstance(explicit_auth, bool)
        else bool(saved_entry.get("authHeader", False))
    )

    if explicit_key.strip():
        token = _resolve_key_value(explicit_key, allow_error_on_missing_env=True)
        return token, extra_headers, auth_header

    if clear_api_key:
        return None, extra_headers, auth_header

    if pid:
        saved_key = saved_entry.get("apiKey")
        if isinstance(saved_key, str) and saved_key.strip():
            token = _resolve_key_value(saved_key, allow_error_on_missing_env=False)
            if token:
                return token, extra_headers, auth_header
        auth_data = _read_json_dict(pi_auth_path(), strict=False)
        auth_entry = auth_data.get(pid) if isinstance(auth_data.get(pid), dict) else None
        if auth_entry and auth_entry.get("type") == "api_key" and isinstance(auth_entry.get("key"), str):
            val = auth_entry["key"].strip()
            if val:
                return val, extra_headers, auth_header

    return None, extra_headers, auth_header


def _scan_candidate_urls(base_url: str, api: str) -> list[tuple[str, str]]:
    parsed = urllib.parse.urlsplit(base_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("baseUrl must be an http:// or https:// URL")

    path = parsed.path.rstrip("/")
    for suffix in ("/chat/completions", "/completions", "/responses", "/messages"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break

    root = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", "")).rstrip("/")
    origin = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))

    candidates: list[tuple[str, str]] = []

    def _add(url: str, mode: str) -> None:
        if (url, mode) not in candidates:
            candidates.append((url, mode))

    if api == "anthropic-messages":
        if path.endswith("/v1") or path.endswith("/v1beta"):
            _add(f"{root}/models", "anthropic")
        else:
            _add(f"{root}/v1/models", "anthropic")
            _add(f"{root}/models", "anthropic")
    elif api == "google-generative-ai":
        if path.endswith("/v1beta") or path.endswith("/v1"):
            _add(f"{root}/models", "gemini")
        else:
            _add(f"{root}/models", "gemini")
            _add(f"{root}/v1beta/models", "gemini")
            _add(f"{root}/v1/models", "gemini")
    else:
        _add(f"{root}/models", "openai")
        if not path.endswith("/v1") and not path.endswith("/v1beta"):
            _add(f"{root}/v1/models", "openai")
            _add(f"{root}/api/tags", "ollama")
        else:
            _add(f"{root.rsplit('/', 1)[0]}/api/tags", "ollama")
        _add(f"{origin}/api/tags", "ollama")

    return candidates


def _build_scan_headers(
    mode: str,
    token: Optional[str],
    auth_header: bool,
    extra_headers: dict[str, str],
) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "pythagoras",
        **extra_headers,
    }
    if not token:
        return headers

    if mode == "anthropic":
        headers.setdefault("x-api-key", token)
        headers.setdefault("anthropic-version", "2023-06-01")
    elif mode == "gemini":
        if auth_header and token.startswith("ya29."):
            headers.setdefault("Authorization", f"Bearer {token}")
        else:
            headers.setdefault("x-goog-api-key", token)
    elif auth_header:
        headers.setdefault("Authorization", f"Bearer {token}")
    return headers


def _fetch_scan_json(url: str, headers: dict[str, str]) -> Any:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=_SCAN_TIMEOUT_SEC) as resp:
        raw = resp.read(_SCAN_MAX_BYTES + 1)
    if len(raw) > _SCAN_MAX_BYTES:
        raise ValueError("Endpoint /models response exceeded 8 MB limit")
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise ValueError("Endpoint did not return valid JSON") from exc


def _parse_scanned_models(
    payload: Any,
    mode: str,
    base_url: str,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    raw_items: Optional[list[Any]] = None
    next_url: Optional[str] = None

    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            raw_items = payload["data"]
        elif isinstance(payload.get("models"), list):
            raw_items = payload["models"]
        elif isinstance(payload.get("error"), dict) and payload["error"].get("message"):
            raise ValueError(str(payload["error"]["message"]))
        elif isinstance(payload.get("error"), str):
            raise ValueError(payload["error"])

        if mode == "anthropic" and payload.get("has_more") and isinstance(payload.get("last_id"), str):
            sep = "&" if "?" in base_url else "?"
            next_url = f"{base_url}{sep}after_id={urllib.parse.quote(payload['last_id'])}"
        elif mode == "gemini" and isinstance(payload.get("nextPageToken"), str) and payload["nextPageToken"].strip():
            sep = "&" if "?" in base_url else "?"
            next_url = f"{base_url}{sep}pageToken={urllib.parse.quote(payload['nextPageToken'].strip())}"
    elif isinstance(payload, list):
        raw_items = payload

    if raw_items is None:
        raise ValueError("Unexpected response shape (expected JSON 'data' or 'models' array)")

    out: list[dict[str, Any]] = []
    for item in raw_items:
        if isinstance(item, str):
            mid = item.strip()
            if mid:
                out.append({"id": mid, "name": mid, "reasoning": False})
            continue
        if not isinstance(item, dict):
            continue

        if mode == "gemini":
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and methods:
                if "generateContent" not in methods and "streamGenerateContent" not in methods:
                    continue

        raw_id = item.get("id") or item.get("model") or item.get("name")
        if not isinstance(raw_id, str) or not raw_id.strip():
            continue
        mid = raw_id.strip()
        if mode == "gemini" and mid.startswith("models/"):
            mid = mid[len("models/"):]

        display = item.get("display_name") or item.get("displayName") or item.get("name")
        name = display.strip() if isinstance(display, str) and display.strip() else mid
        if mode == "gemini" and name.startswith("models/"):
            name = name[len("models/"):]

        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        top_provider = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
        arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}

        ctx = (
            _positive_int(item.get("contextWindow"), min_val=1024, max_val=10_000_000)
            or _positive_int(item.get("context_length"), min_val=1024, max_val=10_000_000)
            or _positive_int(item.get("max_model_len"), min_val=1024, max_val=10_000_000)
            or _positive_int(item.get("inputTokenLimit"), min_val=1024, max_val=10_000_000)
            or _positive_int(meta.get("n_ctx_train"), min_val=1024, max_val=10_000_000)
            or _positive_int(top_provider.get("context_length"), min_val=1024, max_val=10_000_000)
        )
        max_tok = (
            _positive_int(item.get("maxTokens"), min_val=1, max_val=2_000_000)
            or _positive_int(item.get("max_tokens"), min_val=1, max_val=2_000_000)
            or _positive_int(item.get("max_output_tokens"), min_val=1, max_val=2_000_000)
            or _positive_int(item.get("outputTokenLimit"), min_val=1, max_val=2_000_000)
            or _positive_int(top_provider.get("max_completion_tokens"), min_val=1, max_val=2_000_000)
        )

        caps = item.get("capabilities")
        sup_params = item.get("supported_parameters")
        reasoning = bool(
            item.get("reasoning") is True
            or item.get("thinking") is True
            or (isinstance(sup_params, list) and "reasoning" in sup_params)
            or (isinstance(caps, list) and ("thinking" in caps or "reasoning" in caps))
            or (isinstance(caps, dict) and (caps.get("thinking") or caps.get("reasoning")))
        )

        input_mods = item.get("input") or arch.get("input_modalities")
        supports_image = bool(
            (isinstance(input_mods, list) and "image" in input_mods)
            or (isinstance(caps, list) and "vision" in caps)
            or (isinstance(caps, dict) and caps.get("vision"))
        )

        entry: dict[str, Any] = {
            "id": mid,
            "name": name,
            "reasoning": reasoning,
        }
        if ctx:
            entry["contextWindow"] = ctx
        if max_tok:
            entry["maxTokens"] = max_tok
        if supports_image:
            entry["input"] = ["text", "image"]
        out.append(entry)

    return out, next_url


def scan_provider_models(payload: dict[str, Any]) -> dict[str, Any]:
    """Probe a custom provider's HTTP endpoint to list available models."""
    if not isinstance(payload, dict):
        raise ValueError("Scan payload must be a JSON object")

    raw_base_url = (payload.get("baseUrl") or "").strip() if isinstance(payload.get("baseUrl"), str) else ""
    raw_pid = (payload.get("provider") or "").strip() if isinstance(payload.get("provider"), str) else ""
    raw_api = (payload.get("api") or "").strip() if isinstance(payload.get("api"), str) else ""

    if not raw_base_url and raw_pid:
        models_data = _read_json_dict(pi_models_path(), strict=False)
        providers = models_data.get("providers") if isinstance(models_data.get("providers"), dict) else {}
        saved = providers.get(raw_pid) if isinstance(providers.get(raw_pid), dict) else {}
        if isinstance(saved.get("baseUrl"), str):
            raw_base_url = saved["baseUrl"].strip()
        if not raw_api and isinstance(saved.get("api"), str):
            raw_api = saved["api"].strip()

    if not raw_base_url:
        raise ValueError("baseUrl is required to scan models")

    api = raw_api or "openai-completions"
    token, extra_headers, auth_header = _resolve_scan_credentials(payload)
    candidates = _scan_candidate_urls(raw_base_url, api)

    last_http_err: Optional[tuple[int, str, str]] = None
    for url, mode in candidates:
        headers = _build_scan_headers(mode, token, auth_header, extra_headers)
        try:
            page_url: Optional[str] = url
            seen_ids: set[str] = set()
            collected: list[dict[str, Any]] = []
            for _ in range(_SCAN_MAX_PAGES):
                if not page_url:
                    break
                data = _fetch_scan_json(page_url, headers)
                batch, page_url = _parse_scanned_models(data, mode, url)
                for m in batch:
                    if m["id"] not in seen_ids:
                        seen_ids.add(m["id"])
                        collected.append(m)
            return {
                "ok": True,
                "models": collected,
                "count": len(collected),
                "endpoint": url,
            }
        except urllib.error.HTTPError as exc:
            msg = ""
            try:
                raw_err = exc.read(1024).decode("utf-8", "replace").strip()
                try:
                    parsed = json.loads(raw_err)
                    eobj = parsed.get("error") if isinstance(parsed, dict) else None
                    if isinstance(eobj, dict) and isinstance(eobj.get("message"), str):
                        msg = eobj["message"].strip()
                    elif isinstance(eobj, str):
                        msg = eobj.strip()
                except ValueError:
                    msg = raw_err[:180]
            except Exception:
                pass
            finally:
                exc.close()
            suffix = f": {msg}" if msg else ""
            if exc.code in (401, 403):
                raise ValueError(
                    f"Authentication failed at {url} (HTTP {exc.code}){suffix}"
                ) from exc
            if exc.code in (404, 405, 501):
                last_http_err = (exc.code, url, suffix)
                continue
            raise ValueError(f"Endpoint {url} returned HTTP {exc.code}{suffix}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Could not reach {url}: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise ConnectionError(f"Could not reach {url}: {exc}") from exc

    code, url, suffix = last_http_err or (404, candidates[0][0], "")
    raise ValueError(f"Model listing endpoint not found (last tried {url}, HTTP {code}){suffix}")


def models_routes(app: App) -> None:
    @app.get("/api/models")
    def models_overview_get(req):
        refresh = req.query.get("refresh", "").strip().lower() in ("1", "true", "yes")
        session_id = req.query.get("sessionId", "").strip() or None
        return build_models_overview(refresh=refresh, session_id=session_id)

    @app.put("/api/models/credentials")
    def models_credential_put(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            result = save_provider_credential(body.get("provider"), body.get("apiKey"))
            overview = build_models_overview(refresh=True, prefer_probe=True)
            return {**result, **overview}
        except ValueError as exc:
            return error_response(400, str(exc))
        except OSError as exc:
            return error_response(500, str(exc))

    @app.delete("/api/models/credentials")
    def models_credential_delete(req):
        provider = req.query.get("provider", "").strip()
        try:
            result = delete_provider_credential(provider)
            overview = build_models_overview(refresh=True, prefer_probe=True)
            return {**result, **overview}
        except ValueError as exc:
            return error_response(400, str(exc))
        except OSError as exc:
            return error_response(500, str(exc))

    @app.post("/api/models/providers/scan")
    def models_provider_scan(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            return scan_provider_models(body)
        except ValueError as exc:
            return error_response(400, str(exc))
        except ConnectionError as exc:
            return error_response(502, str(exc))

    @app.put("/api/models/providers")
    def models_provider_put(req):
        body = req.json if isinstance(req.json, dict) else {}
        try:
            result = save_custom_provider(body.get("provider"), body)
            overview = build_models_overview(refresh=True, prefer_probe=True)
            return {**result, **overview}
        except ValueError as exc:
            return error_response(400, str(exc))
        except OSError as exc:
            return error_response(500, str(exc))

    @app.delete("/api/models/providers")
    def models_provider_delete(req):
        provider = req.query.get("provider", "").strip()
        try:
            result = delete_custom_provider(provider)
            overview = build_models_overview(refresh=True, prefer_probe=True)
            return {**result, **overview}
        except ValueError as exc:
            return error_response(400, str(exc))
        except OSError as exc:
            return error_response(500, str(exc))
