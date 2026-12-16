"""CLI helper to reset a forgotten portal password and disable SSO-only lockout.

Usage:
    python3 -m pythagoras.reset_password
"""

from __future__ import annotations

from .db import _db_lock, get_db
from .password import AUTH_EPOCH_KEY, PASSWORD_HELD_KEY, PASSWORD_KEY, PASSWORD_SHORT_KEY


def reset_portal_password() -> None:
    with _db_lock:
        d = get_db()
        for key in (PASSWORD_KEY, PASSWORD_HELD_KEY, PASSWORD_SHORT_KEY, AUTH_EPOCH_KEY, "sso_only"):
            d.execute("DELETE FROM settings WHERE key = ?", (key,))


def main() -> None:
    reset_portal_password()
    print(
        "Portal password cleared and SSO-only disabled.\n"
        "Restart Pythagoras and open the web UI to set a new password."
    )


if __name__ == "__main__":
    main()
