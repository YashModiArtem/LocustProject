"""
Analyze the most recent Locust report and emit a professional Markdown report.

The analyzer does not hardcode performance thresholds. Instead, it parses
``analyzer_rules.md`` for threshold sections and report-template sections.
Update the markdown file to retune thresholds or templates without touching
Python.

Inputs
------
- ``reports/*.csv``  — Locust per-request stats (preferred; richest data).
- ``reports/*.html`` — Locust HTML report (used for the run summary header).
- ``analyzer_rules.md`` — thresholds + report template.

Output
------
- ``reports/analysis_<timestamp>.md``
"""

from __future__ import annotations

import argparse
import csv
import re
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import ANALYZER_RULES_FILE, REPORTS_DIR, ensure_directories  # noqa: E402
from utils.helpers import read_file  # noqa: E402
from utils.logger import get_logger  # noqa: E402

logger = get_logger("report_analyzer")


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class RequestStat:
    """One row from ``<run>_stats.csv``."""

    method: str
    name: str
    requests: int
    failures: int
    median_ms: float
    p95_ms: float
    avg_ms: float
    min_ms: float
    max_ms: float
    rps: float
    avg_size: float

    @property
    def success_rate(self) -> float:
        if self.requests == 0:
            return 0.0
        return ((self.requests - self.failures) / self.requests) * 100

    @property
    def failure_rate(self) -> float:
        return 100 - self.success_rate


@dataclass
class FailureStat:
    """One row from ``<run>_failures.csv``."""

    method: str
    name: str
    error: str
    occurrences: int


@dataclass
class ReportData:
    """Aggregated data extracted from a single Locust run."""

    run_name: str
    stats: list[RequestStat]
    failures: list[FailureStat]
    csv_paths: list[Path]
    aggregated: dict[str, Any]
    profile: "RunProfile | None" = None


@dataclass
class RunProfile:
    """Load profile of a Locust run.

    Requested values come from CLI flags (``-u``, ``-r``, ``-t``,
    ``--host``); observed values come from the per-second
    ``*_stats_history.csv`` written alongside ``*_stats.csv``. The two
    are rendered side-by-side so a saturated run (requested 100, peak
    observed 47) is visible at a glance.
    """

    requested_users: int | None = None
    spawn_rate: float | None = None
    requested_duration: str | None = None
    host: str | None = None
    observed_peak_users: int | None = None
    observed_start: str | None = None
    observed_end: str | None = None


# ---------------------------------------------------------------------------
# Rule parsing
# ---------------------------------------------------------------------------
@dataclass
class Thresholds:
    """Performance thresholds extracted from analyzer_rules.md."""

    p95_acceptable: float = 500.0
    p95_warning: float = 1500.0
    failure_rate_warning: float = 1.0
    failure_rate_critical: float = 5.0
    success_rate_target: float = 99.0

    @classmethod
    def from_rules(cls, rules_text: str) -> "Thresholds":
        """Extract numeric thresholds from a simple `key: value` section."""
        defaults = cls()
        section = _extract_section(rules_text, "Thresholds") or rules_text
        for line in section.splitlines():
            if ":" not in line or line.strip().startswith("#"):
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower().replace(" ", "_")
            try:
                num = float(value.strip().rstrip("ms%").strip())
            except ValueError:
                continue
            attr_map = {
                "p95_acceptable": "p95_acceptable",
                "p95_warning": "p95_warning",
                "failure_rate_warning": "failure_rate_warning",
                "failure_rate_critical": "failure_rate_critical",
                "success_rate_target": "success_rate_target",
            }
            if key in attr_map:
                setattr(defaults, attr_map[key], num)
        return defaults


def _extract_section(text: str, heading: str) -> str | None:
    """Return the body under a markdown ``## heading`` block, or None."""
    pattern = re.compile(
        rf"^##\s+{re.escape(heading)}\s*$",
        re.IGNORECASE | re.MULTILINE,
    )
    match = pattern.search(text)
    if not match:
        return None
    rest = text[match.end():]
    next_heading = re.search(r"^##\s+", rest, re.MULTILINE)
    return rest[: next_heading.start()] if next_heading else rest


