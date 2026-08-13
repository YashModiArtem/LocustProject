# Analyzer Rules

These rules drive [`report_analyzer.py`](report_analyzer.py). Edit this file
to retune thresholds or rewrite report sections without touching Python.

The analyzer reads two kinds of content from this file:

- **Thresholds** — `key: value` pairs used to classify severity.
- **Markdown sections** — `## Section Name` blocks used verbatim in the
  Bottlenecks and Recommendations parts of the report.

## Thresholds

```
p95_acceptable: 500ms
p95_warning: 1500ms
failure_rate_warning: 1.0%
failure_rate_critical: 5.0%
success_rate_target: 99.0%
```

Notes:
- `p95_acceptable` — below this P95 we flag nothing.
- `p95_warning` — at or above this P95 we issue a HIGH finding.
- `failure_rate_warning` / `failure_rate_critical` — escalate failure rates.
- `success_rate_target` — minimum acceptable success rate overall.

## Bottlenecks

Typical bottlenecks surfaced by Locust reports:

- Slow database queries (high P95 with stable RPS).
- External service latency (third-party calls in request path).
- Connection pool exhaustion (rising P95 with plateaued throughput).
- Insufficient Locust users to reach target load (low RPS, low P95).
- GC pauses or memory pressure in the system under test.

## Recommendations

When findings are HIGH or CRITICAL, consider:

- Increase Locust users / spawn rate gradually and re-run.
- Capture server-side metrics (CPU, memory, DB slow log) during the run.
- Compare P95 against historical baselines before declaring regressions.
- Add retry-with-backoff only after confirming non-idempotent safety.
- For intermittent 5xx errors, check upstream services and rate limits.

## Severity Definitions

| Severity | Meaning |
|---|---|
| CRITICAL | Test cannot be considered successful; immediate action needed. |
| HIGH | Production risk likely; investigate before next release. |
| MEDIUM | Performance concern; monitor and plan a fix. |
| LOW | Minor inefficiency; nice-to-have improvement. |
| INFO | Observation only; no action required. |