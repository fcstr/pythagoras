"""Lazy MCP tool discovery (`tool_search`) budget solver, lean startup skills
index, and per-model / default context window overrides.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from typing import Any, Optional

from .api_skills import DISABLED, builtin_skills_dir, skills_root
from .db import get_setting, put_setting
from .pi_settings import pi_agent_dir

# ---------------------------------------------------------------------------
# Lazy Tool Budget & Hysteresis Solver (port of tool-lazy.ts)
# ---------------------------------------------------------------------------

DEFAULT_LIMITS: dict[str, int] = {"tokens": 3000, "tools": 20}
RELEASE_AT = 0.8

_LIMITS_KEY = "lazy_tool_limits"
_MARKS_KEY = "lazy_tool_marks"
_LEAN_KEY = "lean_context"
_DEFAULT_CTX_KEY = "default_context_window"
_MODEL_CTX_KEY = "model_context_windows"

VALID_EXPOSURES = ("deferred", "codemode", "direct", "hidden")
MIN_CONTEXT_WINDOW = 1024
MAX_CONTEXT_WINDOW = 10_000_000

_models_lock = threading.Lock()


def tool_entry(name: str) -> str:
    return f"<tool>{name}"


def guess_tokens(name: str, description: str = "") -> int:
    return math.ceil((len(name) + len(description or "") + 160) / 4)


def parse_marks(raw: Any) -> dict[str, str]:
    val = raw
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError:
            return {}
    if not isinstance(val, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in val.items():
        if isinstance(k, str) and k.strip() and v in ("lazy", "direct"):
            out[k.strip()] = v
    return out


def parse_limits(raw: Any) -> dict[str, int]:
    val = raw
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError:
            return dict(DEFAULT_LIMITS)
    if not isinstance(val, dict):
        return dict(DEFAULT_LIMITS)

    def _clamp(v: Any, default: int, hi: int) -> int:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return default
        n = int(v)
        return max(0, min(hi, n))

    return {
        "tokens": _clamp(val.get("tokens"), DEFAULT_LIMITS["tokens"], 200_000),
        "tools": _clamp(val.get("tools"), DEFAULT_LIMITS["tools"], 500),
    }


def mark_of(tool: dict[str, Any], marks: dict[str, str]) -> Optional[str]:
    return marks.get(tool_entry(str(tool.get("name") or ""))) or marks.get(str(tool.get("set") or ""))


def is_lazy(tool: dict[str, Any], marks: dict[str, str], resolved: list[str]) -> bool:
    if not tool.get("allowed", True):
        return False
    m = mark_of(tool, marks)
    if m is not None:
        return m == "lazy"
    return bool(tool.get("auto", True)) and str(tool.get("set") or "") in resolved


def resolve_threshold(
    tools: list[dict[str, Any]],
    marks: dict[str, str],
    limits: dict[str, int],
    before: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Choose which tool sets go lazy so active declarations stay within `limits`.

    Uses 80% hysteresis (`RELEASE_AT`) so sets don't flap in and out on minor
    tool-list edits. Returns ``{"lazy": [...], "over": bool}``.
    """
    before = list(before or [])
    listed = [
        t for t in tools
        if t.get("counted", True) and not (t.get("allowed", True) and mark_of(t, marks) == "lazy")
    ]
    total_tokens = sum(int(t.get("tokens") or 0) for t in listed)
    total_count = len(listed)

    sets: dict[str, dict[str, Any]] = {}
    for t in tools:
        if not t.get("allowed", True):
            continue
        sname = str(t.get("set") or "")
        entry = sets.setdefault(sname, {"tokens": 0, "count": 0, "blocked": False})
        if not t.get("auto", True):
            entry["blocked"] = True
        elif mark_of(t, marks) is None and t.get("counted", True):
            entry["tokens"] += int(t.get("tokens") or 0)
            entry["count"] += 1

    candidates = [
        {"name": name, **info}
        for name, info in sets.items()
        if not info["blocked"] and name not in marks and info["count"] > 0
    ]

    lim_tokens = int(limits.get("tokens") or 0)
    lim_tools = int(limits.get("tools") or 0)

    def within(tok: int, cnt: int, share: float) -> bool:
        ok_t = (lim_tokens == 0) or (tok <= lim_tokens * share)
        ok_c = (lim_tools == 0) or (cnt <= lim_tools * share)
        return ok_t and ok_c

    lazy: dict[str, dict[str, Any]] = {}
    for name in before:
        found = next((c for c in candidates if c["name"] == name), None)
        if found:
            lazy[name] = found
            total_tokens -= found["tokens"]
            total_count -= found["count"]

    # Release previously lazy sets (smallest first) only once comfortably under 80%.
    for one in sorted(lazy.values(), key=lambda c: (c["tokens"], c["name"])):
        if within(total_tokens + one["tokens"], total_count + one["count"], RELEASE_AT):
            del lazy[one["name"]]
            total_tokens += one["tokens"]
            total_count += one["count"]

    # Evict largest remaining sets until within limits.
    while not within(total_tokens, total_count, 1.0):
        remaining = [c for c in candidates if c["name"] not in lazy]
        if not remaining:
            break
        remaining.sort(key=lambda c: (-c["tokens"], c["name"]))
        pick = remaining[0]
        lazy[pick["name"]] = pick
        total_tokens -= pick["tokens"]
        total_count -= pick["count"]

    return {
        "lazy": sorted(lazy.keys()),
        "over": not within(total_tokens, total_count, 1.0),
    }