# ---------------------------------------------------------------------------
# Locust CSV parsing
# ---------------------------------------------------------------------------
def _find_run(
    api: str | None,
    date: datetime | None,
    reports_dir: Path,
) -> tuple[Path, str, datetime | None] | None:
    """Locate the stats CSV for a run, honoring the ``<api>_<date>`` convention.

    Selection rules:
      - ``api`` + ``date``: must match exactly; otherwise ``None``.
      - ``api`` only: most recent run for that API.
      - neither: most recent run across all APIs.
      - Legacy un-dated ``<api>_stats.csv`` files are accepted as a
        last-resort fallback when ``api`` is given, so existing runs keep
        working until the user re-runs with the new convention.

    Returns ``(stats_path, run_basename, date_or_None)`` on success.
    """
    ensure_directories()

    # New convention: <api>_<YYYY-MM-DD>_stats.csv
    if api and date:
        from utils.run_layout import stats_filename  # local import avoids cycles

        candidate = reports_dir / stats_filename(api, date)
        if candidate.exists():
            return candidate, f"{api}_{date:%Y-%m-%d}", date
        return None

    glob_pat = f"{api}_*_stats.csv" if api else "*_*_stats.csv"
    from utils.run_layout import parse_run_basename  # local import

    def _sort_key(p: Path) -> tuple[int, float]:
        # Primary: parsed date (epoch days, 0 for undated/legacy so they sort first).
        # Secondary: mtime, so among legacy files we still pick the newest.
        parsed = parse_run_basename(p.name[: -len("_stats.csv")])
        if parsed and parsed[1]:
            return (parsed[1].toordinal(), p.stat().st_mtime)
        return (0, p.stat().st_mtime)

    matches = sorted(
        (p for p in reports_dir.glob(glob_pat)
         if not p.name.endswith("_stats_history.csv")),
        key=_sort_key,
    )
    if api and date is None and matches:
        # Newest run for this API.
        path = matches[-1]
        basename = path.name[: -len("_stats.csv")]
        parsed = parse_run_basename(basename)
        return path, basename, parsed[1] if parsed else None
    if matches:
        path = matches[-1]
        basename = path.name[: -len("_stats.csv")]
        parsed = parse_run_basename(basename)
        return path, basename, parsed[1] if parsed else None

    # Legacy fallback: <api>_stats.csv (no date segment).
    if api:
        legacy = reports_dir / f"{api}_stats.csv"
        if legacy.exists():
            return legacy, api, None
        return None

    # Last resort: most recent un-dated file.
    legacy_matches = sorted(
        (p for p in reports_dir.glob("*_stats.csv")
         if not p.name.endswith("_stats_history.csv")),
        key=lambda p: p.stat().st_mtime,
    )
    if legacy_matches:
        path = legacy_matches[-1]
        return path, path.name[: -len("_stats.csv")], None
    return None


def _load_stats(stats_path: Path) -> list[RequestStat]:
    stats: list[RequestStat] = []
    with stats_path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if row.get("Name") in (None, "Name", "Aggregated"):
                continue
            try:
                stats.append(
                    RequestStat(
                        method=row.get("Method", ""),
                        name=row.get("Name", ""),
                        requests=int(row.get("Request Count", 0) or 0),
                        failures=int(row.get("Failure Count", 0) or 0),
                        median_ms=float(row.get("Median Response Time", 0) or 0),
                        p95_ms=float(row.get("95%", 0) or 0),
                        avg_ms=float(row.get("Average Response Time", 0) or 0),
                        min_ms=float(row.get("Min Response Time", 0) or 0),
                        max_ms=float(row.get("Max Response Time", 0) or 0),
                        rps=float(row.get("Requests/s", 0) or 0),
                        avg_size=float(row.get("Average Content Size", 0) or 0),
                    )
                )
            except ValueError as exc:
                logger.warning("Skipping malformed stats row: %s (%s)", row, exc)
    return stats


def _load_failures(failures_path: Path) -> list[FailureStat]:
    failures: list[FailureStat] = []
    if not failures_path.exists():
        return failures
    with failures_path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            try:
                failures.append(
                    FailureStat(
                        method=row.get("Method", ""),
                        name=row.get("Name", ""),
                        error=row.get("Error", ""),
                        occurrences=int(row.get("Occurrences", 0) or 0),
                    )
                )
            except ValueError as exc:
                logger.warning("Skipping malformed failure row: %s (%s)", row, exc)
    return failures


