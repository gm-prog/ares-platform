# Phase 0.18 Expanded Normal Evaluation

## Purpose

Phase 0.18 evaluates the existing autoencoder against the mean-vector baseline using an expanded real normal corpus and source-aware chronological folds. It adds workload-stratified reporting to the existing evaluation; it does not add or train a model.

## Evidence and method

The normal candidate combines 120 explicitly normal windows from 15 source/runs: 48 windows from six Phase 0.15 runs and 72 windows from nine Phase 0.17 workload runs. The fault evaluation uses the 48 degraded windows from the six Phase 0.15 runs. Each source/run is kept intact, and the expanding walk-forward evaluation produces 14 folds. Repeated degraded evaluations across folds are not independent samples.

The comparison uses the existing `2 → 4 → 1 → 4 → 2` autoencoder and mean-vector baseline, fixed training configuration, normalization, and training-error threshold rule. The report-only utility joins the stored per-observation decisions to original telemetry and summarizes normal false positives and degraded TP/FN/recall by source, configured fault profile, achieved workload band, and fold. It also reports fold threshold ranges and preserves the existing evaluator comparison.

## Workload context

Achieved request rate is `request_count / window_seconds` and remains context only. The established analysis bands are LOW `< 7` RPS, MEDIUM `>= 7` and `< 12` RPS, and HIGH `>= 12` RPS. The detector feature contract remains `avg_latency_ms` and `error_rate_pct`; request rate is not used for normalization, training, scoring, or threshold selection.

## Reproduction

Prepare the candidate with the existing training-data utility using the Phase 0.15 and Phase 0.17 telemetry, run the existing independent-run backtest and alert-policy backtest, then join the evaluation decisions to all source files:

```powershell
python .\scripts\analyze_phase_0_18_evaluation.py `
  --evaluation .\data\telemetry\training\phase-0.18\independent-run.json `
  --telemetry <all Phase 0.15 and Phase 0.17 JSONL paths> `
  --output-dir .\data\telemetry\training\phase-0.18
```

The analysis outputs are local ignored artifacts under `data/telemetry/training/phase-0.18/`.

## Limits

Source/run is the primary analysis unit; windows are nested observations. Workload bands describe measured context and do not establish causation. Phase 0.17 HIGH-load rows remain normal observations. The reused degraded rows are repeated fold evaluations. Phase 0.18 does not evaluate recovery, tune thresholds, create production weights, change serving, or establish production readiness. The live detector remains not ready.
