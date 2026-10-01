# ARES Phase 0.12 - Reusable Chronological Anomaly Backtesting

This tool evaluates the existing Phase 0.11 autoencoder and mean-vector baseline across multiple temporal splits. It is an evaluation tool, not a production detector; the live detector readiness behavior is unchanged.

## Why chronological evaluation

Telemetry is ordered in time. Training on earlier normal observations and validating on later observations better reflects future use and prevents future data from informing an earlier model or normalization fit.

## Fold construction and leakage rules

The script sorts candidates by timestamp, source path, and source line. It reserves the earliest half (floor division) as the initial training window, then partitions every remaining normal observation into up to three contiguous validation blocks. Training expands through all observations preceding each block. At least four normal candidates are required.

Each fold fits `DetectorNormalization` on its training normals only. That fold's own fresh autoencoder and mean-vector baseline use those same training normals. Validation normals and degraded rows are transformed using that fold's parameters, but never affect normalization, model fitting, or threshold calculation. Each method's threshold is derived only from its own training reconstruction errors using mean + 3 × population SD.

Metrics include error distributions and FP, FN, TP, TN counts per method and fold, followed by aggregate counts across folds. Precision and recall are shown when defined. Aggregate metrics count the same degraded set once per fold, so they summarize repeated fold evaluations rather than independent degraded observations.

## Comparison and current limitations

The autoencoder remains `2 → 4 → 1 → 4 → 2`, with the fixed Phase 0.11 CPU training configuration and seed. The only comparison is the existing mean-vector baseline. Source paths and SHA-256 hashes, feature order, fold boundaries, normalization parameters, training configuration, and metrics are stored in the JSON artifact.

The current normal sample is tiny and the degraded rows come from controlled fault injection. Repeated use of those degraded observations across folds is not independent evidence, and results do not establish generalization or production performance.

**The autoencoder has not demonstrated an advantage over the trivial baseline on the current small sample.** The Phase 0.11 conclusion remains unchanged.

## Run

```bash
python scripts/backtest_anomaly_experiment.py \
  --candidate data/telemetry/training/normal-candidate.jsonl \
  --telemetry data/telemetry/*.jsonl
```

By default, JSON and Markdown artifacts are written under the Git-ignored `data/telemetry/training/phase-0.12/` directory.
