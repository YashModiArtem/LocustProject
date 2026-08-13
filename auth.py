"""
Authentication and shared HTTP headers.

Never hardcode the Bearer token in API scripts. Always import ``get_headers``
from this module. The token is resolved at runtime from the environment
variable defined in ``config.py`` (``LOCUST_AUTH_TOKEN`` by default).

Resolution order (first match wins):
  1. Real environment variable (e.g. ``set LOCUST_AUTH_TOKEN=...``)
  2. Local ``.env`` file at the project root (loaded by ``config``)
  3. Empty string (all requests will be unauthorized — surfaced clearly
     in logs)
"""

import os

from config import ENV_FILE, TOKEN_ENV_VAR
from utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Token resolution
# ---------------------------------------------------------------------------
TOKEN = os.getenv(TOKEN_ENV_VAR, "")

if TOKEN:
    source = ".env" if ENV_FILE.exists() and os.environ.get(TOKEN_ENV_VAR, "") == TOKEN else "environment"
    logger.info(
        "Loaded %s (%d chars, prefix=%s)",
        TOKEN_ENV_VAR,
        len(TOKEN),
        TOKEN[:10] + "...",
    )
else:
    logger.warning(
        "%s not set. .env file present: %s. Requests will lack Authorization.",
        TOKEN_ENV_VAR,
        ENV_FILE.exists(),
    )

# ---------------------------------------------------------------------------
# Common headers shared by every API request
# ---------------------------------------------------------------------------
COMMON_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Content-Type": "application/json",
    "Origin": "https://qa.bmchealth.in",
    "Priority": "u=1, i",
    "Sec-CH-UA": '"Not;A=Brand";v="8", "Chromium";v="150", "Google Chrome";v="150"',
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/150.0.0.0 Safari/537.36"
    ),
}


def get_headers(extra_headers: dict | None = None) -> dict:
    """Return a fresh copy of ``COMMON_HEADERS`` with auth + any extras.

    Parameters
    ----------
    extra_headers:
        Optional dict of request-specific headers (e.g. ``Referer``).
        These override common headers if keys collide, *except* for
        ``Authorization``: the real Bearer token always wins so that a
        stale or placeholder value in ``extra_headers`` cannot strip auth
        from the outgoing request.

    Returns
    -------
    dict
        Headers ready to pass to ``self.client.post(..., headers=...)``.
    """
    headers = dict(COMMON_HEADERS)
    auth_value = f"Bearer {TOKEN}" if TOKEN else ""

    if extra_headers:
        # Preserve the real auth header even if extra_headers contains a
        # placeholder/stale Authorization value.
        incoming = dict(extra_headers)
        incoming.pop("Authorization", None)
        headers.update(incoming)

    headers["Authorization"] = auth_value

    return headers
