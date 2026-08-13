"""
Convert a pasted cURL command into a production-ready Locust user module.

Usage
-----

    python curl_converter.py "curl -X POST https://... -H 'Authorization: ...' -d '{...}'"

Behavior
--------
- Detects HTTP method (GET / POST / PUT / DELETE / PATCH).
- Extracts headers, cookies, payload, and query parameters.
- Replaces secrets (``Authorization``, cookie tokens, payment data) with
  placeholders that resolve at runtime via ``auth.py``.
- Generates one ``HttpUser`` class per request, saved under ``users/``.
- If the JSON payload is large, it is split out into ``payloads/`` and
  loaded by the generated module.
- Never overwrites an existing file unless ``--overwrite`` is supplied.

Reuses
------
- ``utils.parser`` for tokenization.
- ``utils.helpers`` for slugification, JSON IO, and the inline-size heuristic.
- ``utils.validator`` to confirm the generated module is valid Python.
- ``auth.py`` for header composition; generated modules never hardcode tokens.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

# Allow running this file directly: ``python curl_converter.py ...``
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import HOST, PAYLOADS_DIR, USERS_DIR, ensure_directories  # noqa: E402
from utils.helpers import (  # noqa: E402
    PAYLOAD_INLINE_LIMIT,
    is_large_payload,
    slugify,
    write_file,
    write_json,
)
from utils.logger import get_logger  # noqa: E402
from utils.parser import ParsedRequest, parse_curl  # noqa: E402
from utils.validator import has_auth_token_hardcoded, has_user_class, is_valid_python  # noqa: E402

logger = get_logger("curl_converter")

# ---------------------------------------------------------------------------
# Secret handling
# ---------------------------------------------------------------------------
SECRET_HEADER_NAMES = {"authorization", "cookie"}
SECRET_COOKIE_NAMES = {"token", "refresh", "access_token", "session", "sessionid"}

PLACEHOLDER = "PLACEHOLDER_SET_AT_RUNTIME"


def _scrub_headers(headers: dict[str, str]) -> dict[str, str]:
    """Replace secret headers with placeholders."""
    scrubbed: dict[str, str] = {}
    for name, value in headers.items():
        if name.lower() in SECRET_HEADER_NAMES:
            scrubbed[name] = PLACEHOLDER
        else:
            scrubbed[name] = value
    return scrubbed


def _scrub_cookies(cookies: dict[str, str]) -> dict[str, str]:
    """Replace secret cookie values with placeholders."""
    scrubbed: dict[str, str] = {}
    for name, value in cookies.items():
        if name.lower() in SECRET_COOKIE_NAMES:
            scrubbed[name] = PLACEHOLDER
        else:
            scrubbed[name] = value
    return scrubbed


# ---------------------------------------------------------------------------
# Filename selection
# ---------------------------------------------------------------------------
def _pick_filename(request: ParsedRequest) -> str:
    """Derive a meaningful snake_case filename from the URL path."""
    parsed_path = request.path.split("?")[0].strip("/")
    last_segment = parsed_path.split("/")[-1] if parsed_path else ""
    if not last_segment:
        last_segment = request.method.lower()
    slug = slugify(last_segment.replace("-", "_"))
    return f"{request.method.lower()}_{slug}.py"


# ---------------------------------------------------------------------------
# Header value cleanup
# ---------------------------------------------------------------------------
_URL_REPAIR_RE = re.compile(r"%\s([0-9a-fA-F]{2})")


def _clean_header_value(name: str, value: str) -> str:
    """Normalize a header value after parsing.

    Fixes three common artifacts from Windows-cmd and browser-pasted cURLs:

    1. Stray surrounding double quotes left over from incomplete escape
       cleanup, BUT only when the entire value is one quoted token. Valid
       ``sec-ch-ua`` quoted lists like
       ``"Not;A=Brand";v="8", "Chromium";v="150"`` are preserved.
    2. Stray trailing spaces introduced by caret-to-space normalization.
    3. URL-encoded characters in ``Referer``/``Origin`` values:
       ``%20`` -> space, ``%2F`` -> ``/``, etc. Also repairs the cmd-escape
       artifact where ``% 20`` (percent-space-20) appears because cmd
       dropped a caret between ``%`` and ``20``.
    """
    cleaned = value.strip()

    # Only strip a single wrapping pair of quotes when there are NO other
    # quotes inside (i.e. the value is one quoted token, not a quoted list).
    if (
        len(cleaned) >= 2
        and cleaned[0] == cleaned[-1] == '"'
        and cleaned.count('"') == 2
    ):
        cleaned = cleaned[1:-1]

    if name.lower() in ("referer", "origin"):
        # Re-join "% XX" -> "%XX" so unquote() recognizes the encoding.
        cleaned = _URL_REPAIR_RE.sub(r"%\1", cleaned)
        cleaned = unquote(cleaned)

    return cleaned.strip()


def _clean_all_headers(headers: dict[str, str]) -> dict[str, str]:
    """Apply :func:`_clean_header_value` to every header."""
    return {k: _clean_header_value(k, v) for k, v in headers.items()}


# ---------------------------------------------------------------------------
# Code generation
# ---------------------------------------------------------------------------
def _class_name(
    request: ParsedRequest,
    override: str | None = None,
    name_override: str | None = None,
) -> str:
    """Generate a CamelCase class name from the request.

    Precedence: explicit ``override`` > ``name_override`` (file stem) >
    URL-derived stem.

    When deriving from a single-token stem like ``OPDRegistration`` (no
    ``_`` separator), we preserve the original casing entirely — the
    user already chose the casing. For underscore-separated stems we
    capitalize each segment while preserving all-uppercase acronyms.
    """
    if override:
        if not override.endswith("User"):
            override = override + "User"
        return override
    stem = name_override or Path(_pick_filename(request)).stem

    # Single-token stems: trust the user's casing.
    if "_" not in stem and "-" not in stem:
        if not stem.endswith("User"):
            stem = stem + "User"
        return stem

    parts = stem.replace("-", "_").split("_")
    return "".join(_smart_capitalize(p) for p in parts) + "User"


def _smart_capitalize(segment: str) -> str:
    """Capitalize a segment while preserving all-uppercase acronyms."""
    if not segment:
        return segment
    if segment.isupper() and len(segment) > 1:
        return segment
    return segment.capitalize()


def _format_inline_payload(payload: Any) -> str:
    """Render payload as a Python literal for inline embedding."""
    if isinstance(payload, str):
        # Raw form payload: wrap in a dict for consistency.
        return repr({"data": payload})
    # Compact repr so the generated module stays readable.
    import json as _json
    return _json.dumps(payload, indent=4)


def _generate_user_module(
    request: ParsedRequest,
    payload_file: str | None,
    class_name_override: str | None = None,
    name_override: str | None = None,
) -> str:
    """Return Python source for a generated Locust HttpUser module."""
    class_name = _class_name(request, class_name_override, name_override)
    # Authorization is injected by auth.get_headers() at runtime — omit it
    # from the generated module so a stale/placeholder value can't clobber
    # the real Bearer token.
    headers_for_module = {
        k: v for k, v in request.headers.items() if k.lower() != "authorization"
    }
    headers_repr = _dict_repr(headers_for_module)
    cookies_repr = _dict_repr(request.cookies)
    path = request.path

    # Body construction: load from payloads/ when split, else inline.
    if payload_file:
        payload_block = (
            "import json\n\n"
            "from config import PAYLOADS_DIR\n\n"
            "_PAYLOAD_FILE = PAYLOADS_DIR / "
            f'"{payload_file}"\n\n'
            "def _load_payload() -> dict:\n"
            '    """Load the request payload from the payloads/ directory."""\n'
            "    return json.loads(_PAYLOAD_FILE.read_text(encoding=\"utf-8\"))\n"
        )
        payload_ref = "_load_payload()"
    else:
        payload_block = ""
        payload_ref = "payload"

    # Inline payload literal (only when no payload file).
    inline_literal = ""
    if not payload_file and request.payload is not None:
        inline_literal = (
            "payload = "
            f"{_format_inline_payload(request.payload)}\n\n"
        )

    module = f'''"""Auto-generated Locust user module.