def get_lazy_config() -> dict[str, Any]:
    return {
        "limits": parse_limits(get_setting(_LIMITS_KEY)),
        "marks": parse_marks(get_setting(_MARKS_KEY)),
    }


def set_lazy_config(
    *,
    limits: Optional[dict[str, Any]] = None,
    marks: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if limits is not None:
        put_setting(_LIMITS_KEY, json.dumps(parse_limits(limits)))
    if marks is not None:
        put_setting(_MARKS_KEY, json.dumps(parse_marks(marks)))
    return get_lazy_config()


# ---------------------------------------------------------------------------
# Lean Startup Context (One-Liner Skill Listing)
# ---------------------------------------------------------------------------

def get_lean_context() -> bool:
    return (get_setting(_LEAN_KEY) or "0") == "1"


def set_lean_context(enabled: bool) -> bool:
    put_setting(_LEAN_KEY, "1" if enabled else "0")
    return enabled


def _scan_enabled_skills() -> list[dict[str, Any]]:
    """Collect enabled SKILL.md entries from builtin and agent skill folders."""
    dirs: list[str] = []
    b = builtin_skills_dir()
    if b:
        dirs.append(b)
    dirs.append(skills_root())

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for root in dirs:
        if not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            folder = os.path.join(root, entry)
            if not os.path.isdir(folder):
                continue
            if os.path.isfile(os.path.join(folder, DISABLED)):
                continue
            md_path = os.path.join(folder, "SKILL.md")
            if not os.path.isfile(md_path):
                continue
            try:
                with open(md_path, encoding="utf-8", errors="replace") as f:
                    body = f.read()
            except OSError:
                continue
            name = entry
            desc = ""
            fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", body)
            if fm:
                block = fm.group(1)
                mn = re.search(r"^name\s*:\s*(.+)$", block, re.MULTILINE)
                md = re.search(r"^description\s*:\s*(.+)$", block, re.MULTILINE)
                if mn:
                    name = mn.group(1).strip().strip("\"'") or entry
                if md:
                    desc = md.group(1).strip().strip("\"'")
            if name in seen:
                continue
            seen.add(name)
            items.append({
                "name": name,
                "description": desc or f"Skill in {entry}",
                "path": os.path.abspath(md_path),
                "chars": len(body),
            })
    return items


def build_lean_skills_prompt() -> tuple[str, dict[str, int]]:
    """Return a compact one-liner skill catalog plus token-saving stats."""
    skills = _scan_enabled_skills()
    full_chars = sum(s["chars"] for s in skills)
    if not skills:
        return "", {"skillsCount": 0, "fullChars": 0, "leanChars": 0, "savedTokens": 0}
    lines = [
        "Available skills (lean index — use the `read` tool on a skill's SKILL.md only when relevant to the task):"
    ]
    for s in skills:
        desc = re.sub(r"\s+", " ", s["description"]).strip()[:140]
        lines.append(f"- {s['name']}: {desc} ({s['path']})")
    prompt = "\n".join(lines)
    lean_chars = len(prompt)
    saved_tokens = max(0, (full_chars - lean_chars) // 4)
    return prompt, {
        "skillsCount": len(skills),
        "fullChars": full_chars,
        "leanChars": lean_chars,
        "savedTokens": saved_tokens,
    }


# ---------------------------------------------------------------------------
# Per-Model & Default Context Windows (with models.json override sync)
# ---------------------------------------------------------------------------

def pi_models_path() -> str:
    return os.path.join(pi_agent_dir(), "models.json")


def _parse_window(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float, str)):
        raise ValueError("Context window must be a positive integer")
    try:
        n = int(val)
    except (TypeError, ValueError) as e:
        raise ValueError("Context window must be a positive integer") from e
    if n < MIN_CONTEXT_WINDOW or n > MAX_CONTEXT_WINDOW:
        raise ValueError(
            f"Context window must be between {MIN_CONTEXT_WINDOW:,} and {MAX_CONTEXT_WINDOW:,} tokens"
        )
    return n


def get_context_window_config() -> dict[str, Any]:
    raw_default = get_setting(_DEFAULT_CTX_KEY)
    default_ctx: Optional[int] = None
    if raw_default:
        try:
            default_ctx = _parse_window(raw_default)
        except ValueError:
            default_ctx = None

    overrides: dict[str, int] = {}
    raw_map = get_setting(_MODEL_CTX_KEY)
    if raw_map:
        try:
            parsed = json.loads(raw_map)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if isinstance(k, str) and k.strip():
                        try:
                            n = _parse_window(v)
                            if n is not None:
                                overrides[k.strip()] = n
                        except ValueError:
                            pass
        except ValueError:
            pass
    return {"defaultContextWindow": default_ctx, "overrides": overrides}


def set_default_context_window(value: Any) -> Optional[int]:
    parsed = _parse_window(value)
    put_setting(_DEFAULT_CTX_KEY, str(parsed) if parsed is not None else "")
    return parsed


def _sync_models_json_override(spec: str, tokens: Optional[int]) -> None:
    """Best-effort sync of `contextWindow` into pi's `~/.pi/agent/models.json` `modelOverrides`."""
    if "/" not in spec:
        return
    provider, model_id = spec.split("/", 1)
    provider = provider.strip()
    model_id = model_id.strip()
    if not provider or not model_id:
        return
    path = pi_models_path()
    with _models_lock:
        data: dict[str, Any] = {}
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                return
        providers = data.get("providers")
        if not isinstance(providers, dict):
            if tokens is None:
                return
            providers = {}
            data["providers"] = providers
        prov = providers.get(provider)
        if not isinstance(prov, dict):
            if tokens is None:
                return
            prov = {}
            providers[provider] = prov

        # If provider defines an explicit custom `models` list containing model_id, update it directly.
        updated_custom = False
        if isinstance(prov.get("models"), list):
            for entry in prov["models"]:
                if isinstance(entry, dict) and entry.get("id") == model_id:
                    if tokens is not None:
                        entry["contextWindow"] = tokens
                    else:
                        entry.pop("contextWindow", None)
                    updated_custom = True
                    break

        if not updated_custom:
            mo = prov.get("modelOverrides")
            if not isinstance(mo, dict):
                if tokens is None:
                    return
                mo = {}
                prov["modelOverrides"] = mo
            if tokens is not None:
                cur = mo.get(model_id) if isinstance(mo.get(model_id), dict) else {}
                mo[model_id] = {**cur, "contextWindow": tokens}
            elif model_id in mo and isinstance(mo[model_id], dict):
                mo[model_id].pop("contextWindow", None)
                if not mo[model_id]:
                    mo.pop(model_id, None)
                if not mo:
                    prov.pop("modelOverrides", None)
                if not prov:
                    providers.pop(provider, None)

        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, path)


