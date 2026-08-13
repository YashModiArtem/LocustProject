# Project Context

This document is the architecture and workflow reference for the Locust
performance-testing framework in this directory. Future Claude sessions
should read this file (alongside `README.md` and `analyzer_rules.md`)
before doing any work.

---

## Purpose

Provide a modular, reusable scaffold for running Locust-based performance
tests against HTTP APIs. The framework optimizes for:

1. **No hardcoded secrets.** Tokens are environment variables.
2. **One API per file.** Each endpoint lives in `users/<name>.py`.
3. **Reusable helpers.** Common logic lives in `utils/`.
4. **Editable thresholds.** Performance rules are in `analyzer_rules.md`,
   not in Python source.
5. **Reproducible reports.** Every Locust run produces CSV/HTML, and the
   analyzer turns those into a structured Markdown brief.

---

## File Responsibilities

| File | Responsibility |
|---|---|
| [`config.py`](config.py) | Base URL, paths, defaults, env var name for the token. |
| [`auth.py`](auth.py) | Reads token from env, defines `COMMON_HEADERS`, exposes `get_headers(extra)`. |
| [`curl_converter.py`](curl_converter.py) | CLI tool: cURL → `users/<name>.py` (and optional `payloads/<name>.json`). |
| [`report_analyzer.py`](report_analyzer.py) | CLI tool: latest `*_stats.csv` + `analyzer_rules.md` → Markdown report. |
| `users/` | One `HttpUser` subclass per API. Each module imports `get_headers`. |
| `payloads/` | JSON payloads too large to inline inside a user module. |
| `reports/` | Locust output (`*_stats.csv`, `*_failures.csv`, `*.html`) and analyzer Markdown. |
| `utils/parser.py` | Tokenize and structure cURL commands. |
| `utils/validator.py` | AST-based checks on generated modules. |
| `utils/logger.py` | Shared stderr logger. |
| `utils/helpers.py` | Filename slugification, file IO, payload size heuristic. |
| [`analyzer_rules.md`](analyzer_rules.md) | Thresholds + Bottlenecks + Recommendations text. Edit this to retune the analyzer. |
| [`README.md`](README.md) | User-facing usage docs. |

---

## Naming Conventions

- User modules typically live in `users/<API_NAME>.py`. The converter
  derives the filename from the URL path (e.g.
  `users/OPDPatientRegistration.py`) or accepts an explicit `--name`
  override at generation time.
- Payload files mirror the user module name with a `.json` extension.
  Example: `users/OPDPatientRegistration.py` →
  `payloads/OPDPatientRegistration.json`.
- Locust runs use the `<api>_<YYYY-MM-DD>` filename convention; the
  analyzer picks the most recent matching `*_stats.csv` in `reports/`.

---

## Standard Workflow

### Adding a new API

1. Paste the cURL into `curl_converter.py`:
   ```bash
   python curl_converter.py "curl -X POST https://qa.bmhealth.in/api/v1/..."
   ```
2. The tool writes `users/<name>.py` (and possibly `payloads/<name>.json`).
3. Run it:
   ```bash
   locust -f users/<name>.py --headless -u 50 -r 5 -t 5m --csv reports/<run>
   ```

### Updating auth headers

Edit `auth.COMMON_HEADERS` (or change the env var in `config.py`). Do
**not** patch each `users/*.py` module individually.

### Retuning the analyzer

Edit thresholds or section text inside `analyzer_rules.md`. Do not touch
`report_analyzer.py` for threshold changes.

---

## Integration Points

- **Locust** discovers user modules under `users/` when invoked with
  `-f users/<file>.py`. To run several at once, write a small
  orchestrator that imports each — or run them sequentially.
- **Tokens** flow through three sources in priority order: a real
  environment variable (`LOCUST_AUTH_TOKEN`), the local `.env` file at
  the project root, or empty string. `config.py` loads `.env` at
  import time; already-set env vars win. `auth.TOKEN` and
  `get_headers()` then emit the `Bearer` header per request.
- **Reports** flow: `Locust --csv reports/<run>` →
  `report_analyzer.py` reads `reports/<run>_stats.csv` →
  writes `reports/analysis_<timestamp>.md`.

---

## Conventions for Future Sessions

When asked to do something in this project:

1. Read `README.md` and this file first.
2. Read `analyzer_rules.md` if the task touches the analyzer.
3. Inspect `users/` and `payloads/` to see what already exists.
4. Never hardcode tokens; always use `auth.get_headers`.
5. Reuse `utils/` helpers — don't reimplement parsing or validation.
6. Prefer editing existing files to creating new ones.
7. When generating new API modules, use `curl_converter.py` if possible.

---

## Common Prompts You Will Receive

- *"Generate `users/login.py` from this cURL."* → run `curl_converter.py`.
- *"Generate `users/create_order.py`."* → same workflow, different cURL.
- *"Update `auth.py`."* → edit `COMMON_HEADERS` or `TOKEN_ENV_VAR`.
- *"Analyze the latest report."* → run `report_analyzer.py`.
- *"Improve `analyzer_rules.md`."* → edit the markdown; no Python change.