Source endpoint: {request.method} {request.url}
Generated by: curl_converter.py

This module deliberately avoids hardcoded tokens. Authorization and any
sensitive cookies are resolved at runtime through ``auth.get_headers``.
"""

from locust import HttpUser, task, between

from auth import get_headers
{('from config import HOST' if not HOST else '')}
{payload_block}


class {class_name}(HttpUser):
    """Locust user for {request.method} {path}."""

    host = "{request.host or HOST}"
    wait_time = between(1, 3)

    # Headers shared by every request. Authorization is injected at
    # runtime by auth.get_headers(); do not include it here.
    _HEADERS = {headers_repr}

    # Cookies shared by every request (secrets replaced with placeholders).
    _COOKIES = {cookies_repr}

    @task
    def perform_request(self) -> None:
        """Execute the {request.method} request and validate the response."""
        headers = get_headers(self._HEADERS)
        cookies = dict(self._COOKIES)

        {inline_literal}with self.client.{request.method.lower()}(
            {path!r},
            json={payload_ref} if {request.payload_is_json!r} else None,
            data=None if {request.payload_is_json!r} else {payload_ref},
            headers=headers,
            cookies=cookies,
            catch_response=True,
            name="{request.method} {path}",
        ) as response:
            if response.status_code in (200, 201, 204):
                response.success()
            else:
                response.failure(
                    f"Status: {{response.status_code}}, Body: {{response.text[:200]}}"
                )
'''
    return module


def _dict_repr(d: dict[str, str]) -> str:
    """Return a Python literal string for a dict, one entry per line."""
    if not d:
        return "{}"
    lines = ["{"]
    for key, value in d.items():
        lines.append(f"    {key!r}: {value!r},")
    lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def convert(
    curl: str,
    overwrite: bool = False,
    user_dir: Path | None = None,
    payload_dir: Path | None = None,
    name: str | None = None,
    class_name: str | None = None,
) -> dict[str, str]:
    """Convert ``curl`` into files. Return mapping of created file paths.

    Parameters
    ----------
    curl:
        The pasted cURL command.
    overwrite:
        Overwrite existing files when present.
    user_dir, payload_dir:
        Override the default output directories (for tests).
    name:
        Override the output filename stem (without ``.py``). The matching
        payload file (when split) reuses the same stem with ``.json``.
        Example: ``name="OPDRegistration"`` writes
        ``users/OPDRegistration.py`` and ``payloads/OPDRegistration.json``.
    class_name:
        Override the generated ``HttpUser`` subclass name. If unset, the
        class name is derived from the filename.
    """
    ensure_directories()
    user_dir = user_dir or USERS_DIR
    payload_dir = payload_dir or PAYLOADS_DIR

    request = parse_curl(curl)
    request.headers = _scrub_headers(_clean_all_headers(request.headers))
    request.cookies = _scrub_cookies(request.cookies)

    # Derive a filename; honor the override.
    if name:
        filename = f"{name}.py"
    else:
        filename = _pick_filename(request)
    user_path = user_dir / filename

    payload_file: str | None = None
    if request.payload is not None:
        line_count = _format_inline_payload(request.payload).count("\n") + 1
        if is_large_payload(request.payload, line_count):
            payload_file = filename.replace(".py", ".json")
            write_json(payload_dir / payload_file, request.payload, overwrite=overwrite)
        else:
            payload_file = None

    module_source = _generate_user_module(
        request,
        payload_file,
        class_name_override=class_name,
        name_override=name,
    )

    created: dict[str, str] = {}
    if write_file(user_path, module_source, overwrite=overwrite):
        created[str(user_path)] = module_source

    # Safety checks on the file we just wrote.
    if user_path.exists():
        if not is_valid_python(user_path):
            logger.error("Generated module failed syntax check: %s", user_path)
        elif has_auth_token_hardcoded(user_path):
            logger.error("Generated module still contains a hardcoded token: %s", user_path)
        elif not has_user_class(user_path):
            logger.error("Generated module has no HttpUser subclass: %s", user_path)
        else:
            logger.info("Validation passed for %s", user_path)

    return created


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a cURL command into a Locust HttpUser module.",
    )
    parser.add_argument(
        "curl",
        nargs="?",
        help="cURL string. If omitted, the command reads from stdin.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing users/<file>.py and payloads/<file>.json.",
    )
    parser.add_argument(
        "--name",
        help=(
            "Override the output filename stem (without .py). The matching "
            "payload file (when split) reuses the same stem with .json. "
            'Example: --name OPDRegistration -> users/OPDRegistration.py.'
        ),
    )
    parser.add_argument(
        "--class",
        dest="class_name",
        help=(
            "Override the generated HttpUser subclass name. "
            "Defaults to a CamelCase derivation of the filename."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    curl_text = args.curl or sys.stdin.read()
    if not curl_text.strip():
        logger.error("No cURL provided.")
        return 1
    try:
        created = convert(
            curl_text,
            overwrite=args.overwrite,
            name=args.name,
            class_name=args.class_name,
        )
    except ValueError as exc:
        logger.error("Could not parse cURL: %s", exc)
        return 2
    if not created:
        logger.warning("No files created (targets already exist). Use --overwrite to replace.")
        return 0
    for path in created:
        logger.info("Created: %s", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())