def _load_observed_profile(run_name: str, reports_dir: Path | None = None) -> dict[str, Any]:
    """Extract observed load-profile values from ``<run>_stats_history.csv``.

    Returns a dict with keys ``observed_peak_users``, ``observed_start``,
    ``observed_end`` (ISO strings). Missing or malformed files return an
    empty dict so callers can use ``.get()`` defaults.
    """
    base = reports_dir or REPORTS_DIR
    history_path = base / f"{run_name}_stats_history.csv"
    if not history_path.exists():
        return {}
    peak: int | None = None
    first_ts: int | None = None
    last_ts: int | None = None
    with history_path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            ts_raw = row.get("Timestamp")
            user_raw = row.get("User Count")
            if not ts_raw or user_raw is None:
                continue
            try:
                ts = int(ts_raw)
                users = int(user_raw)
            except ValueError:
                continue
            if first_ts is None:
                first_ts = ts
            last_ts = ts
            if peak is None or users > peak:
                peak = users

    from datetime import datetime, timezone  # local import keeps top tidy

    def _iso(epoch: int | None) -> str | None:
        if epoch is None:
            return None
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()

    return {
        "observed_peak_users": peak,
        "observed_start": _iso(first_ts),
        "observed_end": _iso(last_ts),
    }


def load_report(  # noqa: PLR0913
    *,
    api: str | None = None,
    date: datetime | None = None,
    requested_users: int | None = None,
    spawn_rate: float | None = None,
    requested_duration: str | None = None,
    host: str | None = None,
    reports_dir: Path | None = None,
) -> ReportData | None:
    """Locate and parse a Locust run from ``reports_dir`` (default: REPORTS_DIR).

    Selection rules (see :func:`_find_run`):
      - ``api`` + ``date``: must match exactly.
      - ``api`` only: most recent run for that API.
      - neither: most recent run across all APIs.
    """
    base = reports_dir or REPORTS_DIR
    found = _find_run(api, date, base)
    if found is None:
        if api and date:
            logger.error(
                "No stats CSV for --api %s --date %s in %s",
                api, date.strftime("%Y-%m-%d"), base,
            )
        elif api:
            logger.error("No stats CSV found for --api %s in %s", api, base)
        else:
            logger.error("No stats CSV found in %s", base)
        raise SystemExit(1)

    stats_path, run_name, run_date = found
    failures_path = base / f"{run_name}_failures.csv"

    stats = _load_stats(stats_path)
    failures = _load_failures(failures_path)

    aggregated = _aggregate(stats)

    observed = _load_observed_profile(run_name, reports_dir=base)
    profile = RunProfile(
        requested_users=requested_users,
        spawn_rate=spawn_rate,
        requested_duration=requested_duration,
        host=host,
        observed_peak_users=observed.get("observed_peak_users"),
        observed_start=observed.get("observed_start"),
        observed_end=observed.get("observed_end"),
    )

    return ReportData(
        run_name=run_name,
        stats=stats,
        failures=failures,
        csv_paths=[stats_path] + ([failures_path] if failures_path.exists() else []),
        aggregated=aggregated,
        profile=profile,
    )


# Backward-compatible alias used by existing callers / tests.
def load_latest_report(  # noqa: PLR0913
    *,
    requested_users: int | None = None,
    spawn_rate: float | None = None,
    requested_duration: str | None = None,
    host: str | None = None,
) -> ReportData | None:
    """Deprecated: prefer :func:`load_report` with explicit ``api``/``date``."""
    return load_report(
        requested_users=requested_users,
        spawn_rate=spawn_rate,
        requested_duration=requested_duration,
        host=host,
    )


