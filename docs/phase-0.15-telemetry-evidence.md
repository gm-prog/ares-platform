# Phase 0.15 — Independent Telemetry Evidence and Coverage

## Purpose

ARES already has chronological evaluation and alert-policy tooling. Its current evidence is limited by few normal source runs, few degraded contexts, and one main combined fault profile. Phase 0.15 makes it easier to collect separate campaign files and reports which evidence is represented before rerunning those evaluations.

The source JSONL file remains the ARES run/group boundary used by Phase 0.13. The independent campaign runner writes one file per campaign and never combines runs. Separate source/run contexts improve evaluation separation, but they do **not** establish statistical independence.

> Phase 0.15 improves and qualifies experiment evidence. It does not establish anomaly-detector generalization or production readiness.

No detector, training configuration, feature, serving behavior, or model weights are changed in this phase.

## Controlled campaigns

The existing `run_telemetry_campaign.py` supports configurable degraded latency and error-rate settings. Defaults remain 500 ms and 50%. Each campaign continues to collect normal at `(0 ms, 0%)`, the configured degraded profile, then recovery at `(0 ms, 0%)`; it resets injected faults in `finally`.

The independent runner invokes that campaign repeatedly and writes stable, numbered JSONL files. For example:

```bash
python scripts/run_independent_telemetry_campaign.py \
  --runs 6 \
  --windows-per-phase 8 \
  --requests 10 \
  --interval 0.1 \
  --degraded-latency-ms 500 \
  --degraded-error-rate-pct 50 \
  --output-dir data/telemetry/phase-0.15
```

Other profiles can be collected by changing the two fault settings, including a zero-fault control `(0, 0)`, latency-only `(500, 0)`, error-only `(0, 50)`, and combined `(500, 50)`. These are controlled settings recorded as experiment metadata. The campaign still labels the middle collection stage `degraded`; that label records the experiment phase and does not claim an anomaly was observed. Settings are not detector features and do not replace measured outcomes.

The runner stops on the first failed campaign and identifies the numbered file. Earlier completed files remain available as explicitly partial evidence; the runner does not silently retry or fabricate missing runs. Non-empty target files are not overwritten.

## Coverage inventory

Run the deterministic coverage report over the collected files:

```bash
python scripts/qualify_telemetry_coverage.py data/telemetry/phase-0.15/*.jsonl
```

The JSON and Markdown reports are written under the Git-ignored `data/telemetry/training/phase-0.15/` directory. Reports record source SHA-256 hashes, source order by earliest observation time, per-source phase counts and time span, normal detector-feature distributions, derived normal request-rate context, optional-field availability, configured degraded profiles, degraded contiguous contexts, recovery coverage, and data-quality issues. Malformed rows, schema-invalid rows, blank lines, duplicate timestamps, and exact duplicate observations are counted; source rows are never edited or deduplicated.

`request_rate_rps` is derived from `request_count / window_seconds` when the duration is positive. It is workload context only and does not change the frozen detector feature order `avg_latency_ms`, `error_rate_pct`.

The report preserves existing field semantics:

- `packet_loss_pct` stays unavailable unless network-layer packet loss is directly measured on the relevant path. HTTP errors and request timeouts are not packet-loss measurements.
- `cpu_usage_pct` is diagnostic system-wide collector-host CPU, not payment-service CPU.
- `avg_success_latency_ms` and `avg_error_latency_ms` remain the separately observed subgroup latency fields and may be null when unavailable.
- Configured fault values describe an experiment; observed latency and error rate remain the measured telemetry.

Degraded contexts are contiguous degraded blocks within one source file. They never span source boundaries. A context can include multiple explicitly configured profiles if the source records them that way. Repeated windows within a context are evidence rows, not a count of statistically independent experiments.

## Evidence qualification

The report uses explicit prototype targets:

| Evidence dimension | Target |
|---|---:|
| Normal source runs | 6 |
| Normal windows per source | at least 8 |
| Degraded source runs | 3 |
| Degraded contexts | 3 |
| Distinct configured degraded profiles | 2 |

These are engineering targets for deciding whether ARES has enough variety to rerun Phase 0.13/0.14 meaningfully. They are not statistical guarantees, confidence thresholds, or industry standards. Six files do not prove generalization.

- `INSUFFICIENT_EVIDENCE`: fewer than six normal source runs.
- `PARTIAL_EVIDENCE`: the normal run count is met, but one or more depth, degraded-run, context, or profile targets are unmet.
- `EVALUATION_READY`: all listed evidence targets are met, making a broader offline evaluation practical.

`EVALUATION_READY` means only that the listed experiment-coverage gates were met. It is not model approval, detector generalization, or production readiness.

## Use in later evaluation

After inspecting the coverage report, select the normal candidate and the source files for the established Phase 0.13 independent-run backtest and Phase 0.14 alert-policy backtest. Keep source files intact so their established source/run boundaries remain valid. Interpret repeated degraded evaluations as repeated evaluation contexts, not independent production samples. Unexpected measurements remain in the evidence and should be reported rather than corrected after collection.

The coverage tool inventories evidence; it does not train, score, tune, select, promote, or deploy a model. The autoencoder has not demonstrated a reproducible advantage over the trivial baseline, and the live detector remains not ready.
