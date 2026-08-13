"""Smoke tests for the cURL parser and converter.

Run from the project root:

    python tests/run_smoke.py

Verifies that the parser handles three real-world cURL shapes:
  - browser_devtools.curl      : bash-style with single quotes
  - postman_get_orders.curl    : Postman with --url flag
  - cmd_windows_voucher.curl   : Windows cmd with ^-escapes and ^" body wrapper

And verifies that curl_converter produces a clean Locust module from
each fixture, with no hardcoded tokens, an HttpUser subclass, and (for
the body-bearing fixture) a split-out JSON payload file.

Exit code 0 on success, 1 on any failure.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config import PAYLOADS_DIR, USERS_DIR  # noqa: E402
from curl_converter import convert  # noqa: E402
from utils.helpers import read_file  # noqa: E402
from utils.parser import parse_curl  # noqa: E402
from utils.validator import (  # noqa: E402
    has_auth_token_hardcoded,
    has_user_class,
    is_valid_python,
)

FIXTURES = PROJECT_ROOT / "tests" / "fixtures"


def _check(condition: bool, message: str) -> None:
    if not condition:
        print(f"  FAIL: {message}")
        raise SystemExit(1)
    print(f"  ok  : {message}")


def test_parser_browser_devtools() -> None:
    print("\n[parser] browser dev-tools (bash + single quotes)")
    text = read_file(FIXTURES / "browser_devtools.curl")
    p = parse_curl(text)
    _check(p.method == "GET", f"method is GET (got {p.method})")
    _check(p.host == "https://api.example.com", f"host parsed (got {p.host!r})")
    _check(p.path == "/v1/users/42", f"path parsed (got {p.path!r})")
    _check("Accept" in p.headers, "Accept header present")
    _check(
        p.headers.get("Authorization", "").startswith("Bearer "),
        "Authorization header present",
    )
    _check(
        "eyJhbGciOiJIUzI1NiJ9" in p.headers.get("Authorization", ""),
        "JWT prefix detected",
    )


def test_parser_postman() -> None:
    print("\n[parser] postman --url")
    text = read_file(FIXTURES / "postman_get_orders.curl")
    p = parse_curl(text)
    _check(p.method == "GET", f"method is GET (got {p.method})")
    _check(p.host == "https://api.example.com", f"host parsed (got {p.host!r})")
    _check(p.path == "/v1/orders", f"path parsed (got {p.path!r})")
    _check(p.headers.get("X-Api-Key") == "demo-key", "X-Api-Key header present")


def test_parser_cmd_windows() -> None:
    print("\n[parser] windows cmd ^-escapes with JSON body")
    text = read_file(FIXTURES / "cmd_windows_voucher.curl")
    p = parse_curl(text)
    _check(p.method == "POST", f"method is POST (got {p.method})")
    _check(p.host == "https://qa.bmchealth.in", f"host parsed (got {p.host!r})")
    _check(
        p.path == "/api/v1/front-desk/voucher/save-data",
        f"path parsed (got {p.path!r})",
    )
    _check(p.payload_is_json, "payload parses as JSON")
    _check(
        isinstance(p.payload, dict) and p.payload.get("name") == "Vikash Patel",
        "payload.name == 'Vikash Patel'",
    )
    _check(
        isinstance(p.payload, dict) and p.payload.get("amount") == 10,
        "payload.amount == 10",
    )


def test_parser_bash_quoted_header() -> None:
    print("\n[parser] bash single-quoted cURL with quoted-list headers")
    from curl_converter import _clean_all_headers, _scrub_headers  # noqa: PLC0415

    text = read_file(FIXTURES / "bash_quoted_header.curl")
    p = parse_curl(text)
    cleaned = _scrub_headers(_clean_all_headers(p.headers))
    expected_ch_ua = '"Not;A=Brand";v="8", "Chromium";v="150", "Google Chrome";v="150"'
    _check(
        cleaned.get("sec-ch-ua") == expected_ch_ua,
        f"sec-ch-ua preserves inner quotes (got {cleaned.get('sec-ch-ua')!r})",
    )
    _check(
        cleaned.get("sec-ch-ua-platform") == "Windows",
        "sec-ch-ua-platform strips stray quotes (got "
        f"{cleaned.get('sec-ch-ua-platform')!r})",
    )


def test_converter_e2e(tmp_users: Path, tmp_payloads: Path) -> None:
    print("\n[converter] end-to-end with --name override")
    text = read_file(FIXTURES / "cmd_windows_voucher.curl")
    created = convert(
        text,
        user_dir=tmp_users,
        payload_dir=tmp_payloads,
        name="OPDRegistration",
    )
    _check(bool(created), "files created")
    py_path = tmp_users / "OPDRegistration.py"
    _check(py_path.exists(), f"{py_path.name} exists")
    _check(is_valid_python(py_path), "module parses as Python")
    _check(has_user_class(py_path), "module has HttpUser subclass")
    _check(
        not has_auth_token_hardcoded(py_path),
        "no hardcoded Bearer token in module",
    )
    body = py_path.read_text(encoding="utf-8")
    _check("class OPDRegistrationUser" in body, "class is OPDRegistrationUser")
    _check("from auth import get_headers" in body, "imports get_headers")
    # Header cleanup: stray quotes around sec-ch-ua-platform should be gone.
    _check("'Windows'" in body, "sec-ch-ua-platform has clean value (no stray quotes)")
    _check('"%20Cash%20Memo"' not in body, "Referer URL-decoded (no %20)")


def test_converter_large_payload(tmp_users: Path, tmp_payloads: Path) -> None:
    print("\n[converter] large payload splits to payloads/")
    text = read_file(FIXTURES / "large_payload_orders.curl")
    created = convert(
        text,
        user_dir=tmp_users,
        payload_dir=tmp_payloads,
        name="BulkOrders",
    )
    _check(bool(created), "files created")
    py_path = tmp_users / "BulkOrders.py"
    json_path = tmp_payloads / "BulkOrders.json"
    _check(py_path.exists(), f"{py_path.name} exists")
    _check(json_path.exists(), f"{json_path.name} exists (large payload split)")
    body = py_path.read_text(encoding="utf-8")
    _check('PAYLOADS_DIR / "BulkOrders.json"' in body, "payload file reference correct")
    _check("_load_payload" in body, "module uses _load_payload()")
    _check(is_valid_python(py_path), "module parses as Python")
    _check(has_user_class(py_path), "module has HttpUser subclass")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    _check(len(payload["orders"]) == 30, f"30 orders in payload (got {len(payload['orders'])})")


def test_analyzer_load_profile(tmp_reports: Path) -> None:
    print("\n[analyzer] load profile (requested + observed + missing)")
    from report_analyzer import (  # noqa: PLC0415
        ReportData, RequestStat, Thresholds, _format_load_profile,
        _load_observed_profile, load_latest_report, render_markdown,
    )

    tmp_reports.mkdir(parents=True, exist_ok=True)

    # Seed a minimal but realistic stats CSV so load_latest_report() finds
    # something and picks a stable run_name.
    stats_csv = tmp_reports / "analyzer_profile_stats.csv"
    stats_csv.write_text(
        "Type,Name,Request Count,Failure Count,Median Response Time,"
        "Average Response Time,Min Response Time,Max Response Time,"
        "Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,"
        "95%,98%,99%,99.9%,99.99%,100%\n"
        "POST,POST /x,10,0,18,20,11,100,134,5.0,0.0,18,20,22,23,37,85,"
        "100,100,100,100,100\n,Aggregated,10,0,18,20,11,100,134,5.0,0.0,"
        "18,20,22,23,37,85,100,100,100,100,100\n",
        encoding="utf-8",
    )
    stats_csv.with_name("analyzer_profile_failures.csv").write_text(
        "Method,Name,Error,Occurrences\n", encoding="utf-8"
    )
    # Copy the fixture history CSV into the temp reports dir.
    history_fixture = FIXTURES / "analyzer_load_profile_stats_history.csv"
    history_csv = stats_csv.with_name("analyzer_profile_stats_history.csv")
    history_csv.write_text(history_fixture.read_text(encoding="utf-8"), encoding="utf-8")

    # Redirect the analyzer's REPORTS_DIR at the temp dir for this test only.
    import report_analyzer as ra  # noqa: PLC0415
    original_reports_dir = ra.REPORTS_DIR
    ra.REPORTS_DIR = tmp_reports
    try:
        # Case A: requested only (no flags).
        report_a = load_latest_report()
        assert report_a is not None, "load_latest_report returned None"
        body_a = render_markdown(report_a, [], "PASS", "")
        # observed peak users should be derived from the fixture (50).
        assert "50" in body_a, "observed peak users (50) should appear in report"
        # requested column should NOT have a users value (no flags passed).
        profile = _load_observed_profile("analyzer_profile")
        assert profile["observed_peak_users"] == 50, (
            f"observed peak = {profile['observed_peak_users']}"
        )

        # Case B: with all four flags.
        report_b = load_latest_report(
            requested_users=50,
            spawn_rate=5.0,
            requested_duration="5m",
            host="https://example.test",
        )
        body_b = render_markdown(report_b, [], "PASS", "")
        _check("50" in body_b, "requested users (50) appears in report")
        _check("https://example.test" in body_b, "host appears in report")
        _check("5m" in body_b, "run-time appears in report")

        # Case C: missing everything → recovery hint.
        report_c = load_latest_report()
        # Build a ReportData with profile=None directly to simulate "no data".
        report_c.profile = None
        body_c = render_markdown(report_c, [], "PASS", "")
        _check(
            "Load profile not provided" in body_c,
            "missing-profile recovery hint appears in report",
        )

        # Case D: _format_load_profile unit shape (both columns populated).
        from report_analyzer import RunProfile  # noqa: PLC0415
        full_profile = RunProfile(
            requested_users=50,
            spawn_rate=5.0,
            requested_duration="5m",
            host="https://example.test",
            observed_peak_users=50,
        )
        section = _format_load_profile(full_profile)
        _check("| Concurrent users |" in section, "table has Concurrent users row")
        _check("50" in section, "table contains requested users")
        _check(
            "Spawn rate" in section and "5" in section,
            "table has spawn rate",
        )

    finally:
        ra.REPORTS_DIR = original_reports_dir


def test_run_layout_roundtrip() -> None:
    print("\n[run_layout] filename helpers round-trip")
    from utils.run_layout import (  # noqa: PLC0415
        parse_run_basename, run_basename, stats_filename,
    )

    from datetime import datetime  # noqa: PLC0415

    d = datetime(2026, 8, 7)
    name = run_basename("OPDPatientRegistration", d)
    _check(name == "OPDPatientRegistration_2026-08-07", f"basename (got {name!r})")
    parsed = parse_run_basename(name)
    _check(parsed is not None, "parse_run_basename returned a tuple")
    _check(parsed == ("OPDPatientRegistration", d), f"round-trip (got {parsed!r})")

    f = stats_filename("OPDPatientRegistration", d)
    _check(
        f == "OPDPatientRegistration_2026-08-07_stats.csv",
        f"stats filename (got {f!r})",
    )


def test_run_layout_garbage() -> None:
    print("\n[run_layout] garbage input returns None")
    from utils.run_layout import parse_run_basename  # noqa: PLC0415

    for bad in ("not_a_run", "no_date_here", "_2026-08-07", "API_2026-13-99", ""):
        _check(parse_run_basename(bad) is None, f"garbage rejected: {bad!r}")


def test_analyzer_api_filter(tmp_reports: Path) -> None:
    print("\n[analyzer] --api filter selects the right API's run")
    import report_analyzer as ra  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415

    tmp_reports.mkdir(parents=True, exist_ok=True)
    _seed_minimal_run(tmp_reports, "OPDPatient_2026-08-07")
    _seed_minimal_run(tmp_reports, "OPDPatientRegistration_2026-08-07")
    _seed_minimal_run(tmp_reports, "OPDPatient_2026-08-06")  # older OPDPatient

    original = ra.REPORTS_DIR
    ra.REPORTS_DIR = tmp_reports
    try:
        # --api Login (no matching files) should fail clearly
        try:
            ra.load_report(api="Login")
        except SystemExit:
            pass
        else:
            raise AssertionError("expected SystemExit when --api has no match")

        # --api OPDPatientRegistration picks that API's only run
        report = ra.load_report(api="OPDPatientRegistration")
        _check(
            report.run_name == "OPDPatientRegistration_2026-08-07",
            f"correct run selected (got {report.run_name!r})",
        )

        # --api OPDPatient picks that API's most recent run (the 2026-08-07 one)
        report = ra.load_report(api="OPDPatient")
        _check(
            report.run_name == "OPDPatient_2026-08-07",
            f"most recent OPDPatient selected (got {report.run_name!r})",
        )

        # No --api: most recent across all APIs by date (newest date wins).
        # The seeds above include OPDPatient_2026-08-07 and
        # OPDPatientRegistration_2026-08-07 — same date, so the API name
        # is whichever the glob+stable-sort lands on; just assert it picks
        # a dated run from the seeded set, not a legacy un-dated file.
        report = ra.load_report()
        _check(
            report.run_name.endswith("_2026-08-07"),
            f"no-api: most recent dated run (got {report.run_name!r})",
        )

        # Legacy un-dated CSVs still work (backward compat)
        (tmp_reports / "LegacyAPI_stats.csv").write_text(
            "Type,Name,Request Count,Failure Count,Median Response Time,"
            "Average Response Time,Min Response Time,Max Response Time,"
            "Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,"
            "95%,98%,99%,99.9%,99.99%,100%\n"
            "POST,POST /x,1,0,1,1,1,1,0,0.1,0.0,1,1,1,1,1,1,1,1,1,1,1\n"
            ",Aggregated,1,0,1,1,1,1,0,0.1,0.0,1,1,1,1,1,1,1,1,1,1,1\n",
            encoding="utf-8",
        )
        (tmp_reports / "LegacyAPI_failures.csv").write_text(
            "Method,Name,Error,Occurrences\n", encoding="utf-8"
        )
        report = ra.load_report(api="LegacyAPI")
        _check(
            report.run_name == "LegacyAPI",
            f"legacy run selected (got {report.run_name!r})",
        )

    finally:
        ra.REPORTS_DIR = original


def test_analyzer_api_and_date(tmp_reports: Path) -> None:
    print("\n[analyzer] --api X --date Y picks exact run; wrong date errors")
    import report_analyzer as ra  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415

    tmp_reports.mkdir(parents=True, exist_ok=True)
    _seed_minimal_run(tmp_reports, "OPDPatient_2026-08-06")
    _seed_minimal_run(tmp_reports, "OPDPatient_2026-08-07")

    original = ra.REPORTS_DIR
    ra.REPORTS_DIR = tmp_reports
    try:
        report = ra.load_report(api="OPDPatient", date=datetime(2026, 8, 6))
        _check(
            report.run_name == "OPDPatient_2026-08-06",
            f"older run selected (got {report.run_name!r})",
        )

        # Wrong date for the API: clean error
        try:
            ra.load_report(api="OPDPatient", date=datetime(2025, 1, 1))
        except SystemExit:
            _check(True, "--api + wrong --date raises SystemExit")
        else:
            raise AssertionError("expected SystemExit for --api with no matching date")

    finally:
        ra.REPORTS_DIR = original


def test_run_test_wrapper_dry_run() -> None:
    print("\n[run_test] dry-run prints commands without spawning")
    import subprocess  # noqa: PLC0415

    result = subprocess.run(
        [
            sys.executable, "run_test.py",
            "--api", "OPDPatientRegistration",
            "--users", "50", "--spawn-rate", "5",
            "--run-time", "5m", "--host", "https://qa.bmchealth.in",
            "--dry-run",
        ],
        capture_output=True, text=True, cwd=PROJECT_ROOT,
    )
    _check(result.returncode == 0, f"dry-run exit 0 (got {result.returncode})")
    combined = result.stdout + result.stderr
    _check("locust" in combined, "dry-run output mentions locust command")
    _check(
        "OPDPatientRegistration" in combined,
        "dry-run output mentions the API name",
    )
    _check(
        "report_analyzer.py" in combined,
        "dry-run output mentions the analyzer command",
    )


def _seed_minimal_run(reports_dir: Path, run_basename: str) -> None:
    """Write the minimal CSV trio for a run into ``reports_dir``."""
    body = (
        "Type,Name,Request Count,Failure Count,Median Response Time,"
        "Average Response Time,Min Response Time,Max Response Time,"
        "Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,"
        "95%,98%,99%,99.9%,99.99%,100%\n"
        "POST,POST /x,10,0,18,20,11,100,134,5.0,0.0,18,20,22,23,37,85,"
        "100,100,100,100,100\n,Aggregated,10,0,18,20,11,100,134,5.0,0.0,"
        "18,20,22,23,37,85,100,100,100,100,100\n"
    )
    (reports_dir / f"{run_basename}_stats.csv").write_text(body, encoding="utf-8")
    (reports_dir / f"{run_basename}_failures.csv").write_text(
        "Method,Name,Error,Occurrences\n", encoding="utf-8"
    )


def main() -> int:
    import tempfile
    import shutil

    test_parser_browser_devtools()
    test_parser_postman()
    test_parser_cmd_windows()
    test_parser_bash_quoted_header()
    test_run_layout_roundtrip()
    test_run_layout_garbage()

    # End-to-end tests write to a temp directory so they never touch
    # the real users/ or payloads/.
    tmp = Path(tempfile.mkdtemp(prefix="locust_smoke_"))
    tmp_users = tmp / "users"
    tmp_payloads = tmp / "payloads"
    tmp_reports = tmp / "reports"
    tmp_users.mkdir()
    tmp_payloads.mkdir()
    try:
        test_converter_e2e(tmp_users, tmp_payloads)
        test_converter_large_payload(tmp_users, tmp_payloads)
        test_analyzer_load_profile(tmp_reports)
        test_analyzer_api_filter(tmp_reports)
        test_analyzer_api_and_date(tmp_reports)
        test_run_test_wrapper_dry_run()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== ALL SMOKE TESTS PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())