def _aggregate(stats: list[RequestStat]) -> dict[str, Any]:
    """Roll up totals across endpoints."""
    if not stats:
        return {
            "total_requests": 0,
            "total_failures": 0,
            "success_rate": 0.0,
            "failure_rate": 0.0,
            "avg_response_ms": 0.0,
            "p95_response_ms": 0.0,
            "p99_response_ms": 0.0,
            "max_response_ms": 0.0,
            "throughput_rps": 0.0,
            "endpoints": 0,
        }

    total_requests = sum(s.requests for s in stats)
    total_failures = sum(s.failures for s in stats)
    success_rate = ((total_requests - total_failures) / total_requests * 100) if total_requests else 0.0

    p95_samples = [s.p95_ms for s in stats if s.p95_ms > 0]
    max_samples = [s.max_ms for s in stats if s.max_ms > 0]
    avg_samples = [s.avg_ms for s in stats if s.avg_ms > 0]

    return {
        "total_requests": total_requests,
        "total_failures": total_failures,
        "success_rate": success_rate,
        "failure_rate": 100 - success_rate,
        "avg_response_ms": statistics.mean(avg_samples) if avg_samples else 0.0,
        "p95_response_ms": max(p95_samples) if p95_samples else 0.0,
        # Locust's CSV gives 95%; treat the worst-case endpoint P95 as a P99 proxy.
        "p99_response_ms": max(p95_samples) if p95_samples else 0.0,
        "max_response_ms": max(max_samples) if max_samples else 0.0,
        "throughput_rps": sum(s.rps for s in stats),
        "endpoints": len(stats),
    }


# ---------------------------------------------------------------------------
# Findings + verdict
# ---------------------------------------------------------------------------
@dataclass
class Finding:
    """One issue or observation surfaced by the analyzer."""

    severity: str  # INFO, LOW, MEDIUM, HIGH, CRITICAL
    title: str
    detail: str


def _derive_findings(report: ReportData, thresholds: Thresholds) -> list[Finding]:
    findings: list[Finding] = []
    agg = report.aggregated

    if agg["failure_rate"] >= thresholds.failure_rate_critical:
        findings.append(
            Finding("CRITICAL", "Failure rate is critical",
                    f"Overall failure rate {agg['failure_rate']:.2f}% exceeds "
                    f"the {thresholds.failure_rate_critical}% threshold.")
        )
    elif agg["failure_rate"] >= thresholds.failure_rate_warning:
        findings.append(
            Finding("HIGH", "Failure rate is elevated",
                    f"Overall failure rate {agg['failure_rate']:.2f}% exceeds "
                    f"the {thresholds.failure_rate_warning}% warning threshold.")
        )

    if agg["success_rate"] < thresholds.success_rate_target:
        findings.append(
            Finding("HIGH", "Success rate below target",
                    f"Success rate {agg['success_rate']:.2f}% is below the "
                    f"{thresholds.success_rate_target}% target.")
        )

    if agg["p95_response_ms"] >= thresholds.p95_warning:
        findings.append(
            Finding("HIGH", "P95 response time is high",
                    f"Worst-endpoint P95 is {agg['p95_response_ms']:.0f} ms "
                    f"(warning at {thresholds.p95_warning:.0f} ms).")
        )
    elif agg["p95_response_ms"] >= thresholds.p95_acceptable:
        findings.append(
            Finding("MEDIUM", "P95 response time is elevated",
                    f"Worst-endpoint P95 is {agg['p95_response_ms']:.0f} ms "
                    f"(acceptable up to {thresholds.p95_acceptable:.0f} ms).")
        )

    # Per-endpoint hotspots.
    slow_endpoints = [s for s in report.stats if s.p95_ms >= thresholds.p95_warning]
    for stat in sorted(slow_endpoints, key=lambda s: s.p95_ms, reverse=True)[:3]:
        findings.append(
            Finding("MEDIUM", f"Slow endpoint: {stat.name}",
                    f"P95 {stat.p95_ms:.0f} ms, avg {stat.avg_ms:.0f} ms "
                    f"over {stat.requests} requests.")
        )

    failing_endpoints = [s for s in report.stats if s.failures > 0]
    for stat in sorted(failing_endpoints, key=lambda s: s.failure_rate, reverse=True)[:3]:
        findings.append(
            Finding("HIGH", f"Failing endpoint: {stat.name}",
                    f"{stat.failures}/{stat.requests} requests failed "
                    f"({stat.failure_rate:.2f}%).")
        )

    if not findings:
        findings.append(
            Finding("INFO", "All metrics within thresholds",
                    "No bottlenecks or failures detected.")
        )
    return findings


