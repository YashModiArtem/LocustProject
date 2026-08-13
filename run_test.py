"""Run a Locust test for one API and analyze the result.

Wraps the two-step workflow so the date-stamped filename convention is
applied automatically:

  1. Invoke ``locust -f users/<api>.py --headless ...`` with
     ``--csv reports/<api>_<YYYY-MM-DD>`` and ``--html
     reports/<api>_<YYYY-MM-DD>.html`` so the run's files don't collide
     with other APIs' runs or with prior runs of the same API.
  2. Invoke ``report_analyzer.py --api <api> --date <YYYY-MM-DD>`` (with
     the same load-profile flags forwarded) so the Markdown analysis
     is date-stamped and selects the right files.

Use ``--dry-run`` to print the two commands without spawning Locust;
useful in tests and for sanity-checking the workflow.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def build_locust_argv(args: argparse.Namespace, run_basename: str) -> list[str]:
    """Build the ``locust`` command for the test run."""
    argv = [
        "locust",
        "-f", str(PROJECT_ROOT / "users" / f"{args.api}.py"),
        "--headless",
        "-u", str(args.users),
        "-r", str(args.spawn_rate),
        "-t", args.run_time,
        "--host", args.host,
        "--csv", str(PROJECT_ROOT / "reports" / run_basename),
        "--html", str(PROJECT_ROOT / "reports" / f"{run_basename}.html"),
    ]
    return argv


def build_analyzer_argv(args: argparse.Namespace, run_date: datetime) -> list[str]:
    """Build the ``report_analyzer.py`` command for the post-run analysis."""
    argv = [
        sys.executable, str(PROJECT_ROOT / "report_analyzer.py"),
        "--api", args.api,
        "--date", run_date.strftime("%Y-%m-%d"),
    ]
    if args.users is not None:
        argv += ["--users", str(args.users)]
    if args.spawn_rate is not None:
        argv += ["--spawn-rate", str(args.spawn_rate)]
    if args.run_time:
        argv += ["--run-time", args.run_time]
    if args.host:
        argv += ["--host", args.host]
    return argv


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run a Locust test for one API with date-stamped filenames, "
            "then analyze the result."
        ),
    )
    parser.add_argument("--api", required=True, help="API name (e.g. OPDPatientRegistration).")
    parser.add_argument("--users", type=int, required=True, help="Concurrent users (-u).")
    parser.add_argument("--spawn-rate", type=float, required=True, help="Spawn rate (-r).")
    parser.add_argument("--run-time", required=True, help="Run duration (-t, e.g. 5m).")
    parser.add_argument("--host", required=True, help="Target host (--host).")
    parser.add_argument(
        "--date",
        help="Run date in YYYY-MM-DD. Defaults to today. Pass to back-fill a past run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the locust + analyzer commands and exit without running them.",
    )
    parser.add_argument(
        "--skip-analyzer",
        action="store_true",
        help="Run Locust but don't invoke the analyzer afterward.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.date:
        run_date = datetime.strptime(args.date, "%Y-%m-%d")
    else:
        run_date = datetime.now()
    run_basename = f"{args.api}_{run_date:%Y-%m-%d}"

    locust_argv = build_locust_argv(args, run_basename)
    analyzer_argv = build_analyzer_argv(args, run_date)

    print("Locust command:")
    print("  " + " ".join(locust_argv))
    if not args.skip_analyzer:
        print("Analyzer command:")
        print("  " + " ".join(analyzer_argv))

    if args.dry_run:
        return 0

    locust_rc = subprocess.call(locust_argv, cwd=PROJECT_ROOT)
    if locust_rc != 0:
        print(f"locust exited with code {locust_rc}; skipping analyzer", file=sys.stderr)
        return locust_rc

    if args.skip_analyzer:
        return 0

    return subprocess.call(analyzer_argv, cwd=PROJECT_ROOT)


if __name__ == "__main__":
    raise SystemExit(main())