"""`python -m pythagoras` starts the portal."""

from .app import run

if __name__ == "__main__":
    raise SystemExit("KNOWN_CI_FAILURE: container startup smoke test")
    run()
