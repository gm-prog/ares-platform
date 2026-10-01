# Phase 0.17 — Workload-Stratified Normal Robustness & Fault/Workload Confounding

## Purpose and boundary

Phase 0.17 answers two evidence questions with measured request rate as workload context:

1. Does normal ARES telemetry remain sufficiently characterized across legitimate workload levels?
2. How much do the existing controlled fault experiments also change achieved workload/request rate?

It reuses the shared `TelemetryObservation` schema, the real payment telemetry collector, and the Phase 0.15 coverage qualification. It does not change telemetry, detector behavior, model configuration, or thresholds.

> Phase 0.17 is descriptive evidence analysis. It does not prove detector generalization, statistical independence, production readiness, or superiority of any model.

The frozen detector feature order remains `avg_latency_ms`, `error_rate_pct`. Request rate is workload context only and is never a detector feature.

## Normal-load campaign collection

`scripts/run_workload_normal_campaign.py` collects repeated normal-only source/run files at three requested workload presets:

```bash
python scripts/run_workload_normal_campaign.py \
  --output-dir data/telemetry/phase-0.17 \
  --runs-per-preset 3 \
  --windows 8 \
  --requests 10
```

Default presets are requested traffic settings only:

| Preset | Requested interval |
|---|---:|
| low | 0.20 s |
| medium | 0.10 s |
| high | 0.05 s |

Requested intervals are never treated as achieved request rates. The intended default inventory is 3 low + 3 medium + 3 high = 9 separate source/run files = 72 normal windows, laid out as:

```text
data/telemetry/phase-0.17/
    low/independent-01.jsonl ... independent-03.jsonl
    medium/independent-01.jsonl ... independent-03.jsonl
    high/independent-01.jsonl ... independent-03.jsonl
```

The workload preset is experiment metadata recoverable from the source path; it is not stored as a telemetry field. The runner:

- runs presets and runs sequentially, creating exactly one source file per independent run;
- refuses to overwrite any non-empty planned run file before collection starts;
- stops on the first failed campaign and reports the exact workload preset and run that failed;
- preserves earlier successfully collected source files as explicitly partial evidence;
- always collects with `experiment_phase = "normal"` and never appends degraded or recovery observations;
- verifies each produced JSONL file with the shared telemetry loader and fails the run if validation fails;
- never changes payment fault configuration — normal-load collection assumes the payment service runs without injected faults, and configured fault values are recorded per observation as read-only metadata;
- checks both service health endpoints before collecting and aborts before creating files if either is unavailable.

The existing collector's harmless detector call (recorded as a skip when the detector is not ready) is unchanged; no detector behavior is added or modified.

## Workload classification

`scripts/analyze_workload_robustness.py` classifies each measured window by achieved request rate:

```text
request_rate_rps = request_count / window_seconds
```

Default engineering analysis bands:

| Band | Achieved request rate |
|---|---|
| LOW | < 7.0 rps |
| MEDIUM | >= 7.0 and < 12.0 rps |
| HIGH | >= 12.0 rps |

These boundaries are configurable with `--low-max-rps` and `--medium-max-rps`. The defaults are based on ARES's earlier empirical normal-load observations. They are engineering analysis bands, not universal production limits or detector thresholds, and they are not silently changed based on new data.

Analyze explicit files or shell-style globs (including recursive `**` patterns):

```bash
python scripts/analyze_workload_robustness.py \
  data/telemetry/phase-0.17/**/*.jsonl

python scripts/analyze_workload_robustness.py \
  data/telemetry/phase-0.17/**/*.jsonl \
  data/telemetry/phase-0.15/independent-01.jsonl \
  --low-max-rps 7.0 --medium-max-rps 12.0 \
  --output-dir data/telemetry/training/phase-0.17
```

The deterministic outputs are `workload-robustness.json` and `workload-robustness.md` under `data/telemetry/training/phase-0.17/` by default. No generation timestamp is added. Input telemetry is never modified.

Normal workload inputs and optional Phase 0.15 fault inputs are separate populations. Supply fault sources explicitly to run the confounding audit:

```bash
python scripts/analyze_workload_robustness.py \
  data/telemetry/phase-0.17/**/*.jsonl \
  --fault-telemetry data/telemetry/phase-0.15/**/*.jsonl
```

The report includes source/run-weighted pairwise normal comparisons in the fixed order MEDIUM−LOW, HIGH−MEDIUM, HIGH−LOW. For each achieved band, it first calculates one mean per source/run using that source's normal windows, then summarizes eligible source means; it does not pool windows across runs. Latency ratios are omitted when the lower-band source-mean average is zero, and error-rate differences are percentage-point deltas without ratios. These are descriptive workload associations and do not establish causation.

When `--fault-telemetry` is supplied, the separate Phase 0.15 audit compares source-local normal and degraded achieved request-rate distributions. It reports the degraded-minus-normal mean-rate delta, degraded/normal ratio only when the normal mean is nonzero, and median-rate workload-band shifts, grouped by configured fault profile from metadata. Missing or partial profile metadata remains unknown. Each eligible source/profile contributes one effect to profile aggregates, regardless of its window count. A fault coinciding with changed achieved request rate is experimental-design context, not a causal estimate.

## Report contents

The primary analysis unit remains a source/run; windows are nested observations, not independent experiments.

- **Source/run inventory** — SHA-256, valid rows, requested workload preset recovered from the source path, achieved-band window counts, phase window counts, and mean achieved request rate per source.
- **Detector feature statistics by achieved band** — `avg_latency_ms` and `error_rate_pct` distributions within each achieved workload band, showing whether normal telemetry stays characterized across legitimate workload levels.
- **Requested preset vs achieved band** — cross-tabulation that keeps experiment metadata (requested interval, from the path) strictly separate from measured outcomes (achieved band, from recorded windows).
- **Achieved request rate by experiment phase** — normal, degraded, and recovery request-rate summaries that expose how much controlled fault experiments also change achieved workload. Phase-level differences are measured confounding, not causal estimates.
- **Data quality** — Phase 0.15 counts for blank lines, malformed rows, schema-invalid rows, load issues, duplicate timestamps, and exact duplicate observations, carried forward from the shared loader.

## Limitations

- Workload bands are descriptive analysis bands, not detector thresholds or universal production limits.
- Requested intervals are never achieved rates; only measured `request_count / window_seconds` classifies workload.
- Windows are nested within source/runs; separate files are distinct run contexts, not proof of statistical independence.
- No significance tests, p-values, confidence intervals, causal inference, classifier fitting, or model comparison are performed.
- Configured fault values are metadata only and are never inferred from measured outcomes.
- `EVALUATION_READY` carried forward from Phase 0.15 is an experiment-coverage status, not model approval, detector readiness, or production readiness.

The live anomaly detector remains not ready. No model is trained, tuned, promoted, or deployed, and no weights are created.