def _verdict(findings: list[Finding]) -> str:
    severities = {f.severity for f in findings}
    if "CRITICAL" in severities:
        return "FAIL - critical issues detected"
    if "HIGH" in severities:
        return "CONDITIONAL PASS - investigate high-severity findings"
    if "MEDIUM" in severities:
        return "PASS WITH NOTES - monitor the medium-severity findings"
    return "PASS"


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------
def _format_p95_section(stats: list[RequestStat]) -> str:
    if not stats:
        return "_No endpoint data available._"
    rows = ["\n", "| Endpoint | Method | Requests | Failures | Failure % | Avg (ms) | P95 (ms) | RPS |", "|---|---|---:|---:|---:|---:|---:|---:|"]
    for s in sorted(stats, key=lambda x: x.p95_ms, reverse=True):
        rows.append(
            f"| `{s.name}` | {s.method} | {s.requests} | {s.failures} | "
            f"{s.failure_rate:.2f}% | {s.avg_ms:.0f} | {s.p95_ms:.0f} | {s.rps:.1f} |"
        )
    return "\n".join(rows)


def _format_failures_section(failures: list[FailureStat]) -> str:
    if not failures:
        return "_No failures recorded._"
    rows = ["\n", "| Endpoint | Method | Error | Occurrences |", "|---|---|---|---:|"]
    for f in sorted(failures, key=lambda x: x.occurrences, reverse=True):
        short_err = (f.error[:120] + "...") if len(f.error) > 120 else f.error
        rows.append(f"| `{f.name}` | {f.method} | `{short_err}` | {f.occurrences} |")
    return "\n".join(rows)


def _format_load_profile(profile: RunProfile | None) -> str:
    """Render the Load Profile table for section 4 of the report."""
    if profile is None:
        return (
            "Load profile not provided. Re-run with `--users`, `--spawn-rate`, "
            "`--run-time`, `--host` to populate this section."
        )

    def _req(value, suffix: str = "") -> str:
        return f"{value}{suffix}" if value is not None else "—"

    spawn = profile.spawn_rate
    spawn_str = f"{spawn:g}/s" if spawn is not None else "—"

    # Observed duration: prefer end - start when both are present.
    observed_duration = "—"
    if profile.observed_start and profile.observed_end:
        from datetime import datetime  # local import keeps top tidy

        try:
            t0 = datetime.fromisoformat(profile.observed_start)
            t1 = datetime.fromisoformat(profile.observed_end)
            secs = int((t1 - t0).total_seconds())
            if secs >= 3600:
                observed_duration = f"{secs // 3600}h {(secs % 3600) // 60}m"
            elif secs >= 60:
                observed_duration = f"{secs // 60}m {secs % 60}s"
            else:
                observed_duration = f"{secs}s"
        except ValueError:
            observed_duration = "—"

    rows = ["\n", "| Field | Requested | Observed |", "|---|---:|---:|"]
    rows.append(
        f"| Concurrent users | {_req(profile.requested_users)} "
        f"| {_req(profile.observed_peak_users)} |"
    )
    rows.append(f"| Spawn rate | {spawn_str} | — |")
    rows.append(
        f"| Run duration | {_req(profile.requested_duration)} "
        f"| {observed_duration} |"
    )
    rows.append(f"| Target host | {_req(profile.host)} | — |")
    return "\n".join(rows)


def _format_findings_section(findings: list[Finding]) -> str:
    order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
    rows = []
    for f in sorted(findings, key=lambda x: order.get(x.severity, 99)):
        rows.append(f"### {f.severity} - {f.title}\n\n{f.detail}\n")
    return "\n".join(rows)


