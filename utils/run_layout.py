"""Filename convention for per-API, date-stamped Locust runs.

Every Locust run writes a fixed set of files into ``reports/``. To scale
to many APIs and many runs per day without collisions or analyzer
confusion, each run's files share a single ``run basename`` of the form
``<api>_<YYYY-MM-DD>``. The functions here are the only place that
filename shape is defined — analyzers and orchestrators go through these
helpers so a future naming change is a one-file edit.

Backward compatibility: legacy runs predating this convention are named
``<api>_stats.csv`` with no date segment. They round-trip through
:func:`parse_run_basename` with a synthetic ``None`` date so callers can
still load them via ``--api <name>`` until the user re-runs with the
new convention.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

_DATE_FMT = "%Y-%m-%d"


def run_basename(api: str, date: datetime) -> str:
    """Return ``<api>_<YYYY-MM-DD>`` for a given API and run date."""
    return f"{api}_{date.strftime(_DATE_FMT)}"


def stats_filename(api: str, date: datetime) -> str:
    """Filename for the per-endpoint summary CSV."""
    return f"{run_basename(api, date)}_stats.csv"


def failures_filename(api: str, date: datetime) -> str:
    """Filename for the per-endpoint failure CSV."""
    return f"{run_basename(api, date)}_failures.csv"


def history_filename(api: str, date: datetime) -> str:
    """Filename for Locust's per-second time-series CSV."""
    return f"{run_basename(api, date)}_stats_history.csv"


def exceptions_filename(api: str, date: datetime) -> str:
    """Filename for Locust's exception traceback CSV."""
    return f"{run_basename(api, date)}_exceptions.csv"


def html_filename(api: str, date: datetime) -> str:
    """Filename for Locust's HTML report."""
    return f"{run_basename(api, date)}.html"


def stats_path(reports_dir: Path, api: str, date: datetime) -> Path:
    return reports_dir / stats_filename(api, date)


def failures_path(reports_dir: Path, api: str, date: datetime) -> Path:
    return reports_dir / failures_filename(api, date)


def history_path(reports_dir: Path, api: str, date: datetime) -> Path:
    return reports_dir / history_filename(api, date)


def analysis_filename(api: str, date: datetime, when: datetime) -> str:
    """Filename for the analyzer's Markdown report.

    Includes a ``<HHMMSS>`` suffix so multiple analyses of the same
    run on the same day don't overwrite each other.
    """
    return f"analysis_{run_basename(api, date)}_{when.strftime('%H%M%S')}.md"


def parse_run_basename(name: str) -> tuple[str, datetime | None] | None:
    """Parse a run basename into ``(api, date | None)``.

    Returns ``None`` when ``name`` doesn't match the convention. A legacy
    name like ``"LegacyAPI"`` (no date segment) parses successfully with
    ``date = None`` so callers can still address it via ``--api``.
    """
    if not name:
        return None
    if "_" not in name:
        # Legacy: bare API name with no date.
        return (name, None)
    api, _, tail = name.rpartition("_")
    try:
        date = datetime.strptime(tail, _DATE_FMT).date()
    except ValueError:
        return None
    if not api:
        return None
    return (api, datetime(date.year, date.month, date.day))