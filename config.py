"""
Global configuration for the Locust performance-testing framework.

All shared constants (host, paths, defaults) live here so individual
API modules never hardcode values.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Target environment
# ---------------------------------------------------------------------------
HOST = "https://qa.bmchealth.in"

# ---------------------------------------------------------------------------
# Filesystem layout (absolute paths, derived from project root)
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
USERS_DIR = PROJECT_ROOT / "users"
PAYLOADS_DIR = PROJECT_ROOT / "payloads"
REPORTS_DIR = PROJECT_ROOT / "reports"
UTILS_DIR = PROJECT_ROOT / "utils"

# ---------------------------------------------------------------------------
# Locust defaults
# ---------------------------------------------------------------------------
DEFAULT_WAIT_MIN = 1
DEFAULT_WAIT_MAX = 3
DEFAULT_REQUEST_TIMEOUT = 30  # seconds

# ---------------------------------------------------------------------------
# Auth defaults
# ---------------------------------------------------------------------------
# Environment variable name holding the Bearer token. auth.py reads this
# at import time so secrets stay out of source control.
TOKEN_ENV_VAR = "LOCUST_AUTH_TOKEN"

# Path to the local .env file. Listed in .gitignore so it never gets
# committed. Format: one ``KEY=VALUE`` per line, ``#`` for comments,
# optional surrounding single or double quotes around the value.
ENV_FILE = PROJECT_ROOT / ".env"


def _load_dotenv(path: Path) -> None:
    """Populate ``os.environ`` from a simple ``KEY=VALUE`` file.

    Stdlib-only implementation: no new dependency. Only sets a key if it
    is not already present in the environment, so an explicit shell-level
    export always wins over the file.
    """
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        # Strip a single layer of matching surrounding quotes.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


# Load .env at import time. Existing process env wins, so a CI runner
# or developer shell can still override per-invocation.
_load_dotenv(ENV_FILE)

# ---------------------------------------------------------------------------
# Analyzer defaults
# ---------------------------------------------------------------------------
ANALYZER_RULES_FILE = PROJECT_ROOT / "analyzer_rules.md"


def ensure_directories() -> None:
    """Create required directories if they don't exist."""
    for directory in (USERS_DIR, PAYLOADS_DIR, REPORTS_DIR, UTILS_DIR):
        directory.mkdir(parents=True, exist_ok=True)