def render_markdown(
    report: ReportData,
    findings: list[Finding],
    verdict: str,
    rules_text: str,
) -> str:
    """Render a full performance report as Markdown."""
    agg = report.aggregated
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    md = f"""# Performance Test Report - {report.run_name}

_Generated: {timestamp}_
_Source files: {", ".join(p.name for p in report.csv_paths)}_

## 1. Executive Summary

{verdict}

The run executed **{agg['total_requests']}** requests across **{agg['endpoints']}**
endpoint(s). The overall success rate was **{agg['success_rate']:.2f}%**, with
**{agg['total_failures']}** failures. Worst-endpoint P95 response time was
**{agg['p95_response_ms']:.0f} ms**, and aggregate throughput was
**{agg['throughput_rps']:.1f} req/s**.

## 2. APIs Tested

{", ".join(f"`{s.method} {s.name}`" for s in report.stats) or "_None recorded._"}

## 3. Total Requests

| Metric | Value |
|---|---:|
| Total requests | {agg['total_requests']} |
| Total failures | {agg['total_failures']} |
| Endpoints exercised | {agg['endpoints']} |

## 4. Load Profile

{_format_load_profile(report.profile)}

## 5. Success Rate

**{agg['success_rate']:.2f}%** of requests completed without error.

## 6. Failure Rate

**{agg['failure_rate']:.2f}%** of requests failed ({agg['total_failures']} of {agg['total_requests']}).

## 7. Response Time Statistics

| Metric | Value |
|---|---:|
| Average | {agg['avg_response_ms']:.0f} ms |
| P95 (worst endpoint) | {agg['p95_response_ms']:.0f} ms |
| P99 (worst endpoint) | {agg['p99_response_ms']:.0f} ms |
| Max | {agg['max_response_ms']:.0f} ms |

## 8. Throughput

**{agg['throughput_rps']:.1f}** requests per second (aggregated across all endpoints).

## 9. Endpoint Performance

{_format_p95_section(report.stats)}

## 10. Error Analysis

{_format_failures_section(report.failures)}

## 11. Issues (ranked by severity)

{_format_findings_section(findings)}

## 12. Bottlenecks

{_section_or_default(rules_text, "Bottlenecks", "No bottlenecks explicitly flagged.")}

## 13. Recommendations

{_section_or_default(rules_text, "Recommendations", "No additional recommendations provided.")}

## 14. Final Verdict

**{verdict}**

Findings ranked above should drive follow-up work. Severity is determined
by the thresholds configured in `analyzer_rules.md`.
"""
    return md


def _section_or_default(rules_text: str, heading: str, fallback: str) -> str:
    body = _extract_section(rules_text, heading)
    if not body:
        return fallback
    return body.strip()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze a Locust run and write a Markdown summary.",
    )
    parser.add_argument(
        "--api",
        type=str,
        help=(
            "API name to analyze (e.g. OPDPatientRegistration). With --date, "
            "selects that exact run; without --date, picks the most recent "
            "run for that API. Omit to pick the most recent run across all APIs."
        ),
    )
    parser.add_argument(
        "--date",
        type=str,
        help="Run date in YYYY-MM-DD format. Requires --api.",
    )
    parser.add_argument(
        "--rules",
        type=Path,
        default=ANALYZER_RULES_FILE,
        help="Path to analyzer_rules.md (defaults to project root).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Output Markdown path. Defaults to reports/analysis_<api>_<date>_<HHMMSS>.md.",
    )
    parser.add_argument(
        "--users",
        type=int,
        help="Concurrent users requested (matches Locust's -u flag).",
    )
    parser.add_argument(
        "--spawn-rate",
        type=float,
        help="Spawn rate requested (matches Locust's -r flag, users/sec).",
    )
    parser.add_argument(
        "--run-time",
        type=str,
        help="Run duration requested (matches Locust's -t flag, e.g. 5m).",
    )
    parser.add_argument(
        "--host",
        type=str,
        help="Target host (matches Locust's --host flag).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    ensure_directories()

    parsed_date: datetime | None = None
    if args.date:
        try:
            parsed_date = datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            logger.error("--date must be YYYY-MM-DD, got %r", args.date)
            return 2
        if not args.api:
            logger.error("--date requires --api")
            return 2

    rules_text = read_file(args.rules) if args.rules.exists() else ""
    thresholds = Thresholds.from_rules(rules_text)

    try:
        report = load_report(
            api=args.api,
            date=parsed_date,
            requested_users=args.users,
            spawn_rate=args.spawn_rate,
            requested_duration=args.run_time,
            host=args.host,
        )
    except SystemExit:
        return 1

    findings = _derive_findings(report, thresholds)
    verdict = _verdict(findings)
    md = render_markdown(report, findings, verdict, rules_text)

    if args.out:
        out_path = args.out
    else:
        from utils.run_layout import analysis_filename  # local import
        from utils.run_layout import parse_run_basename
        # Recover the date for the filename; fall back to today's local date.
        parsed = parse_run_basename(report.run_name)
        run_date = parsed[1] if parsed and parsed[1] else datetime.now()
        out_path = REPORTS_DIR / analysis_filename(
            api=(parsed[0] if parsed else report.run_name),
            date=run_date,
            when=datetime.now(),
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    logger.info("Wrote analysis to %s", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())