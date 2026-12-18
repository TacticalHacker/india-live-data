"""Read settings such as DATAGOV_API_KEY from a .env file in the repo root.

A variable that is already set in the environment always wins, so the .env
file only fills in what is missing. Lines look like ``NAME=value``; blank
lines and lines starting with ``#`` are skipped, an ``export`` prefix and
matching quotes around the value are allowed.
"""
from __future__ import annotations

import os
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_ENV_FILE = REPO_ROOT / ".env"
PLACEHOLDER_VALUES = {"", "your-key-here", "paste-your-key-here", "changeme"}


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    # utf-8-sig drops the byte-order mark Notepad can add at the start of the file.
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    return values


def load_env_file(path: Path | None = None) -> Path | None:
    """Fill os.environ from the .env file. Returns the file used, or None."""
    if path is None:
        override = os.environ.get("DATAGOV_ENV_FILE")
        path = Path(override) if override else DEFAULT_ENV_FILE
    if not path.is_file():
        return None
    for name, value in parse_env_file(path).items():
        if not os.environ.get(name):
            os.environ[name] = value
    return path
