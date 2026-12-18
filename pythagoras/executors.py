"""How pi is launched for a session — port of executors/index.ts.

Two kinds:

* `host` runs pi as a child process of the portal, working directly on the
  mounted workspace directories. Fast and simple; pi has the portal's own
  permissions, so this assumes you trust the tasks you submit. (The JS portal
  prefers pi's in-process SDK here; that SDK is JavaScript, so the Python port
  always uses the RPC child process — one code path for both executors.)
* `container` runs pi inside a throwaway Docker container with only the
  workspace directory mounted, so a task cannot reach the rest of the host.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
from typing import Optional

from .pi_rpc import PiRpcClient

EXECUTOR_KIND = os.environ.get("EXECUTOR", "host")
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def resolve_pi_bin() -> str:
    """Locate the `pi` CLI binary from env, PATH, or local node_modules."""
    override = os.environ.get("PI_BIN", "").strip()
    if override:
        return override
    found = shutil.which("pi")
    if found:
        return found
    bin_names = ("pi.exe", "pi.cmd", "pi") if os.name == "nt" else ("pi",)
    local_candidates: list[str] = []
    for name in bin_names:
        local_candidates.append(os.path.join(_REPO_ROOT, "node_modules", ".bin", name))
    for name in bin_names:
        local_candidates.extend(
            sorted(
                glob.glob(
                    os.path.join(
                        _REPO_ROOT,
                        "node_modules",
                        ".bun",
                        "*pi-coding-agent*",
                        "node_modules",
                        ".bin",
                        name,
                    )
                )
            )
        )
    for candidate in local_candidates:
        if os.path.isfile(candidate) and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return candidate
    return "pi"


def _is_placeholder_key(val: str) -> bool:
    v = val.strip()
    return not v or v == "MY_GEMINI_API_KEY" or (v.startswith("<") and v.endswith(">"))


def _looks_like_google_key(val: str) -> bool:
    v = val.strip()
    return v.startswith("AIza") or v.startswith("AQ.")


def resolve_gemini_key(env: Optional[dict] = None) -> str:
    src = env if env is not None else os.environ
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (src.get(name) or "").strip()
        if not _is_placeholder_key(val):
            return val
    # If the user pasted a Google/Gemini key into OPENROUTER_API_KEY because
    # OpenRouter was the default field, route it to Google automatically.
    openrouter = (src.get("OPENROUTER_API_KEY") or "").strip()
    if _looks_like_google_key(openrouter):
        return openrouter
    return ""


def has_real_gemini_key(env: Optional[dict] = None) -> bool:
    return bool(resolve_gemini_key(env))


def has_real_openrouter_key(env: Optional[dict] = None) -> bool:
    src = env if env is not None else os.environ
    val = (src.get("OPENROUTER_API_KEY") or "").strip()
    if _is_placeholder_key(val) or _looks_like_google_key(val):
        return False
    return True


_PI_EXTENSIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pi_extensions")
_PRIMARY_CONTEXT_FILES = ("SOUL.md", "PrimaryUser.md", "MEMORY.md")
_SHARED_CONTEXT_FILES = ("SOUL.md", "TEAM.md")
_KANBAN_TOOL_SET = frozenset({
    "kanban_boards",
    "kanban_board",
    "kanban_create_board",
    "kanban_add_column",
    "kanban_add_card",
    "kanban_update_card",
    "kanban_move_card",
    "kanban_archive_card",
})
_DOCS_TOOL_SET = frozenset({
    "doc_list",
    "doc_read",
    "doc_create",
    "doc_edit",
    "doc_comment",
})
_MEDIA_TOOL_SET = frozenset({
    "generate_image",
    "edit_image",
    "generate_video",
    "show_image",
    "show_video",
})
_SEMANTIC_TOOL_SET = frozenset({
    "semantic_map",
    "semantic_search",
    "semantic_navigate",
    "semantic_expand",
    "semantic_recall",
})


def agent_context_files(agent_home_dir: Optional[str], role: Optional[str] = None) -> list[str]:
    """Return existing agent context files to append to pi's system prompt."""
    if not agent_home_dir or not os.path.isdir(agent_home_dir):
        return []
    names = _PRIMARY_CONTEXT_FILES if (not role or role == "primary") else _SHARED_CONTEXT_FILES
    out: list[str] = []
    for name in names:
        candidate = os.path.join(agent_home_dir, name)
        if os.path.isfile(candidate):
            out.append(candidate)
    return out


