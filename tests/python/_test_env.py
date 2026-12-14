"""Shared isolated test environment bootstrap for all Python backend tests.

Ensures `unittest discover` (regardless of alphabetical file order) and
standalone test invocations ALWAYS run against fresh temporary directories
and never touch a live container's DATA_DIR, WORKSPACE_ROOT, or runner socket.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_TMP_ROOT: str | None = None


def ensure_test_env() -> str:
    """Configure isolated temp paths and auth secrets once per test process."""
    global _TMP_ROOT
    if os.environ.get("PYTHAGORAS_TEST_ISOLATED") == "1" and _TMP_ROOT:
        return _TMP_ROOT

    _TMP_ROOT = tempfile.mkdtemp(prefix="pythagoras-test-")
    os.environ["PYTHAGORAS_TEST_ISOLATED"] = "1"
    os.environ["DATA_DIR"] = os.path.join(_TMP_ROOT, "data")
    os.environ["WORKSPACE_ROOT"] = os.path.join(_TMP_ROOT, "workspaces")
    os.environ["AGENT_HOME"] = os.path.join(_TMP_ROOT, "agent-home")
    os.environ["SESSION_DIR"] = os.path.join(_TMP_ROOT, "sessions")
    os.environ["PI_CODING_AGENT_DIR"] = os.path.join(_TMP_ROOT, "pi-agent")
    os.environ["CHANNELS_DIR"] = os.path.join(_TMP_ROOT, "channels")
    os.environ["PORTAL_PASSWORD"] = "test-secret-pass"
    os.environ["PORTAL_SECRET"] = "test-signing-key-1234567890"
    os.environ["RUNNER_SOCKET"] = os.path.join(_TMP_ROOT, "run", "runner.sock")
    os.environ["HOME"] = os.path.join(_TMP_ROOT, "home")
    os.makedirs(os.environ["HOME"], exist_ok=True)
    os.makedirs(os.environ["WORKSPACE_ROOT"], exist_ok=True)

    atexit.register(shutil.rmtree, _TMP_ROOT, True)
    return _TMP_ROOT
