"""OS-level agent sandbox — policy, per-agent Linux identities, filesystem ACLs, and trusted commands.

When enabled on Linux (as root, e.g. in the Docker container):

- Every agent gets its own unprivileged Linux user/group (``pi-agent-<hash>``)
  and its own ``HOME``/``TMPDIR`` under ``<DATA_DIR>/sandbox-home/<agentId>``,
  while sharing the ``pi-sandbox`` secondary group for collaborative Projects.
- Built-in pi tools (``bash``, ``read``, ``write``, ``edit``, ``ls``, ``grep``,
  ``find``) execute as that agent's OS user via ``setpriv --inh-caps=-all``
  with a scrubbed environment (no portal secrets, tokens, or provider API keys),
  so the kernel enforces every path rule even against scripts or symlinks.
- Trusted commands live in ``<DATA_DIR>/trusted`` (root-owned, unmodifiable by
  agents) and run via ``sudo -n -u pi-tools`` through a validated sudoers file;
  only ``pi-tools`` can read ``<DATA_DIR>/.secrets``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from typing import Any, Optional

from .agents import agents_root, agent_of, list_agents
from .db import get_setting, put_setting

try:
    import grp
    import pwd
except ImportError:  # pragma: no cover - non-POSIX
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]

TOOLS_USER = "pi-tools"
SANDBOX_GROUP = "pi-sandbox"
FIRST_ID = 10100
IDS_SETTING = "sandbox_agent_ids"
SUDOERS_PATH = "/etc/sudoers.d/pythagoras-sandbox"
WRAPPER_MARK = "# pythagoras sandbox: generated"

_ACCESS_VALUES = ("none", "read", "write")
_CMD_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$", re.IGNORECASE)


def _data_dir() -> str:
    return os.path.abspath(os.environ.get("DATA_DIR", "./data"))


def _bin_dir() -> str:
    return os.path.abspath(os.environ.get("BIN_DIR") or os.path.join(_data_dir(), "bin"))


def trusted_dir() -> str:
    return os.path.join(_data_dir(), "trusted")


def secrets_dir() -> str:
    return os.path.join(_data_dir(), ".secrets")


def sandbox_home_root() -> str:
    return os.path.join(_data_dir(), "sandbox-home")


def state_dir() -> str:
    return os.path.join(_data_dir(), "sandbox")


def on_flag_path() -> str:
    return os.path.join(state_dir(), "enabled")


def default_rules() -> list[dict[str, str]]:
    data = _data_dir()
    workspace = os.path.abspath(
        os.environ.get("WORKSPACE_ROOT") or os.environ.get("WORKSPACES_DIR") or os.path.join(data, "workspaces")
    )
    session_dir = os.path.abspath(os.environ.get("SESSION_DIR") or os.path.join(data, "sessions"))
    home = os.path.abspath(os.environ.get("HOME", "/data/home"))
    return [
        {"path": workspace, "access": "write", "note": "The projects."},
        {"path": _bin_dir(), "access": "read", "note": "Commands on PATH: run, not changed."},
        {"path": secrets_dir(), "access": "none", "note": "Keys for trusted commands."},
        {"path": os.path.join(data, "portal.db"), "access": "none", "note": "The portal's database, with its settings."},
        {"path": os.path.join(data, "run"), "access": "none", "note": "Runner socket and internal callback token."},
        {"path": home, "access": "none", "note": "The portal's HOME: pi's auth.json, SSH keys, packages."},
        {"path": session_dir, "access": "none", "note": "Every chat's transcript."},
        {"path": os.path.join(data, "backups"), "access": "none", "note": "Database backups."},
        {"path": "/certs", "access": "none", "note": "The portal's TLS key."},
    ]


def default_policy() -> dict[str, Any]:
    return {"enabled": False, "rules": default_rules(), "trusted": []}


def parse_policy(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("A sandbox policy must be an object")
    if not isinstance(value.get("enabled"), bool):
        raise ValueError("enabled must be true or false")
    raw_rules = value.get("rules")
    if not isinstance(raw_rules, list) or len(raw_rules) > 200:
        raise ValueError("rules must be a list of at most 200 entries")

    seen_paths: set[str] = set()
    rules: list[dict[str, str]] = []
    for r in raw_rules:
        if not isinstance(r, dict):
            raise ValueError("Each rule must be an object")
        raw_p = r.get("path", "")
        p = raw_p.strip() if isinstance(raw_p, str) else ""
        if not p or not os.path.isabs(p):
            raise ValueError(f'"{p}" is not an absolute path')
        clean = os.path.abspath(p)
        if clean == "/":
            raise ValueError("The whole filesystem cannot be one rule")
        access = r.get("access")
        if access not in _ACCESS_VALUES:
            raise ValueError(f"{clean}: access must be none, read or write")
        if clean in seen_paths:
            raise ValueError(f"{clean} is listed twice")
        seen_paths.add(clean)
        entry: dict[str, str] = {"path": clean, "access": str(access)}
        note = r.get("note")
        if isinstance(note, str) and note.strip():
            entry["note"] = note.strip()[:200]
        rules.append(entry)

    raw_trusted = value.get("trusted")
    if not isinstance(raw_trusted, list) or len(raw_trusted) > 100:
        raise ValueError("trusted must be a list of at most 100 entries")

    tdir = trusted_dir()
    seen_names: set[str] = set()
    trusted: list[dict[str, str]] = []
    for t in raw_trusted:
        if not isinstance(t, dict):
            raise ValueError("Each trusted command must be an object")
        raw_name = t.get("name", "")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not _CMD_NAME_RE.match(name):
            raise ValueError(f'"{name}" is not a valid command name (letters, digits, dot, dash, underscore)')
        if name in seen_names:
            raise ValueError(f"{name} is listed twice")
        seen_names.add(name)
        raw_script = t.get("script")
        script_part = raw_script.strip() if isinstance(raw_script, str) and raw_script.strip() else name
        script = os.path.abspath(os.path.join(tdir, script_part))
        if os.path.dirname(script) != os.path.abspath(tdir):
            raise ValueError(f"{name}: its script must live directly inside {tdir}")
        trusted.append({"name": name, "script": script})

    return {"enabled": value["enabled"], "rules": rules, "trusted": trusted}


def sandbox_policy() -> dict[str, Any]:
    try:
        saved = get_setting("sandbox")
        if not saved:
            return default_policy()
        return parse_policy(json.loads(saved))
    except Exception:
        return default_policy()


def save_sandbox_policy(policy: dict[str, Any]) -> None:
    put_setting("sandbox", json.dumps(policy))


def id_of(kind: str, name: str) -> Optional[int]:
    try:
        if kind == "user" and pwd is not None:
            if name.isdigit():
                return pwd.getpwuid(int(name)).pw_uid
            return pwd.getpwnam(name).pw_uid
        if kind == "group" and grp is not None:
            if name.isdigit():
                return grp.getgrgid(int(name)).gr_gid
            return grp.getgrnam(name).gr_gid
    except KeyError:
        return None
    except Exception:
        return None
    return None


def _has_binary(*names: str) -> Optional[str]:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
        for d in ("/usr/bin", "/bin", "/usr/sbin", "/sbin"):
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


def sandbox_support() -> dict[str, Any]:
    if sys.platform != "linux":
        return {"available": False, "reason": "The sandbox needs Linux: it runs the agent as an unprivileged OS user."}
    if os.geteuid() != 0:
        return {
            "available": False,
            "reason": "The portal runs as a non-root user that cannot switch UIDs: the sandbox needs root, as the Docker image runs.",
        }
    tools_uid = id_of("user", TOOLS_USER)
    group_gid = id_of("group", SANDBOX_GROUP)
    if tools_uid is None or group_gid is None:
        return {
            "available": False,
            "reason": (
                f"The user {TOOLS_USER} and the group {SANDBOX_GROUP} do not exist here. "
                "The Docker image creates them automatically; on a host install, create them manually."
            ),
        }
    for req in (("setpriv",), ("sudo",), ("useradd", "adduser"), ("groupadd", "addgroup")):
        if not _has_binary(*req):
            return {"available": False, "reason": f"{req[0]} is not installed."}
    return {"available": True, "ids": {"tools": tools_uid, "group": group_gid}}


def sandbox_on() -> bool:
    return bool(sandbox_policy().get("enabled")) and bool(sandbox_support().get("available"))


def rule_for(policy: dict[str, Any], target: str) -> Optional[dict[str, str]]:
    clean = os.path.abspath(target)
    best: Optional[dict[str, str]] = None
    for rule in policy.get("rules", []):
        rp = rule["path"]
        prefix = rp if rp.endswith("/") else rp + "/"
        if clean == rp or clean.startswith(prefix):
            if best is None or len(rp) > len(best["path"]):
                best = rule
    return best


# ---------------------------------------------------------------------------
# Per-Agent OS Identities
# ---------------------------------------------------------------------------

def user_for(agent_id: str) -> str:
    digest = hashlib.sha256(agent_id.encode("utf-8")).hexdigest()[:8]
    return f"pi-agent-{digest}"


def _saved_agent_ids() -> dict[str, int]:
    try:
        parsed = json.loads(get_setting(IDS_SETTING) or "{}")
        if isinstance(parsed, dict):
            return {str(k): int(v) for k, v in parsed.items() if isinstance(v, int)}
    except Exception:
        pass
    return {}


def _id_for_agent(agent_id: str) -> int:
    all_ids = _saved_agent_ids()
    if agent_id in all_ids:
        return all_ids[agent_id]
    used = set(all_ids.values())
    existing = id_of("user", user_for(agent_id))
    if existing is not None and existing not in used:
        all_ids[agent_id] = existing
        put_setting(IDS_SETTING, json.dumps(all_ids))
        return existing
    nxt = FIRST_ID
    while nxt in used or id_of("user", str(nxt)) is not None or id_of("group", str(nxt)) is not None:
        nxt += 1
    all_ids[agent_id] = nxt
    put_setting(IDS_SETTING, json.dumps(all_ids))
    return nxt


def _ensure_user(user: str, uid: int, shared_gid: int, home: str) -> None:
    for kind in ("user", "group"):
        has = id_of(kind, user)
        if has is not None and has != uid:
            raise RuntimeError(f"The {kind} {user} already exists with id {has}, not {uid}")
    if id_of("group", user) is None:
        groupadd = _has_binary("groupadd")
        if groupadd:
            subprocess.run([groupadd, "--gid", str(uid), user], check=True)
        else:
            addgroup = _has_binary("addgroup")
            assert addgroup is not None
            subprocess.run([addgroup, "-g", str(uid), user], check=True)
    if id_of("user", user) is None:
        shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
        useradd = _has_binary("useradd")
        if useradd:
            subprocess.run(
                [
                    useradd,
                    "--uid", str(uid),
                    "--gid", str(uid),
                    "--groups", str(shared_gid),
                    "--no-create-home",
                    "--home-dir", home,
                    "--shell", shell,
                    user,
                ],
                check=True,
            )
        else:
            adduser = _has_binary("adduser")
            assert adduser is not None
            subprocess.run([adduser, "-D", "-H", "-h", home, "-s", shell, "-u", str(uid), "-G", user, user], check=True)
            addgroup = _has_binary("addgroup")
            if addgroup:
                subprocess.run([addgroup, user, SANDBOX_GROUP], check=True)


def identity_of(agent_id: str, support: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    sup = support or sandbox_support()
    if not sup.get("available") or not sup.get("ids"):
        raise RuntimeError(sup.get("reason") or "The sandbox is not available here")
    user = user_for(agent_id)
    uid = _id_for_agent(agent_id)
    home = os.path.join(sandbox_home_root(), agent_id)
    shared = int(sup["ids"]["group"])
    _ensure_user(user, uid, shared, home)
    return {
        "user": user,
        "uid": uid,
        "gid": uid,
        "shared": shared,
        "home": home,
        "tmp": os.path.join(home, "tmp"),
    }


# ---------------------------------------------------------------------------
# Applying Rules, Agent Homes, and Trusted Commands
# ---------------------------------------------------------------------------

def _widest_first(policy: dict[str, Any]) -> list[dict[str, str]]:
    return sorted(policy.get("rules", []), key=lambda r: len(r["path"]))


def rules_hash(policy: dict[str, Any]) -> str:
    encoded = json.dumps(_widest_first(policy), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _run_recursive(argv: list[str], report: dict[str, Any]) -> None:
    try:
        res = subprocess.run(argv, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            msg = (res.stderr or res.stdout or f"exit {res.returncode}").strip().splitlines()[0]
            report["warnings"].append(f"{' '.join(argv)}: {msg}")
    except Exception as e:
        report["warnings"].append(f"{' '.join(argv)}: {e}")


def _passable(policy: dict[str, Any], target: str, report: dict[str, Any]) -> None:
    d = os.path.dirname(target)
    while d and d != os.path.dirname(d):
        above = rule_for(policy, d)
        if above and above["access"] == "none":
            report["warnings"].append(
                f"{target} is inside {above['path']}, which the agent may not enter: it cannot reach it."
            )
            return
        try:
            mode = os.stat(d).st_mode
            if not (mode & 0o001):
                os.chmod(d, (mode & 0o7777) | 0o001)
                report["done"].append(f"{d}: others may pass through")
        except OSError:
            return
        d = os.path.dirname(d)


def _per_agent_path(target: str) -> bool:
    clean = os.path.abspath(target)
    protected = [os.path.abspath(sandbox_home_root()), os.path.abspath(agents_root())]
    try:
        for a in list_agents():
            if a.get("home"):
                protected.append(os.path.abspath(a["home"]))
    except Exception:
        pass
    return any(clean == d or clean.startswith(d + "/") for d in protected)


def _apply_rule(
    policy: dict[str, Any],
    rule: dict[str, str],
    ids: dict[str, int],
    report: dict[str, Any],
    deep: bool,
) -> None:
    target = rule["path"]
    if _per_agent_path(target):
        report["done"].append(f"{target}: kept per agent")
        return
    if not os.path.exists(target):
        report["done"].append(f"{target}: not there yet")
        return
    st = os.stat(target)
    is_dir = stat.S_ISDIR(st.st_mode)
    access = rule["access"]
    if access == "none":
        is_secrets = os.path.abspath(target) == os.path.abspath(secrets_dir())
        os.chown(target, 0, ids["tools"] if is_secrets else 0)
        os.chmod(target, (0o750 if is_secrets else 0o700) if is_dir else (0o640 if is_secrets else 0o600))
        if not is_dir:
            for side in ("-wal", "-shm", "-journal"):
                sib = target + side
                if os.path.exists(sib):
                    os.chown(sib, 0, 0)
                    os.chmod(sib, 0o600)
        report["done"].append(f"{target}: no access")
        return

    _passable(policy, target, report)
    if access == "read":
        if deep and is_dir:
            real = os.path.realpath(target)
            _run_recursive(["chown", "-R", "-h", ":0", real], report)
            _run_recursive(["chmod", "-R", "go-w,o+rX", real], report)
        else:
            os.chown(target, st.st_uid, 0)
            os.chmod(target, (st.st_mode & 0o7777 & ~0o022) | (0o005 if is_dir else 0o004))
        report["done"].append(f"{target}: read-only")
    else:
        if deep and is_dir:
            real = os.path.realpath(target)
            _run_recursive(["chown", "-R", "-h", f":{ids['group']}", real], report)
            _run_recursive(["chmod", "-R", "g+rwX", real], report)
            _run_recursive(["find", real, "-type", "d", "-exec", "chmod", "g+s", "{}", "+"], report)
        else:
            os.chown(target, st.st_uid, ids["group"])
            os.chmod(target, (st.st_mode & 0o7777) | (0o2070 if is_dir else 0o060))
        report["done"].append(f"{target}: read and write")


def _apply_rules(policy: dict[str, Any], ids: dict[str, int], report: dict[str, Any], deep: bool) -> None:
    for rule in _widest_first(policy):
        try:
            _apply_rule(policy, rule, ids, report, deep)
        except OSError as e:
            if e.errno == 30:  # EROFS
                report["done"].append(f"{rule['path']}: on a read-only filesystem, left as it is")
            else:
                report["ok"] = False
                report["warnings"].append(f"{rule['path']}: {e}")


def _is_our_wrapper(file_path: str) -> bool:
    try:
        with open(file_path, encoding="utf-8", errors="ignore") as f:
            return WRAPPER_MARK in f.read(1024)
    except OSError:
        return False


def _wrapper_content(script: str) -> str:
    return (
        "#!/bin/sh\n"
        f"{WRAPPER_MARK}: runs {script} as {TOOLS_USER}, which only sudo may do.\n"
        f'exec sudo -n -u {TOOLS_USER} -- {script} "$@"\n'
    )


def _apply_trusted(policy: dict[str, Any], ids: dict[str, int], report: dict[str, Any]) -> None:
    tdir = trusted_dir()
    sdir = secrets_dir()
    bdir = _bin_dir()

    os.makedirs(tdir, exist_ok=True)
    os.chown(tdir, 0, 0)
    os.chmod(tdir, 0o755)

    os.makedirs(sdir, exist_ok=True)
    os.chown(sdir, 0, ids["tools"])
    os.chmod(sdir, 0o750)
    for name in os.listdir(sdir):
        fpath = os.path.join(sdir, name)
        if os.path.isfile(fpath) and not os.path.islink(fpath):
            os.chown(fpath, 0, ids["tools"])
            os.chmod(fpath, 0o640)

    os.makedirs(bdir, exist_ok=True)

    sudo_lines: list[str] = []
    trusted_names: set[str] = set()
    for t in policy.get("trusted", []):
        name = t["name"]
        script = t["script"]
        trusted_names.add(name)
        on_path = os.path.join(bdir, name)
        if not os.path.exists(script) and os.path.exists(on_path) and not _is_our_wrapper(on_path):
            shutil.copy2(on_path, script)
            os.unlink(on_path)
            report["done"].append(f"{name}: moved from {bdir} into {tdir}")
        if not os.path.exists(script):
            report["warnings"].append(f"{name}: {script} does not exist; place the script there.")
            continue
        os.chown(script, 0, 0)
        os.chmod(script, 0o755)
        if os.path.exists(on_path) and not _is_our_wrapper(on_path):
            report["warnings"].append(
                f"{name}: {on_path} is another file of the same name; left alone."
            )
        else:
            with open(on_path, "w", encoding="utf-8") as f:
                f.write(_wrapper_content(script))
            os.chmod(on_path, 0o755)
            os.chown(on_path, 0, 0)
        sudo_lines.append(f"%{SANDBOX_GROUP} ALL=({TOOLS_USER}) NOPASSWD: {script}")
        report["done"].append(f"{name}: runs {script} as {TOOLS_USER}")

    for name in os.listdir(bdir):
        fpath = os.path.join(bdir, name)
        if _is_our_wrapper(fpath) and name not in trusted_names:
            os.unlink(fpath)
            report["done"].append(f"{name}: no longer trusted, wrapper removed")

    sudoers_dir = os.path.dirname(SUDOERS_PATH)
    if not os.path.isdir(sudoers_dir):
        report["warnings"].append(f"{sudoers_dir} does not exist: sudo is not set up.")
        return

    content = (
        f"# Written by the Pythagoras sandbox: agents may run only these as {TOOLS_USER}.\n"
        f"Defaults:%{SANDBOX_GROUP} !requiretty, env_reset\n"
        + ("\n".join(sudo_lines) + "\n" if sudo_lines else "")
    )
    draft = f"{SUDOERS_PATH}.new"
    with open(draft, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(draft, 0o440)
    visudo = _has_binary("visudo")
    if visudo:
        check = subprocess.run([visudo, "-cf", draft], capture_output=True, text=True, check=False)
        if check.returncode != 0:
            try:
                os.unlink(draft)
            except OSError:
                pass
            err = (check.stderr or check.stdout or "syntax error").strip().splitlines()[0]
            report["warnings"].append(f"The sudo rules did not validate, so they were not changed: {err}")
            return
    os.replace(draft, SUDOERS_PATH)


def _apply_agent(agent: dict[str, Any], support: dict[str, Any], report: dict[str, Any], deep: bool) -> None:
    who = identity_of(agent["id"], support)
    for d in (who["home"], who["tmp"]):
        os.makedirs(d, exist_ok=True)
        os.chown(d, 0, who["gid"])
        os.chmod(d, 0o2770)
    home = agent.get("home")
    if not home or not os.path.exists(home):
        return
    if deep:
        _run_recursive(["chown", "-R", "-h", f":{who['gid']}", home], report)
        _run_recursive(["chmod", "-R", "g+rwX,o-rwx", home], report)
        _run_recursive(["find", home, "-type", "d", "-exec", "chmod", "g+s", "{}", "+"], report)
    os.chown(home, 0, who["gid"])
    os.chmod(home, 0o2770)
    report["done"].append(f"{home}: {who['user']}'s only")


def _apply_agents(support: dict[str, Any], report: dict[str, Any], deep: bool) -> None:
    for d in (sandbox_home_root(), agents_root()):
        os.makedirs(d, exist_ok=True)
        os.chown(d, 0, 0)
        os.chmod(d, 0o711)
    agents = list_agents()
    agent_ids = {a["id"] for a in agents}
    for name in os.listdir(sandbox_home_root()):
        if name not in agent_ids:
            old = os.path.join(sandbox_home_root(), name)
            try:
                os.chown(old, 0, 0)
                os.chmod(old, 0o700 if os.path.isdir(old) and not os.path.islink(old) else 0o600)
            except OSError:
                pass
    for agent in agents:
        try:
            _apply_agent(agent, support, report, deep)
        except Exception as e:
            report["ok"] = False
            report["warnings"].append(f"{agent.get('name', agent['id'])}: {e}")


def apply_sandbox(
    policy: dict[str, Any],
    support: Optional[dict[str, Any]] = None,
    deep: bool = True,
) -> dict[str, Any]:
    sup = support or sandbox_support()
    report: dict[str, Any] = {"ok": True, "done": [], "warnings": []}
    if not sup.get("available") or not sup.get("ids"):
        return {
            "ok": False,
            "done": [],
            "warnings": [sup.get("reason") or "The sandbox is not available here."],
        }
    os.makedirs(state_dir(), exist_ok=True)
    os.chmod(state_dir(), 0o755)
    if not policy.get("enabled"):
        try:
            os.unlink(on_flag_path())
        except FileNotFoundError:
            pass
        report["done"].append("The sandbox is off: the agent works as the portal's user.")
        return report

    try:
        _apply_rules(policy, sup["ids"], report, deep)
        _apply_agents(sup, report, deep)
        _apply_trusted(policy, sup["ids"], report)
    except Exception as e:
        report["ok"] = False
        report["warnings"].append(str(e))

    with open(on_flag_path(), "w", encoding="utf-8") as f:
        f.write("on\n")
    os.chmod(on_flag_path(), 0o644)
    if report["ok"] and deep:
        put_setting("sandbox_applied", rules_hash(policy))
    return report


def apply_on_start() -> Optional[dict[str, Any]]:
    policy = sandbox_policy()
    sup = sandbox_support()
    if not policy.get("enabled") or not sup.get("available"):
        return None
    deep = get_setting("sandbox_applied") != rules_hash(policy)
    return apply_sandbox(policy, sup, deep)


def prepare_folder(folder: str, agent_id: Optional[str] = None) -> None:
    """Ensure a chat's workspace (or agent home) has sandbox group permissions before launch."""
    policy = sandbox_policy()
    sup = sandbox_support()
    if not policy.get("enabled") or not sup.get("available") or not sup.get("ids") or not os.path.exists(folder):
        return
    report: dict[str, Any] = {"ok": True, "done": [], "warnings": []}
    owner = agent_of(folder)
    if owner:
        _apply_agent(owner, sup, report, True)
        return
    r = rule_for(policy, folder)
    if not r or r["access"] != "write":
        return
    _run_recursive(["chown", "-R", "-h", f":{sup['ids']['group']}", folder], report)
    _run_recursive(["chmod", "-R", "g+rwX", folder], report)
    _run_recursive(["find", folder, "-type", "d", "-exec", "chmod", "g+s", "{}", "+"], report)
    inside = [
        sub for sub in policy.get("rules", [])
        if sub["path"] != os.path.abspath(folder) and sub["path"].startswith(os.path.abspath(folder) + "/")
    ]
    if inside:
        _apply_rules({**policy, "rules": inside}, sup["ids"], report, True)


