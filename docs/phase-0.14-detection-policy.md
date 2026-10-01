# ARES Phase 0.14 - Model-Agnostic Detection and Alert Policy

**Phase 0.14 defines and evaluates operational alert semantics; it does not establish production readiness and does not enable live detector serving.** No model weights are deployed and no notification or incident integration is added.

## Separate detector evidence from alerting

The detector produces an already-computed `NORMAL`, `ANOMALOUS`, or `UNKNOWN` decision. The alert policy consumes that decision plus timestamp, method, score, threshold, and source metadata. It does not inspect model internals, so the same component evaluates the Phase 0.13 mean-vector baseline and experimental autoencoder. Detection evidence and alert lifecycle remain separate.

## State machine

The pure `evaluate_alert_policy` function processes one ordered decision stream with local state and returns one state per observation plus immutable alert episode records. The states are `INACTIVE`, `PENDING`, `ALERTING`, and `RECOVERING`; `RECOVERING` is still externally active until recovery is confirmed.

The default prototype configuration requires **2 consecutive anomalous windows** to trigger and **2 consecutive normal windows** to recover. Both values are explicit CLI/configuration settings and may be changed for evaluation. Two is an ARES experimental default, not an industry-wide or production recommendation. A sustained anomalous run produces one episode; a recovery closes that episode once.

An episode records method, source, start and optional end timestamp, duration in observed windows, triggering anomaly timestamps, and recovery evidence timestamps. If a stream ends while alerting, the episode remains open with no end timestamp.

## Unknown-data behavior

`UNKNOWN` is never converted to normal. Before an alert, it cancels any pending trigger accumulation. During an alert, it preserves the active alert and clears consecutive recovery evidence. Thus detector unavailability or missing telemetry cannot count as healthy recovery. Service anomalies, telemetry quality problems, and detector unavailability remain distinct conditions.

## Offline backtest

The backtest reuses Phase 0.13 independent-source walk-forward folds, normalization, models, and thresholds. It adds per-observation validation/degraded decisions (`timestamp`, `source`, source line, method, score, threshold, and verdict) while retaining all existing Phase 0.13 distributions and aggregate counts. Whole normal source groups and their chronological fold boundaries remain unchanged.

For unseen normal validation groups it reports validation windows, false alert episodes, normal windows inside alert episodes, recovery counts, and false alert episodes per validation window. For degraded evidence it reports detected/missed episodes, policy trigger delay in windows, and any recovery completed within each contiguous source context inside each fold. Policy trigger delay measures how many evaluated degraded windows the alert policy needs before opening an alert; it is not detector detection latency. The same degraded observations recur across folds; those fold/context results are explicitly repeated evaluations and are never pooled as independent degraded episodes. Baseline and autoencoder use identical policy configuration. Similar or different policy outcomes are descriptive evidence, not a model winner or performance claim.

Inputs are represented by their candidate and telemetry SHA-256 hashes. JSON and Markdown results contain no generation-time timestamp and are written to the Git-ignored `data/telemetry/training/phase-0.14/` directory.

## Reproduce

```bash
python scripts/backtest_alert_policy.py \
  --candidate data/telemetry/training/normal-candidate.jsonl \
  --telemetry data/telemetry/*.jsonl \
  --trigger-consecutive 2 \
  --recovery-consecutive 2
```

## Limitations and readiness

There are few independent normal telemetry files, while degraded data is a small controlled injection set repeated during fold evaluation. Evaluation is sensitive to these local examples and the selected policy settings. It cannot establish production detector quality or alert utility. The autoencoder has not demonstrated a reproducible advantage over the trivial baseline and remains undeployed.

**Phase 0.14 defines and evaluates operational alert semantics; it does not establish production readiness and does not enable live detector serving.** The live anomaly API remains intentionally not ready.
