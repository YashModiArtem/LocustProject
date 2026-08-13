"""
Parse raw cURL commands into structured Python dicts.

The parser is intentionally tolerant: cURL pasted from browser dev tools,
Postman, or hand-written may differ in quoting, line continuations, and
header formatting. We accept a wide range of inputs.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

from utils.logger import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class ParsedRequest:
    """Structured representation of a parsed cURL command."""

    method: str = "GET"
    url: str = ""
    path: str = ""            # path + query string, no host
    host: str = ""            # scheme://host
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, str] = field(default_factory=dict)
    payload: Any = None
    payload_is_json: bool = False
    raw: str = ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def parse_curl(curl: str) -> ParsedRequest:
    """Parse a cURL command string into a :class:`ParsedRequest`."""
    request = ParsedRequest(raw=curl)

    if not curl or not curl.strip():
        raise ValueError("Empty cURL input")

    # _tokenize internally extracts the body as an opaque blob and
    # restores it into the tokens list, so downstream code finds it.
    tokens = _tokenize(curl)
    method, path_args = _extract_method(tokens)

    request.method = method
    request.url = _first_url(path_args) or ""
    request.headers = _extract_headers(tokens)
    request.cookies = _extract_cookies(tokens)
    body_arg = _extract_body_token(tokens)
    request.payload, request.payload_is_json = _parse_body_value(body_arg)
    request.query_params = _extract_query_params(request.url)
    request.host, request.path = _split_url(request.url)

    logger.info(
        "Parsed cURL: %s %s (headers=%d, cookies=%d, payload=%s)",
        request.method,
        request.path or request.url,
        len(request.headers),
        len(request.cookies),
        "yes" if request.payload is not None else "no",
    )
    return request


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------
def _tokenize(curl: str) -> list[str]:
    """Strip Windows-cmd escapes, then shlex-split respecting quotes.

    Windows cmd.exe uses ``^`` to escape special characters (``^"`` for a
    literal quote, ``^^`` for a literal caret, ``^<``/``^>``/``^&`` etc.)
    and ``\\\"`` inside JSON bodies. We normalize those into plain
    shell-style input before invoking ``shlex``.

    The body is extracted BEFORE the cmd-cleanup steps so we can spot
    the wrapper as ``^"…^"`` (distinct from JSON's bare ``"``).
    """
    body_placeholder = "\x00BODY\x00"
    body_value, prepared = _extract_body_for_shlex(curl, body_placeholder)

    tokens = shlex.split(prepared, posix=True)
    tokens = [_unquote(t) for t in tokens]

    if body_value is not None:
        tokens = _restore_body(tokens, body_value)

    return tokens


def _extract_body_for_shlex(curl: str, placeholder: str) -> tuple[str | None, str]:
    """Isolate the request body before any other cleanup.

    The body wrapper in Windows-cmd-style cURL is ``^"<BODY>^"`` — both
    quotes carry a leading caret, which distinguishes them from JSON
    quotes inside the body. Extracting on this signature avoids trying
    to balance JSON quotes.

    The bash / DevTools form wraps the body in plain ``"…"`` with inner
    ``\"`` escapes (and occasional ``\\"`` for an escaped backslash
    followed by a literal quote). A naive non-greedy regex would stop at
    the first inner ``"``, truncating the body to ``{``. We instead match
    either ``\\.`` (any backslash-escape) or ``[^"\\]`` (any non-quote
    non-backslash char) inside the wrapper.

    Returns the body text (with cmd escapes normalized but JSON escapes
    preserved) and the remaining curl text with the body replaced by
    ``placeholder``.
    """
    # Match the cmd-escape-quoted body wrapper: ^" ... ^"
    body_pattern = re.compile(
        r"(?P<flag>--data(?:-raw|-binary)?|-d)\s+\^\"(?P<body>.*?)\^\"",
        re.DOTALL,
    )
    match = body_pattern.search(curl)
    if not match:
        # Fallback to plain bash / DevTools wrapper: "…". Inside the
        # wrapper, allow \" (escaped quote) or any non-quote non-backslash
        # char, so the regex doesn't terminate at the first inner quote.
        fallback = re.compile(
            r'(?P<flag>--data(?:-raw|-binary)?|-d)\s+(?P<quote>["\'])'
            r'(?P<body>(?:\\.|[^"\\])*)'
            r"(?P=quote)",
            re.DOTALL,
        )
        m2 = fallback.search(curl)
        if not m2:
            return None, _cleanup_cmd(curl)
        body_raw = m2.group("body")
        replaced = (
            curl[: m2.start()]
            + m2.group("flag")
            + " "
            + placeholder
            + curl[m2.end():]
        )
        return _cleanup_cmd_body(body_raw), _cleanup_cmd(replaced)

    body_raw = match.group("body")
    replaced = (
        curl[: match.start()]
        + match.group("flag")
        + " "
        + placeholder
        + curl[match.end():]
    )
    return _cleanup_cmd_body(body_raw), _cleanup_cmd(replaced)


def _cleanup_cmd_body(body: str) -> str:
    """Normalize cmd escapes inside a request body.

    Browser-generated cURL wraps a JSON body in ``^"…^"`` (cmd-style) and
    re-escapes every quote inside as ``\\"`` so cmd passes literal quotes
    through. We collapse that re-escaping back to plain JSON so the
    resulting text is what the server actually receives.

    Transformations:
      - ``\\\\"`` (backslash+quote) -> ``"``
      - ``^<special>`` -> ``<special>`` (cmd quote/escape removal)
      - ``\\\n`` -> ``\n`` (line continuation collapse)
    """
    cleaned = body
    # First: collapse any backslash+quote (common shell-escape of a literal
    # quote inside a -d body) into a plain quote. This handles both the
    # browser's \" escaping and any leftover ^\" that survived earlier
    # passes.
    cleaned = cleaned.replace('\\"', '"').replace("\\'", "'")
    # ``^\<char>`` -> ``<char>`` for cmd-specials.
    cleaned = re.sub(r"\^([\"'<>&|()%!,])", r"\1", cleaned)
    # Remaining carets are line-breaks; turn them into spaces so JSON keys
    # that were split across lines stay readable.
    cleaned = cleaned.replace("^", " ")
    # Backslash-newline line continuations: collapse to nothing.
    cleaned = cleaned.replace("\\\n", "").replace("\\\r\n", "")
    return cleaned


def _cleanup_cmd(text: str) -> str:
    """Strip Windows-cmd escapes from non-body text.

    Order matters:
      1. ``\\\n`` -> space (line continuation).
      2. ``^\\`` -> ``\\`` (cmd escapes a literal backslash).
      3. ``^<special>`` -> ``<special>`` (cmd quote/escape removal).
      4. Bare ``^`` -> space (cmd line-break).

    Note: we deliberately do NOT collapse ``\\"`` -> ``"`` here. The
    ``-H "sec-ch-ua: \\"Not;A=Brand\\";v=\\"8\\", ..."`` pattern from
    bash / browser DevTools relies on shlex's posix mode handling
    ``\\"`` natively as a literal quote inside a quoted string. Pre-
    collapsing it leaves shlex with unbalanced quotes, which truncates
    multi-quoted header values like ``sec-ch-ua``.
    """
    cleaned = text.replace("\\\n", " ").replace("\\\r\n", " ")
    cleaned = cleaned.replace("^\\", "\\")
    cleaned = re.sub(r"\^([\"'<>&|()%!,])", r"\1", cleaned)
    cleaned = cleaned.replace("^", " ")
    return cleaned


def _restore_body(tokens: list[str], body_value: str) -> list[str]:
    """Replace the placeholder token with the original body value."""
    restored: list[str] = []
    replaced = False
    for tok in tokens:
        if not replaced and "\x00BODY\x00" in tok:
            restored.append(tok.replace("\x00BODY\x00", body_value))
            replaced = True
        else:
            restored.append(tok)
    if not replaced:
        # Placeholder was absent (e.g. -d with no following quoted token).
        # Append at end so downstream code still finds a body.
        restored.append(body_value)
    return restored


def _unquote(token: str) -> str:
    """Strip a single layer of matched surrounding single or double quotes."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


