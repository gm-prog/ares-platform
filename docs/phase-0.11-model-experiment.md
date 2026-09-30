# ARES Phase 0.11 - First Real Anomaly Model Experiment

> Prototype evidence only. This small local experiment does not establish production performance or generalization.

## Dataset

- Explicit normal candidates: 34
- Training normals: 27
- Held-out normals: 7
- Explicit degraded rows: 10
- Training timestamps (UTC): 2026-09-30T17:49:40.547406+00:00 to 2026-09-30T18:11:52.302179+00:00
- Held-out timestamps (UTC): 2026-09-30T18:11:53.455890+00:00 to 2026-09-30T18:12:00.800075+00:00

## Normalization

- Training-only latency mean: 13.5012935188 ms
- Training-only latency population SD: 5.17161293159 ms
- Error-rate divisor: 100
- Fit source: chronological training normals only; held-out and degraded rows were not used.

## Model and training

- Architecture: `2 -> 4 -> 1 -> 4 -> 2` (latent dimension 1)
- Seed: 42; epochs: 500; optimizer: Adam; learning rate: 0.01; loss: mean squared error.
- Threshold for each method: training reconstruction-error mean + 3 x population SD.

## Results

| Method | Training error (mean; range) | Threshold | Held-out normal error (mean; range) | Degraded error (mean; range) | FP | FN | TP | TN | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Autoencoder | 0.000112536 [1.00284e-09, 0.00303733] | 0.00183333 | 8.33009e-09 [1.40046e-10, 1.37202e-08] | 4740.1 [4574.91, 4801.8] | 0 | 0 | 10 | 7 | 1.0000 | 1.0000 |
| Mean-vector baseline | 0.5 [0.00566632, 2.24038] | 2.12068 | 0.0534012 [0.00127842, 0.290166] | 4882.38 [4714.71, 4945] | 0 | 0 | 10 | 7 | 1.0000 | 1.0000 |

## Decision

**AUTOENCODER NOT JUSTIFIED.** On this sample the mean-vector baseline matches the autoencoder's held-out normal and degraded classifications, so the learned model shows no demonstrated detection benefit over the trivial baseline.

The data is small, observations are from local controlled experiments, and the degraded cohort reflects injected faults. No statistical significance or production accuracy is claimed. The live API remains not ready; these experimental weights are not deployed.

Reproducibility artifacts (ignored local files): `data/telemetry/training/phase-0.11/experiment.json` and `weights.json`.
