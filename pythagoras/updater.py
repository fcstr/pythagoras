"""Git-tag auto-updater for Pythagoras.

Supports three modes, auto-detected at runtime:

* `git` — running from a git checkout. Fetches `v*` semver tags, checks out the
  target tag, rebuilds `web/dist` when `web/` changed, and restarts only the
  web portal process (`os.execv`). When `pythagoras-runner` is attached, active
  `pi` sessions keep running uninterrupted. Frontend-only updates skip the
  restart altogether.
* `docker` — running from a prebuilt registry image (`ghcr.io/...`) with
  `/var/run/docker.sock` mounted. Pulls the new semver image tag and spawns a
  short-lived helper container (`python3 -m pythagoras.updater --replace-container`)
  that swaps the web portal container with automatic healthcheck + rollback while
  the `pythagoras-runner` sidecar keeps `pi` sessions alive.
* `notify` — fallback (e.g. local `docker compose build`) that checks for new
  tags and surfaces update instructions in the UI.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import __version__
from . import docker_sock
from .db import get_stored_settings, set_settings

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_REPO = os.environ.get("UPDATE_REPO", "fcstr/pythagoras").strip() or "fcstr/pythagoras"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# --- semver helpers ---


def parse_semver(tag: str) -> Optional[tuple[int, int, int, str]]:
    """Parse a git tag like `v1.2.3` or `v1.2.3-rc.1` into (major, minor, patch, pre)."""
    m = _SEMVER_RE.match((tag or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or ""


def compare_semver(a: str, b: str) -> int:
    """Return -1 if a < b, 0 if equal, 1 if a > b."""
    pa = parse_semver(a)
    pb = parse_semver(b)
    if pa is None or pb is None:
        return 0
    if pa[:3] != pb[:3]:
        return -1 if pa[:3] < pb[:3] else 1
    # Stable release > prerelease for the same major.minor.patch.
    if pa[3] == pb[3]:
        return 0
    if not pa[3]:
        return 1
    if not pb[3]:
        return -1
    return -1 if pa[3] < pb[3] else 1


def select_latest_tag(tags: list[str], *, include_prerelease: bool = False) -> Optional[str]:
    best: Optional[str] = None
    for tag in tags:
        parsed = parse_semver(tag)
        if parsed is None:
            continue
        if parsed[3] and not include_prerelease:
            continue
        if best is None or compare_semver(tag, best) > 0:
            best = tag
    return best


def _canonical_tag(tag: str) -> str:
    t = tag.strip()
    return t if t.startswith("v") else f"v{t}"


def _manifest_without_version(ref: str, rel_path: str, repo_root: str) -> Optional[dict]:
    """Read a JSON manifest from `ref` with its package version fields stripped."""
    res = _run_git(["show", f"{ref}:{rel_path}"], repo_root, timeout=10)
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data.pop("version", None)
    if rel_path == "package-lock.json":
        packages = data.get("packages")
        if isinstance(packages, dict) and isinstance(packages.get(""), dict):
            packages[""] = {k: v for k, v in packages[""].items() if k != "version"}
    return data


def _npm_deps_changed(prev_sha: str, target_tag: str, changed: list[str], repo_root: str) -> bool:
    """Return True if npm manifests changed beyond a routine package version bump."""
    for rel_path in ("package.json", "package-lock.json", "web/package.json"):
        if rel_path not in changed:
            continue
        before = _manifest_without_version(prev_sha, rel_path, repo_root)
        after = _manifest_without_version(target_tag, rel_path, repo_root)
        if before is None or after is None or before != after:
            return True
    return False


# --- git & environment helpers ---


def _run_git(args: list[str], repo_root: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def has_git_repo(repo_root: str = _REPO_ROOT) -> bool:
    return os.path.exists(os.path.join(repo_root, ".git"))


def detect_github_repo(repo_root: str = _REPO_ROOT) -> str:
    env_repo = os.environ.get("UPDATE_REPO", "").strip()
    if env_repo:
        return env_repo
    if has_git_repo(repo_root):
        try:
            res = _run_git(["remote", "get-url", "origin"], repo_root, timeout=5)
            if res.returncode == 0:
                url = res.stdout.strip()
                m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url)
                if m:
                    return m.group(1)
        except Exception:
            pass
    return DEFAULT_REPO


def current_version(repo_root: str = _REPO_ROOT) -> str:
    env_ver = os.environ.get("PYTHAGORAS_VERSION", "").strip()
    if env_ver and parse_semver(env_ver):
        return _canonical_tag(env_ver)
    if has_git_repo(repo_root):
        try:
            res = _run_git(["describe", "--tags", "--exact-match"], repo_root, timeout=5)
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
            res = _run_git(["describe", "--tags", "--abbrev=0"], repo_root, timeout=5)
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            pass
    return _canonical_tag(__version__)


def _container_name() -> str:
    return os.environ.get("PORTAL_CONTAINER_NAME", "pythagoras").strip() or "pythagoras"


def _current_docker_image() -> Optional[str]:
    if not docker_sock.docker_available():
        return None
    try:
        status, body = docker_sock.request("GET", f"/containers/{_container_name()}/json", timeout=5)
        if status == 200 and isinstance(body, dict):
            return (body.get("Config") or {}).get("Image")
    except Exception:
        pass
    return None


def detect_mode(repo_root: str = _REPO_ROOT) -> str:
    if has_git_repo(repo_root):
        return "git"
    in_docker = os.path.exists("/.dockerenv") or bool(os.environ.get("PORTAL_CONTAINER_NAME"))
    if in_docker and docker_sock.docker_available():
        image = _current_docker_image()
        # Registry images contain a slash (e.g. ghcr.io/owner/pythagoras:latest).
        if image and "/" in image:
            return "docker"
    return "notify"


def fetch_remote_tags(
    repo_root: str = _REPO_ROOT,
    repo: Optional[str] = None,
    remote: str = "origin",
) -> list[str]:
    """Return available git tags from the git remote or GitHub API."""
    if has_git_repo(repo_root):
        res = _run_git(["ls-remote", "--tags", "--refs", remote], repo_root, timeout=20)
        if res.returncode == 0:
            tags: list[str] = []
            for line in res.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) == 2 and parts[1].startswith("refs/tags/"):
                    tags.append(parts[1][len("refs/tags/"):])
            return tags
        raise RuntimeError(res.stderr.strip() or f"git ls-remote failed (code={res.returncode})")

    slug = (repo or detect_github_repo(repo_root)).strip()
    url = f"https://api.github.com/repos/{slug}/tags?per_page=100"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"pythagoras/{__version__}",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"GitHub tags request failed ({e.code})") from e
    except OSError as e:
        raise RuntimeError(f"Failed to reach GitHub API: {e}") from e
    if not isinstance(data, list):
        return []
    return [str(item["name"]) for item in data if isinstance(item, dict) and item.get("name")]


# --- Updater service ---


class Updater:
    """Checks for newer `v*` git tags and applies live updates."""

    def __init__(
        self,
        *,
        repo_root: str = _REPO_ROOT,
        session_manager: Any = None,
        on_restart: Optional[Callable[[], None]] = None,
        tag_fetcher: Optional[Callable[[], list[str]]] = None,
    ):
        self._repo_root = repo_root
        self._sessions = session_manager
        self._on_restart = on_restart
        self._tag_fetcher = tag_fetcher
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._state = "idle"  # idle | checking | updating | restarting | error
        self._latest_version: Optional[str] = None
        self._available_tags: list[str] = []
        self._last_checked_at: Optional[str] = None
        self._last_error: Optional[str] = None
        self._progress: list[str] = []

    # --- config persisted in SQLite `settings` table ---

    def config(self) -> dict:
        stored = get_stored_settings()
        return {
            "enabled": stored.get("updater.enabled", "1") != "0",
            "autoApply": stored.get("updater.autoApply", "0") == "1",
            "intervalMinutes": max(5, int(stored.get("updater.intervalMinutes", "360") or "360")),
            "includePrerelease": stored.get("updater.includePrerelease", "0") == "1",
            "repo": stored.get("updater.repo") or detect_github_repo(self._repo_root),
        }

    def update_config(self, patch: dict) -> dict:
        kv: dict[str, str] = {}
        if "enabled" in patch:
            kv["updater.enabled"] = "1" if patch["enabled"] else "0"
        if "autoApply" in patch:
            kv["updater.autoApply"] = "1" if patch["autoApply"] else "0"
        if "intervalMinutes" in patch:
            mins = max(5, min(10080, int(patch["intervalMinutes"])))
            kv["updater.intervalMinutes"] = str(mins)
        if "includePrerelease" in patch:
            kv["updater.includePrerelease"] = "1" if patch["includePrerelease"] else "0"
        if "repo" in patch and isinstance(patch["repo"], str):
            kv["updater.repo"] = patch["repo"].strip()
        if kv:
            set_settings(kv)
            # Wake a sleeping poll loop immediately so interval or auto-apply
            # changes take effect right away instead of waiting out the old timer.
            self._wake.set()
        return self.config()

    # --- status ---

    def _log(self, msg: str) -> None:
        with self._lock:
            self._progress.append(f"[{_now_iso()}] {msg}")
            if len(self._progress) > 100:
                self._progress = self._progress[-100:]

    def status(self) -> dict:
        cfg = self.config()
        cur = current_version(self._repo_root)
        mode = detect_mode(self._repo_root)
        runner_connected = bool(getattr(self._sessions, "runner_connected", False)) if self._sessions else False
        runner_version = getattr(self._sessions, "runner_version", None) if self._sessions else None
        runner_outdated = bool(getattr(self._sessions, "runner_outdated", False)) if self._sessions else False
        active = self._sessions.active_session_ids() if self._sessions else []
        busy = (
            self._sessions.busy_session_ids()
            if self._sessions and hasattr(self._sessions, "busy_session_ids")
            else []
        )
        with self._lock:
            latest = self._latest_version
            update_available = bool(
                latest and parse_semver(cur) and parse_semver(latest) and compare_semver(latest, cur) > 0
            )
            return {
                "state": self._state,
                "mode": mode,
                "currentVersion": cur,
                "latestVersion": latest,
                "updateAvailable": update_available,
                "availableTags": list(self._available_tags[:20]),
                "runnerConnected": runner_connected,
                "runnerVersion": _canonical_tag(runner_version) if runner_version else None,
                "runnerOutdated": runner_outdated,
                "liveUpdateSafe": runner_connected,
                "activeSessions": len(active),
                "busySessions": len(busy),
                "lastCheckedAt": self._last_checked_at,
                "lastError": self._last_error,
                "progress": list(self._progress),
                "config": cfg,
            }

    # --- checking ---

    def check(self) -> dict:
        with self._lock:
            if self._state in ("updating", "restarting"):
                return self.status()
            self._state = "checking"
            self._last_error = None
        cfg = self.config()
        try:
            tags = (
                self._tag_fetcher()
                if self._tag_fetcher is not None
                else fetch_remote_tags(self._repo_root, repo=cfg["repo"])
            )
            semver_tags = [t for t in tags if parse_semver(t) is not None]
            semver_tags.sort(key=lambda t: parse_semver(t) or (0, 0, 0, ""), reverse=True)
            latest = select_latest_tag(tags, include_prerelease=cfg["includePrerelease"])
            with self._lock:
                self._available_tags = semver_tags
                self._latest_version = latest
                self._last_checked_at = _now_iso()
                self._state = "idle"
        except Exception as e:
            with self._lock:
                self._last_error = str(e)
                self._last_checked_at = _now_iso()
                self._state = "error"
        return self.status()

    # --- applying ---

    def start_update(self, target_tag: Optional[str] = None) -> dict:
        """Kick off an asynchronous update to `target_tag` (or the latest tag)."""
        with self._lock:
            if self._state in ("updating", "restarting"):
                raise RuntimeError("An update is already in progress")
            tag = (target_tag or self._latest_version or "").strip()
            if not tag:
                raise RuntimeError("No target version available — check for updates first")
            if parse_semver(tag) is None:
                raise RuntimeError(f"Invalid semver tag: {tag}")
            self._state = "updating"
            self._last_error = None
            self._progress = []

        threading.Thread(target=self._apply_worker, args=(tag,), daemon=True).start()
        return self.status()

    def _apply_worker(self, tag: str) -> None:
        mode = detect_mode(self._repo_root)
        try:
            if mode == "git":
                self._apply_git(tag)
            elif mode == "docker":
                self._apply_docker(tag)
            else:
                raise RuntimeError(
                    "Self-update is not available in this deployment mode. "
                    "Update manually with: git pull && docker compose up -d --build"
                )
        except Exception as e:
            self._log(f"Update failed: {e}")
            with self._lock:
                self._last_error = str(e)
                self._state = "error"

    def _apply_git(self, tag: str) -> None:
        self._log(f"Starting git update to {tag}")
        dirty = _run_git(["status", "--porcelain"], self._repo_root, timeout=10)
        if dirty.returncode != 0:
            raise RuntimeError(dirty.stderr.strip() or "git status failed")
        if dirty.stdout.strip():
            raise RuntimeError("Working tree has uncommitted changes; commit or stash them before updating")

        prev = _run_git(["rev-parse", "HEAD"], self._repo_root, timeout=10)
        if prev.returncode != 0:
            raise RuntimeError("Could not determine current git commit")
        prev_sha = prev.stdout.strip()

        self._log("Fetching tags from origin...")
        fetch = _run_git(["fetch", "--tags", "origin"], self._repo_root, timeout=60)
        if fetch.returncode != 0:
            raise RuntimeError(fetch.stderr.strip() or "git fetch --tags failed")

        diff = _run_git(["diff", "--name-only", f"{prev_sha}..{tag}"], self._repo_root, timeout=15)
        changed = [line.strip() for line in diff.stdout.splitlines() if line.strip()] if diff.returncode == 0 else []
        deps_changed = bool(changed) and _npm_deps_changed(prev_sha, tag, changed, self._repo_root)
        web_changed = not changed or deps_changed or any(p.startswith("web/") for p in changed)
        backend_changed = not changed or any(
            p.startswith(("pythagoras/", "channels/", "skills/")) for p in changed
        )

        self._log(f"Checking out {tag}...")
        co = _run_git(["checkout", "--quiet", tag], self._repo_root, timeout=30)
        if co.returncode != 0:
            raise RuntimeError(co.stderr.strip() or f"git checkout {tag} failed")

        try:
            if deps_changed:
                self._log("Installing updated npm dependencies...")
                has_lockfile = os.path.isfile(os.path.join(self._repo_root, "package-lock.json"))
                npm_cmd = (
                    ["npm", "ci", "--no-audit", "--no-fund"]
                    if has_lockfile
                    else ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]
                )
                inst = subprocess.run(
                    npm_cmd,
                    cwd=self._repo_root,
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if inst.returncode != 0:
                    raise RuntimeError(inst.stderr.strip() or "npm dependency install failed")

            if web_changed:
                self._log("Building web frontend...")
                bld = subprocess.run(
                    ["npm", "run", "build", "-w", "@pythagoras/web"],
                    cwd=self._repo_root,
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if bld.returncode != 0:
                    raise RuntimeError(bld.stderr.strip() or "web frontend build failed")
        except Exception:
            self._log(f"Rolling back to {prev_sha[:8]}...")
            _run_git(["checkout", "--quiet", prev_sha], self._repo_root, timeout=30)
            raise

        if not backend_changed:
            label = "Frontend-only update" if web_changed else "Update"
            self._log(f"{label} to {tag} complete — no restart needed.")
            with self._lock:
                self._state = "idle"
            return

        self._log(f"Update to {tag} staged — restarting Pythagoras web portal...")
        with self._lock:
            self._state = "restarting"
        self._trigger_restart()

    def _apply_docker(self, tag: str) -> None:
        cname = _container_name()
        current_img = _current_docker_image()
        if not current_img:
            raise RuntimeError(f"Could not inspect running container '{cname}'")
        repo_base = current_img.split(":", 1)[0]
        parsed = parse_semver(tag)
        assert parsed is not None
        img_tag = f"{parsed[0]}.{parsed[1]}.{parsed[2]}" + (f"-{parsed[3]}" if parsed[3] else "")
        target_image = f"{repo_base}:{img_tag}"

        self._log(f"Pulling {target_image}...")
        docker_sock.pull_image(target_image, on_progress=lambda line: self._log(line))

        self._log(f"Spawning updater helper to swap container '{cname}'...")
        helper_name = f"{cname}-updater-{int(time.time())}"
        body = {
            "Image": target_image,
            "Cmd": [
                "python3",
                "-m",
                "pythagoras.updater",
                "--replace-container",
                cname,
                "--image",
                target_image,
            ],
            "HostConfig": {
                "AutoRemove": True,
                "NetworkMode": "host",
                "Binds": [f"{docker_sock.SOCKET}:{docker_sock.SOCKET}"],
            },
        }
        status, res = docker_sock.request(
            "POST",
            f"/containers/create?name={urllib.parse.quote(helper_name)}",
            body=body,
            timeout=15,
        )
        if status >= 400:
            raise RuntimeError(f"Failed to create updater helper ({status}): {res}")
        helper_id = (res or {}).get("Id")
        with self._lock:
            self._state = "restarting"
        st, start_res = docker_sock.request("POST", f"/containers/{helper_id}/start", timeout=15)
        if st >= 400:
            raise RuntimeError(f"Failed to start updater helper ({st}): {start_res}")
        self._log("Container swap in progress — active sessions remain running in pythagoras-runner.")

    def _trigger_restart(self) -> None:
        def _do_restart() -> None:
            time.sleep(0.5)
            if self._on_restart is not None:
                self._on_restart()
                return
            os.execv(sys.executable, [sys.executable, "-m", "pythagoras"])

        threading.Thread(target=_do_restart, daemon=True).start()

    # --- background scheduler ---

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _poll_loop(self) -> None:
        # Initial check shortly after boot so startup isn't slowed down.
        self._wake.wait(10.0)
        self._wake.clear()
        while not self._stop.is_set():
            cfg = self.config()
            if cfg["enabled"]:
                st = self.check()
                if cfg["autoApply"] and st["updateAvailable"] and st["mode"] in ("git", "docker"):
                    if st["liveUpdateSafe"] or st["activeSessions"] == 0:
                        try:
                            self.start_update(st["latestVersion"])
                        except Exception as e:
                            self._log(f"Auto-update skipped: {e}")
            self._wake.wait(cfg["intervalMinutes"] * 60)
            self._wake.clear()


# --- Docker self-replacement helper (executed in ephemeral container) ---


def replace_docker_container(container_name: str, target_image: str, health_timeout: int = 30) -> None:
    """Stop `container_name`, recreate it with `target_image`, verify health, or roll back."""
    status, info = docker_sock.request("GET", f"/containers/{container_name}/json", timeout=10)
    if status != 200 or not isinstance(info, dict):
        raise RuntimeError(f"Cannot inspect container '{container_name}' (status={status})")

    old_id = info["Id"]
    backup_name = f"{container_name}-backup-{int(time.time())}"
    config = dict(info.get("Config") or {})
    host_config = dict(info.get("HostConfig") or {})
    config["Image"] = target_image
    # Extract PORT for health check.
    port = "4100"
    for item in config.get("Env") or []:
        if isinstance(item, str) and item.startswith("PORT="):
            port = item.split("=", 1)[1].strip() or port

    # Stop and rename old container.
    docker_sock.request("POST", f"/containers/{old_id}/stop?t=15", timeout=25)
    st, res = docker_sock.request(
        "POST",
        f"/containers/{old_id}/rename?name={urllib.parse.quote(backup_name)}",
        timeout=10,
    )
    if st >= 400:
        docker_sock.request("POST", f"/containers/{old_id}/start", timeout=15)
        raise RuntimeError(f"Failed to rename old container ({st}): {res}")

    new_id = None
    try:
        create_body = {**config, "HostConfig": host_config}
        st, created = docker_sock.request(
            "POST",
            f"/containers/create?name={urllib.parse.quote(container_name)}",
            body=create_body,
            timeout=20,
        )
        if st >= 400:
            raise RuntimeError(f"Failed to create new container ({st}): {created}")
        new_id = created["Id"]
        st, started = docker_sock.request("POST", f"/containers/{new_id}/start", timeout=20)
        if st >= 400:
            raise RuntimeError(f"Failed to start new container ({st}): {started}")

        # Healthcheck the newly started web portal.
        deadline = time.monotonic() + health_timeout
        healthy = False
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/auth/status", timeout=2) as r:
                    if r.status == 200:
                        healthy = True
                        break
            except Exception:
                time.sleep(0.5)
        if not healthy:
            raise RuntimeError("New container failed health check")

        # Success: remove backup container.
        docker_sock.request("DELETE", f"/containers/{old_id}?force=1", timeout=15)
        print(f"[updater] successfully updated '{container_name}' to {target_image}")
    except Exception as e:
        print(f"[updater] rolling back '{container_name}': {e}")
        if new_id:
            docker_sock.request("DELETE", f"/containers/{new_id}?force=1", timeout=15)
        docker_sock.request(
            "POST",
            f"/containers/{old_id}/rename?name={urllib.parse.quote(container_name)}",
            timeout=10,
        )
        docker_sock.request("POST", f"/containers/{old_id}/start", timeout=15)
        raise


def _cli() -> None:
    parser = argparse.ArgumentParser(description="Pythagoras updater helper")
    parser.add_argument("--replace-container", help="Docker container name to replace")
    parser.add_argument("--image", help="Target Docker image")
    args = parser.parse_args()
    if args.replace_container:
        if not args.image:
            raise SystemExit("--image is required with --replace-container")
        replace_docker_container(args.replace_container, args.image)


if __name__ == "__main__":
    _cli()
