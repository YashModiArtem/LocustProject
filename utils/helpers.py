"""Generic helpers shared across the framework."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from utils.logger import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Filename slugification
# ---------------------------------------------------------------------------
def slugify(text: str) -> str:
    """Convert arbitrary text into a safe snake_case filename stem."""
    text = text.strip().lower()
    text = re.sub(r"https?://", "", text)
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_") or "api"


# ---------------------------------------------------------------------------
# File IO helpers
# ---------------------------------------------------------------------------
def read_file(path: Path | str) -> str:
    """Return UTF-8 text from ``path``."""
    return Path(path).read_text(encoding="utf-8")


def write_file(path: Path | str, content: str, overwrite: bool = False) -> bool:
    """Write ``content`` to ``path``. Return True on success.

    Skips silently when the file already exists and ``overwrite`` is False,
    so the converter never clobbers user work.
    """
    path = Path(path)

    if path.exists() and not overwrite:
        logger.info("Skipping existing file: %s", path)
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    logger.info("Wrote %s (%d bytes)", path, len(content))
    return True


def write_json(path: Path | str, data: Any, overwrite: bool = False) -> bool:
    """Pretty-print ``data`` as JSON to ``path``."""
    return write_file(path, json.dumps(data, indent=4) + "\n", overwrite=overwrite)


def load_json(path: Path | str) -> Any:
    """Load and return JSON from ``path``."""
    return json.loads(read_file(path))


# ---------------------------------------------------------------------------
# Payload size heuristic
# ---------------------------------------------------------------------------
PAYLOAD_INLINE_LIMIT = 30  # lines; above this we move payload to a file


def is_large_payload(payload: Any, line_count: int) -> bool:
    """Return True if a payload should be split out to its own file."""
    return line_count > PAYLOAD_INLINE_LIMIT