# ---------------------------------------------------------------------------
# Method, URL, body extraction
# ---------------------------------------------------------------------------
_METHOD_FLAGS = {"-X", "--request"}
_HEADER_FLAGS = {"-H", "--header"}
_COOKIE_FLAGS = {"-b", "--cookie"}
_DATA_FLAGS = {"-d", "--data", "--data-raw", "--data-binary"}
_URL_FLAGS = {"--url", "-url"}  # Postman and Windows console variants


def _extract_method(tokens: list[str]) -> tuple[str, list[str]]:
    """Return (method, positional-url-args).

    The body is preserved in the token stream (via placeholder restoration)
    and pulled out separately by :func:`_extract_body_token`.
    """
    method = "GET"
    urls: list[str] = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]

        if tok in _METHOD_FLAGS and i + 1 < len(tokens):
            method = tokens[i + 1].upper()
            i += 2
            continue

        if tok in _URL_FLAGS and i + 1 < len(tokens):
            urls.append(tokens[i + 1])
            i += 2
            continue

        if tok in _DATA_FLAGS and i + 1 < len(tokens):
            # Implies POST when the user used -d without -X.
            if method == "GET":
                method = "POST"
            i += 2
            continue

        if tok in _HEADER_FLAGS or tok in _COOKIE_FLAGS:
            i += 2
            continue

        # Skip the leading literal "curl" token.
        if tok.lower() == "curl":
            i += 1
            continue

        # Positional argument -> URL candidate.
        if not tok.startswith("-"):
            urls.append(tok)
        i += 1

    return method, urls