def _has_existing_session_files(directory: Optional[str]) -> bool:
    if not directory or not os.path.isdir(directory):
        return False
    try:
        return any(name.endswith(".jsonl") for name in os.listdir(directory))
    except OSError:
        return False


def _pi_args(
    opts: dict,
    session_dir: str,
    *,
    host: bool = True,
    host_session_dir: Optional[str] = None,
) -> list[str]:
    # Deliberately omit --provider/--model here: pi treats an unknown CLI
    # provider (e.g. an offline local llama-server from settings.json) as a
    # fatal startup error (exit 1). Starting without those flags lets pi boot
    # cleanly onto an available fallback model, and apply_initial_model() then
    # requests the preferred provider/model via RPC set_model (which fails
    # softly without killing the process if that model is unavailable).
    args = ["--mode", "rpc", "--session-dir", session_dir]
    host_dir = host_session_dir or (session_dir if host else None)
    raw_session_file = (opts.get("sessionFile") or "").strip()
    if raw_session_file:
        if host:
            if os.path.isfile(raw_session_file):
                args.extend(["--session", raw_session_file])
            elif _has_existing_session_files(host_dir):
                args.append("--continue")
        else:
            base = os.path.basename(raw_session_file)
            if base and host_dir and os.path.isfile(os.path.join(host_dir, base)):
                args.extend(["--session", f"{session_dir.rstrip('/')}/{base}"])
            elif _has_existing_session_files(host_dir):
                args.append("--continue")
    elif _has_existing_session_files(host_dir):
        args.append("--continue")
    if host:
        for ctx_file in agent_context_files(opts.get("agentHome"), opts.get("role")):
            args.extend(["--append-system-prompt", ctx_file])
        mode_instr = (opts.get("modeInstructions") or "").strip()
        if mode_instr:
            args.extend(["--append-system-prompt", mode_instr])
        if opts.get("leanContext"):
            args.append("--no-skills")
            lean_skills = (opts.get("leanSkillsPrompt") or "").strip()
            if lean_skills:
                args.extend(["--append-system-prompt", lean_skills])
        guard_enabled = bool(opts.get("guardEnabled"))
        if guard_enabled:
            from .guard import OUTSIDE_CONTENT_GUIDELINE

            args.extend(["--append-system-prompt", OUTSIDE_CONTENT_GUIDELINE])
        sandbox_enabled = bool(
            opts.get("sandboxEnabled") and opts.get("sandboxWho") and opts.get("sandboxPiModule")
        )
        if sandbox_enabled:
            # Untrusted project files (.pi/extensions, .pi/settings.json, .pi/mcp.json)
            # would otherwise execute as the portal's root user.
            args.append("--no-approve")
            for skill_dir in opts.get("sandboxSkillPaths") or []:
                if isinstance(skill_dir, str) and skill_dir:
                    args.extend(["--skill", skill_dir])
        excluded = [str(t).strip() for t in (opts.get("excludeTools") or []) if str(t).strip()]
        excluded_set = set(excluded)
        if opts.get("sessionKind") == "heartbeat":
            ext = os.path.join(_PI_EXTENSIONS_DIR, "heartbeat-note.mjs")
            if os.path.isfile(ext):
                args.extend(["--tools", "read,grep,find,ls,note_activity", "-e", ext])
            else:
                args.extend(["--tools", "read,grep,find,ls"])
            if guard_enabled:
                gext = os.path.join(_PI_EXTENSIONS_DIR, "guard.mjs")
                if os.path.isfile(gext):
                    args.extend(["-e", gext])
            if sandbox_enabled:
                sext = os.path.join(_PI_EXTENSIONS_DIR, "sandbox-tools.mjs")
                if os.path.isfile(sext):
                    args.extend(["-e", sext])
        else:
            # Build explicit `+tool` modifiers for all non-excluded built-ins
            # and enabled portal extensions so:
            # 1. Optional built-ins (`grep`, `find`, `ls`) are enabled by default.
            # 2. Resuming an existing `.jsonl` session (`--session`/`--continue`)
            #    after leaving Plan mode or re-enabling a tool re-activates tools
            #    previously recorded in `toolsRemoved`, while remaining modifier-only
            #    (never an allowlist) so MCP and user extensions stay enabled.
            enabled_modifiers: list[str] = [
                f"+{t}"
                for t in ("read", "bash", "edit", "write", "grep", "find", "ls")
                if t not in excluded_set
            ]
            if opts.get("toolSearchEnabled") and "tool_search" not in excluded_set:
                enabled_modifiers.append("+tool_search")
            ext_args: list[str] = []
            if guard_enabled:
                gext = os.path.join(_PI_EXTENSIONS_DIR, "guard.mjs")
                if os.path.isfile(gext):
                    ext_args.extend(["-e", gext])
            if sandbox_enabled:
                sext = os.path.join(_PI_EXTENSIONS_DIR, "sandbox-tools.mjs")
                if os.path.isfile(sext):
                    ext_args.extend(["-e", sext])
            if opts.get("subagentEnabled") and not ({"subagent", "subagents"} <= excluded_set):
                ext = os.path.join(_PI_EXTENSIONS_DIR, "subagent.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    for t in ("subagent", "subagents"):
                        if t not in excluded_set:
                            enabled_modifiers.append(f"+{t}")
            if opts.get("askUserEnabled") and "ask_user" not in excluded_set:
                ext = os.path.join(_PI_EXTENSIONS_DIR, "ask-user.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    enabled_modifiers.append("+ask_user")
            if opts.get("chatHistoryEnabled") and "chat_history" not in excluded_set:
                ext = os.path.join(_PI_EXTENSIONS_DIR, "chat-history.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    enabled_modifiers.append("+chat_history")
            if opts.get("kanbanEnabled") and not (_KANBAN_TOOL_SET <= excluded_set):
                ext = os.path.join(_PI_EXTENSIONS_DIR, "kanban.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    for t in sorted(_KANBAN_TOOL_SET):
                        if t not in excluded_set:
                            enabled_modifiers.append(f"+{t}")
            if opts.get("docsEnabled") and not (_DOCS_TOOL_SET <= excluded_set):
                ext = os.path.join(_PI_EXTENSIONS_DIR, "docs.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    for t in sorted(_DOCS_TOOL_SET):
                        if t not in excluded_set:
                            enabled_modifiers.append(f"+{t}")
            if opts.get("mediaEnabled") and not (_MEDIA_TOOL_SET <= excluded_set):
                ext = os.path.join(_PI_EXTENSIONS_DIR, "media.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    for t in sorted(_MEDIA_TOOL_SET):
                        if t not in excluded_set:
                            enabled_modifiers.append(f"+{t}")
            raw_sem_tools = opts.get("semanticTools")
            semantic_compact_on = bool(opts.get("semanticCompactEnabled"))
            if isinstance(raw_sem_tools, (list, tuple, set)):
                active_sem_tools = [
                    t for t in sorted(set(str(x) for x in raw_sem_tools) & _SEMANTIC_TOOL_SET)
                    if t not in excluded_set
                ]
            else:
                semantic_tools_on = bool(opts.get("semanticToolsEnabled"))
                if semantic_tools_on:
                    active_sem_tools = [t for t in sorted(_SEMANTIC_TOOL_SET) if t not in excluded_set]
                elif semantic_compact_on and "semantic_recall" not in excluded_set:
                    active_sem_tools = ["semantic_recall"]
                else:
                    active_sem_tools = []
            if active_sem_tools or semantic_compact_on:
                ext = os.path.join(_PI_EXTENSIONS_DIR, "semantic.mjs")
                if os.path.isfile(ext):
                    ext_args.extend(["-e", ext])
                    for t in active_sem_tools:
                        enabled_modifiers.append(f"+{t}")
            if enabled_modifiers:
                args.extend(["--tools", ",".join(enabled_modifiers)])
            if excluded:
                args.extend(["--exclude-tools", ",".join(excluded)])
            args.extend(ext_args)
    return args


def apply_initial_model(client, opts: dict, *, label: str = "") -> None:
    """Best-effort RPC model/thinking selection right after `pi --mode rpc` starts."""
    provider = (opts.get("provider") or "").strip()
    model = (opts.get("model") or "").strip()
    thinking = (opts.get("thinkingLevel") or "").strip()
    prefix = f"[{label}] " if label else ""

    if model:
        target_provider = provider
        if not target_provider:
            try:
                res = client.send("get_available_models")
                models = (
                    ((res.get("data") or {}).get("models") or [])
                    if res.get("success") is not False
                    else []
                )
                matched = next((m for m in models if m.get("id") == model), None)
                target_provider = (matched or {}).get("provider") or ""
            except Exception:
                target_provider = ""
        if target_provider:
            try:
                res = client.send("set_model", {"provider": target_provider, "modelId": model})
                if res.get("success") is False:
                    err = res.get("error") or "unknown error"
                    print(
                        f"{prefix}requested model {target_provider}/{model} unavailable ({err}); "
                        "keeping pi's fallback model",
                        flush=True,
                    )
            except Exception as e:
                print(
                    f"{prefix}failed to select initial model {target_provider}/{model}: {e}",
                    flush=True,
                )

    if thinking:
        try:
            client.send("set_thinking_level", {"level": thinking})
        except Exception:
            pass


def _pi_env(opts: Optional[dict] = None) -> dict:
    env = dict(os.environ)
    gemini_key = resolve_gemini_key(env)
    if gemini_key:
        env["GEMINI_API_KEY"] = gemini_key
    elif _is_placeholder_key(env.get("GEMINI_API_KEY", "")):
        env.pop("GEMINI_API_KEY", None)
    if not has_real_openrouter_key(env):
        env.pop("OPENROUTER_API_KEY", None)
    # pi writes nothing interactive; make sure it never tries.
    env["CI"] = "1"
    env["TERM"] = "dumb"
    if opts:
        if opts.get("internalUrl"):
            env["PYTHAGORAS_INTERNAL_URL"] = str(opts["internalUrl"])
        if opts.get("internalToken"):
            env["PYTHAGORAS_INTERNAL_TOKEN"] = str(opts["internalToken"])
        if opts.get("agentId"):
            env["PYTHAGORAS_AGENT_ID"] = str(opts["agentId"])
        if opts.get("sessionId"):
            env["PYTHAGORAS_SESSION_ID"] = str(opts["sessionId"])
        if opts.get("subagentMode"):
            env["PYTHAGORAS_SUBAGENT_MODE"] = str(opts["subagentMode"])
        if opts.get("subagentMaxParallel"):
            env["PYTHAGORAS_SUBAGENT_MAX_PARALLEL"] = str(opts["subagentMaxParallel"])
        excluded = [str(t).strip() for t in (opts.get("excludeTools") or []) if str(t).strip()]
        if excluded:
            env["PYTHAGORAS_EXCLUDE_TOOLS"] = ",".join(excluded)
        if opts.get("sandboxEnabled") and opts.get("sandboxWho") and opts.get("sandboxPiModule"):
            env["PYTHAGORAS_SANDBOX_WHO"] = json.dumps(opts["sandboxWho"])
            env["PYTHAGORAS_SANDBOX_PI_MODULE"] = str(opts["sandboxPiModule"])
        else:
            env.pop("PYTHAGORAS_SANDBOX_WHO", None)
            env.pop("PYTHAGORAS_SANDBOX_PI_MODULE", None)
        raw_sem_tools = opts.get("semanticTools")
        if isinstance(raw_sem_tools, (list, tuple, set)):
            excluded_set = set(excluded)
            active_sem_tools = [
                t for t in sorted(set(str(x) for x in raw_sem_tools) & _SEMANTIC_TOOL_SET)
                if t not in excluded_set
            ]
            if active_sem_tools:
                env["PYTHAGORAS_SEMANTIC_TOOL_LIST"] = ",".join(active_sem_tools)
                env["PYTHAGORAS_SEMANTIC_TOOLS"] = "1"
            else:
                env.pop("PYTHAGORAS_SEMANTIC_TOOL_LIST", None)
                env.pop("PYTHAGORAS_SEMANTIC_TOOLS", None)
        else:
            env.pop("PYTHAGORAS_SEMANTIC_TOOL_LIST", None)
            if opts.get("semanticToolsEnabled"):
                env["PYTHAGORAS_SEMANTIC_TOOLS"] = "1"
            else:
                env.pop("PYTHAGORAS_SEMANTIC_TOOLS", None)
        if opts.get("semanticCompactEnabled"):
            env["PYTHAGORAS_SEMANTIC_COMPACT"] = "1"
        else:
            env.pop("PYTHAGORAS_SEMANTIC_COMPACT", None)
    return env


def build_host_launch_spec(opts: dict, session_root: str) -> dict:
    """Compute the exact `pi` argv and environment on the portal side.

    Sent to `pythagoras.runner` inside `launch_opts["launchSpec"]` so that even
    if the persistent runner daemon predates a live web-portal update, newly
    launched sessions still receive the updated portal's extensions, flags, and
    environment variables immediately.
    """
    session_dir = os.path.join(session_root, opts["sessionId"])
    return {
        "bin": resolve_pi_bin(),
        "args": _pi_args(opts, session_dir, host=True),
        "env": _pi_env(opts),
        "cwd": opts["workspacePath"],
    }


class HostExecutor:
    kind = "host"

    def __init__(self, session_root: str):
        self._session_root = session_root

    def launch(self, opts: dict) -> PiRpcClient:
        session_dir = os.path.join(self._session_root, opts["sessionId"])
        os.makedirs(session_dir, exist_ok=True)
        spec = opts.get("launchSpec")
        if (
            isinstance(spec, dict)
            and isinstance(spec.get("args"), list)
            and isinstance(spec.get("env"), dict)
        ):
            pi_bin = str(spec.get("bin") or resolve_pi_bin())
            argv = [pi_bin, *[str(a) for a in spec["args"]]]
            env = {str(k): str(v) for k, v in spec["env"].items()}
            cwd = str(spec.get("cwd") or opts["workspacePath"])
        else:
            argv = [resolve_pi_bin(), *_pi_args(opts, session_dir, host=True)]
            env = _pi_env(opts)
            cwd = opts["workspacePath"]
        child = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        return PiRpcClient(child)

    def cleanup(self, session_id: str) -> None:
        pass


class ContainerExecutor:
    """`docker run -i` keeps stdin open, which is what the JSONL protocol
    needs, and the container is labelled so a crashed portal can still find
    and reap it."""

    kind = "container"

    def __init__(self, image: str, session_root: str, limits: dict):
        self._image = image
        self._session_root = session_root
        self._limits = limits

    def launch(self, opts: dict) -> PiRpcClient:
        container_name = f"pythagoras-{opts['sessionId']}"
        session_dir = os.path.join(self._session_root, opts["sessionId"])
        os.makedirs(session_dir, exist_ok=True)

        passthrough: list[str] = []
        gemini_key = resolve_gemini_key()
        if gemini_key:
            passthrough += ["-e", f"GEMINI_API_KEY={gemini_key}"]
        for key in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "PI_PROVIDER", "PI_MODEL"):
            if os.environ.get(key):
                if key == "OPENROUTER_API_KEY" and not has_real_openrouter_key():
                    continue
                passthrough += ["-e", f"{key}={os.environ[key]}"]

        args = [
            "docker", "run", "-i", "--rm",
            "--name", container_name,
            "--label", f"pythagoras.session={opts['sessionId']}",
            "--label", "pythagoras.managed=true",
            "-w", "/workspace",
            "-v", f"{opts['workspacePath']}:/workspace",
            "-v", f"{session_dir}:/sessions",
            # Same hardening posture as the sandboxes: no extra capabilities, no
            # privilege escalation, and hard resource ceilings.
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--memory", f"{self._limits['memoryMb']}m",
            "--memory-swap", f"{self._limits['memoryMb']}m",
            "--cpus", str(self._limits["cpus"]),
            "--pids-limit", str(self._limits["pidsLimit"]),
            *passthrough,
            self._image,
            "pi", *_pi_args(opts, "/sessions", host=False, host_session_dir=session_dir),
        ]
        child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, bufsize=0)
        return PiRpcClient(child)

    def cleanup(self, session_id: str) -> None:
        subprocess.run(["docker", "rm", "-f", f"pythagoras-{session_id}"],
                       capture_output=True, timeout=30)


def build_executor(kind: Optional[str] = None, session_root: str = "./data/sessions"):
    kind = kind or EXECUTOR_KIND
    if kind == "container":
        return ContainerExecutor(
            os.environ.get("PI_IMAGE", "pythagoras-runner:latest"),
            session_root,
            {
                "memoryMb": int(os.environ.get("TASK_MEMORY_MB", "2048")),
                "cpus": int(os.environ.get("TASK_CPUS", "2")),
                "pidsLimit": int(os.environ.get("TASK_PIDS_LIMIT", "512")),
            },
        )
    return HostExecutor(session_root)