def set_model_context_window(spec: str, value: Any) -> dict[str, Any]:
    clean = spec.strip()
    if not clean:
        raise ValueError("Model identifier is required (e.g. provider/modelId)")
    tokens = _parse_window(value)
    if tokens is None:
        raise ValueError("Context window is required")
    cfg = get_context_window_config()
    overrides = dict(cfg["overrides"])
    overrides[clean] = tokens
    put_setting(_MODEL_CTX_KEY, json.dumps(overrides))
    try:
        _sync_models_json_override(clean, tokens)
    except Exception:
        pass
    return get_context_window_config()


def delete_model_context_window(spec: str) -> dict[str, Any]:
    clean = spec.strip()
    cfg = get_context_window_config()
    overrides = dict(cfg["overrides"])
    overrides.pop(clean, None)
    put_setting(_MODEL_CTX_KEY, json.dumps(overrides))
    try:
        _sync_models_json_override(clean, None)
    except Exception:
        pass
    return get_context_window_config()


def effective_context_window(
    provider: Optional[str],
    model_id: Optional[str],
    reported: Optional[int] = None,
) -> Optional[int]:
    """Resolve effective context window: per-model override > reported (>0) > portal default."""
    cfg = get_context_window_config()
    overrides = cfg["overrides"]
    candidates = []
    if provider and model_id:
        candidates.append(f"{provider}/{model_id}")
    if model_id:
        candidates.append(model_id)
    for key in candidates:
        if key in overrides:
            return overrides[key]
    if isinstance(reported, (int, float)) and reported > 0:
        return int(reported)
    return cfg["defaultContextWindow"]