def _extract_body_token(tokens: list[str]) -> str | None:
    """Return the body value sitting after the last ``-d``/``--data*`` flag."""
    for i, tok in enumerate(tokens):
        if tok in _DATA_FLAGS and i + 1 < len(tokens):
            return tokens[i + 1]
    return None


def _first_url(urls: list[str]) -> str | None:
    """Return the first URL that actually looks like one."""
    for candidate in urls:
        if candidate.startswith("http://") or candidate.startswith("https://"):
            return candidate
    return urls[0] if urls else None


# ---------------------------------------------------------------------------
# Headers / cookies / body
# ---------------------------------------------------------------------------
def _extract_headers(tokens: list[str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    i = 0
    while i < len(tokens):
        if tokens[i] in _HEADER_FLAGS and i + 1 < len(tokens):
            name, _, value = tokens[i + 1].partition(":")
            if name:
                headers[name.strip()] = value.strip()
            i += 2
        else:
            i += 1
    return headers


def _extract_cookies(tokens: list[str]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    i = 0
    while i < len(tokens):
        if tokens[i] in _COOKIE_FLAGS and i + 1 < len(tokens):
            raw = tokens[i + 1]
            # Cookies can be passed as a single "k=v; k2=v2" string.
            for chunk in raw.split(";"):
                if "=" in chunk:
                    name, _, value = chunk.strip().partition("=")
                    cookies[name] = value
            i += 2
        else:
            i += 1
    return cookies


def _extract_body(body: str | None) -> tuple[Any, bool]:
    """Return (parsed-body, is-json-flag). Falls back to raw string."""
    return _parse_body_value(body)


def _parse_body_value(body: str | None) -> tuple[Any, bool]:
    """Return (parsed-body, is-json-flag). Falls back to raw string."""
    if body is None:
        return None, False
    try:
        return json.loads(body), True
    except (ValueError, TypeError):
        return body, False


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------
def _extract_query_params(url: str) -> dict[str, str]:
    if not url:
        return {}
    parsed = urlparse(url)
    flat: dict[str, str] = {}
    for key, values in parse_qs(parsed.query).items():
        flat[key] = values[0] if values else ""
    return flat


def _split_url(url: str) -> tuple[str, str]:
    """Return (host-with-scheme, path-with-query)."""
    if not url:
        return "", ""
    parsed = urlparse(url)
    host = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme else ""
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return host, path
