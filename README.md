# Locust Performance Testing Framework

A reusable, modular framework for performance testing HTTP APIs with
[Locust](https://docs.locust.io/). Each API lives in its own file, secrets
are resolved at runtime, and reports are converted into a structured
Markdown analysis you can hand to developers, QA, and managers.

---

## Features

- **cURL → Locust** generator: paste a cURL, get a validated `HttpUser` module.
- **No hardcoded secrets** — Bearer tokens are resolved from the environment.
- **Date-stamped reports** — every run is `<api>_<YYYY-MM-DD>`, so multiple
  APIs and multiple runs per day don't collide.
- **Editable thresholds** — retune performance rules in `analyzer_rules.md`
  without touching Python.
- **Markdown reports** — the analyzer turns Locust CSV/HTML output into a
  structured brief (executive summary, load profile, per-endpoint stats,
  findings, bottlenecks, recommendations, verdict).

---

## Prerequisites

- Python 3.10+ (the project has been verified on Python 3.14).
- [Locust](https://docs.locust.io/) — installed via `pip install locust`.
- A Bearer JWT for the target API. Copy it from your browser DevTools
  while signed in: Network tab → any authenticated request → copy the
  value after `Bearer ` in the `Authorization` header.

---

## Installation

```bash
# 1. Clone the repository
git clone <repo-url> LocustProject
cd LocustProject

# 2. Install Locust (the only runtime dependency)
pip install locust

# 3. Create your local .env from the template
cp .env.example .env       # macOS/Linux
copy .env.example .env     # Windows cmd
```

Then edit `.env` and paste your token:

```
LOCUST_AUTH_TOKEN=eyJhbGciOi...
```

The `.env` file is in `.gitignore` and never gets committed.

---

## Configuration

The framework reads one environment variable: `LOCUST_AUTH_TOKEN`. The
name and target host are defined in [`config.py`](config.py).

Resolution order (first match wins):

1. **Real environment variable** — recommended for CI:
   ```bash
   # Windows cmd
   set LOCUST_AUTH_TOKEN=eyJhbGciOiJIUzI1NiJ9...
   # PowerShell
   $env:LOCUST_AUTH_TOKEN = "eyJhbGciOiJIUzI1NiJ9..."
   # macOS/Linux
   export LOCUST_AUTH_TOKEN=eyJhbGciOiJIUzI1NiJ9...
   ```

2. **Local `.env` file** — recommended for local dev:
   ```
   LOCUST_AUTH_TOKEN=eyJhbGciOiJIUzI1NiJ9...
   ```
   Loaded by [`config.py`](config.py) at import time. An already-exported
   shell variable always wins, so you can still override per-run.

3. **Empty string** — all requests will be unauthorized. The framework
   logs a clear warning at startup if no token is found.

> The token is **never** hardcoded in any script. If you ever see a
> hardcoded `Bearer eyJ...`, flag it — the framework exists to avoid that.

Other settings (host, paths, defaults, env-var name) live in
[`config.py`](config.py). Edit them there.

---

## Project Structure

```
LocustProject/
├── README.md                  # This file
├── project_context.md         # Architecture & workflow notes
├── analyzer_rules.md          # Thresholds + report template (editable)
├── config.py                  # Host, paths, defaults, env-var name
├── auth.py                    # Token resolution + common headers
├── curl_converter.py          # cURL → Locust user module
├── report_analyzer.py         # CSV/HTML → Markdown analysis
├── run_test.py                # Run Locust + auto-analyze (date-stamped)
├── users/                     # One HttpUser module per API
│   ├── OPDPatient.py
│   ├── OPDPatientRegistration.py
│   ├── ERregistration.py
│   └── OPDregistrationPRUN.py
├── payloads/                  # Large JSON payloads extracted from users
├── reports/                   # Locust CSV/HTML output + analysis Markdown
├── tests/
│   ├── run_smoke.py           # Smoke tests (parser, converter, analyzer)
│   └── fixtures/              # Sample cURL inputs for the smoke tests
└── utils/                     # parser, validator, logger, helpers, run_layout
```

---

## Generating API Scripts

Use [`curl_converter.py`](curl_converter.py):

```bash
python curl_converter.py "curl -X POST https://qa.bmchealth.in/api/v1/login -H 'Authorization: Bearer ...' -d '{\"user\":\"...\"}'"
```

What the converter does:

- Parses the cURL (method, URL, headers, cookies, payload, query params).
- Replaces secret values (`Authorization`, cookie tokens) with a
  `PLACEHOLDER_SET_AT_RUNTIME` marker.
- Saves the generated `HttpUser` module into `users/`.
- If the JSON payload is large (>30 lines), splits it into `payloads/`.
- Refuses to overwrite existing files unless `--overwrite` is supplied.

The generated module imports [`get_headers`](auth.py) instead of carrying
its own `Authorization` header.

Useful flags:

- `--name <stem>` — override the output filename stem (e.g.
  `users/OPDregistrationPRUN.py`).
- `--class <Name>` — override the generated `HttpUser` subclass name.
- `--overwrite` — replace existing `users/<file>.py` /
  `payloads/<file>.json`.

---

## Running Locust

### Recommended workflow

Use [`run_test.py`](run_test.py). It stamps every run's files with
`<api>_<YYYY-MM-DD>` so multiple APIs and multiple runs per day don't
collide, then automatically invokes the analyzer:

```bash
python run_test.py --api OPDPatientRegistration --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in
```

Required flags: `--api`, `--users`, `--spawn-rate`, `--run-time`, `--host`.

Output files in `reports/`:
- `<api>_<YYYY-MM-DD>_stats.csv`
- `<api>_<YYYY-MM-DD>_failures.csv`
- `<api>_<YYYY-MM-DD>_stats_history.csv`
- `<api>_<YYYY-MM-DD>_exceptions.csv`
- `<api>_<YYYY-MM-DD>.html`
- `analysis_<api>_<YYYY-MM-DD>_<HHMMSS>.md`

Other useful flags:
- `--date YYYY-MM-DD` — back-fill a past run.
- `--dry-run` — print the locust + analyzer commands without spawning.
- `--skip-analyzer` — run Locust but don't invoke the analyzer afterward.

### Direct Locust invocation

For ad-hoc runs or the Locust UI, invoke `locust` directly. Match the
`<api>_<YYYY-MM-DD>` filename convention so the analyzer can find the
files automatically:

```bash
locust -f users/OPDPatientRegistration.py --host https://qa.bmchealth.in
```

Useful Locust flags:

- `-u <count>` — number of concurrent users.
- `-r <rate>` — spawn rate (users per second).
- `-t <duration>` — total run duration (e.g. `5m`, `1h`).
- `--csv <prefix>` — write `reports/<prefix>_stats.csv` etc.
- `--html <prefix>.html` — write the HTML report.

For headless runs:

```bash
locust -f users/OPDPatientRegistration.py --headless -u 50 -r 5 -t 5m --csv reports/OPDPatientRegistration_2026-08-13 --html reports/OPDPatientRegistration_2026-08-13.html
```

---

## Analyzing Reports

Run the analyzer after a Locust run. It picks the CSV by API and date
— there is no "latest file wins" guessing:

```bash
# Most recent run for an API
python report_analyzer.py --api OPDPatientRegistration --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in

# Specific run by date
python report_analyzer.py --api OPDPatientRegistration --date 2026-08-13 --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in

# Most recent run across all APIs (no --api)
python report_analyzer.py --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in
```

Selection rules:

- `--api X --date Y` — exact match for that API and date; errors
  cleanly if no file exists.
- `--api X` (no `--date`) — most recent run for that API.
- Neither — most recent run across all APIs in `reports/`.

Legacy un-dated files (`<api>_stats.csv` with no date segment) are
still picked up via `--api <name>` so existing runs keep working until
you re-run them under the new convention.

The `--users`, `--spawn-rate`, `--run-time`, and `--host` flags
(equivalent to Locust's `-u`, `-r`, `-t`, `--host`) populate the **Load
Profile** table in section 4 of the report. The analyzer also reads
`*_stats_history.csv` automatically and reports the *observed* peak
users and duration alongside the requested values, so you can see when
a run didn't reach the configured load.

Output:

- Reads `reports/<api>_<YYYY-MM-DD>_stats.csv` and the matching
  `_failures.csv` (or the legacy `<api>_stats.csv` if that's all that
  exists).
- Loads thresholds from [`analyzer_rules.md`](analyzer_rules.md).
- Writes `reports/analysis_<api>_<YYYY-MM-DD>_<HHMMSS>.md` so multiple
  re-analyses of the same run on the same day don't overwrite each
  other.

The Markdown report includes: executive summary, APIs tested, total
requests, **load profile (requested + observed)**, success/failure
rates, response time statistics (avg / P95 / P99), throughput,
per-endpoint table, error analysis, ranked findings, bottlenecks,
recommendations, and a final verdict.

---

## Running Tests

```bash
python tests/run_smoke.py
```

The smoke suite covers the cURL parser, the converter end-to-end
(`--name` override, large-payload splitting), the run-layout filename
helpers, the analyzer's load-profile and `--api`/`--date` selection,
and the `run_test.py` dry-run path. Exit code 0 on success.

---

## Best Practices

- **One API per file** inside `users/`. Keep modules focused.
- **No hardcoded tokens.** Always import `get_headers` from `auth.py`.
- **Keep payloads separate** when they exceed ~30 lines.
- **Reuse helpers** (`utils/helpers.py`, `utils/parser.py`) instead of
  duplicating logic.
- **Update [`analyzer_rules.md`](analyzer_rules.md)** to retune
  thresholds — never edit the Python analyzer to change a number.

---

## Troubleshooting

**`No module named locust`** — Locust isn't installed. Run
`pip install locust`.

**`LOCUST_AUTH_TOKEN not set`** — `auth.py` logs this warning at
startup when the token is empty. Copy `.env.example` to `.env` and
fill in `LOCUST_AUTH_TOKEN`, or export the variable in your shell.

**401 Unauthorized responses** — the token is missing, expired, or for
the wrong environment. Re-copy it from DevTools while signed in.

**Analyzer: `No stats CSV found for --api X --date Y`** — the run
files for that API and date don't exist. Check `reports/` and either
re-run Locust or omit `--date` to pick the most recent run for the API.

**Analyzer: `No stats CSV found in reports/`** — no `*_stats.csv`
files exist. Run a Locust test first.

**Generated module fails the hardcoded-token check** — the converter
should scrub `Authorization` automatically; if a token still appears
in the generated file, don't edit it manually — re-run
`curl_converter.py` and pass the cURL without the real `Authorization`
header.

---

## Contributing

The framework is intentionally small. Before adding code:

1. Read [`README.md`](README.md) and [`project_context.md`](project_context.md).
2. Read [`analyzer_rules.md`](analyzer_rules.md) if your change touches
   the analyzer.
3. Reuse `utils/` helpers instead of reimplementing.
4. Run `python tests/run_smoke.py` before opening a PR.

---

## Quick Reference

| Task | Command |
|---|---|
| Install Locust | `pip install locust` |
| Create local env file | `cp .env.example .env` |
| Run smoke tests | `python tests/run_smoke.py` |
| Generate API from cURL | `python curl_converter.py "curl ..."` |
| Generate (overwrite) | `python curl_converter.py "curl ..." --overwrite` |
| Run Locust (UI) | `locust -f users/OPDPatientRegistration.py` |
| Run Locust (headless) | `locust -f users/OPDPatientRegistration.py --headless -u 50 -r 5 -t 5m --csv reports/OPDPatientRegistration_2026-08-13 --html reports/OPDPatientRegistration_2026-08-13.html` |
| Run + auto-analyze | `python run_test.py --api OPDPatientRegistration --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in` |
| Analyze latest run (one API) | `python report_analyzer.py --api OPDPatientRegistration --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in` |
| Analyze specific date | `python report_analyzer.py --api OPDPatientRegistration --date 2026-08-13 --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in` |
| Dry-run the wrapper | `python run_test.py --api OPDPatientRegistration --users 50 --spawn-rate 5 --run-time 5m --host https://qa.bmchealth.in --dry-run` |