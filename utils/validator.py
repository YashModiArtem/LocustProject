"""Validation helpers for generated Locust modules and payloads."""

from __future__ import annotations

import ast
from pathlib import Path

from utils.logger import get_logger

logger = get_logger(__name__)


def is_valid_python(path: Path | str) -> bool:
    """Return True if ``path`` parses as valid Python source."""
    try:
        ast.parse(Path(path).read_text(encoding="utf-8"))
        return True
    except SyntaxError as exc:
        logger.error("Syntax error in %s: %s", path, exc)
        return False


def has_auth_token_hardcoded(path: Path | str) -> bool:
    """Return True if a file appears to contain a hardcoded Bearer token.

    We only flag genuine JWT-shaped tokens (``Bearer eyJ...``). The empty
    placeholder emitted by ``auth.get_headers()`` (``Bearer `` with no
    token) is safe and not a leak.
    """
    text = Path(path).read_text(encoding="utf-8")
    return "Bearer eyJ" in text


def has_user_class(path: Path | str) -> bool:
    """Return True if ``path`` defines a Locust ``HttpUser`` subclass."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                name = getattr(base, "id", None) or getattr(base, "attr", None)
                if name == "HttpUser":
                    return True
    return False