def project_skill_paths(cwd: str) -> list[str]:
    """Return existing project skill folders (.pi/skills, .agents/skills) up to git root."""
    start = os.path.abspath(cwd)
    repo_root: Optional[str] = None
    cur = start
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            repo_root = cur
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    own = os.path.abspath(os.path.join(os.path.expanduser("~"), ".agents", "skills"))
    found: list[str] = [os.path.join(start, ".pi", "skills")]
    cur = start
    while True:
        found.append(os.path.join(cur, ".agents", "skills"))
        if cur == repo_root or os.path.dirname(cur) == cur:
            break
        cur = os.path.dirname(cur)
    return [d for d in found if os.path.abspath(d) != own and os.path.isdir(d)]


def resolve_pi_module_path() -> Optional[str]:
    """Locate `@earendil-works/pi-coding-agent/dist/index.js` for sandboxed extension tool imports."""
    override = (os.environ.get("PYTHAGORAS_PI_MODULE") or "").strip()
    if override and os.path.isfile(override):
        return override
    candidates = [
        "/usr/local/lib/node_modules/@earendil-works/pi-coding-agent/dist/index.js",
        "/usr/lib/node_modules/@earendil-works/pi-coding-agent/dist/index.js",
    ]
    pi_bin = shutil.which("pi")
    if pi_bin:
        real = os.path.realpath(pi_bin)
        pkg_root = os.path.abspath(os.path.join(os.path.dirname(real), ".."))
        candidates.insert(0, os.path.join(pkg_root, "dist", "index.js"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None
