# ARES Phase 0.13 - Independent-Run Generalization Check

This capability tests the existing autoencoder and mean-vector baseline across telemetry source files. It is an evaluation tool only; serving readiness and the live detector remain unchanged.

## Why run-level evaluation

Row-level chronological folds can still share local conditions and measurement characteristics when training and validation rows come from the same campaign or telemetry file. Holding out a complete later source file gives a more independent check of generalization.

## Source grouping and chronological folds

The existing normal-candidate `source` path is the run/group identifier. No new run ID or telemetry schema is introduced. Groups are ordered by the earliest timestamp among their explicit normal candidate rows, with source path as a deterministic tie-breaker. At least three distinct normal source groups are required.

For each validation group after the first, training contains every normal row from all strictly earlier groups, provided those rows are sufficient for `DetectorNormalization` (at least two). Validation contains all normal rows from exactly one later source group. A source group is never split across training and validation, and groups at or after the validation group do not inform its fit.

Each fold fits normalization on its training normals, trains one fresh Phase 0.11 autoencoder and evaluates the existing mean-vector baseline from those same training rows. Each method's threshold uses only its own training reconstruction errors: mean + 3 × population SD. Validation normals and degraded rows are transformed with the training-fold normalization and do not influence fitting or threshold selection.

## Reporting repeated degraded observations

The same available degraded rows are evaluated in each fold. Their TP, FN, and recall are therefore reported separately per fold, with min/max recall across folds. They are not summed or described as independent aggregate samples. Unseen-normal FP counts and false-positive rate are aggregated over the distinct validation normal rows. No single accuracy score is calculated.

## Model comparison and limitations

Only the fixed `2 → 4 → 1 → 4 → 2` autoencoder and the existing mean-vector baseline are compared. An AE advantage is called repeated only when it improves the observed tradeoff in at least two folds without increasing normal false positives in any fold. Matching behavior is reported as no demonstrated advantage; other outcomes are inconclusive. No model tuning or promotion is performed.

There are few independent telemetry runs in the current dataset, and controlled degraded examples do not represent a broad range of production failures. This small sample cannot establish generalization or production performance.

**The autoencoder has not yet demonstrated a reproducible advantage over the trivial baseline.** This preserves the Phase 0.11 and 0.12 conclusion unless broader evidence changes it.

## Run

```bash
python scripts/run_independent_run_backtest.py \
  --candidate data/telemetry/training/normal-candidate.jsonl \
  --telemetry data/telemetry/*.jsonl
```

The JSON and Markdown artifacts are written to the Git-ignored `data/telemetry/training/phase-0.13/` directory by default. Results include candidate and source telemetry SHA-256 hashes, source-group order, fold boundaries, normalization parameters, model configuration, thresholds, and counts.
