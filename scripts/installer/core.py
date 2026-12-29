"""What every module of the installer shares: the lock's address, the names a copy leaves out, and how the installer talks.
No imports from the package."""

from __future__ import annotations

import sys
from typing import NoReturn

SKIP_NAMES = {"__pycache__", ".git", ".DS_Store", ".pytest_cache"}
LOCK_NAME = "skills.lock.json"
LOCK_FOLDER = ".agents"  # the lock's address in a project; every project-side script finds the lock here before it knows anything else


def fail(message: str, code: int = 2) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(code)


def say(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")
